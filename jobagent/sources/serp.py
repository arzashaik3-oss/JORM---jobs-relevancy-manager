"""Google Jobs through SerpApi (paid API, key in SERPAPI_KEY). Google Jobs aggregates LinkedIn/Indeed/company listings legitimately."""
from __future__ import annotations

import os
from urllib.parse import urlparse

from .. import http
from ..models import Job, infer_country
from .. import me as ME

SERP_LOCATIONS = {"NL": "Netherlands", "IE": "Ireland", "SE": "Sweden", "DE": "Germany", "DK": "Denmark", "GB": "United Kingdom",
                  "AU": "Australia", "JP": "Japan", "US": "United States", "CH": "Switzerland", "ES": "Spain", "PT": "Portugal", "PL": "Poland", "FR": "France", "AT": "Austria", "BE": "Belgium", "LU": "Luxembourg", "FI": "Finland", "NO": "Norway", "IT": "Italy", "CA": "Canada", "NZ": "New Zealand", "SG": "Singapore", "AE": "United Arab Emirates", "IN": "India"}
AGG = ("linkedin.", "indeed.", "glassdoor.", "ziprecruiter.", "monster.", "talent.com", "jooble.", "adzuna.", "careerjet.", "jobrapido.")


def fetch_google_jobs(query: str, country: str, pages: int = 3) -> list[Job]:
    key = os.getenv("SERPAPI_KEY")
    if not key or country not in SERP_LOCATIONS:
        return []
    out, token = [], None
    for _ in range(pages):
        params = {"engine": "google_jobs", "q": query if country == ME.cc() else f"{query} visa sponsorship", "location": SERP_LOCATIONS[country], "api_key": key}
        if token:
            params["next_page_token"] = token
        data = http.get("https://serpapi.com/search.json", params=params) or {}
        for j in data.get("jobs_results", []):
            opts = j.get("apply_options") or []
            own = next((o["link"] for o in opts if not any(a in urlparse(o["link"]).netloc for a in AGG)), "")
            first = opts[0]["link"] if opts else ""
            loc = j.get("location", "")
            out.append(Job(source="google_jobs", company=j.get("company_name", ""), title=j.get("title", ""), location=loc,
                           country=infer_country(loc) or country, url=first, apply_url=own, description=j.get("description", ""),
                           posted=(j.get("detected_extensions") or {}).get("posted_at", ""), ext_id=j.get("job_id", "")[:80],
                           extra={"aggregator": not own, "via": j.get("via", "")}))
        token = (data.get("serpapi_pagination") or {}).get("next_page_token")
        if not token:
            break
    return out
