"""Run with: python -m pytest backend/tests  (all data here is made up)."""
import pytest
from app.cvtext import BLOCK, build_docx, paragraphs, tailor
from app.fetcher import NeedsText, check_url, fetch_job, parse_job, site_name
from app.keywords import compare, keywords

JD = """Accounting Specialist
Responsibilities
- Process accounts payable and accounts receivable
- Bank reconciliations and month-end close
Requirements
- CPA is a plus
- General ledger, advanced Excel (pivot tables), SAP
"""
CV = """Sam Sample
PROFESSIONAL SUMMARY
Accountant who worked at a CPA firm for two years.
CORE COMPETENCIES
Skills: Team Collaboration | Bank Reconciliation | General Ledger Management | Microsoft Excel
EXPERIENCE
Handled AP and AR for three clients.
"""


def test_keywords_and_compare():
    tags, score = compare(keywords(JD, "Accounting Specialist"), CV)
    by = {t["k"]: t["in_cv"] for t in tags}
    assert by["Bank reconciliation"] and by["General ledger"] and by["Excel"]
    assert by["Accounts payable"] and by["Accounts receivable"]  # matched through "AP" and "AR"
    assert by["SAP"] is False and by["Pivot tables"] is False
    assert by["CPA"] is False  # working at a CPA firm is not holding the licence
    assert 0 < score < 100


def test_no_broken_phrases_become_keywords():
    text = JD + ("Excellent research and problem-solving skills and ability to propose solutions to problems.\n"
                 "Time management, analytical and multi-tasking skills required.\n"
                 "Vendor statement review is part of the role. Vendor statement review happens weekly.\n") * 2
    labels = [d["k"] for d in keywords(text, "Staff Accountant")]
    for junk in ("Solving skill", "Tasking skill", "Solution to problem"):
        assert junk not in labels
    assert "Multitasking" in labels and "Analytical skills" in labels
    assert "Vendor statement review" in labels and "Vendor statement" not in labels  # a real repeated phrase, kept whole


def test_tailor_only_adds_true_things():
    tags, _ = compare(keywords(JD, "Accounting Specialist"), CV)
    out = tailor(CV, tags, confirmed=["Pivot tables"]).splitlines()
    skills = out[out.index(BLOCK) + 1]
    assert "Bank reconciliation" in skills and "Pivot tables" in skills
    assert "SAP" not in skills and "CPA" not in skills
    assert out.index(BLOCK) > out.index("PROFESSIONAL SUMMARY")
    line = next(l for l in out if l.startswith("Skills:"))
    assert line.index("Bank Reconciliation") < line.index("Team Collaboration")
    assert tailor("\n".join(out), tags).count(BLOCK) == 1  # cutting twice does not stack blocks
    assert build_docx("\n".join(out))[:2] == b"PK"
    many = [{"k": f"Skill {i}", "s": 1, "in_cv": True} for i in range(20)] + [{"k": "Pivot tables", "s": .1, "in_cv": False}]
    line = tailor(CV, many, confirmed=["Pivot tables"]).splitlines()
    assert "Pivot tables" in line[line.index(BLOCK) + 1]  # a ticked gap is never crowded out by the cap


def test_paragraphs_rejoin_wrapped_lines():
    text = "Name\nSUMMARY\n" + "Managed the month end close for the whole regional office and kept every\nledger tidy.\nEDUCATION"
    assert "kept every ledger tidy." in paragraphs(text)[2]


@pytest.mark.parametrize("bad", ["http://127.0.0.1/", "http://10.1.2.3/", "http://169.254.169.254/x", "ftp://example.com/", "http://user:pw@example.com/"])
def test_private_and_odd_links_are_refused(bad):
    with pytest.raises(ValueError):
        check_url(bad)


def test_linkedin_is_never_fetched():
    with pytest.raises(NeedsText):
        fetch_job("https://www.linkedin.com/jobs/view/123")
    assert site_name("https://ph.linkedin.com/jobs/view/1") == "LinkedIn"


def test_parse_job_reads_structured_data():
    body = "Bank reconciliation and month-end close. " * 12
    html = '<script type="application/ld+json">{"@type":"JobPosting","title":"Clerk","hiringOrganization":{"name":"Acme"},"description":"<p>%s</p>"}</script>' % body
    job = parse_job(html, "https://jobs.example.com/1")
    assert job["title"] == "Clerk" and job["company"] == "Acme" and len(job["description_text"]) > 300
    with pytest.raises(NeedsText):
        parse_job("<html><body><div id='app'></div></body></html>", "https://jobs.example.com/2")


def test_indeed_is_never_fetched():
    with pytest.raises(NeedsText):
        fetch_job("https://ph.indeed.com/viewjob?jk=0000000000000000")


class FakeDb:
    """Stands in for Supabase so the routes can be tested without a network."""

    def __init__(self):
        self.jobs, self.cvs, self.n = [], [{"id": "base-1", "file_path": None, "file_type": "pdf", "content_text": CV}], 0

    def __call__(self, method, path, token, **kw):
        class R:
            def __init__(self, data):
                self.data = data

            def json(self):
                return self.data
        if method == "GET" and path.endswith("/cvs"):
            return R(self.cvs[:1])
        if method == "POST" and path.endswith("/jobs"):
            self.n += 1
            row = dict(kw["json"], id=f"job-{self.n}", status="saved", cv_version_id=None)
            self.jobs.append(row)
            return R([dict(row)])
        if method == "POST" and path.endswith("/cvs"):
            self.n += 1
            row = dict(kw["json"], id=f"cv-{self.n}")
            self.cvs.append(row)
            return R([dict(row)])
        if method == "PATCH" and path.endswith("/jobs"):
            self.jobs[-1].update(kw["json"])
            return R([])
        raise AssertionError((method, path))


@pytest.fixture
def client(monkeypatch):
    from starlette.testclient import TestClient
    from app import main
    db = FakeDb()
    monkeypatch.setattr(main, "sb", db)
    monkeypatch.setattr(main, "who", lambda request: "token")
    c = TestClient(main.app)
    c.db, c.main = db, main
    return c


def test_measuring_a_job_cuts_the_first_version_without_gaps(client):
    r = client.post("/jobs", json={"url": "https://jobs.example.com/1", "title": "Accounting Specialist", "company": "Example Co", "text": JD * 4})
    job = r.json()
    assert r.status_code == 201 and job["cv_version_id"] and job["status"] == "tailored" and job["company"] == "Example Co"
    cut = [c for c in client.db.cvs if c.get("kind") == "tailored"]
    assert len(cut) == 1 and cut[0]["id"] == job["cv_version_id"] and cut[0]["parent_cv_id"] == "base-1"
    skills = cut[0]["content_text"].splitlines()
    skills = skills[skills.index(BLOCK) + 1]
    assert "General ledger" in skills
    for gap in ("SAP", "Pivot tables", "CPA"):  # nothing the CV lacks is written in on its own
        assert gap not in skills
    assert client.db.jobs[-1]["confirmed_gaps"] == []


def test_preview_reads_and_saves_nothing(client, monkeypatch):
    monkeypatch.setattr(client.main, "fetch_job", lambda url: {"title": "Bookkeeper", "company": "Example Co", "description_text": "x" * 400, "website": "Example"})
    r = client.post("/jobs/preview", json={"url": "https://jobs.example.com/2"})
    assert r.status_code == 200 and r.json() == {"title": "Bookkeeper", "company": "Example Co", "website": "Example", "description": "x" * 400}
    assert client.db.jobs == [] and len(client.db.cvs) == 1


def test_preview_says_when_a_site_must_be_pasted(client):
    for link in ("https://www.linkedin.com/jobs/view/1", "https://ph.indeed.com/viewjob?jk=1"):
        r = client.post("/jobs/preview", json={"url": link})
        assert r.status_code == 422 and r.json()["code"] == "needs_text"
    assert client.post("/jobs/preview", json={"url": "ftp://example.com"}).status_code == 400
