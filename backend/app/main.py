"""Sastre back end. Holds no secret key: every database call is made with the signed-in user's own
login token, so the database's access rules decide what it may read or write."""
import os
import re
import time

import httpx
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .cvtext import build_docx, extract_text, tailor
from .fetcher import NeedsText, fetch_job, site_name
from .keywords import compare, keywords

# Both defaults are public values (the project address and its publishable key), so the service needs no settings to run.
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://obktgtvusljqkgzxohaz.supabase.co").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "sb_publishable_EGgbugultATHyRqcVuoMzQ_B8AGkQqd")
ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "https://lullabyoflies.github.io").split(",") if o.strip()]
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_users, _hits = {}, {}


class Fail(Exception):
    def __init__(self, status, message, code="error"):
        self.status, self.message, self.code = status, message, code


def sb(method, path, token, **kw):
    headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {token}", **kw.pop("headers", {})}
    r = httpx.request(method, SUPABASE_URL + path, headers=headers, timeout=20, **kw)
    if r.status_code >= 400:
        detail = ""
        try:
            detail = r.json().get("message", "")
        except ValueError:
            pass
        raise Fail(400 if r.status_code < 500 else 502, detail or "The database refused that.")
    return r


def who(request):
    """The signed-in user, checked with Supabase. Also a small per-user rate limit."""
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    if not token:
        raise Fail(401, "Sign in first.")
    now = time.time()
    cached = _users.get(token)
    if not cached or cached[1] < now:
        r = httpx.get(SUPABASE_URL + "/auth/v1/user", headers={"apikey": SUPABASE_KEY, "Authorization": f"Bearer {token}"}, timeout=15)
        if r.status_code != 200:
            raise Fail(401, "Your sign-in has expired. Sign in again.")
        if len(_users) > 500:
            _users.clear()
        cached = _users[token] = (r.json().get("id", ""), now + 60)
    uid = cached[0]
    recent = [t for t in _hits.get(uid, []) if t > now - 600]
    if len(recent) >= 60:
        raise Fail(429, "Too many requests. Wait a few minutes.")
    _hits[uid] = recent + [now]
    return token


def base_cv(token):
    rows = sb("GET", "/rest/v1/cvs", token, params={"kind": "eq.base", "is_current_base": "eq.true", "limit": "1",
                                                     "select": "id,file_path,file_type,content_text"}).json()
    if not rows:
        raise Fail(409, "Upload your base CV first.", "no_cv")
    return ensure_text(rows[0], token)


def ensure_text(cv, token):
    if not cv.get("content_text") and cv.get("file_path"):
        data = sb("GET", "/storage/v1/object/authenticated/cvs/" + cv["file_path"], token).content
        try:
            text = extract_text(data, cv["file_type"])[:200000]
        except Exception:
            raise Fail(422, "Sastre could not read the text in that CV file. Try saving it again as PDF or Word.")
        if len(text.strip()) < 80:
            raise Fail(422, "That CV file has no readable text. A scanned image cannot be used.")
        sb("PATCH", "/rest/v1/cvs", token, params={"id": f"eq.{cv['id']}"}, json={"content_text": text})
        cv["content_text"] = text
    return cv


async def body_of(request):
    try:
        data = await request.json()
    except ValueError:
        raise Fail(400, "That request could not be read.")
    if not isinstance(data, dict):
        raise Fail(400, "That request could not be read.")
    return data


def link_of(data):
    url = str(data.get("url") or "").strip()
    if not re.match(r"^https?://", url, re.I) or len(url) > 2000:
        raise Fail(400, "Paste the full link to the job, starting with https://")
    return url


def read_link(url):
    try:
        return fetch_job(url)
    except NeedsText as e:
        raise Fail(422, str(e), "needs_text")
    except ValueError as e:
        raise Fail(400, str(e))


def preview_job(data):
    """Reads the posting behind a link and hands it back. Saves nothing."""
    url = link_of(data)
    job = read_link(url)
    return {"title": job["title"], "company": job["company"], "website": job["website"], "description": job["description_text"]}


def add_job(token, data):
    url = link_of(data)
    text = str(data.get("text") or "").strip()
    title = str(data.get("title") or "").strip()[:200]
    company = str(data.get("company") or "").strip()[:200]
    if len(text) > 60000:
        raise Fail(400, "That job text is too long.")
    cv = base_cv(token)
    if text:
        if len(text) < 200:
            raise Fail(400, "That job text is too short to measure. Paste the whole description.")
        job = {"title": title or text.splitlines()[0].strip()[:200], "company": company, "description_text": text[:20000], "website": site_name(url)}
    else:
        job = read_link(url)
        if title:
            job["title"] = title
    tags, score = compare(keywords(job["description_text"], job["title"]), cv["content_text"])
    row = {"url": url, "title": job["title"] or "Untitled job", "company": job["company"] or None, "website": job["website"],
           "description_text": job["description_text"], "tags": tags, "match_score": score, "processing": "keywords_ready"}
    saved = sb("POST", "/rest/v1/jobs", token, json=row, headers={"Prefer": "return=representation"}).json()[0]
    # The first tailored version is cut straight away, from the keywords the CV already has.
    # Missing keywords stay out until the user ticks them. A failed cut never loses the measured job.
    try:
        version = make_version(token, saved, cv, [])
        saved.update(cv_version_id=version["id"], status="tailored", confirmed_gaps=[])
    except Fail:
        pass
    return saved


def make_version(token, job, cv, confirmed):
    text = tailor(cv["content_text"], job["tags"], confirmed)
    new = sb("POST", "/rest/v1/cvs", token, headers={"Prefer": "return=representation"},
             json={"kind": "tailored", "label": ("Cut for " + job["title"])[:200], "content_text": text,
                   "job_id": job["id"], "parent_cv_id": cv["id"]}).json()[0]
    sb("PATCH", "/rest/v1/jobs", token, params={"id": f"eq.{job['id']}"},
       json={"cv_version_id": new["id"], "status": "tailored", "confirmed_gaps": confirmed})
    return {"id": new["id"], "label": new["label"]}


def cut_version(token, job_id, data):
    confirmed = [str(k)[:80] for k in (data.get("confirmed") or []) if isinstance(k, str)][:20]
    jobs = sb("GET", "/rest/v1/jobs", token, params={"id": f"eq.{job_id}", "select": "id,title,tags"}).json()
    if not jobs:
        raise Fail(404, "That job was not found.")
    job, cv = jobs[0], base_cv(token)
    allowed = {t["k"] for t in job["tags"] if not t.get("in_cv")}
    return make_version(token, job, cv, [k for k in confirmed if k in allowed])


async def health(request):
    return JSONResponse({"ok": True})


async def preview_post(request):
    who(request)
    return JSONResponse(preview_job(await body_of(request)))


async def jobs_post(request):
    return JSONResponse(add_job(who(request), await body_of(request)), status_code=201)


async def tailor_post(request):
    job_id = request.path_params["job_id"]
    if not UUID.match(job_id):
        raise Fail(400, "That job id is not valid.")
    return JSONResponse(cut_version(who(request), job_id, await body_of(request)), status_code=201)


async def cv_docx(request):
    cv_id = request.path_params["cv_id"]
    if not UUID.match(cv_id):
        raise Fail(400, "That CV id is not valid.")
    token = who(request)
    rows = sb("GET", "/rest/v1/cvs", token, params={"id": f"eq.{cv_id}", "select": "id,label,file_path,file_type,content_text"}).json()
    if not rows:
        raise Fail(404, "That CV was not found.")
    cv = ensure_text(rows[0], token)
    name = re.sub(r"[^A-Za-z0-9 _-]+", "", cv["label"]).strip()[:80] or "CV"
    return Response(build_docx(cv["content_text"] or ""), headers={"Content-Disposition": f'attachment; filename="{name}.docx"'},
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


async def on_fail(request, exc):
    return JSONResponse({"error": exc.message, "code": exc.code}, status_code=exc.status)


async def on_crash(request, exc):
    return JSONResponse({"error": "Something went wrong on the server.", "code": "server"}, status_code=500)


app = Starlette(
    routes=[Route("/health", health), Route("/wake", health),  # /wake: the page calls it; some ad blockers stop requests to a path named health
            Route("/jobs/preview", preview_post, methods=["POST"]), Route("/jobs", jobs_post, methods=["POST"]),
            Route("/jobs/{job_id}/tailor", tailor_post, methods=["POST"]), Route("/cvs/{cv_id}/docx", cv_docx)],
    middleware=[Middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST"],
                           allow_headers=["authorization", "content-type"], expose_headers=["content-disposition"], max_age=600)],
    exception_handlers={Fail: on_fail, Exception: on_crash},
)
