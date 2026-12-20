""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlparse

from .models import Job, infer_country, norm_company, norm_text
from .sources.ats import ATS_HOSTS, FETCHERS, detect_ats

AGGREGATOR_SOURCES = {"claude_board", "linkedin_lead", "adzuna", "reed", "arbeitnow", "relocate", "globalmove", "jobspy", "serpapi", "google", "getro", "solidjobs", "justjoin", "nofluffjobs", "bulldogjob", "jobscz", "pracecz", "joinup", "swissdevjobs.ch", "germantechjobs.de", "devitjobs.uk", "devitjobs.nl", "jobindex", "itjobs", "landingjobs", "vdab", "thehub", "jobbankca", "mycareersfuture", "japandev", "eures", "himalayas", "remotive", "jobicy", "remoteok", "weworkremotely"}
AGGREGATOR_HOSTS = ("adzuna.", "reed.co.uk", "arbeitnow.", "relocate.me", "theglobalmove", "linkedin.com", "indeed.", "glassdoor.",
                    "gaijinpot.com", "landing.jobs", "jobsintech", "stepstone.", "monster.", "ziprecruiter.", "jooble.", "careerjet.",
                    "google.com", "talent.com", "jobrapido.", "simplyhired.", "seek.com", "irishjobs.", "jobs.ie", "jobindex.dk", "himalayas.app", "europa.eu", "remotive.com", "jobicy.com", "remoteok.com", "weworkremotely.com")
PROBE_ORDER = ["greenhouse", "lever", "ashby", "recruitee", "workable", "smartrecruiters", "personio", "teamtailor"]
URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+")


def is_aggregator(job: Job) -> bool:
    if job.source in AGGREGATOR_SOURCES or job.extra.get("aggregator"):
        return True
    host = urlparse(job.apply_url or job.url).netloc.lower()
    return any(h in host for h in AGGREGATOR_HOSTS)


GENERIC = {"deutsche", "deutsches", "german", "germany", "global", "group", "international", "digital", "technologies", "technology", "services",
           "solutions", "systems", "consulting", "software", "holding", "european", "europe", "united", "national", "first", "new", "data",
           "media", "capital", "partners", "management", "engineering", "industries", "energy", "health", "medical", "finance", "bank"}


def slug_candidates(company: str) -> list[str]:
    toks = norm_company(company).replace("&", " ").split()
    toks = [re.sub(r"[^a-z0-9]", "", t) for t in toks]
    toks = [t for t in toks if t]
    if not toks:
        return []
    cands = ["-".join(toks), "".join(toks), "-".join(toks[:2]), "".join(toks[:2])]
    if len(toks[0]) >= 7 and toks[0] not in GENERIC:          # a lone first word is only safe when distinctive
        cands.append(toks[0])
    elif len(toks) == 1:
        cands.append(toks[0])
    out = []
    for c in cands:
        if c and c not in out:
            out.append(c)
    return out[:5]


def board_belongs(jobs, company: str, slug: str) -> bool:
    """Reject boards that merely share a slug with another firm: the board's own company name must match the lead's."""
    if not jobs:
        return False
    want = set(norm_company(company).split())
    got = set(norm_company(jobs[0].company).split())
    if not want or not got:
        return False
    if want == got or want <= got or got <= want and len(got) >= 2:
        return True
    return len(want & got) / len(want | got) >= 0.6 or (len(got) == 1 and next(iter(got)) in want and len(next(iter(got))) >= 7 and next(iter(got)) not in GENERIC)


def title_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, norm_text(a), norm_text(b)).ratio()


def _match_in_board(board: list[Job], job: Job) -> Job | None:
    best, best_s = None, 0.0
    for b in board:
        s = title_similarity(job.title, b.title)
        if job.country and b.country and job.country != b.country:
            s -= 0.25
        if s > best_s:
            best, best_s = b, s
    return best if best and best_s >= 0.85 else None


def load_overrides(base: str | Path = "data") -> tuple[dict, dict]:
    ""
    out = []
    for name in ("company_boards.json", "resolved_links.json"):
        try:
            d = json.loads((Path(base) / name).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            d = {}
        out.append({k: v for k, v in d.items() if not k.startswith("_")})
    boards = {norm_company(k): tuple(v) for k, v in out[0].items() if isinstance(v, (list, tuple)) and len(v) == 2}
    return boards, out[1]


_OVR: tuple | None = None


def _overrides() -> tuple[dict, dict]:
    global _OVR
    if _OVR is None:
        _OVR = load_overrides()
    return _OVR


def resolve(job: Job, search_fn=None, cache: dict | None = None, probe: bool = True) -> dict | None:
    """Return {'apply_url','ats','token','how'} for the employer's own posting, or None."""
    cache = cache if cache is not None else {}
    boards_ovr, links_ovr = _overrides()
    url0 = links_ovr.get(job.id)
    if url0:
        det = detect_ats(url0)
        return {"apply_url": url0, "ats": det[0] if det else "", "token": det[1] if det else "", "how": "employer link found by search"}
    if norm_company(job.company) in boards_ovr:
        cache[norm_company(job.company)] = boards_ovr[norm_company(job.company)]
    link = (job.extra or {}).get("employer_link") or ""      # e.g. EURES: the employer's own link from the ad's apply instructions
    if link:
        det = detect_ats(link)
        if det:
            return {"apply_url": link, "ats": det[0], "token": det[1], "how": "employer link in ad"}
    # 1) ATS links in the ad text
    for url in URL_RE.findall(job.description or ""):
        det = detect_ats(url)
        if det and det[1].lower() not in ("embed",):
            return {"apply_url": url, "ats": det[0], "token": det[1], "how": "link in ad"}
    ck = norm_company(job.company)
    # 2) probe likely boards (cache negative results so each company is probed once)
    if probe and ck:
        known = cache.get(ck)
        boards = [tuple(known)] if known else ([] if ck in cache else
                  [(ats, slug) for slug in slug_candidates(job.company) for ats in PROBE_ORDER])
        for ats, slug in boards:
            try:
                jobs = FETCHERS[ats](slug)
            except Exception:  # noqa: BLE001
                continue
            if not jobs or not (ck in boards_ovr or board_belongs(jobs, job.company, slug)):   # a looked-up board is the employer's own
                continue
            cache[ck] = (ats, slug)
            m = _match_in_board(jobs, job)
            if m:
                return {"apply_url": m.apply_url or m.url, "ats": ats, "token": slug, "how": f"{ats} board match",
                        "description": m.description, "location": m.location}
            break
        if ck not in cache:
            cache[ck] = None
    if link and not any(h in urlparse(link).netloc.lower() for h in AGGREGATOR_HOSTS):
        return {"apply_url": link, "ats": "", "token": "", "how": "employer link in ad (company site)"}

    #    own site). An ATS hit is checked by finding the same title on that board; a hit without a readable board is taken
    #    only when its address names the company and the job title.
    if search_fn:
        co = re.sub(r"\b(pvt|private|limited|ltd|inc|llc|gmbh|india|careers?)\b\.?", "", job.company or "", flags=re.I).strip()
        if not co:
            return None
        title_words = [w for w in re.findall(r"[a-z]+", norm_text(job.title)) if len(w) > 2][:6]
        tried = set()
        for q in (f'"{co}" "{job.title}" apply', f"{co} careers {job.title} {job.location or ''}".strip()):
            for url in search_fn(q) or []:
                host = urlparse(url).netloc.lower()
                if any(h in host for h in AGGREGATOR_HOSTS) or "linkedin." in host:
                    continue
                det = detect_ats(url)
                if det:
                    if det in tried:
                        continue
                    tried.add(det)
                    try:
                        board = FETCHERS[det[0]](det[1]) if det[0] in FETCHERS else []
                    except Exception:  # noqa: BLE001
                        board = []
                    if board:
                        if not board_belongs(board, job.company, det[1]) and norm_company(co).split()[0] not in det[1].lower():
                            continue
                        m = _match_in_board(board, job)
                        if m:
                            return {"apply_url": m.apply_url or m.url, "ats": det[0], "token": det[1], "how": "web search + board match",
                                    "description": m.description, "location": m.location}
                        continue
                path = urlparse(url).path.lower().replace("-", " ").replace("_", " ")
                if norm_company(co).split()[0] in (host + path).replace("-", "").replace(".", " ") or det:
                    hits = sum(w in path for w in title_words)
                    if title_words and hits >= max(2, int(len(title_words) * 0.6)):
                        return {"apply_url": url, "ats": det[0] if det else "", "token": det[1] if det else "",
                                "how": "web search (employer page, title in address)"}
    return None


def queue_unresolved(job: Job, path: str | Path = "queue/resolve.jsonl") -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {"id": job.id, "company": job.company, "title": job.title, "location": job.location, "found_on": job.url,
           "todo": "find this role on the employer's own careers site (WebSearch/WebFetch), then run: "
                   f"jobagent set-apply-url {job.id} <url>"}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
