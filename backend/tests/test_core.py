"""Run with: python -m pytest backend/tests  (all data here is made up)."""
import pytest
import io
from urllib.parse import unquote

from app.cvtext import BLOCK, build_docx, build_pdf, disposition, file_stem, paragraphs, tailor
from app.fetcher import NeedsText, check_url, fetch_job, parse_job, site_name
from app.keywords import check, compare, keywords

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
        self.jobs, self.known, self.n = [], [], 0
        self.cvs = [{"id": "00000000-0000-4000-8000-000000000001", "kind": "base", "file_name": "Sample, Sam Resume 2026.pdf",
                     "file_path": None, "file_type": "pdf", "content_text": CV}]

    def _id(self):
        self.n += 1
        return f"00000000-0000-4000-8000-0000000001{self.n:02d}"

    def __call__(self, method, path, token, **kw):
        class R:
            def __init__(self, data):
                self.data = data

            def json(self):
                return self.data
        if path.endswith("/confirmed_keywords"):
            if method == "GET":
                return R([dict(r) for r in self.known])
            if method == "POST":
                have = {r["key"] for r in self.known}
                self.known += [dict(r) for r in kw["json"] if r["key"] not in have]
                return R([])
            if method == "DELETE":
                gone = {k.strip('"') for k in kw["params"]["key"][4:-1].split(",")}
                self.known = [r for r in self.known if r["key"] not in gone]
                return R([])
        table = self.cvs if path.endswith("/cvs") else self.jobs if path.endswith("/jobs") else None
        assert table is not None, (method, path)
        wanted = (kw.get("params") or {}).get("id", "")[3:]
        if method == "GET":
            return R([dict(r) for r in table if r["id"] == wanted] if wanted else [dict(r) for r in table if r.get("kind") == "base"][:1])
        if method == "POST":
            row = dict(kw["json"], id=self._id())
            if table is self.jobs:
                row.update(status="saved", cv_version_id=None)
            table.append(row)
            return R([dict(row)])
        if method == "PATCH":
            for r in table:
                if r["id"] == wanted:
                    r.update(kw["json"])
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
    assert len(cut) == 1 and cut[0]["id"] == job["cv_version_id"] and cut[0]["parent_cv_id"] == client.db.cvs[0]["id"]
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


def test_keyword_check_counts_the_postings_own_wording():
    tags, _ = compare(keywords(JD, "Accounting Specialist"), CV)
    base = check(tags, CV)
    assert base["total"] == len(tags) and "version" not in base
    # the CV says "AP" and "AR", so those two count as owned but not as written the posting's way
    assert "Accounts payable" in base["reworded"] and "Accounts receivable" in base["reworded"]
    cut = tailor(CV, tags, confirmed=["Pivot tables"])
    both = check(tags, CV, cut, ["Pivot tables"])
    owned = sum(1 for t in tags if t["in_cv"])
    assert both["base"] == owned - len(both["reworded"])
    assert both["version"] == owned + 1  # every owned keyword in the posting's wording, plus the ticked one
    assert both["version"] <= both["total"]
    # a keyword the owner did not tick never counts, even if the text happens to hold the word
    assert check(tags, CV, cut + "\nSAP", [])["version"] == owned


def test_reworded_keywords_get_into_the_line_past_the_cap():
    many = [{"k": f"Skill {i}", "s": 1, "in_cv": True} for i in range(16)] + [{"k": "Accounts payable", "s": .1, "in_cv": True}]
    text = CV + "\n" + " ".join(f"skill {i}" for i in range(16))
    line = tailor(text, many).splitlines()
    assert "Accounts payable" in line[line.index(BLOCK) + 1] and "Skill 15" not in line[line.index(BLOCK) + 1]


def test_file_names_are_base_name_dash_job_title():
    assert file_stem("Sample, Sam Resume 2026.pdf", "Staff Accountant (AP)") == "Sample, Sam Resume 2026 - Staff Accountant (AP)"
    assert file_stem("cv.final.DOCX", 'Analyst: Finance/Ops? "Lead"') == "cv.final - Analyst Finance Ops Lead"
    assert file_stem("", "") == "CV" and file_stem("Resume.pdf") == "Resume"
    assert len(file_stem("a" * 300 + ".pdf", "b" * 300)) <= 150
    header = disposition("Se\u00f1a, Sam Resume - Staff Accountant (AP)", "pdf")
    header.encode("latin-1")  # a header must fit in Latin-1
    assert 'filename="Se_a_ Sam Resume - Staff Accountant (AP).pdf"' in header
    assert unquote(header.split("filename*=UTF-8''")[1]) == "Se\u00f1a, Sam Resume - Staff Accountant (AP).pdf"


def test_pdf_holds_real_text_a_scanner_can_read():
    from pypdf import PdfReader
    tags, _ = compare(keywords(JD, "Accounting Specialist"), CV)
    text = tailor(CV + "- Reconciled 40 accounts each month for Se\u00f1or \u201cSample\u201d clients\n\u2022 Closed the books early", tags, ["Pivot tables"])
    data = build_pdf(text, "Sample, Sam Resume 2026 - Accounting Specialist")
    assert data[:5] == b"%PDF-"
    read = " ".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    flat = " ".join(read.split())
    assert BLOCK in flat and "Sam Sample" in flat and "Se\u00f1or" in flat
    for word in ("General ledger", "Bank reconciliation", "Accounts payable", "Pivot tables", "Closed the books early"):
        assert word in flat, word


def test_downloads_are_named_and_typed(client):
    job = client.post("/jobs", json={"url": "https://jobs.example.com/1", "title": "Staff Accountant (AP)", "text": JD * 4}).json()
    assert job["keyword_check"]["total"] == len(job["tags"]) and job["keyword_check"]["version"] >= job["keyword_check"]["base"]
    for ext, kind, magic in (("pdf", "application/pdf", b"%PDF-"), ("docx", "application/vnd.openxmlformats", b"PK")):
        r = client.get(f"/cvs/{job['cv_version_id']}/{ext}")
        assert r.status_code == 200 and r.headers["content-type"].startswith(kind) and r.content.startswith(magic)
        named = unquote(r.headers["content-disposition"].split("filename*=UTF-8''")[1])
        assert named == f"Sample, Sam Resume 2026 - Staff Accountant (AP).{ext}"
    assert client.get(f"/cvs/{job['cv_version_id']}/exe").status_code == 404
    base = client.get(f"/cvs/{client.db.cvs[0]['id']}/pdf")
    assert unquote(base.headers["content-disposition"].split("filename*=UTF-8''")[1]) == "Sample, Sam Resume 2026.pdf"


def test_check_fills_in_for_an_older_job(client):
    job = client.post("/jobs", json={"url": "https://jobs.example.com/1", "title": "Accounting Specialist", "text": JD * 4}).json()
    client.db.jobs[-1]["keyword_check"] = None  # as a job measured before the check existed
    r = client.post(f"/jobs/{job['id']}/check")
    assert r.status_code == 200 and r.json() == job["keyword_check"] and client.db.jobs[-1]["keyword_check"] == job["keyword_check"]


def test_confirmed_keywords_are_remembered_for_the_next_job(client):
    first = client.post("/jobs", json={"url": "https://jobs.example.com/1", "title": "Accounting Specialist", "text": JD * 4}).json()
    gaps = [t["k"] for t in first["tags"] if not t["in_cv"]]
    assert first["confirmed_gaps"] == [] and "Pivot tables" in gaps and "SAP" in gaps
    before = first["keyword_check"]["version"]
    cut = client.post(f"/jobs/{first['id']}/tailor", json={"confirmed": ["Pivot tables", "SAP", "Not a keyword of this job"]}).json()
    assert cut["keyword_check"]["version"] == before + 2
    assert sorted(r["label"] for r in client.db.known) == ["Pivot tables", "SAP"]
    # a later job starts with what the user already confirmed, and with nothing else
    second = client.post("/jobs", json={"url": "https://jobs.example.com/2", "title": "Accounting Specialist", "text": JD * 4}).json()
    assert sorted(second["confirmed_gaps"]) == ["Pivot tables", "SAP"]
    assert second["keyword_check"]["version"] == before + 2 and "CPA" not in second["confirmed_gaps"]
    newest = [c for c in client.db.cvs if c.get("kind") == "tailored"][-1]["content_text"].splitlines()
    line = newest[newest.index(BLOCK) + 1]
    assert "Pivot tables" in line and "SAP" in line and "CPA" not in line and "VLOOKUP" not in line
    # unticking one is the user saying it is not true: it is forgotten
    client.post(f"/jobs/{second['id']}/tailor", json={"confirmed": ["Pivot tables"]})
    assert [r["label"] for r in client.db.known] == ["Pivot tables"]


def test_every_gap_ticked_reaches_a_full_match(client):
    job = client.post("/jobs", json={"url": "https://jobs.example.com/1", "title": "Accounting Specialist", "text": JD * 4}).json()
    gaps = [t["k"] for t in job["tags"] if not t["in_cv"]]
    cut = client.post(f"/jobs/{job['id']}/tailor", json={"confirmed": gaps}).json()
    assert cut["keyword_check"]["version"] == cut["keyword_check"]["total"]  # 100% when the owner confirms every one


def test_measure_again_keeps_ticks_and_a_later_status(client):
    job = client.post("/jobs", json={"url": "https://jobs.example.com/1", "title": "Accounting Specialist", "text": JD * 4}).json()
    client.post(f"/jobs/{job['id']}/tailor", json={"confirmed": ["Pivot tables"]})
    row = client.db.jobs[-1]
    row["status"] = "applied"
    row["tags"] = row["tags"] + [{"k": "Solving skill", "s": 0.1, "in_cv": False}]  # as a job measured by the old finder
    again = client.post(f"/jobs/{job['id']}/remeasure").json()
    assert "Solving skill" not in [t["k"] for t in again["tags"]] and again["confirmed_gaps"] == ["Pivot tables"]
    assert row["status"] == "applied" and row["cv_version_id"] == again["cv_version_id"]
    assert again["keyword_check"]["total"] == len(again["tags"])
