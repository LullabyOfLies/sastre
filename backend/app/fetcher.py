"""Reads a public job page, politely and safely, and pulls out the posting."""
import ipaddress
import json
import re
import socket
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

UA = "SastreBot/0.1 (+https://github.com/LullabyOfLies/sastre)"
MAX_BYTES = 1_500_000
# Sites whose own rules ban reading by a program, so Sastre never asks them for a page.
# LinkedIn: user agreement bans bots and automated access (read 2026-12-29).
# Indeed: robots.txt disallows /viewjob for every program and Terms section D.21 bars bots and
# scrapers without written permission (read 2026-12-29).
NO_FETCH = ("linkedin.com", "indeed.com")
SITES = {"linkedin.com": "LinkedIn", "indeed.com": "Indeed", "jobstreet.com": "JobStreet", "jobstreet.com.ph": "JobStreet",
         "glassdoor.com": "Glassdoor", "kalibrr.com": "Kalibrr", "onlinejobs.ph": "OnlineJobs.ph", "greenhouse.io": "Greenhouse",
         "lever.co": "Lever", "workable.com": "Workable", "seek.com.au": "SEEK", "upwork.com": "Upwork", "bossjob.ph": "Bossjob"}


class NeedsText(Exception):
    """The page cannot or must not be read by a program; the user pastes the text instead."""


def site_name(url):
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    for dom, name in SITES.items():
        if host == dom or host.endswith("." + dom):
            return name
    parts = host.split(".")
    core = parts[-3] if len(parts) >= 3 and parts[-2] in ("com", "co", "org", "net", "gov", "github") else (parts[-2] if len(parts) >= 2 else host)
    return core.capitalize() if core else host


def check_url(url):
    """Only public http(s) addresses. Blocks private, loopback and link-local targets."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        raise ValueError("That is not a web link.")
    if u.port not in (None, 80, 443):
        raise ValueError("That link uses an unusual port.")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError:
        raise ValueError("That site could not be found.")
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("That link does not point to a public website.")
    return u


def _get(client, url, limit=MAX_BYTES):
    for _ in range(4):  # follow redirects by hand so each hop is checked
        check_url(url)
        with client.stream("GET", url) as r:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            body = b""
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > limit:
                    break
            return r.status_code, r.headers.get("content-type", ""), body[:limit], url
    raise NeedsText("The link redirects too many times.")


def banned(url):
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in NO_FETCH)


def fetch_job(url):
    if banned(url):
        raise NeedsText(f"{site_name(url)} does not let programs read its job pages.")
    u = check_url(url)
    with httpx.Client(headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"}, timeout=10, follow_redirects=False) as client:
        try:
            status, _, robots, _ = _get(client, f"{u.scheme}://{u.netloc}/robots.txt", 200_000)
        except (httpx.HTTPError, ValueError, NeedsText):
            status, robots = 404, b""
        if status in (401, 403):
            raise NeedsText("This site does not allow programs to read its pages.")
        if status == 200:
            rp = robotparser.RobotFileParser()
            rp.parse(robots.decode("utf-8", "replace").splitlines())
            if not rp.can_fetch("SastreBot", url):
                raise NeedsText("This site asks programs not to read its job pages.")
        try:
            status, ctype, body, final = _get(client, url)
        except httpx.HTTPError:
            raise NeedsText("The page did not answer in time.")
    if status != 200 or "html" not in ctype.lower():
        raise NeedsText("The page could not be read.")
    return parse_job(body.decode("utf-8", "replace"), final)


def _text(html):
    soup = BeautifulSoup(html, "html.parser")
    for br in soup.find_all(["br", "p", "li", "div", "h1", "h2", "h3", "h4", "tr"]):
        br.append("\n")
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\xa0]+", " ", soup.get_text())).strip()


def _find_posting(node):
    if isinstance(node, list):
        for n in node:
            hit = _find_posting(n)
            if hit:
                return hit
    elif isinstance(node, dict):
        t = node.get("@type")
        if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
            return node
        return _find_posting(node.get("@graph")) if "@graph" in node else None
    return None


def parse_job(html, url):
    soup = BeautifulSoup(html, "html.parser")
    title = company = desc = ""
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            post = _find_posting(json.loads(tag.string or ""))
        except (ValueError, TypeError):
            post = None
        if post:
            title = str(post.get("title") or "")
            org = post.get("hiringOrganization")
            company = str(org.get("name") or "") if isinstance(org, dict) else str(org or "")
            desc = _text(str(post.get("description") or ""))
            break
    if not title:
        og = soup.find("meta", property="og:title")
        title = (og.get("content") if og else "") or (soup.title.string if soup.title and soup.title.string else "")
    if len(desc) < 300:
        for junk in soup(["script", "style", "noscript", "nav", "footer", "header", "form", "svg"]):
            junk.decompose()
        main = soup.find("main") or soup.find("article") or soup.body or soup
        desc = _text(str(main))
    if len(desc) < 300:
        raise NeedsText("The page shows too little text to a program, probably because it loads in the browser.")
    return {"title": title.strip()[:200], "company": company.strip()[:200], "description_text": desc[:20000], "website": site_name(url)}
