"""Getro-powered VC portfolio job boards (b2venture, Earlybird, Atomico, Speedinvest, ...).

Method (public endpoint used by those boards' own pages): read the board page, take the network id from __NEXT_DATA__,
then POST to api.getro.com .../search/jobs newest-first and stop when postings get older than `max_age_days`.
Idea and endpoint shape learned from the MIT-licensed career-ops project (https://github.com/career-ops-hq/career-ops).
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import requests

from ..models import Job
from .ats import detect_ats

UA = "Mozilla/5.0 (compatible; jobagent/0.1; personal job search)"
API = "https://api.getro.com/api/v2/collections/{id}/search/jobs"


def extract_collection_id(html: str) -> str | None:
    m = re.search(r"<script\b[^>]*\sid\s*=\s*[\"']__NEXT_DATA__[\"'][^>]*>([\s\S]*?)</script>", html or "")
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return None
    nid = ((data.get("props") or {}).get("pageProps") or {}).get("network", {}).get("id")
    return str(nid) if nid and re.fullmatch(r"\d+", str(nid)) else None


def _to_dt(v) -> datetime | None:
    if v in (None, "", 0):
        return None
    if isinstance(v, (int, float)):
        v = v / 1000 if v > 1e12 else v
        return datetime.fromtimestamp(v, tz=timezone.utc)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_jobs(results: dict, board_name: str) -> list[Job]:
    out = []
    for j in (results.get("results") or {}).get("jobs", []):
        org = (j.get("organization") or {}).get("name") or ""
        locs = j.get("locations") or []
        loc = "; ".join(l if isinstance(l, str) else (l.get("name") or "") for l in locs)
        url = j.get("url") or ""
        dt = _to_dt(j.get("created_at"))
        det = detect_ats(url)
        out.append(Job(source="getro", company=org, title=j.get("title", ""), location=loc, url=url,
                       posted=dt.isoformat() if dt else "", ats=det[0] if det else "", ats_token=det[1] if det else "",
                       extra={"board": board_name, "aggregator": True}))
    return [x for x in out if x.company and x.title and x.url]


def fetch_getro(careers_url: str, max_age_days: int = 90, max_pages: int = 40, name: str = "") -> list[Job]:
    p = urlparse(careers_url)
    if p.scheme != "https":
        return []
    s = requests.Session()
    s.headers.update({"User-Agent": UA})
    page = s.get(careers_url, timeout=30)
    page.raise_for_status()
    cid = extract_collection_id(page.text)
    if not cid:
        return []
    origin = f"{p.scheme}://{p.netloc}"
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    jobs: list[Job] = []
    for n in range(max_pages):
        r = s.post(API.format(id=cid), timeout=30, headers={"Referer": f"{origin}/", "Content-Type": "application/json", "Accept": "application/json"},
                   json={"hitsPerPage": 20, "page": n, "filters": {"page": n}, "query": ""})
        r.raise_for_status()
        data = r.json()
        batch = parse_jobs(data, name or p.netloc)
        if not (data.get("results") or {}).get("jobs"):
            break
        jobs += batch
        dts = [_to_dt(j.get("created_at")) for j in data["results"]["jobs"]]
        dts = [d for d in dts if d]
        if dts and max(dts) < cutoff:
            break
        time.sleep(0.25)
    return jobs
