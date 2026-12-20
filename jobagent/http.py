""
from __future__ import annotations

import threading
import time
from urllib.parse import urlparse

import requests

UA = "Mozilla/5.0 (compatible; jobagent/0.1; personal job search)"   # honest bot UA in the common Mozilla-compatible form
_last_call: dict[str, float] = {}
_host_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_session = requests.Session()
_session.headers.update({"User-Agent": UA, "Accept": "application/json, text/html;q=0.8"})

# Minimum seconds between requests per host. EURES asks for 10s; JobStream for 60s.
HOST_DELAY = {
    "europa.eu": 10.0,
    "eures.europa.eu": 10.0,
    "data.jobtechdev.se": 60.0,
    "myworkdayjobs.com": 3.0,
    "www.linkedin.com": 2.5,
    "api.adzuna.com": 3.0,
    "apply.workable.com": 1.5,
    "default": 0.4,
}


def _delay_for(host: str) -> float:
    for k, v in HOST_DELAY.items():
        if k != "default" and host.endswith(k):
            return v
    return HOST_DELAY["default"]


def _pace_key(host: str) -> str:
    return "myworkdayjobs.com" if host.endswith(".myworkdayjobs.com") else host


def _pace(host: str) -> None:
    """Per-host spacing that also holds when several threads hit the same host (company boards are read 8 at a time)."""
    host = _pace_key(host)
    with _locks_guard:
        lk = _host_locks.setdefault(host, threading.Lock())
    with lk:
        wait = _delay_for(host) - (time.time() - _last_call.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.time()


def _retry_after(value, default: float) -> float:
    """Retry-After may be seconds or an HTTP date; never wait more than 30 s."""
    try:
        return max(0.5, min(30.0, float(value)))
    except (TypeError, ValueError):
        return min(30.0, float(default))


class HostNotFound(Exception):
    """The address doesn't exist (e.g. company.jobs.personio.de for a company that isn't on Personio): a 'no', not a network problem."""


_online_cache: dict = {"t": 0.0, "ok": True}


def online() -> bool:
    """Is the internet reachable at all? (so a dead address is told apart from a dropped Wi-Fi). Cached for 60 s."""
    import socket
    if time.time() - _online_cache["t"] < 60:
        return _online_cache["ok"]
    ok = False
    for h in ("boards-api.greenhouse.io", "api.lever.co", "www.google.com"):
        try:
            socket.getaddrinfo(h, 443); ok = True; break
        except OSError:
            continue
    _online_cache.update(t=time.time(), ok=ok)
    return ok


def _dns_failure(e: Exception) -> bool:
    import re as _re
    return bool(_re.search(r"NameResolutionError|getaddrinfo failed|Name or service not known|nodename nor servname|No address associated|"
                           r"Temporary failure in name resolution|Failed to resolve", f"{type(e).__name__} {e}"))


def get(url: str, *, params=None, headers=None, auth=None, timeout=30, retries=3, as_json=True):
    host = urlparse(url).netloc
    for attempt in range(retries):
        _pace(host)
        try:
            r = _session.get(url, params=params, headers=headers, auth=auth, timeout=timeout)
        except requests.RequestException as e:
            if _dns_failure(e) and online():
                raise HostNotFound(host) from None       # no such address: no point retrying
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)
            continue
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
            time.sleep(_retry_after(r.headers.get("Retry-After"), 2 ** (attempt + 1)))
            continue
        if r.status_code == 404:
            return None
        if r.status_code == 429:
            raise RateLimited(f"429 Too Many Requests: {host}")
        r.raise_for_status()
        return r.json() if as_json else r.text
    return None


def workday_headers(url: str) -> dict:
    """What the company's own careers page sends with its job search: where the request comes from and the language."""
    u = urlparse(url)
    parts = u.path.split("/")
    site = parts[4] if len(parts) > 4 and parts[1] == "wday" else ""
    return {"Origin": f"{u.scheme}://{u.netloc}", "Referer": f"{u.scheme}://{u.netloc}/{site}" if site else f"{u.scheme}://{u.netloc}/",
            "Accept-Language": "en-US,en;q=0.9"}


class RateLimited(Exception):
    ""


def post_json(url: str, body: dict, *, timeout=30, retries=3):
    """JSON POST with the same pacing and retries as get() (Workday's public job search is a POST)."""
    import json as _json
    host = urlparse(url).netloc
    for attempt in range(retries):
        _pace(host)
        try:
            r = _session.post(url, data=_json.dumps(body), timeout=timeout,
                              headers={"Content-Type": "application/json", "Accept": "application/json",
                                       **(workday_headers(url) if ".myworkdayjobs.com" in host else {})})
        except requests.RequestException as e:
            if _dns_failure(e):
                raise HostNotFound(host) from None       # no such address (or no internet): no point retrying
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 429:
            if attempt == retries - 1:
                raise RateLimited(f"429 Too Many Requests: {host}")
            time.sleep(max(_retry_after(r.headers.get("Retry-After"), 10 * (attempt + 1)), 10 * (attempt + 1)))
            continue
        if r.status_code in (500, 502, 503, 504) and attempt < retries - 1:
            time.sleep(_retry_after(r.headers.get("Retry-After"), 2 ** (attempt + 1)))
            continue
        if r.status_code in (400, 404, 422):
            return None          # wrong tenant / site name: nothing there
        r.raise_for_status()
        return r.json()
    return None
