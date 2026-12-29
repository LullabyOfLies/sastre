"""Keyword engine. No AI: a skills list, counting, and a few rules.

keywords(job_text, title) -> ranked list of {"k", "s", "key", "variants"}
compare(tags, cv_text)    -> same list with "in_cv", plus a 0-100 match score
"""
import re

ACRONYMS = set("""cpa sap seo gaap ifrs pfrs erp ap ar gl kpi sql vat bir sec html css cms crm ui ux ppc ga4 sem
aeo geo sox bi etl rpa hr it api aws p&l fp&a php ms qa vlookup xlookup""".split())
# titles and licences: a bare mention in a CV ("worked at a CPA firm") is not a claim to hold one
CREDENTIALS = {"cpa"}
GENERIC = {"reconciliation", "reporting", "audit", "compliance", "training", "documentation", "automation", "inventory", "billing"}

# canonical skill -> other ways of writing it. Matching ignores case, hyphens, slashes and simple plurals.
SKILLS = {
 # accounting and finance
 "accounts payable": ["ap", "payables"], "accounts receivable": ["ar", "receivables"],
 "general ledger": ["gl", "general ledger management"], "bank reconciliation": ["bank recon", "bank recs"],
 "account reconciliation": ["balance sheet reconciliation", "reconciling accounts"], "reconciliation": [],
 "month-end close": ["month end closing", "monthly close", "month end", "period end close"],
 "year-end close": ["year end closing", "year end"], "journal entries": ["journal entry", "journal entry posting"],
 "financial statements": ["financial statement preparation", "fs preparation"], "financial reporting": [],
 "financial analysis": [], "balance sheet": [], "income statement": ["profit and loss", "p&l"], "cash flow": [],
 "trial balance": [], "accruals": ["accrual"], "prepayments": [], "fixed assets": ["fixed asset register"],
 "depreciation": [], "intercompany": ["inter company"], "consolidation": [], "budgeting": ["budget preparation", "budgets"],
 "forecasting": ["forecasts"], "variance analysis": [], "cost accounting": ["costing"], "management reporting": ["management accounts"],
 "tax compliance": [], "tax returns": ["tax return filing", "tax filing", "tax preparation"], "withholding tax": [],
 "vat": ["value added tax"], "income tax": [], "bir": [], "payroll": ["payroll processing"],
 "audit": ["audit support", "auditing"], "internal audit": [], "external audit": [], "internal controls": [],
 "sox": ["sarbanes oxley"], "compliance": ["regulatory compliance"], "gaap": [], "ifrs": [], "pfrs": [],
 "bookkeeping": [], "invoicing": ["invoice processing", "invoices"], "billing": [], "collections": [],
 "disbursements": ["disbursement management"], "expense reports": ["expense processing", "expense claims"],
 "petty cash": [], "treasury": [], "cash management": [], "vendor management": [], "purchase orders": [],
 "inventory": ["inventory management"], "financial modeling": ["financial modelling"], "fp&a": [],
 "erp": ["erp systems"], "sap": [], "oracle": [], "netsuite": [], "quickbooks": ["quick books"], "xero": [],
 "peachtree": [], "sage": [], "microsoft dynamics": ["dynamics 365"],
 "excel": ["microsoft excel", "ms excel", "advanced excel"], "pivot tables": [], "vlookup": ["xlookup"],
 "power bi": [], "tableau": [], "sql": [], "data analysis": [], "data entry": [], "data management": [],
 "cpa": ["certified public accountant"], "accounting software": ["accounting systems"],
 # web and search
 "seo": ["search engine optimization", "search engine optimisation"], "technical seo": [], "local seo": [],
 "on-page seo": ["on page optimization"], "keyword research": [], "link building": [], "google analytics": ["ga4"],
 "google search console": ["search console"], "schema markup": ["structured data"], "core web vitals": [],
 "page speed": ["site speed"], "html": [], "css": [], "javascript": [], "wordpress": [], "duda": [], "shopify": [],
 "webflow": [], "cms": [], "responsive design": [], "ui design": [], "ux": ["user experience"], "figma": [],
 "site migration": ["website migration"], "redirects": ["301 redirects"], "content strategy": [], "copywriting": [],
 "google ads": ["ppc"], "crm": [], "hubspot": [],
 # general
 "project management": [], "customer service": [], "stakeholder management": [], "process improvement": [],
 "automation": [], "documentation": [], "reporting": [], "training": [], "leadership": [],
}
SOFT = {"attention to detail": ["detail oriented"], "analytical skills": ["analytical", "problem solving"],
        "communication skills": ["communication"], "time management": ["deadlines"], "teamwork": ["team collaboration", "team player"],
        "multitasking": ["multi tasking"]}

STOP = set("""a an the and or of to in on for with by at from as is are was were be been it its this that these those
we our you your they their will would can could should may must not no yes about into over than then all any each more
most other some such only very also who what when where why how do does did have has had if but so etc per via
i me my he she them us am being both few many much own same too under up down out off again once here there
across while within without between during before after above below including include includes plus
new well able ability strong good great excellent required requirements preferred minimum least years year experience
work working role position job candidate candidates team teams company business looking join apply responsibilities
qualifications skills knowledge understanding proficient proficiency degree bachelor bachelors related field ensure
support provide perform manage maintain prepare assist using use used based level time full part day days
fast paced handle tight environment
""".split())

STOP |= {w[:-1] for w in STOP if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is"))}  # the forms norm() leaves behind

HEAD_HIGH = ("requirement", "qualification", "skill", "what you need", "what we are looking", "must have", "you have", "who you are")
HEAD_MID = ("responsibilit", "duties", "what you will do", "what youll do", "the role", "key tasks", "about the role")
HEAD_LOW = ("about us", "about the company", "benefit", "perk", "we offer", "why join", "equal opportunity", "how to apply")


def _stem(w):
    if len(w) > 3:
        if w.endswith("ies"):
            return w[:-3] + "y"
        if w.endswith(("xes", "ches", "shes", "sses", "zes")):
            return w[:-2]
        if w.endswith("s") and not w.endswith(("ss", "us", "is")):
            return w[:-1]
    return w


def norm(text):
    text = text.lower().replace("\u2019", "").replace("'", "")
    text = re.sub(r"[-/\u2013\u2014_]", " ", text)
    toks = re.findall(r"[a-z0-9][a-z0-9&+#.]*", text)
    return " ".join(_stem(t.rstrip(".")) for t in toks if t.rstrip("."))


def has(text_norm, phrase):
    p = norm(phrase)
    return bool(p) and f" {p} " in f" {text_norm} "


def display(k):
    words = k.split(" ")
    out = [w.upper() if w in ACRONYMS else w for w in words]
    if out and out[0] == words[0] and words[0] not in ACRONYMS:
        out[0] = out[0][:1].upper() + out[0][1:]
    return " ".join(out)


def _weighted_lines(job_text):
    weight = 1.0
    seen = set()
    for raw in job_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        low = norm(line)
        if len(line) < 60:
            if any(h in low for h in HEAD_HIGH):
                weight = 1.6
            elif any(h in low for h in HEAD_MID):
                weight = 1.25
            elif any(h in low for h in HEAD_LOW):
                weight = 0.4
        if low in seen:  # a pasted page often carries the same line twice; count it once
            continue
        seen.add(low)
        yield low, weight


def keywords(job_text, title="", limit=20):
    lines = list(_weighted_lines(job_text))
    title_n = norm(title)
    found = {}
    for canon, variants in list(SKILLS.items()) + list(SOFT.items()):
        forms = [canon] + variants
        score = 0.0
        for low, weight in lines:
            if any(has(low, f) for f in forms):
                score += weight
        if any(has(title_n, f) for f in forms):
            score += 3
        if score:
            score = min(score, 5.0) * (1.25 if " " in canon else 1.0) * (0.5 if canon in SOFT else 1.0)
            found[canon] = {"k": display(canon), "key": canon, "variants": variants, "raw": score}
    for g in GENERIC:  # drop a bare word when a fuller phrase containing it was found
        if g in found and any(c != g and g in c.split(" ") for c in found):
            del found[g]
    # repeated phrases the list does not know: kept only when they show up at least twice
    counts = {}
    for low, weight in lines:
        toks = low.split()
        for n in (2, 3):
            for i in range(len(toks) - n + 1):
                gram = toks[i:i + n]
                if any(t in STOP for t in gram) or any(t.isdigit() for t in gram) or any(len(t) < 2 for t in gram):
                    continue
                key = " ".join(gram)
                counts.setdefault(key, [0, 0.0])
                counts[key][0] += 1
                counts[key][1] += weight
    known = " | ".join(norm(f) for c, v in list(SKILLS.items()) + list(SOFT.items()) for f in [c] + v)
    extra = []
    for key, (n, w) in counts.items():
        if n >= 2 and key not in known and not any(key in norm(c) or norm(c) in key for c in found):
            extra.append((min(w, 4.0) * 0.6, key))
    picked = []
    for score, key in sorted(extra, key=lambda e: (-e[0], -len(e[1].split()), e[1])):
        if len(picked) == 5:
            break
        if any(key in other or other in key for other in picked):  # a piece of a phrase already taken
            continue
        picked.append(key)
        found[key] = {"k": display(key), "key": key, "variants": [], "raw": score}
    ranked = sorted(found.values(), key=lambda d: (-d["raw"], d["key"]))[:limit]
    top = ranked[0]["raw"] if ranked else 1.0
    for d in ranked:
        d["s"] = round(d["raw"] / top, 2)
    return ranked


def compare(tags, cv_text):
    cv = norm(cv_text or "")
    total = hit = 0.0
    out = []
    for d in tags:
        forms = d.get("variants", []) if d["key"] in CREDENTIALS else [d["key"]] + d.get("variants", [])
        in_cv = any(has(cv, f) for f in forms)
        total += d["raw"]
        hit += d["raw"] if in_cv else 0
        out.append({"k": d["k"], "s": d["s"], "in_cv": in_cv})
    return out, (round(100 * hit / total, 1) if total else 0.0)


def check(tags, base_text, version_text=None, confirmed=()):
    """The keyword check: how many of the posting's keywords each CV carries in the posting's own wording
    (case, hyphens and simple plurals aside), the way a plain keyword scanner reads a CV.
    A count of matches, not a forecast: no one outside a hiring system knows how it ranks people."""
    base = norm(base_text or "")
    version = None if version_text is None else norm(version_text)
    picked = set(confirmed or ())
    out = {"total": len(tags), "base": 0, "reworded": []}
    if version is not None:
        out["version"] = 0
    for tag in tags:
        label, owned = tag["k"], bool(tag.get("in_cv"))
        if owned and has(base, label):
            out["base"] += 1
        elif owned:
            out["reworded"].append(label)  # the base CV says it in other words
        if version is not None and (owned or label in picked) and has(version, label):
            out["version"] += 1
    return out


def forms_for(label):
    """Every written form of a tag label, for matching it inside CV text."""
    key = label.lower()
    return [key] + SKILLS.get(key, SOFT.get(key, []))
