""
from __future__ import annotations

import html as _html
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import requests

CACHE = Path("data/search_cache.json")
MIN_GAP_S = 4.0
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
_lock = threading.Lock()
_state = {"last": 0.0, "blocked": set(), "cache": None, "n": 0}


def _load() -> dict:
    if _state["cache"] is None:
        try:
            _state["cache"] = json.loads(CACHE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            _state["cache"] = {}
    return _state["cache"]


def _save() -> None:
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(_state["cache"] or {}, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def parse_results(page: str) -> list[str]:
    out = []
    for href in re.findall(r'class="result__a"[^>]*href="([^"]+)"', page or ""):
        href = _html.unescape(href)
        if "duckduckgo.com/l/" in href:
            q = parse_qs(urlparse(href if href.startswith("http") else "https:" + href).query)
            href = unquote((q.get("uddg") or [""])[0])
        if href.startswith("http") and "duckduckgo.com" not in urlparse(href).netloc and href not in out:
            out.append(href)
    return out


def parse_bing(page: str) -> list[str]:
    out = []
    for href in re.findall(r'<li class="b_algo"[^>]*>.*?<h2[^>]*>\s*<a[^>]*href="([^"]+)"', page or "", re.S):
        href = _html.unescape(href)
        if href.startswith("http") and "bing.com" not in urlparse(href).netloc and href not in out:
            out.append(href)
    return out


def _ddg(query: str):
    r = requests.post("https://html.duckduckgo.com/html/", data={"q": query}, headers={"User-Agent": UA}, timeout=20)
    ok = r.status_code == 200 and ("result__a" in r.text or "No results" in r.text or "no-results" in r.text)
    return (parse_results(r.text) if ok else None)


def _bing(query: str):
    r = requests.get("https://www.bing.com/search", params={"q": query, "setlang": "en"}, headers={"User-Agent": UA}, timeout=20)
    ok = r.status_code == 200 and "b_results" in r.text and not re.search(r"captcha|verify you are human", r.text[:20000], re.I)
    return (parse_bing(r.text) if ok else None)


ENGINES = [("duckduckgo", _ddg), ("bing", _bing)]


def search(query: str, limit: int = 10) -> list[str]:
    """Result URLs for a query ([] when blocked, offline or nothing found)."""
    cache = _load()
    key = query.strip().lower()
    if key in cache:
        return cache[key][:limit]
    engines = [(n, f) for n, f in ENGINES if n not in _state["blocked"]]
    if not engines:
        return []
    with _lock:
        wait = MIN_GAP_S - (time.time() - _state["last"])
        if wait > 0:
            time.sleep(wait)
        _state["last"] = time.time()
        urls = None
        for name, fn in engines:
            try:
                urls = fn(query)
            except Exception:  # noqa: BLE001
                urls = None
            if urls is not None:
                break
            _state["blocked"].add(name)
            print(f"  [search] {name} refused the look-up (or asked for a robot check): not used again this run", flush=True)
        if urls is None:
            return []
        cache[key] = urls
        _state["n"] += 1
        if _state["n"] % 10 == 0:
            _save()
    return urls[:limit]


def flush() -> None:
    _save()
