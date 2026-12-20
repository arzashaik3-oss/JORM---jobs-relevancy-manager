"""Company career boards through the public job-board endpoints the ATS vendors publish.

No login, no scraping of HTML pages. Each fetcher returns normalized Job objects.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from .. import http
from ..models import Job, strip_html
from .. import me as ME

ATS_HOSTS = {
    "boards.greenhouse.io": "greenhouse", "job-boards.greenhouse.io": "greenhouse",
    "boards.eu.greenhouse.io": "greenhouse", "job-boards.eu.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever", "jobs.eu.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
    "jobs.smartrecruiters.com": "smartrecruiters", "careers.smartrecruiters.com": "smartrecruiters",
    "apply.workable.com": "workable",
}



WD_RE = re.compile(r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)")
WD_NOT_SITE = {"wday", "job", "login", "jobs.html", "cxs", "en", "assets"}


def detect_ats(url: str) -> tuple[str, str] | None:
    """('greenhouse', 'stripe') from a careers or job URL, or None."""
    try:
        u = urlparse(url)
    except ValueError:
        return None
    host, parts = u.netloc.lower(), [p for p in u.path.split("/") if p]
    if host in ATS_HOSTS and parts:
        if ATS_HOSTS[host] == "greenhouse" and parts[0] == "embed":
            m = re.search(r"for=([\w-]+)", u.query)
            return ("greenhouse", m.group(1)) if m else None
        return ATS_HOSTS[host], parts[0]
    if host.endswith(".recruitee.com"):
        return "recruitee", host.split(".")[0]
    if host.endswith(".workable.com") and host.split(".")[0] not in ("www", "apply"):
        return "workable", host.split(".")[0]
    if host.endswith((".jobs.personio.de", ".jobs.personio.com")):
        return "personio", host.split(".")[0]
    if host.endswith(".breezy.hr") and host.split(".")[0] not in ("www", "app", "developer"):
        return "breezy", host.split(".")[0]
    if host.endswith(".pinpointhq.com") and host.split(".")[0] not in ("www", "app"):
        return "pinpoint", host.split(".")[0]
    m = WD_RE.match(url)
    if m and m.group(3).lower() not in WD_NOT_SITE:
        return "workday", "/".join(m.groups())
    if host.endswith(".teamtailor.com") and host.split(".")[0] not in ("www", "app", "api", "partner", "support"):
        return "teamtailor", host.split(".")[0]
    return None


def fetch_greenhouse(token: str) -> list[Job]:
    data = http.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs", params={"content": "true"})
    out = []
    for j in (data or {}).get("jobs", []):
        out.append(Job(source="greenhouse", company=(data.get("meta") or {}).get("name") or token.replace("-", " ").title(),
                       title=j.get("title", ""), location=(j.get("location") or {}).get("name", ""),
                       url=j.get("absolute_url", ""), description=strip_html(j.get("content", "")),
                       posted=j.get("updated_at", ""), ats="greenhouse", ats_token=token, ext_id=str(j.get("id", ""))))
    return out


def fetch_lever(slug: str) -> list[Job]:
    data = http.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
    out = []
    for j in data or []:
        cat = j.get("categories") or {}
        loc = cat.get("location") or ", ".join(cat.get("allLocations") or [])
        out.append(Job(source="lever", company=slug.replace("-", " ").title(), title=j.get("text", ""), location=loc,
                       url=j.get("hostedUrl", ""), apply_url=j.get("applyUrl", ""),
                       description=j.get("descriptionPlain", "") + "\n" + "\n".join(
                           f"{x.get('text','')}\n{strip_html(x.get('content',''))}" for x in j.get("lists", [])),
                       posted=str(j.get("createdAt", "")), ats="lever", ats_token=slug, ext_id=j.get("id", "")))
    return out


def fetch_ashby(name: str) -> list[Job]:
    data = http.get(f"https://api.ashbyhq.com/posting-api/job-board/{name}", params={"includeCompensation": "true"})
    out = []
    for j in (data or {}).get("jobs", []):
        if j.get("isListed") is False:
            continue
        out.append(Job(source="ashby", company=name.replace("-", " ").title(), title=j.get("title", ""),
                       location=j.get("location", "") or "", url=j.get("jobUrl", ""), apply_url=j.get("applyUrl", ""),
                       description=j.get("descriptionPlain", ""), posted=j.get("publishedAt", ""),
                       ats="ashby", ats_token=name, ext_id=j.get("id", "")))
    return out


def fetch_smartrecruiters(company: str, max_pages: int = 5) -> list[Job]:
    out, offset = [], 0
    for _ in range(max_pages):
        data = http.get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings",
                        params={"limit": 100, "offset": offset})
        content = (data or {}).get("content", [])
        for j in content:
            loc = j.get("location") or {}
            out.append(Job(source="smartrecruiters", company=(j.get("company") or {}).get("name", company),
                           title=j.get("name", ""), location=", ".join(x for x in (loc.get("city"), loc.get("country")) if x),
                           url=f"https://jobs.smartrecruiters.com/{company}/{j.get('id')}", posted=j.get("releasedDate", ""),
                           ats="smartrecruiters", ats_token=company, ext_id=j.get("id", ""),
                           extra={"needs_detail": True}))
        if len(content) < 100:
            break
        offset += 100
    return out


def fetch_recruitee(sub: str) -> list[Job]:
    data = http.get(f"https://{sub}.recruitee.com/api/offers/")
    out = []
    for j in (data or {}).get("offers", []):
        out.append(Job(source="recruitee", company=j.get("company_name") or sub.title(), title=j.get("title", ""),
                       location=j.get("location", "") or ", ".join(x for x in (j.get("city"), j.get("country")) if x),
                       url=j.get("careers_url", ""), description=strip_html((j.get("description") or "") + (j.get("requirements") or "")),
                       posted=j.get("published_at", ""), ats="recruitee", ats_token=sub, ext_id=str(j.get("id", ""))))
    return out


def fetch_workable(slug: str) -> list[Job]:
    data = http.get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", params={"details": "true"})
    out = []
    for j in (data or {}).get("jobs", []):
        loc = ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
        out.append(Job(source="workable", company=(data or {}).get("name", slug), title=j.get("title", ""), location=loc,
                       url=j.get("url", "") or j.get("shortlink", ""), description=strip_html(j.get("description", "")),
                       posted=j.get("published_on", ""), ats="workable", ats_token=slug, ext_id=j.get("shortcode", "")))
    return out


def fetch_personio(slug: str) -> list[Job]:
    """Personio public XML feed (very common with German/Dutch/Nordic employers)."""
    import xml.etree.ElementTree as ET
    txt = http.get(f"https://{slug}.jobs.personio.de/xml", params={"language": "en"}, as_json=False)
    if not txt or "<position" not in txt:
        return []
    out = []
    try:
        root = ET.fromstring(txt)
    except ET.ParseError:
        return []
    for p in root.iter("position"):
        desc = "\n".join(strip_html(d.findtext("value") or "") for d in p.iter("jobDescription"))
        office = p.findtext("office") or ""
        jid = p.findtext("id") or ""
        out.append(Job(source="personio", company=slug.replace("-", " ").title(), title=p.findtext("name") or "", location=office,
                       url=f"https://{slug}.jobs.personio.de/job/{jid}", description=desc, posted=p.findtext("createdAt") or "",
                       ats="personio", ats_token=slug, ext_id=jid))
    return out


def parse_teamtailor(xml_text: str, slug: str) -> list[Job]:
    """Teamtailor career-site RSS (the feed Teamtailor documents for sharing a company's open jobs)."""
    import xml.etree.ElementTree as ET
    if not xml_text or "<rss" not in xml_text[:500]:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    ns = {"tt": "https://teamtailor.com/locations"}
    ch = root.find("channel")
    if ch is None:
        return []
    company = (ch.findtext("title") or "").strip() or slug.replace("-", " ").title()
    out = []
    for it in ch.iter("item"):
        link = (it.findtext("link") or "").strip()
        title = (it.findtext("title") or "").strip()
        if not (link.startswith("https://") and title):
            continue
        locs = []
        for loc in it.findall("tt:locations/tt:location", ns):
            parts = [loc.findtext(f"tt:{k}", default="", namespaces=ns) for k in ("city", "country")]
            txt = ", ".join(p for p in parts if p) or loc.findtext("tt:name", default="", namespaces=ns)
            if txt and txt not in locs:
                locs.append(txt)
        remote = (it.findtext("remoteStatus") or "").strip().lower()
        location = "; ".join(locs) or ("Remote" if remote in ("fully", "remote") else "")
        if remote in ("fully", "remote") and "remote" not in location.lower():
            location = f"Remote, {location}" if location else "Remote"
        m = re.search(r"/jobs/(\d+)", link)
        out.append(Job(source="teamtailor", company=company, title=title, location=location, url=link,
                       description=strip_html(it.findtext("description") or ""), posted=it.findtext("pubDate") or "",
                       ats="teamtailor", ats_token=slug, ext_id=(m.group(1) if m else (it.findtext("guid") or link))))
    return out


def fetch_teamtailor(slug: str) -> list[Job]:
    base = slug if slug.startswith("https://") else f"https://{slug}.teamtailor.com"
    token = urlparse(base).netloc.split(".")[0] if not slug.startswith("https://") else slug
    out, seen = [], set()
    for offset in range(0, 1000, 100):
        txt = http.get(f"{base.rstrip('/')}/jobs.rss", params={"offset": offset, "per_page": 100}, as_json=False,
                       headers={"Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.5"})
        batch = [j for j in parse_teamtailor(txt or "", token) if j.url not in seen]
        for j in batch:
            seen.add(j.url)
        out.extend(batch)
        if len(batch) < 100:
            break
    return out


def fetch_breezy(slug: str) -> list[Job]:
    """Breezy HR public board feed (title/location only; the description is fetched later only if needed)."""
    data = http.get(f"https://{slug}.breezy.hr/json")
    out = []
    for j in data if isinstance(data, list) else []:
        if not isinstance(j, dict) or not j.get("name") or not str(j.get("url", "")).startswith("https://"):
            continue
        loc = j.get("location") or {}
        country = (loc.get("country") or {}).get("name", "") if isinstance(loc.get("country"), dict) else str(loc.get("country") or "")
        location = loc.get("name") or ", ".join(x for x in (loc.get("city"), country) if x)
        if loc.get("is_remote") and "remote" not in location.lower():
            location = f"Remote, {location}" if location else "Remote"
        out.append(Job(source="breezy", company=(j.get("company") or {}).get("name") or slug.replace("-", " ").title(),
                       title=j["name"], location=location, url=j["url"], posted=j.get("published_date") or "",
                       description=strip_html(j.get("description") or ""), ats="breezy", ats_token=slug,
                       ext_id=str(j.get("id") or j.get("friendly_id") or j["url"])))
    return out


def fetch_pinpoint(slug: str) -> list[Job]:
    data = http.get(f"https://{slug}.pinpointhq.com/postings.json")
    items = (data or {}).get("data", []) if isinstance(data, dict) else (data or [])
    out = []
    for j in items:
        if not isinstance(j, dict):
            continue
        a = j.get("attributes") if isinstance(j.get("attributes"), dict) else j
        title, url = a.get("title") or "", a.get("url") or a.get("careers_url") or ""
        if not (title and str(url).startswith("https://")):
            continue
        loc = a.get("location") or {}
        location = loc.get("name") if isinstance(loc, dict) else str(loc)
        if isinstance(loc, dict) and not location:
            location = ", ".join(x for x in (loc.get("city"), loc.get("province"), loc.get("country")) if x)
        out.append(Job(source="pinpoint", company=slug.replace("-", " ").title(), title=title, location=location or "", url=url,
                       description=strip_html(a.get("description") or ""), posted=a.get("published_at") or a.get("created_at") or "",
                       ats="pinpoint", ats_token=slug, ext_id=str(j.get("id") or url)))
    return out


WD_QUERIES = ("product manager", "product owner", "program manager")
WD_TITLE = re.compile(r"\bproduct (manager|owner|lead)\b|\bproduct management\b|\bprogram(me)? manag|technical program|\btpm\b", re.I)
_wd_refusals = {"n": 0, "pauses": 0}
WD_PAUSE_S, WD_MAX_PAUSES = 120, 2


def fetch_workday(token: str, company: str = "", max_per_query: int = 100) -> list[Job]:
    """A company's Workday careers site through its public job-search API (the same calls its own job page makes).
    Only product/program titles are opened for their full ad."""
    import time as _t
    if _wd_refusals["n"] >= 3:
        if _wd_refusals["pauses"] >= WD_MAX_PAUSES:
            return []
        _wd_refusals["pauses"] += 1
        print(f"  Workday is asking to slow down: pausing Workday sites for {WD_PAUSE_S // 60} minutes, then carrying on", flush=True)
        _t.sleep(WD_PAUSE_S)
        _wd_refusals["n"] = 0
    for attempt in (1, 2):
        try:
            jobs = _fetch_workday(token, company, max_per_query)
            break
        except http.HostNotFound:
            return []
        except http.RateLimited:
            if attempt == 1:
                _t.sleep(20)
                continue
            _wd_refusals["n"] += 1
            if _wd_refusals["n"] == 3 and _wd_refusals["pauses"] >= WD_MAX_PAUSES:
                print("  Workday is still asking to slow down: the remaining Workday career sites are read next run", flush=True)
            return []
    _wd_refusals["n"] = 0
    return jobs


def _fetch_workday(token: str, company: str = "", max_per_query: int = 100) -> list[Job]:
    from ..models import infer_country
    tenant, wd, site = token.split("/")[:3]
    base = f"https://{tenant}.{wd}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{tenant}/{site}"
    paths, titles = [], {}
    for q in WD_QUERIES:
        off = 0
        while off < max_per_query:
            data = http.post_json(f"{api}/jobs", {"appliedFacets": {}, "limit": 20, "offset": off, "searchText": q})
            posts = (data or {}).get("jobPostings") or []
            for p in posts:
                path = p.get("externalPath") or ""
                if path and path not in titles and WD_TITLE.search(p.get("title") or ""):
                    paths.append(path); titles[path] = p
            if len(posts) < 20:
                break
            off += 20
    out = []
    name = company or tenant.replace("-", " ").title()
    for path in paths:
        try:
            info = ((http.get(api + path, headers=http.workday_headers(api + path)) or {}).get("jobPostingInfo") or {})
        except http.RateLimited:
            if out:
                break
            raise
        if not info or info.get("canApply") is False:
            continue
        if (ME.country() and ME.city() and (info.get("country") or {}).get("descriptor") == ME.country()
                and not ME.city_rx().search(f"{info.get('location')} {info.get('additionalLocations')}")):
            continue
        loc = info.get("location") or titles[path].get("locationsText") or ""
        extra_locs = info.get("additionalLocations") or []
        ctry = (info.get("country") or {}).get("descriptor") or ""
        url = info.get("externalUrl") or f"{base}/{site}{path}"
        out.append(Job(source="workday", company=name, title=info.get("title") or titles[path].get("title", ""),
                       location=", ".join(x for x in [loc, ctry] if x), country=infer_country(f"{loc}, {ctry}"),
                       url=url, apply_url=url, description=strip_html(info.get("jobDescription") or ""),
                       posted=info.get("startDate") or "", ats="workday", ats_token=token,
                       ext_id=str(info.get("jobReqId") or info.get("id") or path),
                       extra={"direct": True, "other_locations": extra_locs[:10]}))
    return out


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
            "smartrecruiters": fetch_smartrecruiters, "recruitee": fetch_recruitee, "workable": fetch_workable, "personio": fetch_personio,
            "teamtailor": fetch_teamtailor, "breezy": fetch_breezy, "pinpoint": fetch_pinpoint,
            "workday": fetch_workday}


_board_refusals: dict = {}


def fetch_board(ats: str, token: str, company: str = "") -> list[Job]:
    ""
    if ats == "workday":
        return fetch_workday(token, company)
    if _board_refusals.get(ats, 0) >= 6:
        return []
    try:
        jobs = FETCHERS[ats](token)
    except http.RateLimited:
        _board_refusals[ats] = _board_refusals.get(ats, 0) + 1
        if _board_refusals[ats] == 6:
            print(f"  {ats} keeps asking to slow down: its remaining boards are read next run", flush=True)
        raise
    _board_refusals[ats] = 0
    return jobs


def fill_detail(job: Job) -> Job:
    """SmartRecruiters list responses carry no description; fetch it for jobs that survive the cheap filters."""
    if job.ats == "smartrecruiters" and job.extra.get("needs_detail"):
        d = http.get(f"https://api.smartrecruiters.com/v1/companies/{job.ats_token}/postings/{job.ext_id}")
        if d:
            secs = (d.get("jobAd") or {}).get("sections") or {}
            job.description = "\n".join(strip_html((v or {}).get("text", "")) for v in secs.values())
            job.apply_url = d.get("applyUrl", job.url)
            job.extra["needs_detail"] = False
    return job
