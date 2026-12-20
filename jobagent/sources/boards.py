"""Country and aggregator job APIs: Arbeitnow, Bundesagentur, JobTech (Sweden), Adzuna, Reed."""
from __future__ import annotations

import base64
import os

from .. import http
from ..models import Job, infer_country, strip_html


def fetch_arbeitnow(visa_only: bool = True, max_pages: int = 5, uk: bool = False) -> list[Job]:
    base = "https://www.arbeitnow.co.uk/api/job-board-api" if uk else "https://www.arbeitnow.com/api/job-board-api"
    out = []
    for page in range(1, max_pages + 1):
        params = {"page": page}
        if visa_only:
            params["visa_sponsorship"] = "true"
        data = http.get(base, params=params)
        rows = (data or {}).get("data", [])
        for j in rows:
            out.append(Job(source="arbeitnow", company=j.get("company_name", ""), title=j.get("title", ""),
                           location=j.get("location", ""), url=j.get("url", ""), description=strip_html(j.get("description", "")),
                           posted=str(j.get("created_at", "")), ext_id=j.get("slug", ""),
                           visa_hint=True if visa_only else None,
                           extra={"remote": j.get("remote"), "tags": j.get("tags")}))
        if not rows or not (data.get("links") or {}).get("next"):
            break
    return out


BA_HEADERS = {"X-API-Key": "jobboerse-jobsuche"}   # public key documented by bund.dev


def fetch_bundesagentur(what: str, where: str = "", max_pages: int = 3, size: int = 50, details: bool = False) -> list[Job]:
    """German Federal Employment Agency, API v6 (v4 now returns 403). Ads carry no full text: the pipeline resolves each listing to
    the employer's own posting (resolve.py) to get the description and the apply link."""
    out = []
    for page in range(1, max_pages + 1):
        params = {k: v for k, v in {"was": what, "wo": where, "angebotsart": 1, "page": page, "size": size}.items() if v not in ("", None)}
        data = http.get("https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs", headers=BA_HEADERS, params=params)
        rows = (data or {}).get("ergebnisliste", [])
        for j in rows:
            loc = ((j.get("stellenlokationen") or [{}])[0].get("adresse") or {})
            ref = j.get("referenznummer", "")
            place = ", ".join(x for x in (loc.get("ort"), loc.get("region"), "Germany") if x)
            out.append(Job(source="bundesagentur", company=j.get("firma", ""), title=j.get("stellenangebotsTitel", ""),
                           location=place, country="DE",
                           url=f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}",
                           apply_url="", posted=j.get("datumErsteVeroeffentlichung", ""), ext_id=ref,
                           description=", ".join(j.get("alleBerufe") or [j.get("hauptberuf", "")]),
                           extra={"aggregator": True}))
        if len(rows) < size or page * size >= (data or {}).get("maxErgebnisse", 0):
            break
    return out


def fetch_jobtech(query: str, limit: int = 100, max_pages: int = 3) -> list[Job]:
    """Sweden: Arbetsförmedlingen JobSearch (open data, CC0, no key)."""
    out = []
    for page in range(max_pages):
        data = http.get("https://jobsearch.api.jobtechdev.se/search", params={"q": query, "limit": limit, "offset": page * limit})
        hits = (data or {}).get("hits", [])
        for h in hits:
            addr = h.get("workplace_address") or {}
            out.append(Job(source="jobtech", company=(h.get("employer") or {}).get("name", ""), title=h.get("headline", ""),
                           location=", ".join(x for x in (addr.get("municipality"), "Sweden") if x), country="SE",
                           url=h.get("webpage_url", ""), apply_url=(h.get("application_details") or {}).get("url") or h.get("webpage_url", ""),
                           description=(h.get("description") or {}).get("text", ""), posted=h.get("publication_date", ""),
                           ext_id=str(h.get("id", ""))))
        if len(hits) < limit:
            break
    return out


ADZUNA_COUNTRIES = {"GB": "gb", "NL": "nl", "DE": "de", "AU": "au", "US": "us", "IN": "in", "CH": "ch", "ES": "es", "PL": "pl", "FR": "fr", "AT": "at", "BE": "be", "IT": "it", "CA": "ca", "NZ": "nz", "SG": "sg"}


def fetch_adzuna(query: str, country: str, pages: int = 3, where: str = "") -> list[Job]:
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    cc = ADZUNA_COUNTRIES.get(country)
    if not (app_id and app_key and cc):
        return []
    out = []
    for p in range(1, pages + 1):
        data = http.get(f"https://api.adzuna.com/v1/api/jobs/{cc}/search/{p}",
                        params={"app_id": app_id, "app_key": app_key, "what": query, "results_per_page": 50,
                                "content-type": "application/json", **({"where": where} if where else {})})
        rows = (data or {}).get("results", [])
        for j in rows:
            out.append(Job(source="adzuna", company=(j.get("company") or {}).get("display_name", ""), title=j.get("title", ""),
                           location=(j.get("location") or {}).get("display_name", ""), country=country,
                           url=j.get("redirect_url", ""), description=j.get("description", ""), posted=j.get("created", ""),
                           ext_id=str(j.get("id", "")), extra={"aggregator": True}))
        if len(rows) < 50:
            break
    return out


def fetch_reed(query: str, take: int = 100) -> list[Job]:
    key = os.getenv("REED_API_KEY")
    if not key:
        return []
    data = http.get("https://www.reed.co.uk/api/1.0/search", params={"keywords": query, "resultsToTake": take}, auth=(key, ""))
    out = []
    for j in (data or {}).get("results", []):
        out.append(Job(source="reed", company=j.get("employerName", ""), title=j.get("jobTitle", ""),
                       location=j.get("locationName", ""), country="GB", url=j.get("jobUrl", ""),
                       apply_url=j.get("externalUrl") or j.get("jobUrl", ""), description=j.get("jobDescription", ""),
                       posted=j.get("date", ""), ext_id=str(j.get("jobId", "")), extra={"aggregator": True}))
    return out


def fetch_themuse(category: str = "Product Management", max_pages: int = 5) -> list[Job]:
    """The Muse public API (US-heavy, no key needed for modest volume)."""
    out = []
    first = 0
    probe = http.get("https://www.themuse.com/api/public/jobs", params={"category": category, "page": 0})
    if not (probe or {}).get("results"):                      # some deployments count pages from 1
        first = 1
    for p in range(first, first + max_pages):
        data = http.get("https://www.themuse.com/api/public/jobs", params={"category": category, "page": p})
        rows = (data or {}).get("results", [])
        for j in rows:
            locs = ", ".join(l.get("name", "") for l in j.get("locations", []))
            out.append(Job(source="themuse", company=(j.get("company") or {}).get("name", ""), title=j.get("name", ""), location=locs,
                           country=infer_country(locs), url=(j.get("refs") or {}).get("landing_page", ""),
                           description=strip_html(j.get("contents", "")), posted=j.get("publication_date", ""),
                           ext_id=str(j.get("id", "")), extra={"aggregator": True}))
        if not rows or p + 1 >= (data or {}).get("page_count", 0):
            break
    return out
