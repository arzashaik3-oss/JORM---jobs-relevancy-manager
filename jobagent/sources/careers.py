"""Generic company career-site reader (priority source: the employer's own website).

Most career sites publish schema.org JobPosting JSON-LD (Google Jobs depends on it). Given a careers page URL we read its
JSON-LD, then follow same-site links that look like job pages (and the sitemap) a bounded number of pages deep.
Respects robots.txt, rate-limits per host, identifies itself honestly, never logs in.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from .. import http
from ..models import Job, infer_country, strip_html
from .ats import detect_ats

JOB_URL = re.compile(r"/(jobs?|careers?|positions?|openings?|vacanc(y|ies)|roles?|opportunit(y|ies)|apply|requisition|postings?)(/|-|_|\?|$)", re.I)
_robots: dict[str, RobotFileParser | None] = {}


def allowed(url: str) -> bool:
    u = urlparse(url)
    base = f"{u.scheme}://{u.netloc}"
    if base not in _robots:
        rp = RobotFileParser()
        try:
            txt = http.get(base + "/robots.txt", as_json=False, retries=1)
            rp.parse((txt or "").splitlines()) if txt else rp.allow_all
            _robots[base] = rp if txt else None
        except Exception:  # noqa: BLE001
            _robots[base] = None
    rp = _robots[base]
    return True if rp is None else rp.can_fetch(http.UA, url)


def _jsonld_postings(html: str) -> list[dict]:
    out = []
    for tag in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                if "@graph" in d:
                    stack.extend(d["@graph"])
                t = d.get("@type")
                if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                    out.append(d)
    return out


def _loc(p: dict) -> tuple[str, str]:
    locs = p.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    parts, cc = [], ""
    for l in locs:
        a = (l or {}).get("address") or {}
        if isinstance(a, str):
            parts.append(a); continue
        parts.append(", ".join(x for x in (a.get("addressLocality"), a.get("addressRegion"), a.get("addressCountry") if isinstance(a.get("addressCountry"), str) else (a.get("addressCountry") or {}).get("name")) if x))
    text = " | ".join(x for x in parts if x) or ("Remote" if p.get("jobLocationType") == "TELECOMMUTE" else "")
    return text, infer_country(text)


def to_job(p: dict, page_url: str) -> Job:
    org = p.get("hiringOrganization") or {}
    company = org.get("name") if isinstance(org, dict) else str(org)
    loc, cc = _loc(p)
    url = p.get("url") or page_url
    det = detect_ats(url) or detect_ats(page_url)
    ident = p.get("identifier")
    return Job(source="company_site", company=company or urlparse(page_url).netloc, title=p.get("title", ""), location=loc, country=cc,
               url=url, apply_url=url, description=strip_html(p.get("description", "")), posted=p.get("datePosted", ""),
               ats=det[0] if det else "", ats_token=det[1] if det else "", ext_id=str(ident.get("value", "") if isinstance(ident, dict) else ident or ""),
               visa_hint=None, extra={"direct": True})


def _job_links(html: str, base: str, host: str) -> list[str]:
    out = []
    for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        u = urljoin(base, a["href"]).split("#")[0]
        if urlparse(u).netloc == host and JOB_URL.search(urlparse(u).path) and u not in out and not re.search(r"\.(pdf|jpg|png|css|js)$", u, re.I):
            out.append(u)
    return out


def fetch_career_site(url: str, max_pages: int = 40) -> list[Job]:
    host = urlparse(url).netloc
    seen, queue, jobs = set(), [url], {}
    # sitemap hint
    try:
        sm = http.get(f"{urlparse(url).scheme}://{host}/sitemap.xml", as_json=False, retries=1) or ""
        queue += [m for m in re.findall(r"<loc>([^<]+)</loc>", sm) if urlparse(m).netloc == host and JOB_URL.search(urlparse(m).path)][:max_pages]
    except Exception:  # noqa: BLE001
        pass
    while queue and len(seen) < max_pages:
        u = queue.pop(0)
        if u in seen or not allowed(u):
            continue
        seen.add(u)
        try:
            html = http.get(u, as_json=False)
        except Exception:  # noqa: BLE001
            continue
        if not html:
            continue
        for p in _jsonld_postings(html):
            j = to_job(p, u)
            if j.title:
                jobs[(j.title, j.location, j.url)] = j
        if len(seen) < max_pages:
            queue += [l for l in _job_links(html, u, host) if l not in seen]
    return list(jobs.values())
