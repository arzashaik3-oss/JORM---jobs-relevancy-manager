""
from __future__ import annotations

import html as _html
import re
from urllib.parse import quote

from .. import http
from ..models import Job
from .. import me as ME

URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
LOCATIONS = {"IN": "India", "NL": "Netherlands", "IE": "Ireland", "DE": "Germany", "GB": "United Kingdom",
             "DK": "Denmark", "SE": "Sweden", "CH": "Switzerland", "LU": "Luxembourg", "FI": "Finland", "NO": "Norway",
             "AT": "Austria", "BE": "Belgium", "FR": "France", "ES": "Spain", "PT": "Portugal", "PL": "Poland",
             "SG": "Singapore", "AE": "United Arab Emirates", "AU": "Australia", "NZ": "New Zealand", "CA": "Canada", "JP": "Japan"}


def _txt(s: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def parse(page: str, cc: str = "") -> list[Job]:
    out = []
    for c in (page or "").split("<li>")[1:]:
        t = re.search(r"base-search-card__title[^>]*>([\s\S]*?)</h3>", c)
        co = re.search(r"base-search-card__subtitle[^>]*>([\s\S]*?)</h4>", c)
        if not t or not co:
            continue
        loc = re.search(r"job-search-card__location[^>]*>([\s\S]*?)</span>", c)
        url = re.search(r'base-card__full-link[^>]*href="([^"?]+)', c)
        posted = re.search(r'<time[^>]*datetime="([^"]+)"', c)
        jid = re.search(r"(\d{8,})$", url.group(1)) if url else None
        out.append(Job(source="linkedin_lead", company=_txt(co.group(1)), title=_txt(t.group(1)), location=_txt(loc.group(1)) if loc else "",
                       country=cc if cc and cc != ME.cc() else "", url=url.group(1) if url else "", posted=posted.group(1) if posted else "",
                       ext_id=jid.group(1) if jid else "", extra={"aggregator": True, "board": "linkedin"}))
    for j in out:
        if not j.country:
            from ..models import infer_country
            j.country = infer_country(j.location) or cc
    return out


def fetch_linkedin(queries: list[str], countries: list[str], hours: int = 24, pages: int = 2) -> list[Job]:
    jobs: list[Job] = []
    fails = 0
    for q in queries:
        for cc in countries:
            loc = LOCATIONS.get(cc)
            if not loc:
                continue
            for p in range(pages):
                u = f"{URL}?keywords={quote(q)}&location={quote(loc)}&f_TPR=r{hours * 3600}&start={p * 25}"
                try:
                    page = http.get(u, as_json=False, retries=2, headers={"Accept": "text/html"})
                    fails = 0
                except http.RateLimited:
                    print(f"linkedin: refused at '{q}' / {cc}: stopped for this run ({len(jobs)} postings read)", flush=True)
                    return jobs
                except Exception as e:  # noqa: BLE001
                    fails += 1
                    if fails >= 5:
                        print(f"linkedin: 5 errors in a row ({type(e).__name__}): stopped for this run ({len(jobs)} postings read)", flush=True)
                        return jobs
                    break
                got = parse(page or "", cc)
                jobs += got
                if len(got) < 25:
                    break
    return jobs
