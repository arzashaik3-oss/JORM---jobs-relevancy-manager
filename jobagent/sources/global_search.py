""
from __future__ import annotations

import json
import re
import time
import uuid
from urllib.parse import quote

from .. import http
from ..models import Job, infer_country, strip_html
from .. import me as ME

ROLE_TITLE = re.compile(r"\bproduct (manager|owner)\b|\bproduct management\b|technical program|\bprogram(me)? manag|\btpm\b|"
                        r"technical product|forward[- ]deployed|deployment strategist", re.I)

COUNTRY_NAMES = {"NL": "Netherlands", "IE": "Ireland", "SE": "Sweden", "DE": "Germany", "DK": "Denmark", "GB": "United Kingdom",
                 "AU": "Australia", "JP": "Japan", "US": "United States", "CH": "Switzerland", "ES": "Spain", "PT": "Portugal",
                 "PL": "Poland", "FR": "France", "AT": "Austria", "BE": "Belgium", "LU": "Luxembourg", "FI": "Finland",
                 "NO": "Norway", "IT": "Italy", "CA": "Canada", "NZ": "New Zealand", "SG": "Singapore", "AE": "United Arab Emirates",
                 "IN": "India"}
NAME_TO_CC = {v.lower(): k for k, v in COUNTRY_NAMES.items()}
NAME_TO_CC.update({"uk": "GB", "united states of america": "US", "usa": "US", "uae": "AE"})


def _cc(name: str) -> str:
    return NAME_TO_CC.get((name or "").strip().lower(), "")


# ------------------------------------------------------------------------------------------------ Workable
def parse_workable_search(data: dict) -> list[Job]:
    out = []
    for j in (data or {}).get("jobs", []) or []:
        if not isinstance(j, dict) or j.get("state", "published") != "published":
            continue
        loc = j.get("location") or {}
        city, country = loc.get("city") or "", loc.get("countryName") or ""
        locs = j.get("locations") or []
        location = locs[0] if locs else ", ".join(x for x in (city, country) if x)
        if (j.get("workplace") or "") == "remote":
            location = f"Remote, {location}" if location else "Remote"
        cc = _cc(country) or infer_country(location)
        if cc and cc == ME.cc() and ME.city() and not (ME.city_rx().search(location) or re.search(r"remote", location, re.I)):
            cc = cc + "-other"
        desc = "\n".join(strip_html(j.get(k) or "") for k in ("description", "requirementsSection", "benefitsSection"))
        comp = (j.get("company") or {}).get("title") or ""
        url = j.get("url") or ""
        if not (comp and j.get("title") and url.startswith("https://")):
            continue
        out.append(Job(source="workable_search", company=comp, title=j["title"], location=location, country=cc, url=url,
                       description=desc.strip(), posted=j.get("created") or "", ext_id=str(j.get("id") or ""),
                       ats="workable_jobs",
                       extra={"aggregator": False, "board": "Workable job search", "company_site": (j.get("company") or {}).get("website") or ""}))
    return out


def fetch_workable_search(keywords: list[str], countries: list[str], max_pages: int = 5) -> list[Job]:
    jobs, seen = [], set()
    for cc in countries:
        name = COUNTRY_NAMES.get(cc)
        if not name:
            continue
        where = ME.location() if cc == ME.cc() and ME.location() else name
        for kw in keywords:
            token = None
            for _ in range(max_pages):
                params = {"query": kw, "location": where}
                if token:
                    params["pageToken"] = token
                data = http.get("https://jobs.workable.com/api/v1/jobs", params=params)
                batch = parse_workable_search(data)
                fresh = 0
                for j in batch:
                    if j.ext_id not in seen:
                        seen.add(j.ext_id); jobs.append(j); fresh += 1
                token = (data or {}).get("nextPageToken")
                relevant = sum(1 for j in batch if ROLE_TITLE.search(j.title))
                if not token or not fresh or relevant < 2:           # results are by relevance: stop once the titles drift
                    break
    return jobs


# ------------------------------------------------------------------------------------------------ EURES
EURES_API = "https://europa.eu/eures/api/jv-searchengine/public"
EURES_CODES = {"NL": "nl", "IE": "ie", "SE": "se", "DE": "de", "DK": "dk", "CH": "ch", "ES": "es", "PT": "pt", "PL": "pl", "FR": "fr",
               "AT": "at", "BE": "be", "LU": "lu", "FI": "fi", "NO": "no", "IT": "it"}


def eures_body(keyword: str, codes: list[str], page: int, session: str, period: str = "LAST_MONTH") -> dict:
    return {"resultsPerPage": 50, "page": page, "sortSearch": "BEST_MATCH",
            "keywords": [{"keyword": keyword, "specificSearchCode": "TITLE"}], "publicationPeriod": period,
            "occupationUris": [], "skillUris": [], "requiredExperienceCodes": [], "positionScheduleCodes": [], "sectorCodes": [],
            "educationAndQualificationLevelCodes": [], "positionOfferingCodes": [], "locationCodes": codes, "euresFlagCodes": [],
            "otherBenefitsCodes": [], "requiredLanguages": [], "sessionId": session, "requestLanguage": "en"}


def _ms_iso(v) -> str:
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(v) / 1000))
    except (TypeError, ValueError):
        return ""


def parse_eures(data: dict) -> list[Job]:
    out = []
    for v in (data or {}).get("jvs", []) or []:
        if not isinstance(v, dict) or not v.get("id") or not v.get("title"):
            continue
        tr = (v.get("translations") or {}).get("en") or {}
        title = tr.get("title") or v["title"]
        desc = strip_html(tr.get("description") or v.get("description") or "")
        locmap = v.get("locationMap") or {}
        ccs = [k.upper() for k in locmap]
        cc = ccs[0] if ccs else ""
        name = COUNTRY_NAMES.get(cc, cc)
        emp = ((v.get("employer") or {}).get("name") or "").strip()
        if not emp:
            continue                                        # anonymous agency ads: nothing to resolve or apply to
        out.append(Job(source="eures", company=emp, title=title.strip(), location=name, country=cc,
                       url=f"https://europa.eu/eures/portal/jv-se/jv-details/{quote(v['id'], safe='')}?lang=en",
                       description=desc, posted=_ms_iso(v.get("creationDate")), ext_id=v["id"],
                       extra={"aggregator": True, "board": "EURES", "company_site": (v.get("employer") or {}).get("website") or ""}))
    return out


HREF = re.compile(r"https?://[^\s\"'<>]+")
NATIONAL_BOARDS = ("europa.eu", "tyomarkkinatori.fi", "arbeidsplassen.nav.no", "jobnet.dk", "arbetsformedlingen.se",
                   "arbeitsagentur.de", "werk.nl", "vdab.be", "forem.be", "actiris", "adem.lu", "iefp.pt", "sepe.es", "francetravail",
                   "pole-emploi", "ams.at", "praca.gov.pl", "jobsireland.ie", "cliclavoro", "job-room.ch")


def eures_apply_link(detail: dict) -> str:
    """The employer's own link from a vacancy's application instructions, when there is one."""
    for prof in (detail or {}).get("jvProfiles", {}).values() if isinstance((detail or {}).get("jvProfiles"), dict) else []:
        for ins in prof.get("applicationInstructions") or []:
            for u in HREF.findall(ins or ""):
                u = u.rstrip(".,;)")
                if not any(b in u for b in NATIONAL_BOARDS):
                    return u
    return ""


def _eures_post(body: dict) -> dict:

    http._pace("europa.eu")
    r = http._session.post(f"{EURES_API}/jv-search/search", data=json.dumps(body), timeout=40,
                           headers={"Content-Type": "application/json", "Accept": "application/json"})
    if r.status_code == 404:
        return {}
    r.raise_for_status()
    return r.json()


def fetch_eures(keywords: list[str], countries: list[str], max_pages: int = 4, detail_limit: int = 40) -> list[Job]:
    codes = [EURES_CODES[c] for c in countries if c in EURES_CODES]
    if not codes:
        return []
    session = "jobagent-" + uuid.uuid4().hex[:12]
    jobs, seen = [], set()
    for kw in keywords:
        for page in range(1, max_pages + 1):
            batch = parse_eures(_eures_post(eures_body(kw, codes, page, session)))
            relevant = [j for j in batch if ROLE_TITLE.search(j.title)]
            for j in relevant:                              # only role-matching titles are kept: EURES matching is loose
                if j.ext_id not in seen:
                    seen.add(j.ext_id); jobs.append(j)
            if len(batch) < 50 or len(relevant) < 5:       # best-match order: later pages are mostly other roles
                break
    # the employer's own apply link (where the ad gives one) lets the resolver skip guessing
    for j in jobs[:detail_limit]:
        try:
            d = http.get(f"{EURES_API}/jv/id/{quote(j.ext_id, safe='')}", params={"requestLang": "en"})
            link = eures_apply_link(d or {})
            if link:
                j.apply_url = link
                j.extra["employer_link"] = link
        except Exception:  # noqa: BLE001
            continue
    return jobs


# ------------------------------------------------------------------------------------------------ Himalayas
def parse_himalayas(data: dict) -> list[Job]:
    out = []
    for j in (data or {}).get("jobs", []) or []:
        if not isinstance(j, dict) or not j.get("title") or not j.get("companyName"):
            continue
        allowed = [str(x).lower() for x in (j.get("locationRestrictions") or [])]
        if allowed and ME.country().lower() not in allowed:
            continue                                        # remote, but only for residents of other countries: needs a visa
        link = j.get("applicationLink") or j.get("guid") or ""
        if not link.startswith("https://"):
            continue
        pub = j.get("pubDate")
        posted = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(pub))) if isinstance(pub, (int, float)) else str(pub or "")
        out.append(Job(source="himalayas", company=j["companyName"], title=j["title"],
                       location=f"Remote ({ME.country()})" if allowed else "Remote (worldwide)", country=ME.cc() or "REMOTE",
                       url=link, description=strip_html(j.get("description") or j.get("excerpt") or ""), posted=posted,
                       ext_id=str(j.get("guid") or link),
                       extra={"aggregator": True, "board": "Himalayas", "remote": True}))
    return out


def fetch_himalayas(keywords: list[str], max_pages: int = 5) -> list[Job]:
    jobs, seen = [], set()
    for kw in keywords:
        for page in range(1, max_pages + 1):
            data = http.get("https://himalayas.app/jobs/api/search",
                            params={"q": kw, "country": ME.cc() or "IN", "sort": "recent", "page": page})
            raw = (data or {}).get("jobs") or []
            for j in parse_himalayas(data):
                if j.ext_id not in seen:
                    seen.add(j.ext_id); jobs.append(j)
            if len(raw) < 20:
                break
    return jobs


def fetch_global_searches(cfg: dict) -> list[tuple[str, list[Job] | Exception]]:
    c = cfg.get("global_search") or {}
    kws = c.get("keywords") or ["product manager", "technical program manager", "product owner", "program manager",
                                "forward deployed strategist"]
    countries = [x for x in cfg.get("countries", []) if x]
    res = []

    def run(name, fn):
        try:
            res.append((name, fn()))
        except Exception as e:  # noqa: BLE001
            res.append((name, e))

    if c.get("workable", True):
        eu = [x for x in countries if x in EURES_CODES or x == "GB"]
        rest = [x for x in countries if x not in eu]
        run("Workable job search (Europe)", lambda: fetch_workable_search(kws, eu, c.get("workable_pages_europe", 10)))
        run("Workable job search (other countries)", lambda: fetch_workable_search(kws, rest, c.get("workable_pages", 5)))
    if c.get("eures", True):
        run("EURES (EU/EEA public employment services)",
            lambda: fetch_eures(kws, c.get("eures_countries") or countries, c.get("eures_pages", 4), c.get("eures_detail_limit", 40)))
    if c.get("himalayas", True):
        run("Himalayas (remote, open to your country)", lambda: fetch_himalayas(kws, c.get("himalayas_pages", 5)))
    if c.get("amazon", True):
        run("Amazon jobs", lambda: fetch_amazon(cfg.get("countries") or []))
    if c.get("zalando", True):
        run("Zalando careers site", fetch_zalando)
    if c.get("remote_boards", True):
        run("Remotive, Jobicy, Remote OK, We Work Remotely (remote, open to your country)", lambda: fetch_remote_boards(kws))
    return res


def _open_to_home() -> re.Pattern:
    words = ["worldwide", "anywhere", "global", "globally", "any location", "no restriction"] + [w.lower() for w in ME.country_names()] + \
        [str(w).lower() for w in (ME.profile().get("home_regions") or [])]
    return re.compile(r"\b(" + "|".join(re.escape(w) for w in words if w) + r")\b", re.I)


def _remote_job(source, board, company, title, where, url, desc, posted, ext_id) -> Job | None:
    company, title, url, where = (company or "").strip(), (title or "").strip(), (url or "").strip(), (where or "").strip()
    if not (company and title and url.startswith("https://")):
        return None
    if where and not _open_to_home().search(where):
        return None                                         # remote only for residents of other countries: needs a visa
    return Job(source=source, company=company, title=title, location=f"Remote ({where or 'worldwide'})", country=ME.cc() or "REMOTE", url=url,
               description=strip_html(desc or ""), posted=str(posted or ""), ext_id=str(ext_id or url),
               extra={"aggregator": True, "board": board, "remote": True})


def parse_remotive(data: dict) -> list[Job]:
    out = []
    for j in (data or {}).get("jobs", []) or []:
        x = _remote_job("remotive", "Remotive", j.get("company_name"), j.get("title"), j.get("candidate_required_location") or "",
                        j.get("url"), j.get("description"), j.get("publication_date"), j.get("id"))
        if x:
            out.append(x)
    return out


def parse_jobicy(data: dict) -> list[Job]:
    out = []
    for j in (data or {}).get("jobs", []) or []:
        geo = j.get("jobGeo") or ""
        geo = ", ".join(geo) if isinstance(geo, list) else str(geo)
        x = _remote_job("jobicy", "Jobicy", j.get("companyName"), j.get("jobTitle"), geo, j.get("url"),
                        j.get("jobDescription") or j.get("jobExcerpt"), j.get("pubDate"), j.get("id"))
        if x:
            out.append(x)
    return out


def parse_remoteok(data) -> list[Job]:
    out = []
    for j in data if isinstance(data, list) else []:
        if not isinstance(j, dict) or not j.get("position"):
            continue                                        # the first element is RemoteOK's legal notice
        x = _remote_job("remoteok", "Remote OK", j.get("company"), j.get("position"), j.get("location") or "",
                        j.get("url") or (f"https://remoteok.com/remote-jobs/{j['id']}" if j.get("id") else ""),
                        j.get("description"), j.get("date"), j.get("id"))
        if x:
            out.append(x)
    return out


def parse_wwr(xml: str) -> list[Job]:
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(xml or "")
    except ET.ParseError:
        return []
    out = []
    for it in root.iter("item"):
        head = it.findtext("title") or ""
        company, _, title = head.partition(":")
        if not title:
            continue
        x = _remote_job("weworkremotely", "We Work Remotely", company, title, it.findtext("region") or "",
                        (it.findtext("link") or "").strip(), it.findtext("description"), it.findtext("pubDate"), it.findtext("guid"))
        if x:
            out.append(x)
    return out


def fetch_remote_boards(keywords: list[str]) -> list[Job]:
    jobs, seen = [], set()

    def add(batch):
        for j in batch:
            if ROLE_TITLE.search(j.title) and j.url not in seen:
                seen.add(j.url); jobs.append(j)
    for kw in keywords:
        add(parse_remotive(http.get("https://remotive.com/api/remote-jobs", params={"search": kw, "limit": 200})))
        add(parse_jobicy(http.get("https://jobicy.com/api/jobs", params={"tag": kw[:50], "count": 200})))
    add(parse_remotive(http.get("https://remotive.com/api/remote-jobs", params={"category": "product", "limit": 300})))
    add(parse_remoteok(http.get("https://remoteok.com/api", params={"tag": "product"})))
    add(parse_wwr(http.get("https://weworkremotely.com/categories/remote-product-jobs.rss", as_json=False,
                           headers={"Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.5"}) or ""))
    return jobs


# ------------------------------------------------------------------------------------------------ Zalando's own careers site
# Zalando runs its own careers site (jobs.zalando.com, Greenhouse behind it but no public board). Each job page carries the full
# application form (resume upload included), so jobs are applied to right there.
def parse_zalando_list(html: str) -> list[dict]:
    out = []
    for chunk in (html or "").split('<a href="/en/jobs/')[1:]:
        m = re.match(r"(\d{6,8})", chunk)
        t = re.search(r"<h2[^>]*>(.*?)</h2>", chunk, re.S)
        if not (m and t):
            continue
        rest = re.sub(r"<[^>]+>", "|", chunk[t.end():t.end() + 1200])
        parts = [p.strip() for p in rest.split("|") if p.strip() and p.strip().lower() != "view job"]
        out.append({"id": m.group(1), "title": strip_html(t.group(1)).strip(),
                    "category": parts[0] if parts else "", "location": parts[1] if len(parts) > 1 else ""})
    return out


def fetch_zalando(max_pages: int = 30) -> list[Job]:
    seen, rows = set(), []
    for page in range(1, max_pages + 1):
        html = http.get("https://jobs.zalando.com/en/jobs", params={"page": page}, as_json=False) or ""
        batch = [r for r in parse_zalando_list(html) if r["id"] not in seen]
        if not batch:
            break
        for r in batch:
            seen.add(r["id"]); rows.append(r)
    jobs = []
    for r in rows:
        if not (ROLE_TITLE.search(r["title"]) or re.search(r"product management|program", r["category"], re.I)):
            continue
        url = f"https://jobs.zalando.com/en/jobs/{r['id']}"
        try:
            page_html = http.get(url, as_json=False) or ""
        except Exception:  # noqa: BLE001
            page_html = ""
        body = re.search(r"<main[^>]*>(.*?)</main>", page_html, re.S)
        desc = strip_html(body.group(1) if body else page_html)
        loc = r["location"] or "Berlin"
        cc = infer_country(loc) or "DE"
        jobs.append(Job(source="zalando", company="Zalando", title=r["title"], location=loc, country=cc, url=url,
                        description=desc[:20000], ext_id=r["id"], ats="zalando",
                        extra={"aggregator": False, "board": "Zalando careers site", "category": r["category"]}))
    return jobs


# ------------------------------------------------------------------------------------------------ Amazon's own job site
AMAZON_CC = {"DE": "DEU", "NL": "NLD", "IE": "IRL", "GB": "GBR", "LU": "LUX", "ES": "ESP", "FR": "FRA", "IT": "ITA", "PL": "POL", "SE": "SWE",
             "AT": "AUT", "CH": "CHE", "DK": "DNK", "FI": "FIN", "BE": "BEL", "PT": "PRT", "NO": "NOR", "CA": "CAN", "AU": "AUS", "NZ": "NZL",
             "SG": "SGP", "AE": "ARE", "JP": "JPN", "US": "USA", "IN": "IND"}


def parse_amazon(data: dict) -> list[Job]:
    out = []
    for x in (data or {}).get("jobs") or []:
        if not ROLE_TITLE.search(x.get("title") or ""):
            continue
        url = "https://www.amazon.jobs" + (x.get("job_path") or "")
        desc = "\n\n".join(strip_html(x.get(k) or "") for k in ("description", "basic_qualifications", "preferred_qualifications"))
        loc = x.get("normalized_location") or x.get("location") or ""
        cc = {v: k for k, v in AMAZON_CC.items()}.get(x.get("country_code") or "", "") or infer_country(loc)
        out.append(Job(source="amazon", company=x.get("company_name") or "Amazon", title=x["title"], location=loc, country=cc, url=url,
                       apply_url=x.get("url_next_step") or url, description=desc, posted=x.get("posted_date") or "",
                       ext_id=str(x.get("id_icims") or x.get("id") or ""), ats="amazon",
                       extra={"aggregator": False, "board": "amazon.jobs", "team": x.get("business_category") or ""}))
    return out


def fetch_amazon(countries: list[str], keywords=("product manager", "program manager", "product owner"), max_pages: int = 3) -> list[Job]:
    jobs, seen = [], set()
    for cc in countries:
        code = AMAZON_CC.get(cc)
        if not code:
            continue
        for kw in keywords:
            for page in range(max_pages):
                data = http.get("https://www.amazon.jobs/en/search.json", params={"base_query": kw, "normalized_country_code[]": code,
                                "result_limit": 100, "offset": page * 100, "sort": "recent"}) or {}
                for j in parse_amazon(data):
                    if j.country == ME.cc() and ME.city() and not ME.city_rx().search(j.location):
                        continue
                    if j.ext_id not in seen:
                        seen.add(j.ext_id); jobs.append(j)
                if len(data.get("jobs") or []) < 100:
                    break
    return jobs
