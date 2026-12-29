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
