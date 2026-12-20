""
from __future__ import annotations

import html as _html
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlencode, urlparse

from .. import http
from ..models import Job
from .ats import detect_ats


def _iso(ms_or_str) -> str:
    if ms_or_str in (None, ""):
        return ""
    try:
        if isinstance(ms_or_str, (int, float)) or re.fullmatch(r"\d{10,13}", str(ms_or_str)):
            v = float(ms_or_str)
            v = v / 1000 if v > 1e11 else v
            return datetime.fromtimestamp(v, tz=timezone.utc).isoformat()
        return datetime.fromisoformat(str(ms_or_str).replace("Z", "+00:00")).isoformat()
    except (ValueError, OverflowError, OSError):
        return ""


def _job(source, company, title, location, url, posted="", language="", board="") -> Job | None:
    company, title, url = (company or "").strip(), (title or "").strip(), (url or "").strip()
    if not (company and title and url.startswith("https://")):
        return None
    det = detect_ats(url)
    return Job(source=source, company=company, title=title, location=(location or "").strip(), url=url, posted=posted,
               ats=det[0] if det else "", ats_token=det[1] if det else "",
               extra={"board": board or source, "aggregator": True, "language": language})


# ---------------- SolidJobs ----------------
def parse_solidjobs(data: dict) -> tuple[list[Job], int]:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError("solidjobs: unexpected response, expected {jobs: [...]}")
    out = []
    for j in data["jobs"]:
        if not isinstance(j, dict):
            continue
        loc = j.get("locations")
        loc = ", ".join(loc) if isinstance(loc, list) else (loc or "")
        x = _job("solidjobs", j.get("company"), j.get("title"), loc, j.get("url"), board="SolidJobs")
        if x:
            out.append(x)
    ps = data.get("pageSize") if isinstance(data.get("pageSize"), int) and data["pageSize"] > 0 else len(data["jobs"])
    return out, ps


def fetch_solidjobs(division: str = "it", max_pages: int = 10) -> list[Job]:
    base = f"https://solid.jobs/public-api/offers/{quote(division)}?campaign=jobagent"     # the API requires a campaign tag
    jobs, seen, size = [], set(), None
    for page in range(max_pages):
        url = base if page == 0 else f"{base}&{urlencode({'pageSize': size, 'pageIndex': page})}"
        data = http.get(url)
        got, ps = parse_solidjobs(data or {})
        if page == 0:
            size = ps
        for j in got:
            if j.url not in seen:
                seen.add(j.url); jobs.append(j)
        if len((data or {}).get("jobs", [])) < (size or 1):
            break
    return jobs


# ---------------- JustJoin.it ----------------
def parse_justjoin(data: dict) -> list[Job]:
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("justjoin: unexpected response, expected {data: [...]}")
    out = []
    for o in data["data"]:
        if not isinstance(o, dict) or not o.get("slug"):
            continue
        parts = []
        if o.get("workplaceType"):
            parts.append(str(o["workplaceType"]))
        for l in o.get("locations") or []:
            if isinstance(l, dict) and l.get("city"):
                parts.append(str(l["city"]))
        if o.get("city"):
            parts.append(str(o["city"]))
        loc = ", ".join(dict.fromkeys(p for p in parts if p))
        x = _job("justjoin", o.get("companyName"), o.get("title"), loc, f"https://justjoin.it/job-offer/{o['slug']}",
                 _iso(o.get("lastPublishedAt") or o.get("publishedAt")), board="JustJoin.it")
        if x:
            out.append(x)
    return out


def fetch_justjoin(max_pages: int = 30, page_size: int = 100) -> list[Job]:
    jobs, frm = [], 0
    for _ in range(max_pages):
        data = http.get("https://justjoin.it/api/candidate-api/offers",
                        params={"from": frm, "itemsCount": page_size, "cityRadius": 30, "currency": "pln", "orderBy": "descending",
                                "sortBy": "publishedAt", "keywordType": "any", "isPromoted": "true"})
        got = parse_justjoin(data or {})
        jobs += got
        nxt = (((data or {}).get("meta") or {}).get("next") or {}).get("cursor")
        if nxt is None or not got:
            break
        try:
            frm = int(nxt)
        except (TypeError, ValueError):
            break
    return jobs


# ---------------- NoFluffJobs ----------------
def parse_nofluff(data: dict) -> list[Job]:
    if not isinstance(data, dict) or not isinstance(data.get("postings"), list):
        raise ValueError("nofluffjobs: unexpected response, expected {postings: [...]}")
    best: dict[str, tuple[str, Job]] = {}
    for p in data["postings"]:
        if not isinstance(p, dict):
            continue
        slug = str(p.get("url") or p.get("id") or "").strip()
        parts = []
        if p.get("fullyRemote") or (p.get("location") or {}).get("fullyRemote"):
            parts.append("Remote")
        for pl in (p.get("location") or {}).get("places") or []:
            if isinstance(pl, dict):
                c = pl.get("city") or pl.get("province") or (pl.get("country") or {}).get("name")
                if c:
                    parts.append(str(c))
        x = _job("nofluffjobs", p.get("name"), p.get("title"), ", ".join(dict.fromkeys(parts)),
                 f"https://nofluffjobs.com/pl/job/{slug}" if slug else "", _iso(p.get("posted")), board="NoFluffJobs")
        if not x:
            continue
        key = f"ref:{p['reference']}" if p.get("reference") else f"url:{slug}"
        if key not in best or slug < best[key][0]:
            best[key] = (slug, x)
    return [v[1] for v in best.values()]


def fetch_nofluff(max_pages: int = 10, page_size: int = 20) -> list[Job]:
    jobs, seen = [], set()
    for page_to in range(1, max_pages + 1):
        url = "https://nofluffjobs.com/api/search/posting?" + urlencode(
            {"sort": "newest", "withSalaryMatch": "true", "pageTo": page_to, "pageSize": page_size,
             "salaryCurrency": "PLN", "salaryPeriod": "month", "region": "pl", "language": "pl-PL"})
        body = {"criteriaSearch": {k: [] for k in ("country", "withSalaryMatch", "city", "more", "employment", "requirement", "salary",
                                                   "jobPosition", "applicationStatus", "province", "company", "id", "category",
                                                   "keyword", "jobLanguage", "seniority")},
                "pageSize": page_size, "withSalaryMatch": True}
        r = http._session.post(url, data=json.dumps(body), timeout=30,
                               headers={"accept": "application/json, text/plain, */*", "content-type": "application/infiniteSearch+json"})
        r.raise_for_status()
        data = r.json()
        got = parse_nofluff(data)
        for j in got:
            if j.url not in seen:
                seen.add(j.url); jobs.append(j)
        tp = int(data.get("totalPages") or 0)
        if not data.get("postings") or (tp and page_to >= tp):
            break
        time.sleep(0.3)
    return jobs


# ---------------- Bulldogjob ----------------
def _next_data(html: str):
    m = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>([\s\S]*?)</script>', html or "")
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


def parse_bulldog(html: str) -> tuple[list[Job], int, int | None]:
    pp = ((_next_data(html) or {}).get("props") or {}).get("pageProps")
    if not isinstance(pp, dict) or not isinstance(pp.get("jobs"), list):
        raise ValueError("bulldogjob: unexpected listing page, no props.pageProps.jobs")
    out = []
    for j in pp["jobs"]:
        if not isinstance(j, dict) or not j.get("id") or not j.get("position"):
            continue
        redirect = j.get("redirectTo") if isinstance(j.get("redirectTo"), str) and j["redirectTo"].startswith("https://") else ""
        parts = (["Remote"] if j.get("remote") is True else []) + ([str(j["city"])] if j.get("city") else [])
        x = _job("bulldogjob", (j.get("company") or {}).get("name"), j["position"], ", ".join(parts),
                 redirect or f"https://bulldogjob.pl/companies/jobs/{quote(str(j['id']), safe='')}",
                 language=j.get("locale") or "", board="Bulldogjob")
        if x:
            out.append(x)
    total = pp.get("totalCount") if isinstance(pp.get("totalCount"), int) else None
    return out, len(pp["jobs"]), total


def fetch_bulldog(max_pages: int = 25, per_page: int = 50) -> list[Job]:
    jobs, seen = [], set()
    for page in range(1, max_pages + 1):
        html = http.get(f"https://bulldogjob.pl/companies/jobs/s/page,{page}", as_json=False)
        got, raw, total = parse_bulldog(html or "")
        for j in got:
            if j.url not in seen:
                seen.add(j.url); jobs.append(j)
        if raw < per_page or (total is not None and page * per_page >= total):
            break
        time.sleep(0.3)
    return jobs


# ---------------- Jobs.cz ----------------
def _txt(s: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]*>", " ", s or ""))).strip()


def parse_jobscz(html: str) -> tuple[list[Job], int | None]:
    cards = re.split(r'<article\s+class="SearchResultCard[^"]*"', html or "")[1:]
    out = []
    for c in cards:
        jid = re.search(r'data-jobad-id="(\d+)"', c)
        title = re.search(r'data-test-ad-title="([^"]*)"', c)
        comp = re.search(r'<span translate="no">([\s\S]*?)</span>', c)
        loc = re.search(r'data-test="serp-locality"[^>]*>([\s\S]*?)</li>', c)
        if not (jid and title):
            continue
        x = _job("jobscz", _txt(comp.group(1)) if comp else "", _txt(title.group(1)), _txt(loc.group(1)) if loc else "",
                 f"https://www.jobs.cz/rpd/{jid.group(1)}/", board="Jobs.cz")
        if x:
            out.append(x)
    if not cards and "Nenašli jsme žádné nabídky" not in _html.unescape(html or ""):
        raise ValueError("jobscz: no result cards and no empty-result notice, page markup changed?")
    m = re.search(r"Našli jsme\s+([\d\s\xa0]+?)\s*nabíd", _txt(html))
    return out, int(re.sub(r"\D", "", m.group(1))) if m else None


def fetch_jobscz(keywords: list[str], location: str = "", max_pages: int = 5) -> list[Job]:
    jobs, seen = [], set()
    for kw in keywords:
        for page in range(1, max_pages + 1):
            path = f"{quote(location)}/" if location else ""
            url = f"https://www.jobs.cz/prace/{path}?q%5B%5D={quote(kw)}" + (f"&page={page}" if page > 1 else "")
            html = http.get(url, as_json=False)
            got, total = parse_jobscz(html or "")
            for j in got:
                if j.url not in seen:
                    seen.add(j.url); jobs.append(j)
            if not got or (total is not None and page * 30 >= total):
                break
            time.sleep(1.0)
    return jobs


# ---------------- Prace.cz ----------------
def extract_prace(html: str) -> tuple[int, list]:
    text = ""
    for m in re.finditer(r"self\.__next_f\.push\((\[[\s\S]*?\])\)</script>", html or ""):
        try:
            chunk = json.loads(m.group(1))
        except ValueError:
            continue
        if isinstance(chunk, list) and len(chunk) > 1 and isinstance(chunk[1], str):
            text += chunk[1]
    total = re.search(r'"totalItems":(\d+)', text)
    key = re.search(r'"currentPageItems":\s*', text)
    start = key.end() if key else -1
    if not total or start < 0 or text[start:start + 1] != "[":
        raise ValueError("pracecz: currentPageItems/totalItems not found, page markup changed?")
    depth, in_str, i = 0, False, start
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return int(total.group(1)), json.loads(text[start:i + 1])
        i += 1
    raise ValueError("pracecz: unterminated currentPageItems")


def parse_prace(items: list) -> list[Job]:
    out = []
    for it in items:
        adv = (it or {}).get("advert") or {}
        aid = ((it or {}).get("metadata") or {}).get("advertId")
        if not adv.get("title") or aid is None:
            continue
        work = adv.get("workLocation") or {}
        places = [p.get("city", "").strip() for p in work.get("places") or [] if isinstance(p, dict) and p.get("city")]
        if work.get("type") == "FULL_REMOTE":
            places.insert(0, "Remote")
        cp = ((it.get("extended") or {}).get("careerPage") or {}).get("url") or ""
        host = urlparse(cp).hostname or ""
        url = cp if cp.startswith("https://") and host.endswith(".jobs.cz") else f"https://www.prace.cz/nabidka/{quote(str(aid), safe='')}/"
        x = _job("pracecz", (it.get("company") or {}).get("publicName"), adv["title"], ", ".join(places), url,
                 _iso(((it.get("metadata") or {}).get("publishedAt"))), language=adv.get("language") or "", board="Prace.cz")
        if x:
            out.append(x)
    return out


def fetch_pracecz(keywords: list[str], location: str = "", max_pages: int = 5) -> list[Job]:
    jobs, seen = [], set()
    for kw in keywords:
        for page in range(1, max_pages + 1):
            path = f"{quote(location)}/" if location else ""
            url = f"https://www.prace.cz/nabidky/{path}?q={quote(kw)}" + (f"&page={page}" if page > 1 else "")
            total, items = extract_prace(http.get(url, as_json=False) or "")
            for j in parse_prace(items):
                if j.url not in seen:
                    seen.add(j.url); jobs.append(j)
            if not items or page * 40 >= total:
                break
            time.sleep(1.0)
    return jobs


def fetch_eu_boards(cfg: dict) -> list[tuple[str, list[Job] | Exception]]:
    ""
    c = cfg.get("eu_boards") or {}
    res = []

    def run(name, fn):
        try:
            res.append((name, fn()))
        except Exception as e:  # one broken board must not stop the rest
            res.append((name, e))

    for div in c.get("solidjobs_divisions", []):
        run(f"solidjobs/{div}", lambda d=div: fetch_solidjobs(d, c.get("max_pages", 10)))
    if c.get("justjoin", True):
        run("justjoin", lambda: fetch_justjoin(c.get("max_pages", 30)))
    if c.get("nofluffjobs", True):
        run("nofluffjobs", lambda: fetch_nofluff(c.get("max_pages", 10)))
    if c.get("bulldogjob", True):
        run("bulldogjob", lambda: fetch_bulldog(c.get("max_pages", 25)))
    kws = c.get("czech_keywords", [])
    if kws and c.get("jobscz", True):
        run("jobscz", lambda: fetch_jobscz(kws, c.get("czech_location", ""), c.get("czech_pages", 5)))
    if kws and c.get("pracecz", True):
        run("pracecz", lambda: fetch_pracecz(kws, c.get("czech_location", ""), c.get("czech_pages", 5)))
    return res


# =====================================================================================================
# More boards (career-ops providers): Switzerland, Denmark, Portugal, Belgium, Nordics, Germany family, Canada, Singapore, Japan
# =====================================================================================================
def _tag(block: str, tag: str) -> str:
    m = re.search(rf"<{tag}\b[^>]*>([\s\S]*?)</{tag}>", block, re.I)
    if not m:
        return ""
    inner = m.group(1).strip()
    c = re.fullmatch(r"<!\[CDATA\[([\s\S]*?)\]\]>", inner)
    return c.group(1).strip() if c else _html.unescape(inner).strip()


def _rss_items(xml: str, who: str) -> list[str]:
    if not re.search(r"<rss\b[\s\S]*<channel\b[\s\S]*</channel>", xml or "", re.I):
        got = re.sub(r"\s+", " ", (xml or "")[:120])
        raise ValueError(f"{who}: unexpected response, expected an RSS <channel>; got: {got!r}")
    masked = re.sub(r"<!\[CDATA\[[\s\S]*?\]\]>|<!--[\s\S]*?-->", lambda m: "#" * len(m.group(0)), xml)
    if len(re.findall(r"<item\b", masked, re.I)) != len(re.findall(r"</item>", masked, re.I)):
        raise ValueError(f"{who}: malformed feed (truncated?)")
    return [xml[m.start():m.end()] for m in re.finditer(r"<item\b[\s\S]*?</item>", masked, re.I)]


RSS_ACCEPT = {"Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.9, */*;q=0.5"}


def _rfc_date(s: str) -> str:
    from email.utils import parsedate_to_datetime
    try:
        return parsedate_to_datetime(s).isoformat()
    except (TypeError, ValueError):
        return _iso(s)


# ---- joinup.ch (Switzerland) ----
def parse_joinup(html: str) -> list[Job]:
    flight = ""
    for m in re.finditer(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', html or ""):
        flight += json.loads(m.group(1))
    at = flight.find('"pages":[[')
    if at < 0:
        raise ValueError("joinup: no pages list in payload (structure changed?)")
    start = at + len('"pages":[[') - 1
    depth, in_str, i, end = 0, False, start, None
    while i < len(flight):
        c = flight[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
        i += 1
    if end is None:
        raise ValueError("joinup: jobs list cut off")
    out = []
    for h in json.loads(flight[start:end]):
        if isinstance(h, dict) and re.fullmatch(r"[0-9a-fA-F-]{36}", str(h.get("id", ""))):
            x = _job("joinup", h.get("company"), h.get("title"), h.get("locationLabel") or "",
                     f"https://joinup.ch/jobs/{h['id']}", _iso(h.get("publishedAt")), board="joinup.ch")
            if x:
                out.append(x)
    return out


def fetch_joinup() -> list[Job]:
    return parse_joinup(http.get("https://joinup.ch/jobs", as_json=False) or "")


# ---- GermanTechJobs family RSS: germantechjobs.de, swissdevjobs.ch, devitjobs.uk, devitjobs.nl ----
def parse_devrss(xml: str, host: str, board: str) -> list[Job]:
    out = []
    for it in _rss_items(xml, board):
        link = (_tag(it, "link") or _tag(it, "guid")).strip()
        if not link.startswith("https://") or host not in link:
            continue
        raw = _tag(it, "title")
        raw = re.sub(r"\s*\[[^\]]*(?:€|£|CHF)[^\]]*\]\s*$", "", raw).strip()
        title, _, company = raw.rpartition(" @ ")
        if not title:
            continue
        desc = strip_html_light(_tag(it, "description") or _tag(it, "content:encoded"))
        x = _job(board, company, title, "", link, _rfc_date(_tag(it, "pubDate")), board=board)
        if x:
            x.description = desc
            if host == "swissdevjobs.ch":
                x.country = "CH"
            elif host == "devitjobs.uk":
                x.country = "GB"
            elif host == "devitjobs.nl":
                x.country = "NL"
            elif host == "germantechjobs.de":
                x.country = "DE"
            out.append(x)
    return out


def strip_html_light(s: str) -> str:
    return _txt(s)


def fetch_devrss(host: str) -> list[Job]:
    xml = http.get(f"https://{host}/rss", as_json=False, headers=RSS_ACCEPT) or ""
    return parse_devrss(xml, host, host)


# ---- Jobindex (Denmark) RSS ----
def parse_jobindex(xml: str) -> list[Job]:
    out = []
    for it in _rss_items(xml, "jobindex"):
        card = _html.unescape(_tag(it, "description"))
        if "jix_robotjob" in card or "PaidJob" not in card:
            continue
        link = _tag(it, "link")
        if not link.startswith("https://www.jobindex.dk"):
            continue
        feed_title = _txt(_tag(it, "title"))
        h4 = re.search(r"<h4\b[^>]*>([\s\S]*?)</h4>", card, re.I)
        title = _txt(h4.group(1)) if h4 else feed_title
        company = feed_title[len(title) + 2:].strip() if h4 and feed_title.startswith(title + ", ") else ""
        if not company:
            alt = re.search(r'<img\b[^>]*\balt="([^"]*)"', card, re.I)
            company = _txt(alt.group(1)) if alt else ""
        x = _job("jobindex", company, title, "Denmark", link, _rfc_date(_tag(it, "pubDate")), board="Jobindex")
        if x:
            x.country = "DK"
            out.append(x)
    return out


def fetch_jobindex(queries: list[str], max_pages: int = 5) -> list[Job]:
    jobs, seen = [], set()
    for q in queries:
        for page in range(1, max_pages + 1):
            xml = http.get("https://www.jobindex.dk/jobsoegning.rss", params={"q": q, **({"page": page} if page > 1 else {})}, as_json=False, headers=RSS_ACCEPT)
            got = parse_jobindex(xml or "")
            for j in got:
                if j.url not in seen:
                    seen.add(j.url); jobs.append(j)
            if not got:
                break
            time.sleep(0.3)
    return jobs


# ---- ITJobs.pt feed ----
def parse_itjobs(xml: str) -> list[Job]:
    out = []
    for it in _rss_items(xml, "itjobs"):
        link = (_tag(it, "link") or _tag(it, "guid")).strip()
        if not re.match(r"https://(www\.)?itjobs\.pt/", link):
            continue
        fields = {}
        for line in re.split(r"<br\s*/?>", _tag(it, "description"), flags=re.I):
            t = _txt(line)
            if ":" in t:
                k, v = t.split(":", 1)
                if v.strip() and v.strip().lower() != "n/d":
                    fields.setdefault(k.strip().lower(), v.strip())
        loc = fields.get("localidade", "")
        if fields.get("modelo de trabalho", "").lower() == "remoto":
            loc = (loc + ", Remote").strip(", ")
        x = _job("itjobs", fields.get("empresa", ""), _txt(_tag(it, "title")), loc or "Portugal", link.split("?")[0],
                 _rfc_date(_tag(it, "pubDate")), board="ITJobs.pt")
        if x:
            if not x.country:
                x.country = "PT"
            out.append(x)
    return out


def fetch_itjobs() -> list[Job]:
    return parse_itjobs(http.get("https://feeds.itjobs.pt/feed/emprego?limit=5000", as_json=False, headers=RSS_ACCEPT) or "")


# ---- Landing.jobs (Portugal) ----
def parse_landing(data) -> list[Job]:
    rows = data if isinstance(data, list) else (data or {}).get("jobs") or []
    out = []
    for j in rows:
        if not isinstance(j, dict) or not str(j.get("url", "")).startswith("https://landing.jobs/"):
            continue
        seg = [s for s in urlparse(j["url"]).path.split("/") if s]
        company = seg[1].replace("-", " ").title() if len(seg) > 1 and seg[0] == "at" else ""
        first = (j.get("locations") or [{}])[0] or {}
        loc = ", ".join(x for x in [first.get("city"), first.get("country_code")] if x) + (", Remote" if j.get("remote") else "")
        x = _job("landingjobs", company, j.get("title"), loc.strip(", "), j["url"], _iso(j.get("published_at")), board="Landing.jobs")
        if x:
            out.append(x)
    return out


def fetch_landing(max_pages: int = 10) -> list[Job]:
    jobs, seen = [], set()
    for page in range(1, max_pages + 1):
        data = http.get("https://landing.jobs/api/v1/jobs", params={"limit": 50, "offset": (page - 1) * 50})
        got = parse_landing(data)
        for j in got:
            if j.url not in seen:
                seen.add(j.url); jobs.append(j)
        if len(data if isinstance(data, list) else (data or {}).get("jobs") or []) < 50:
            break
        time.sleep(0.3)
    return jobs


# ---- VDAB (Belgium / Flanders) ----
VDAB_KEY = "b277002f-e1fa-4fc5-868a-fdab633c3851"   # public front-end key used by vdab.be's own search page


def parse_vdab(data) -> list[Job]:
    out = []
    for r in (data or {}).get("resultaten") or []:
        rid = ((r.get("id") or {}).get("id")) if isinstance(r.get("id"), dict) else None
        title = (r.get("vacaturefunctie") or {}).get("naam")
        if rid is None or not title:
            continue
        x = _job("vdab", r.get("vacatureBedrijfsnaam"), title, r.get("tewerkstellingsLocatieRegioOfAdres") or "Belgium",
                 f"https://www.vdab.be/vindeenjob/vacatures/{quote(str(rid), safe='')}", _iso(r.get("eerstePublicatieDatum")), board="VDAB")
        if x:
            if not x.country:
                x.country = "BE"
            out.append(x)
    return out


def fetch_vdab(keywords: list[str], days: int = 30, max_pages: int = 10) -> list[Job]:
    jobs, seen = [], set()
    for kw in keywords:
        for page in range(max_pages):
            body = {"criteria": {"trefwoord": kw, **{k: [] for k in ("diplomaCodes", "arbeidsduurCodes", "arbeidsregimeCodes", "contractTypeCodes",
                    "jobdomeinCodes", "internationaalCodes", "beroepCodes", "ervaringCodes", "rijbewijsCodes", "attestCodes")},
                    "taalCriteria": {"taalSelecties": []}, "onlineSindsCode": str(days), "sorteerVeld": "STANDAARD"},
                    "pagina": page, "zoekmodus": "C2", "paginaGrootte": 100}
            r = http._session.post("https://www.vdab.be/rest/vindeenjob/v4/vacatureLight/zoek", data=json.dumps(body), timeout=30,
                                   headers={"content-type": "application/json", "vej-key-monitor": VDAB_KEY})
            r.raise_for_status()
            data = r.json()
            for j in parse_vdab(data):
                if j.url not in seen:
                    seen.add(j.url); jobs.append(j)
            if len(data.get("resultaten") or []) < 100:
                break
            time.sleep(0.5)
    return jobs


# ---- The Hub (Nordic startups) ----
def parse_thehub(data) -> list[Job]:
    docs = ((data or {}).get("jobs") or {}).get("docs")
    if not isinstance(docs, list):
        raise ValueError("thehub: unexpected response, expected {jobs:{docs:[...]}}")
    out = []
    for j in docs:
        if not isinstance(j, dict) or not j.get("id") or not j.get("title"):
            continue
        loc = j.get("location") or {}
        base = loc.get("address") or ", ".join(x for x in [loc.get("locality"), loc.get("country")] if x)
        if j.get("isRemote") is True:
            base = (base + ", Remote").strip(", ")
        x = _job("thehub", (j.get("company") or {}).get("name"), j["title"], base, f"https://thehub.io/jobs/{quote(str(j['id']), safe='')}", board="The Hub")
        if x:
            out.append(x)
    return out


def fetch_thehub(country_codes: list[str], max_pages: int = 5) -> list[Job]:
    jobs, seen = [], set()
    for cc in country_codes:
        for page in range(1, max_pages + 1):
            data = http.get("https://thehub.io/api/v2/jobsandfeatured", params={"page": page, "countryCode": cc})
            got = parse_thehub(data)
            for j in got:
                if j.url not in seen:
                    seen.add(j.url); jobs.append(j)
            if not got:
                break
            time.sleep(0.3)
    return jobs


# ---- Job Bank Canada (Atom) ----
def parse_jobbank(xml: str) -> list[Job]:
    out = []
    for e in re.findall(r"<entry\b[^>]*>[\s\S]*?</entry>", xml or "", re.I):
        m = re.search(r'<link\b[^>]*href="([^"]+)"', e, re.I)
        url = _html.unescape(m.group(1)) if m else ""
        if not url.startswith("https://www.jobbank.gc.ca/"):
            continue
        summ = _tag(e, "summary")
        text = re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", _html.unescape(summ)))

        def field(name):
            mm = re.search(rf"{name}\s*:\s*([^\n<]+)", text, re.I)
            return _txt(mm.group(1)) if mm else ""
        x = _job("jobbankca", field("Employer"), _tag(e, "title"), field("Location"), url, _iso(_tag(e, "updated")), board="Job Bank Canada")
        if x:
            if not x.country:
                x.country = "CA"
            out.append(x)
    return out


def fetch_jobbank(keywords: list[str], max_pages: int = 3) -> list[Job]:
    jobs, seen = [], set()
    for kw in keywords:
        for page in range(1, max_pages + 1):
            xml = http.get("https://www.jobbank.gc.ca/jobsearch/feed/jobSearchRSSfeed", params={"searchstring": kw, "locationstring": "", "page": page}, as_json=False, headers=RSS_ACCEPT)
            got = parse_jobbank(xml or "")
            for j in got:
                if j.url not in seen:
                    seen.add(j.url); jobs.append(j)
            if len(got) < 100:
                break
            time.sleep(5)
    return jobs


# ---- MyCareersFuture (Singapore) ----
def parse_mcf(data) -> list[Job]:
    out = []
    for r in (data or {}).get("results") or []:
        meta = r.get("metadata") or {}
        url = meta.get("jobDetailsUrl") or ""
        if not url.startswith("https://www.mycareersfuture.gov.sg/") or not r.get("title"):
            continue
        comp = (r.get("hiringCompany") or {}).get("name") or (r.get("postedCompany") or {}).get("name")
        dist = ", ".join(d.get("location", "") for d in (r.get("address") or {}).get("districts") or [] if d.get("location"))
        x = _job("mycareersfuture", comp, r["title"], dist or "Singapore", url, _iso(meta.get("newPostingDate")), board="MyCareersFuture")
        if x:
            x.country = "SG"
            out.append(x)
    return out


def fetch_mcf(keywords: list[str], max_pages: int = 3) -> list[Job]:
    jobs, seen = [], set()
    for kw in keywords:
        for page in range(max_pages):
            r = http._session.post(f"https://api.mycareersfuture.gov.sg/v2/search?limit=100&page={page}", timeout=30,
                                   data=json.dumps({"search": kw, "sortBy": ["new_posting_date"], "page": page}),
                                   headers={"content-type": "application/json"})
            r.raise_for_status()
            got = parse_mcf(r.json())
            for j in got:
                if j.url not in seen:
                    seen.add(j.url); jobs.append(j)
            if len(got) < 100:
                break
            time.sleep(0.4)
    return jobs


# ---- Japan Dev (Japan). NOT in career-ops; endpoint is unverified, parser is deliberately tolerant. ----
def parse_japandev(data) -> list[Job]:
    rows = data if isinstance(data, list) else ((data or {}).get("data") or (data or {}).get("jobs") or [])
    out = []
    for j in rows:
        if not isinstance(j, dict):
            continue
        comp = j.get("company") if isinstance(j.get("company"), dict) else {}
        company = comp.get("name") or j.get("company_name") or (j.get("company") if isinstance(j.get("company"), str) else "")
        title = j.get("title") or j.get("name")
        slug, cslug = j.get("slug") or j.get("id"), comp.get("slug") or j.get("company_slug")
        url = j.get("url") or (f"https://japan-dev.com/jobs/{cslug}/{slug}" if slug and cslug else "")
        x = _job("japandev", company, title, j.get("location") or j.get("city") or "Japan", url, _iso(j.get("published_at") or j.get("created_at")), board="Japan Dev")
        if x:
            if not x.country:
                x.country = "JP"
            out.append(x)
    return out


def fetch_japandev() -> list[Job]:
    return parse_japandev(http.get("https://japan-dev.com/api/v1/jobs"))


def fetch_more_boards(cfg: dict) -> list[tuple[str, list[Job] | Exception]]:
    c = cfg.get("eu_boards") or {}
    kws = c.get("keywords", ["product manager", "program manager", "product owner", "technical program manager"])
    res = []

    def run(name, fn):
        try:
            res.append((name, fn()))
        except Exception as e:
            res.append((name, e))

    if c.get("joinup", True):
        run("joinup.ch", fetch_joinup)
    for host in c.get("dev_rss_hosts", []):
        run(host, lambda h=host: fetch_devrss(h))
    if c.get("jobindex", True):
        run("jobindex.dk", lambda: fetch_jobindex(kws))
    if c.get("itjobs", True):
        run("itjobs.pt", fetch_itjobs)
    if c.get("landingjobs", True):
        run("landing.jobs", fetch_landing)
    if c.get("vdab", True):
        run("vdab.be", lambda: fetch_vdab(kws))
    if c.get("thehub", True):
        run("thehub.io", lambda: fetch_thehub(c.get("thehub_countries", ["DK", "SE", "NO", "FI"])))
    if c.get("jobbankca", True):
        run("jobbank.gc.ca", lambda: fetch_jobbank(kws))
    if c.get("mycareersfuture", True):
        run("mycareersfuture.gov.sg", lambda: fetch_mcf(kws))
    if c.get("japandev", False):
        run("japan-dev.com", fetch_japandev)
    return res
