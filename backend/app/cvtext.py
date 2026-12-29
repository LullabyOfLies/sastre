"""CV text: reading it out of a PDF or Word file, cutting a tailored version by rules, writing a Word file."""
import io
import re

from .keywords import forms_for, has, norm

HEADINGS = {"summary", "professional summary", "profile", "objective", "career objective", "core competencies", "skills",
            "technical skills", "key skills", "experience", "professional experience", "work experience", "employment history",
            "education", "certifications", "technical proficiencies", "projects", "awards", "references", "training"}
SUMMARY = {"summary", "professional summary", "profile", "objective", "career objective"}
BLOCK = "KEY SKILLS FOR THIS ROLE"
LABEL = re.compile(r"^[A-Z][A-Za-z &/]{2,30}:\s")


def extract_text(data, kind):
    if kind == "pdf":
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages).strip()
    from docx import Document
    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells if c.text.strip()))
    return "\n".join(parts).strip()


def is_heading(line):
    s = line.strip().rstrip(":")
    if not s or len(s.split()) > 5:
        return False
    return s.lower() in HEADINGS or (s.isupper() and any(c.isalpha() for c in s) and "|" not in s and "@" not in s)


def paragraphs(text):
    """Joins lines that a PDF wrapped, so each bullet or sentence is one paragraph again."""
    lines = [l.rstrip() for l in text.splitlines() if l.strip()]
    width = max((len(l) for l in lines), default=0)
    out, last = [], ""
    for line in lines:
        prev = out[-1] if out else ""
        wrapped = len(last) >= 0.8 * width and not last.rstrip().endswith((".", ":", "!", "?"))
        joins = (len(out) > 1 and not is_heading(prev) and not is_heading(line)
                 and (last.rstrip().endswith("|") or line.lstrip().startswith("|")
                      or (prev.count("|") >= 2 and not LABEL.match(line) and ("|" in line or len(line.split()) <= 3))
                      or (wrapped and not line.lstrip()[:1].isupper())
                      or (wrapped and last.rstrip().endswith((",", " and", " to", " with", " of", " in", " for", "/")))
                      or (line.lstrip()[:1].islower() and not last.rstrip().endswith("."))))
        if joins:
            out[-1] = prev.rstrip() + " " + line.strip()
        else:
            out.append(line.strip())
        last = line
    return out


def tailor(cv_text, tags, confirmed=()):
    """Rules only, and only true things: keywords the CV already has, plus gaps the owner ticked.
    1) a KEY SKILLS block in the posting's wording, 2) skill lists reordered so matches come first."""
    seen, skills = set(), []
    have = [t["k"] for t in tags if t.get("in_cv")][:14]
    for k in have + [k for k in confirmed if k]:  # ticked gaps are always kept, never crowded out
        if k.lower() not in seen:
            seen.add(k.lower())
            skills.append(k)
    paras = [p for p in paragraphs(cv_text)]
    # drop a block left by an earlier cut
    if BLOCK in paras:
        i = paras.index(BLOCK)
        del paras[i:i + 2]

    def matched(item):
        n = norm(item)
        return any(has(n, f) for k in skills for f in forms_for(k))

    for i, p in enumerate(paras):
        if p.count("|") >= 2 and not is_heading(p):
            label, sep, rest = p.partition(":") if ":" in p.split("|")[0] else ("", "", p)
            items = [x.strip() for x in rest.split("|") if x.strip()]
            items.sort(key=lambda x: not matched(x))
            paras[i] = (label + sep + " " if sep else "") + " | ".join(items)
    heads = [i for i, p in enumerate(paras) if is_heading(p)]
    at = heads[0] if heads else min(len(paras), 2)
    if heads and paras[heads[0]].strip().rstrip(":").lower() in SUMMARY:
        at = heads[1] if len(heads) > 1 else len(paras)
    if skills:
        paras[at:at] = [BLOCK, " | ".join(skills)]
    return "\n".join(paras)


def build_docx(text):
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    for i, line in enumerate(text.splitlines()):
        if not line.strip():
            continue
        para = doc.add_paragraph()
        run = para.add_run(line.strip())
        para.paragraph_format.space_after = Pt(4)
        if i == 0:
            run.bold = True
            run.font.size = Pt(16)
        elif is_heading(line):
            run.bold = True
            para.paragraph_format.space_before = Pt(10)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
