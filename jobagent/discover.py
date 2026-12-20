""
from __future__ import annotations

import re
import time

from . import http
from .db import get_learned, set_learned
from .resolve import PROBE_ORDER, board_belongs, slug_candidates
from .sources.ats import FETCHERS


NOT_TECH = re.compile(r"\b(farms?|ranch|restaurant|cafe|caf\u00e9|bakery|pizza|kebab|care home|nursing|dental|clinic|pharmacy|"
                      r"construction|builders?|plumbing|roofing|landscap\w*|cleaning|salon|barber|hotel|motel|inn|church|school|"
                      r"academy|nursery|transport|haulage|trucking|logistics ltd|garage|auto repair|greenhouses?|nurseries|"
                      r"dairy|poultry|orchards?|vineyards?|fisheries|meats?|butcher|grocery|supermarket|hospitals?|rehabilitation|therapy|"
                      r"healthcare services|home care|senior living|county|city of|state of|university hospital|nhs|school district|"
                      r"manpower|randstad|adecco|hays|robert half|michael page|page personnel|teksystems|kforce|siehe beschreibung|"
                      r"confidential|undisclosed|anonymous|stealth)\b", re.I)


TEMP_ERR = re.compile(r"\b429\b|too many requests|ratelimited|read timed? ?out|timed? ?out|connection (reset|aborted|refused)|"
                      r"remotedisconnected|\b50[0234]\b|bad gateway|service unavailable", re.I)
REGISTER_ORDER = ["NL", "IE", "DK", "GB", "CA", "US"]
REGISTER_WEIGHT = {"NL": 2}
_ats_strikes: dict = {}
_ats_paused: dict = {}
PAUSE_S = 90


def _probe_company(original: str, boards: dict, reasons: dict | None = None) -> tuple[str, str] | None:
    """Try the company's likely job-board names on each ATS. A temporary problem on ONE service no longer throws away the
    answers from the others: the company is only retried when nothing was found AND some service could not be checked."""
    unsure = paused_only = False
    real_unsure = False
    for slug in slug_candidates(original)[:3]:
        for ats in PROBE_ORDER:
            key = f"{ats}:{slug}"
            if key in boards:
                return key, original
            if _ats_strikes.get(ats, 0) >= 5:
                if time.time() - _ats_paused.setdefault(ats, time.time()) < PAUSE_S:
                    unsure = paused_only = True
                    if reasons is not None:
                        reasons[f"{ats}: paused (rate limit)"] = reasons.get(f"{ats}: paused (rate limit)", 0) + 1
                    continue
                _ats_strikes[ats] = 4; _ats_paused.pop(ats, None)   # one more refusal pauses it again
            try:
                jobs = FETCHERS[ats](slug)
                _ats_strikes[ats] = 0
            except http.HostNotFound:
                jobs = []
            except Exception as e:  # noqa: BLE001
                msg = f"{type(e).__name__} {e}"
                if TEMP_ERR.search(msg) and http.online():
                    unsure = real_unsure = True
                    if re.search(r"429|too many|ratelimited", msg, re.I):
                        _ats_strikes[ats] = _ats_strikes.get(ats, 0) + 1
                    if reasons is not None:
                        k = f"{ats}: " + ("rate limit" if re.search(r"429|too many|ratelimited", msg, re.I) else
                                          "timeout" if re.search(r"time", msg, re.I) else "server/connection error")
                        reasons[k] = reasons.get(k, 0) + 1
                elif not http.online():
                    return "retry"
                jobs = []
            if jobs and board_belongs(jobs, original, slug):
                return key, original
    if unsure and paused_only and not real_unsure:
        return "wait"
    return "retry" if unsure else None


def discover(con, reg, limit: int = 500, countries=None, pace: float = 0.0, reset: bool = False, workers: int = 6) -> dict:
    ""
    from concurrent.futures import ThreadPoolExecutor
    boards = {} if reset else (get_learned(con, "boards", {}) or {})          # "ats:slug" -> company
    tried = set() if reset else set(get_learned(con, "boards_tried", []) or [])
    retries = {} if reset else dict(get_learned(con, "boards_retry", {}) or {})
    todo = []


    order = [c for c in REGISTER_ORDER if c in reg.by_country] + [c for c in reg.by_country if c not in REGISTER_ORDER]

    pools = {cc: (x for x in reg.by_country[cc].items() if x[0] not in tried and x[0] not in retries and not NOT_TECH.search(x[1]))
             for cc in order if not countries or cc in countries}
    seen_t: set = set()
    while pools and len(todo) < limit:
        for cc in list(pools):
            for _ in range(REGISTER_WEIGHT.get(cc, 1)):
                nxt = next(pools[cc], None)
                if nxt is None:
                    pools.pop(cc); break
                if nxt[0] not in seen_t:
                    seen_t.add(nxt[0]); todo.append(nxt)
            if len(todo) >= limit:
                break
    for norm_r in list(retries):                      # then the retries, oldest names first
        if len(todo) >= limit:
            break
        orig = next((reg.by_country[c][norm_r] for c in order if norm_r in reg.by_country.get(c, {})), None)
        if orig and norm_r not in seen_t and (not countries or any(norm_r in reg.by_country.get(c, {}) for c in countries)):
            seen_t.add(norm_r); todo.append((norm_r, orig))
    stats = {"probed": len(todo), "found": 0}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        reasons: dict = {}
        _ats_strikes.clear(); _ats_paused.clear()
        for (norm, original), hit in zip(todo, pool.map(lambda t: _probe_company(t[1], boards, reasons), todo)):
            if hit == "wait":

                # and the rest of the register was never reached. A pause counts as half a try; after 3 tries the company is settled
                # on the services that did answer (its Workable jobs still come in through the Workable job search).
                n_ = retries.get(norm, 0) + 0.5
                if n_ < 3:
                    retries[norm] = n_
                    stats["retry_later"] = stats.get("retry_later", 0) + 1
                    continue
                hit = None
            if hit == "retry":
                n_ = retries.get(norm, 0) + 1
                if n_ < 3:                          # still unsure after 3 runs: counted as checked, never retried forever
                    retries[norm] = n_
                    stats["retry_later"] = stats.get("retry_later", 0) + 1
                    continue
                retries.pop(norm, None)
                hit = None
            retries.pop(norm, None)
            tried.add(norm)
            if hit and hit[0] not in boards:
                boards[hit[0]] = hit[1]; stats["found"] += 1
    set_learned(con, "boards", boards)
    set_learned(con, "boards_tried", sorted(tried))
    set_learned(con, "boards_retry", retries)
    stats["total_boards"] = len(boards)
    if reasons:
        stats["why_retry"] = dict(sorted(reasons.items(), key=lambda kv: -kv[1])[:4])
    return stats


def known_boards(con) -> list[tuple[str, str, str]]:
    """(ats, token, company) for every board found so far."""
    return [tuple(k.split(":", 1)) + (v,) for k, v in (get_learned(con, "boards", {}) or {}).items()]


def discover_companies(con, names: list[str], limit: int = 200) -> dict:
    """Aggregator/alert/Google-Jobs listings are leads: probe each lead company's own ATS board so its direct postings are fetched."""
    from .sponsors import SponsorRegistry
    reg = SponsorRegistry()
    reg.add("XX", names, "leads")
    return discover(con, reg, limit=limit, countries={"XX"})


def discover_seeds(con, seeds: dict, limit: int = 600) -> dict:
    """Hand-picked employers per country (config `seed_companies`): find their boards once; cached like register hits."""
    from .sponsors import SponsorRegistry
    reg = SponsorRegistry()
    for cc, names in (seeds or {}).items():
        reg.add(f"seed-{cc}", [str(n) for n in (names or []) if n not in (None, True, False)], "seed list")   # YAML reads 'On'/'No' as true/false
    return discover(con, reg, limit=limit)


def discover_registers(con, limit: int = 300) -> dict:
    ""
    from .sponsors import SponsorRegistry, load_all
    reg = SponsorRegistry()
    load_all(reg)
    return discover(con, reg, limit=limit)


def learn_workday_boards(con) -> int:
    """Employers whose Workday careers site appears in any ad, apply link or followed page already in the database: their whole
    Workday site is read from then on (most large visa sponsors use Workday, which can't be found by guessing a name)."""
    from .sources.ats import WD_NOT_SITE, WD_RE
    boards = get_learned(con, "boards", {}) or {}
    added = 0
    for company, url, apply_url, desc, extra in con.execute(
            "SELECT company, url, apply_url, description, extra FROM jobs WHERE url LIKE '%myworkdayjobs.com%' OR apply_url LIKE "
            "'%myworkdayjobs.com%' OR description LIKE '%myworkdayjobs.com%' OR extra LIKE '%myworkdayjobs.com%'"):
        for m in WD_RE.finditer(" ".join(str(x or "") for x in (apply_url, url, extra, desc))):
            if m.group(3).lower() in WD_NOT_SITE:
                continue
            key = "workday:" + "/".join(m.groups())
            if key not in boards:
                boards[key] = company or m.group(1); added += 1
    if added:
        set_learned(con, "boards", boards)
    return added
