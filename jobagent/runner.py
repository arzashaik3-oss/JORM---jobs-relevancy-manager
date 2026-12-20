""
from __future__ import annotations

import re

import json
import os
import random
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from . import db
from . import me as ME
from .answers import AnswerBank
from .factbank import FactBank
from .filter import assess
from .models import norm_company
from .score import best_variant, final_score
from .sponsors import SponsorRegistry, load_all
from .tailor import tailor_loop, write_docx

FB_PATH = "data/factbank.json"
TERMINAL = ("submitted", "closed", "failed", "blocked")


def submitted_today(con) -> int:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return con.execute("SELECT COUNT(*) FROM applications WHERE state='submitted' AND submitted_at LIKE ?", (day + "%",)).fetchone()[0]


def company_count_30d(con, company: str) -> int:
    ""
    ck = norm_company(company or "")
    n = 0
    for (c,) in con.execute("SELECT j.company FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.state IN ('submitted','unconfirmed') "
                            "AND REPLACE(a.submitted_at,'T',' ') >= datetime('now','-30 day')"):
        n += norm_company(c or "") == ck
    return n


def role_key(title: str) -> str:
    """A title without location/language/gender tags: 'Senior PM - Self service cloud (Remote, Spain)' == '... (UK)'."""
    t = re.sub(r"\((?:[^)]*)\)|\[[^\]]*\]", " ", (title or "").lower())
    t = re.sub(r"\b(remote|hybrid|onsite|on-site|emea|apac|amer|americas|europe|eu|uk|us|usa|nyc|london|berlin|paris|amsterdam|dublin|"
               r"madrid|barcelona|lisbon|warsaw|singapore|toronto|sydney|melbourne|hamburg|munich|m[üu]nchen|frankfurt|cologne|k[öo]ln|vienna|wien|zurich|z[üu]rich|"
               r"stockholm|copenhagen|oslo|helsinki|brussels|luxembourg|milan|rome|prague|krakow|krak[óo]w|bucharest|athens|tallinn|vilnius|riga|"
               r"rotterdam|utrecht|eindhoven|manchester|edinburgh|bristol|cork|galway|dubai|abu dhabi|tokyo|auckland|vancouver|montreal|"
               r"bengaluru|bangalore|mumbai|delhi|hyderabad|pune|chennai|m/w/d|f/m/d|m/f/d|w/m/d|m/w/x|f/m/x|all genders|h/f|f/h|d/f/m)\b", " ", t)
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def applied_roles(con) -> set:
    return {(norm_company(c or ""), role_key(t or "")) for c, t in con.execute(
        "SELECT j.company, j.title FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.state IN ('submitted','unconfirmed')")}


def recover_stale(con) -> int:
    n = con.execute("UPDATE jobs SET status='scored' WHERE status='applying'").rowcount
    con.commit()
    return n


def stop_requested() -> bool:
    return Path("STOP").exists()


AMAZON_CO = re.compile(r"\bamazon\b|\baws\b|^adci\b|^asspl\b|amazon web services|amazon development|amazon seller services|audible|^a2z\b", re.I)


def is_amazon(r) -> bool:
    """An Amazon job: its own careers site (amazon.jobs) or an Amazon legal entity (ADCI, ASSPL, Amazon EU Sarl, AWS...)."""
    return (r["ats"] or "") == "amazon" or "amazon.jobs" in (r["apply_url"] or r["url"] or "") or bool(AMAZON_CO.search(r["company"] or ""))


def next_candidates(con, cfg, limit: int, skip_ats: set, skip_ids: set, inflight_co: dict | None = None, inflight_roles: set | None = None):
    th, lim = cfg["thresholds"], cfg["limits"]
    rows = con.execute(
        "SELECT j.* FROM jobs j LEFT JOIN applications a ON a.job_id=j.id "
        "WHERE j.status IN ('scored','queued') AND ((j.country=? AND j.score >= ?) OR (COALESCE(j.country,'')!=? AND j.score >= ?)) "
        "AND (a.job_id IS NULL OR (a.state NOT IN ('submitted','closed','failed','blocked','unconfirmed','skipped') AND COALESCE(a.attempts,0) < ?)) "
        "ORDER BY j.score DESC", (ME.cc(), th.get("apply_min_score_in", th["apply_min_score"]), ME.cc(), th["apply_min_score"], lim["max_attempts"])).fetchall()
    from .resolve import is_aggregator
    from .cli import row_to_job
    # priority: the employer's own postings (ATS boards, career sites) before anything found via aggregators
    tier = {"not_needed": 0, "registered": 0, "ad_signal": 0, "company_signal": 0}
    pri = [str(c) for c in (lim.get("country_priority") or [])]
    region = lambda cc: 2 if cc == "US" else (0 if cc in pri else 1)      # noqa: E731


    walled = {str(a): i for i, a in enumerate(lim.get("walled_ats_last") or ["workable", "workable_jobs", "lever", "amazon"], 1)}
    # startups abroad: only with evidence that they sponsor visas (official register, or an ad of theirs says so); after established companies
    from .filter import is_startup
    policy = str(lim.get("startups", "evidence_only"))
    keep, startup = [], {}
    for r in rows:
        st_ = (r["country"] or "") != ME.cc() and is_startup(r["source"] or "", r["description"] or "")
        startup[r["id"]] = st_
        if st_ and (policy == "never" or (policy == "evidence_only" and (r["sponsor_status"] or "unknown") in ("unknown", ""))):
            con.execute("UPDATE jobs SET status='rejected', sponsor_evidence=? WHERE id=?",
                        ("startup with no sign it sponsors visas (your rule, 11 Dec 2026)" if policy != "never" else "startup (your rule)", r["id"]))
            continue
        keep.append(r)
    con.commit()
    rows = keep
    rows = sorted(rows, key=lambda r: (walled.get(r["ats"] or "", 0), region(r["country"] or ""), tier.get(r["sponsor_status"] or "", 1),
                                       1 if startup.get(r["id"]) else 0,
                                       0 if not is_aggregator(row_to_job(r)) else 1, -(r["score"] or 0)))
    out, per_co = [], defaultdict(int, inflight_co or {})
    done_roles = applied_roles(con) | set(inflight_roles or ())
    amz_ok = {str(c).upper() for c in (lim.get("amazon_countries") or [])}
    from .filter import too_old
    max_age = int(cfg.get("max_posting_age_days", 30) or 0)
    for r in rows:
        if r["id"] in skip_ids or (r["ats"] in skip_ats and r["ats"]):
            continue
        if amz_ok and is_amazon(r) and (r["country"] or "").upper() not in amz_ok:
            continue
        keys = r.keys() if hasattr(r, "keys") else r
        if max_age and too_old(r["posted"] if "posted" in keys else "", r["first_seen"] if "first_seen" in keys else "", max_age) is not None:
            continue
        ck = norm_company(r["company"] or "")
        if company_count_30d(con, r["company"]) + per_co[ck] >= lim["max_per_company_30d"]:
            continue

        from .filter import lacks_hard_requirement, needs_unavailable_language
        _txt = f"{r['title'] or ''}\n{r['description'] or ''}"
        _why = lacks_hard_requirement(_txt) or ("written in a language you do not work in" if needs_unavailable_language(_txt) else None)
        if _why:
            con.execute("UPDATE jobs SET status='rejected', score_reason=? WHERE id=?", (f"decision check: {_why}", r["id"]))
            continue
        rk = (ck, role_key(r["title"] or ""))
        if rk in done_roles and lim.get("one_per_role", False):

            # instruction: apply to each city's posting); `limits.one_per_role: true` turns it back on
            continue
        done_roles.add(rk)
        per_co[ck] += 1
        out.append(r)
        if len(out) >= limit:
            break
    return out


def _worker(job_row: dict, resume_path: str, cfg: dict, mode: str, db_path: str, use_llm: bool) -> dict:
    from .cli import row_to_job
    from .apply import apply_job
    time.sleep(random.uniform(0.5, 1.0) * cfg["limits"]["pace_seconds"])
    con = db.connect(db_path)
    con.isolation_level = None     # autocommit: a worker never keeps the database locked while its browser fills a form
    fb = FactBank.load(FB_PATH) if use_llm else None
    bank = AnswerBank(con, cfg["profile"], fb, use_llm=use_llm)
    job = row_to_job(job_row)
    if job_row.get("follow"):
        job.extra["follow"] = True
    try:
        res = apply_job(job, resume_path, bank, cfg, mode=mode)
    finally:
        con.commit(); con.close()
    res["job_id"] = job.id
    return res


def _proc_entry(results, key, row, path, cfg, mode, db_path, use_llm):
    """One application in its own process: a page that hangs only ever costs its own window."""
    try:
        if os.environ.get("JOBAGENT_FAKE_WORKER"):          # tests only: a stand-in browser window
            time.sleep(1000 if "HANG" in (row.get("title") or "") else 1.5)
            res = {"state": "submitted", "detail": "fake", "package": ""}
        else:
            res = _worker(row, path, cfg, mode, db_path, use_llm)
    except Exception as e:  # noqa: BLE001
        res = {"state": "error", "detail": f"worker {type(e).__name__}: {e}", "package": ""}
    try:
        results.put((key, res))
    except Exception:  # noqa: BLE001
        pass


ADZUNA_LEAD = ("Adzuna listing outside your home country: Adzuna hides it from visitors abroad, so the employer's own job board is "
               "looked up instead (lead)")


def classify(res: dict) -> str:
    d = res.get("detail", "").lower()
    if res["state"] in ("submitted", "closed"):
        return res["state"]
    if "captcha" in d:
        return "blocked"
    if res["state"] == "queued" and re.search(r"clicked submit but no confirmation|handoff timed out", d):
        return "unconfirmed"      # may already be submitted: never re-applied automatically (the inbox check confirms it)
    return res["state"]       # queued (needs attention / unverified) or error


WALL_STREAK: dict = {}
RUN_T0 = 0.0
import threading as _threading
FETCHING = _threading.Event()
NO_FOLLOW = {"himalayas", "weworkremotely", "eures"}

TRANSIENT = re.compile(r"net::err_|err_internet|err_name_not_resolved|err_connection|err_timed_out|timeout \d+ ?ms exceeded|"
                       r"target (page, context or browser )?(has been )?closed|browser has been closed|connection (reset|closed|refused)|"
                       r"problem with the network connection|worker brokenprocesspool|blank page: the site refused", re.I)   # a hung page (timeout) does use up a try       # queued (needs attention / unverified) or error


def run(cfg, db_path="data/jobagent.db", mode="live", workers=None, no_llm=False, max_rounds=10000, max_jobs=None) -> dict:
    con = db.connect(db_path)
    for lf in Path("data/locks").glob("*.lock") if Path("data/locks").exists() else []:
        try:
            lf.unlink()
        except OSError:
            pass
    lim = cfg["limits"]; workers = workers or lim["workers"]
    if workers > 8:
        print(f"  using 8 browser windows, not {workers}: more than 8 overloads a laptop (browser crashes and screenshot timeouts)", flush=True)
        workers = 8
    fb = FactBank.load(FB_PATH)
    recover_stale(con)
    if str(lim.get("startups", "allow")) == "allow":
        n_su = con.execute("UPDATE jobs SET status='scored', sponsor_evidence='' WHERE status='rejected' AND sponsor_evidence LIKE 'startup%'").rowcount
        con.commit()
        if n_su:
            print(f"{n_su} startup jobs rejected by the old startup rule are back in the queue", flush=True)
    prepare(con, cfg, fb, no_llm)
    from .learn import load_model
    from .resolve import is_aggregator, queue_unresolved, resolve
    learned = load_model(con)
    from .db import get_learned
    cache: dict = {k: (tuple(v) if v else None) for k, v in (get_learned(con, "resolve_cache", {}) or {}).items()}   # lookups already done
    stats = defaultdict(int)
    err_streak: dict[str, int] = defaultdict(int)
    skip_ats: set = set(); attempted: set = set()
    WALL_STREAK.clear()
    global RUN_T0
    RUN_T0 = time.time()
    paused: dict[str, float] = {}
    target = lim["daily_target"]
    import contextlib
    from concurrent.futures import TimeoutError as FuturesTimeout
    from concurrent.futures.process import BrokenProcessPool
    pool = ProcessPoolExecutor(max_workers=workers)

    def _kill(p_):
        ""
        for proc in list(getattr(p_, "_processes", {}).values()):
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        try:
            p_.shutdown(wait=False, cancel_futures=True)
        except Exception:  # noqa: BLE001
            pass

    _kill(pool)
    from .cli import row_to_job
    from . import library
    import multiprocessing as _mp
    import queue as _queue
    from concurrent.futures import ThreadPoolExecutor
    mpc = _mp.get_context("spawn")
    results = mpc.Queue()
    per_job_s = float(lim.get("per_job_timeout_s", 900))      # one form (incl. an e-mailed code wait); a hung page costs only its own window
    tailor_pool = ThreadPoolExecutor(max_workers=int(lim.get("tailor_threads", 6)))
    tailoring: dict = {}            # future -> row
    ready: list = []                # (row, job, path, score) tailored, waiting for a free window
    running: dict = {}              # key -> dict(proc, job, path, score, t0)
    inflight_co: dict = defaultdict(int); inflight_roles: set = set()
    supply_done = False

    # own connection every `limits.prepare_every_s` while the fetch runs, once more when it ends, and whenever applying runs dry
    from concurrent.futures import ThreadPoolExecutor as _TPE
    prep_pool = _TPE(max_workers=1)
    prep = {"fut": None, "last": time.time(), "final": not FETCHING.is_set()}

    def _prep_bg():
        c3 = db.connect(db_path, autocommit=True)
        try:
            prepare(c3, cfg, fb, no_llm)
        finally:
            c3.close()

    def _maybe_prepare(force: bool = False) -> bool:
        """Start a background prepare if one is due; True while new postings may still come."""
        f = prep["fut"]
        if f is not None and not f.done():
            return True
        if f is not None and f.done():
            prep["fut"] = None
            if f.exception():
                print(f"  preparing new postings failed: {type(f.exception()).__name__}: {f.exception()}", flush=True)
        fetching = FETCHING.is_set()
        if fetching and time.time() - prep["last"] >= (120 if force else int(lim.get("prepare_every_s", 600))):
            prep["fut"] = prep_pool.submit(_prep_bg); prep["last"] = time.time()
            print("  checking newly fetched postings (filter, score, fit check)...", flush=True)
            return True
        if not fetching and not prep["final"]:
            prep["final"] = True
            prep["fut"] = prep_pool.submit(_prep_bg); prep["last"] = time.time()
            print("  fetch done: checking the last new postings...", flush=True)
            return True
        return fetching
    stop_reason = ""
    last_report = [time.time()]

    _web_search = None
    if lim.get("web_search", True):
        from .websearch import search as _web_search

    def _prep(r):
        """Resolve + tailor one job (runs in a thread, so several resumes are tailored while windows fill forms)."""
        j = row_to_job(r)
        follow = False
        if is_aggregator(j) or not j.ats:
            hit = resolve(j, cache=cache, search_fn=_web_search)
            if hit:
                j.apply_url, j.ats, j.ats_token = hit["apply_url"], hit["ats"] or "follow", hit["token"]
                if hit.get("how", "").startswith("web search"):
                    print(f"  [found] {j.company} - {j.title}: employer's own posting {hit['apply_url']}", flush=True)
            elif j.source == "adzuna" or (j.source in NO_FOLLOW and not (j.extra or {}).get("employer_link")):
                return ("lead", r, j, None, None)
            else:
                follow = True
                j.apply_url = (j.extra or {}).get("employer_link") or j.apply_url or j.url
                j.ats = j.ats or "follow"
        reuse = library.best(j, fb, learned, float(cfg.get("reuse_resume_min_score", 9.0))) if cfg.get("reuse_tailored", True) else None
        if reuse:
            resume, s_, notes = reuse[0], reuse[1], [f"reused saved tailored resume {reuse[2]} (score {reuse[1]['score']})"]
        else:
            resume, s_, notes = tailor_loop(j, fb, r["base_resume"], cfg["thresholds"]["tailor_target"], learned=learned)
        path = write_docx(resume, f"out/{j.id}/{fb.name.replace(' ', '_')}_{j.company[:20].replace(' ', '_')}.docx")
        path = _ats_gate(path, resume, fb, r["base_resume"], j, notes)
        if str(cfg.get("resume_format", "pdf")).lower() == "pdf":
            try:
                from .resume_pdf import write_pdf
                src = fb.resumes[r["base_resume"]] if str(path).endswith("_base.docx") and r["base_resume"] in fb.resumes else resume
                path = write_pdf(src, str(path).replace(".docx", ".pdf"))
            except Exception as e:  # noqa: BLE001
                print(f"  [pdf] {j.company}: could not make the PDF ({type(e).__name__}: {e}); uploading the .docx", flush=True)
        if not reuse:
            library.save(resume, j, s_["score"], path)
        return ("ok", r, j, str(path), s_["score"], follow)

    def _done(key, res):
        info = running.pop(key)
        ck = norm_company(info["job"].company or "")
        inflight_co[ck] = max(0, inflight_co[ck] - 1)
        fake = object()
        futs_ = {fake: (info["job"], info["path"], info["score"])}
        _record_impl(fake, res, (futs_, con, stats, err_streak, skip_ats, paused, lim, mode))

    try:
        while True:
            done_today = submitted_today(con)
            if not stop_reason:
                if done_today >= target:
                    stop_reason = "daily target reached"
                elif max_jobs and len(attempted) >= max_jobs:
                    stop_reason = f"--limit {max_jobs} reached"
                elif stop_requested():
                    stop_reason = "STOP file found"
            if not stop_reason:
                _maybe_prepare()
            for a_, until in list(paused.items()):
                if time.time() >= until:
                    paused.pop(a_); skip_ats.discard(a_); err_streak[a_] = 0
                    print(f"  resuming {a_} after a pause", flush=True)
            # 1. keep the tailoring threads fed (two windows' worth ahead of the browsers)
            if not stop_reason and not supply_done and len(ready) + len(tailoring) < workers * 2:
                want = workers * 2 - len(ready) - len(tailoring)
                if max_jobs:
                    want = min(want, max_jobs - len(attempted))
                batch = next_candidates(con, cfg, limit=max(0, want), skip_ats=skip_ats, skip_ids=attempted,
                                        inflight_co=inflight_co, inflight_roles=inflight_roles) if want > 0 else []
                if not batch and not tailoring and not ready and not running and _maybe_prepare(force=True):
                    print("  waiting for newly fetched postings...", flush=True)
                    time.sleep(60); continue
                if not batch and not tailoring and not ready and not running:
                    if paused:
                        wait = max(5.0, min(paused.values()) - time.time())
                        print(f"  waiting {int(wait)}s for paused site(s) {', '.join(paused)} (network or site hiccup)", flush=True)
                        time.sleep(min(wait, 300)); continue
                    stop_reason = f"candidate supply exhausted at {done_today}/{target}"
                for r in batch:
                    attempted.add(r["id"])
                    inflight_co[norm_company(r["company"] or "")] += 1
                    inflight_roles.add((norm_company(r["company"] or ""), role_key(r["title"] or "")))
                    tailoring[tailor_pool.submit(_prep, r)] = r
            # 2. collect tailored resumes
            for tf in [f for f in tailoring if f.done()]:
                r = tailoring.pop(tf)
                try:
                    out = tf.result()
                except Exception as e:  # noqa: BLE001
                    print(f"  tailoring failed for {r['company']}: {type(e).__name__}: {e}", flush=True)
                    inflight_co[norm_company(r["company"] or "")] -= 1
                    continue
                if out[0] == "lead":
                    _, r, j, *_ = out
                    inflight_co[norm_company(r["company"] or "")] -= 1
                    con.execute("UPDATE jobs SET status='lead', sponsor_evidence=? WHERE id=?",
                                (ADZUNA_LEAD if j.source == "adzuna" else f"{j.source} listing: its Apply link never reaches an employer form; "
                                 "the employer's own job board is looked up instead", j.id)); con.commit()
                    continue
                _, r, j, path, sc, follow = out
                if j.ats != r["ats"] or j.apply_url != r["apply_url"]:
                    con.execute("UPDATE jobs SET apply_url=?, ats=?, ats_token=? WHERE id=?", (j.apply_url, j.ats, j.ats_token, j.id)); con.commit()
                ready.append((r, j, path, sc, follow))
            # 3. fill every free browser window
            while ready and len(running) < workers and not stop_reason:
                r, j, path, sc, follow = ready.pop(0)
                if j.ats in skip_ats:
                    inflight_co[norm_company(j.company or "")] -= 1
                    continue
                con.execute("UPDATE jobs SET status='applying', apply_url=?, ats=? WHERE id=?", (j.apply_url, j.ats, j.id)); con.commit()
                row = dict(r); row.update(apply_url=j.apply_url, ats=j.ats, ats_token=j.ats_token, follow=follow)
                key = j.id
                proc = mpc.Process(target=_proc_entry, args=(results, key, row, path, cfg, mode, db_path, not no_llm), daemon=True)
                proc.start()
                running[key] = {"proc": proc, "job": j, "path": path, "score": sc, "t0": time.time(), "dead_at": None}
            if stop_reason and not running and not tailoring:
                break
            if stop_reason and not running:
                for tf in list(tailoring):          # stopping: don't wait for resumes nobody will use
                    tf.cancel()
                break
            # 4. results, hung windows, crashed windows
            try:
                key, res = results.get(timeout=1.0)
                if key in running:
                    _done(key, res)
                continue
            except _queue.Empty:
                pass
            now = time.time()
            for key, info in list(running.items()):
                p_ = info["proc"]
                if now - info["t0"] > per_job_s:
                    p_.terminate()


                    try:
                        for lk in Path("data/locks").glob("*.lock"):
                            if lk.read_text(errors="ignore").strip() == str(p_.pid):
                                lk.unlink()
                    except Exception:  # noqa: BLE001
                        pass
                    last = ""
                    try:
                        tl = (Path("queue") / info["job"].id / "trace.txt").read_text(encoding="utf-8").strip().splitlines()
                        last = tl[-1] if tl else ""
                    except Exception:  # noqa: BLE001
                        pass
                    info["last_step"] = last
                    print(f"  {info['job'].company}: no result after {int(per_job_s / 60)} min: that window was closed (the others carry on)"
                          + (f"; last step: {last}" if last else ""), flush=True)
                    _done(key, {"state": "error", "detail": "worker timeout: a page hung" + (f" (last step: {info.get('last_step', '')[9:120]})" if info.get("last_step") else ""), "package": ""})
                elif not p_.is_alive():
                    info["dead_at"] = info["dead_at"] or now
                    if now - info["dead_at"] > 10:          # its result never arrived: the window crashed
                        _done(key, {"state": "error", "detail": "worker BrokenProcessPool: a browser window crashed", "package": ""})
            if now - last_report[0] > 60:
                last_report[0] = now
                try:
                    from .runreport import build as _report
                    _report(con, RUN_T0)
                except Exception:  # noqa: BLE001
                    pass
    finally:
        for info in running.values():
            try:
                info["proc"].terminate()
            except Exception:  # noqa: BLE001
                pass
        tailor_pool.shutdown(wait=False, cancel_futures=True)
        prep_pool.shutdown(wait=False, cancel_futures=True)
    if stop_reason:
        stats["stopped"] = stop_reason
    try:
        from .runreport import build as _report
        _report(con, RUN_T0)
    except Exception:  # noqa: BLE001
        pass
    stats["submitted_today"] = submitted_today(con)
    AnswerBank(con, cfg["profile"], None).export_pending()
    return dict(stats)


def _record_impl(f, forced, ctx):
    """Store one finished (or timed-out) application attempt."""
    futs, con, stats, err_streak, skip_ats, paused, lim, mode = ctx
    j, path, sc = futs[f]
    if forced is not None:
        res = forced
    else:
        try:
            res = f.result(timeout=5)
        except Exception as e:  # noqa: BLE001
            res = {"state": "error", "detail": f"worker {type(e).__name__}: {e}", "package": ""}
    st = classify(res)
    stats[st] += 1
    err_streak[j.ats] = err_streak[j.ats] + 1 if st == "error" else 0

    wall = st in ("blocked", "queued", "failed", "error") and bool(re.search(r"account step|login did not complete|captcha|verify you are human|cloudflare",
                                                         res.get("detail", ""), re.I))
    WALL_STREAK[j.ats] = WALL_STREAK.get(j.ats, 0) + 1 if wall else 0
    if j.ats and WALL_STREAK[j.ats] == int(lim.get("wall_breaker", 3)):
        skip_ats.add(j.ats); paused.pop(j.ats, None)
        print(f"  {j.ats}: {WALL_STREAK[j.ats]} in a row ended at a sign-in or 'verify you are human' wall: its other jobs wait for the next run "
              f"(filled ones are in `finish`)", flush=True)
    if err_streak[j.ats] >= lim["ats_error_breaker"] and j.ats not in paused:
        skip_ats.add(j.ats); stats[f"breaker:{j.ats}"] += 1
        paused[j.ats] = time.time() + int(lim.get("ats_pause_seconds", 300))
        print(f"  {lim['ats_error_breaker']} errors in a row on {j.ats}: pausing it for {int(lim.get('ats_pause_seconds', 300)) // 60} min, then retrying", flush=True)
    prev = con.execute("SELECT COALESCE(attempts,0) FROM applications WHERE job_id=?", (j.id,)).fetchone()
    transient = st == "error" and bool(TRANSIENT.search(res.get("detail", "")))
    att = (prev[0] if prev else 0) + (0 if transient else 1)      # a Wi-Fi drop or browser crash doesn't use up a try
    if st in ("error", "queued") and att >= lim["max_attempts"]:
        st_db = "failed"
    else:
        st_db = st
    con.execute("INSERT OR REPLACE INTO applications(job_id,mode,state,resume_path,package_dir,submitted_at,notes,attempts) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (j.id, mode, st_db, path, res.get("package", ""), db.now() if st == "submitted" else None,
                 f"tailored score {sc}; {res.get('detail','')}", att))
    con.execute("UPDATE jobs SET status=? WHERE id=?",
                ({"submitted": "applied", "closed": "closed", "blocked": "blocked", "failed": "failed", "skipped": "skipped",
                  "needs_resolve": "needs_resolve", "unconfirmed": "unconfirmed"}.get(st_db, "queued"), j.id))
    con.commit()
    print(f"{st_db:9} {sc:>4} {j.company} - {j.title} ({j.country}) {res.get('detail','')}", flush=True)
    try:
        from . import BUILD
        from .runlog import record
        record(j, res, st_db, BUILD)
    except Exception:  # noqa: BLE001
        pass


def prepare(con, cfg, fb, no_llm: bool) -> None:
    ""
    from .cli import row_to_job
    from .db import get_learned, set_learned
    from .filter import TARGET_COUNTRIES, posting_age_days, role_family
    from .learn import load_model
    from .resolve import is_aggregator, resolve
    learned = load_model(con)
    excl = [norm_company(x) for x in cfg.get("exclude_companies", [])]
    reg = SponsorRegistry(); load_all(reg)
    rcache: dict = {k: (tuple(v) if v else None) for k, v in (get_learned(con, "resolve_cache", {}) or {}).items()}
    budget = cfg.get("resolve_budget", 150)
    looked_up: set = set()
    from .filter import sponsor_signals
    company_signals: set = set()          # companies with sponsorship/relocation wording in ANY of their ads
    company_neg: set = set()              # companies whose ads say they do NOT sponsor
    for r0 in con.execute("SELECT company, title, description, extra FROM jobs").fetchall():
        txt = f"{r0['title']}\n{r0['description'] or ''}"
        pos_, neg_ = sponsor_signals(txt)
        if pos_ or '"visa_hint": true' in (r0["extra"] or "").lower():
            company_signals.add(norm_company(r0["company"]))
        elif neg_:
            company_neg.add(norm_company(r0["company"]))
    company_negatives = company_neg - company_signals         # 'does not sponsor' only if no ad of theirs says otherwise

    swept = 0                                            # jobs stored earlier that today's title rules would now exclude
    from .filter import INELIGIBLE_RE
    refit = con.execute("UPDATE jobs SET status='filtered' WHERE status IN ('scored','queued','blocked') AND COALESCE(score_reason,'') NOT LIKE '%\"fit\"%' "
                        "AND id NOT IN (SELECT job_id FROM applications WHERE state IN ('submitted','skipped','closed'))").rowcount
    if refit:
        print(f"{refit} stored jobs will get the new AI fit check before any application", flush=True)
    for r0 in con.execute("SELECT id, title, description, country, company FROM jobs WHERE status IN ('new','filtered','scored','queued','blocked','needs_resolve')").fetchall():
        if any(x and x in norm_company(r0["company"] or "") for x in excl):
            con.execute("UPDATE jobs SET status='rejected', sponsor_evidence='company excluded in config' WHERE id=?", (r0["id"],))
            con.execute("UPDATE applications SET state='skipped', notes='company excluded in config' WHERE job_id=? AND state IN ('queued','blocked','error')", (r0["id"],))
            swept += 1
            continue
        if r0["country"] != ME.cc() and INELIGIBLE_RE.search(f"{r0['title']}\n{r0['description'] or ''}"):
            con.execute("UPDATE jobs SET status='rejected', sponsor_evidence='needs security clearance / citizenship' WHERE id=?", (r0["id"],))
            con.execute("UPDATE applications SET state='skipped', notes='needs security clearance / citizenship' WHERE job_id=? AND state IN ('queued','blocked')", (r0["id"],))
            swept += 1
            continue
        if role_family(r0["title"], r0["country"]) is None:
            con.execute("UPDATE jobs SET status='rejected', sponsor_evidence='role excluded by title rules (lead/staff/group/director, non-product functions, junior roles at home)' WHERE id=?", (r0["id"],))
            swept += 1
    con.commit()
    if swept:
        print(f"dropped {swept} stored jobs (titles now excluded, or clearance/citizenship required)", flush=True)
    rows = con.execute("SELECT * FROM jobs WHERE status='new'").fetchall()
    print(f"stage 1: filtering {len(rows)} new jobs", flush=True)
    for i, r in enumerate(rows, 1):
        if i % 1000 == 0:
            con.commit(); print(f"  ...{i}/{len(rows)}", flush=True)
        j = row_to_job(r)
        # 1) cheap rejections: no network
        if role_family(j.title, j.country) is None or (j.country and j.country not in TARGET_COUNTRIES) or \
                (not j.country and "remote" not in (j.location or "").lower()) or any(x in norm_company(j.company) for x in excl):
            con.execute("UPDATE jobs SET status='rejected', sponsor_evidence='outside role/country scope or excluded company' WHERE id=?", (j.id,))
            continue
        max_age = int(cfg.get("max_posting_age_days", 30) or 0)
        age = posting_age_days(j.posted) if max_age else None
        if age is not None and age > max_age:
            con.execute("UPDATE jobs SET status='rejected', sponsor_evidence=? WHERE id=?", (f"stale posting ({age} days old)", j.id))
            continue

        if j.source == "adzuna" and j.country != ME.cc():
            hit = resolve(j, cache=rcache, probe=False)         # only an ATS link written in the ad itself
            if not hit:
                con.execute("UPDATE jobs SET status='lead', sponsor_evidence=? WHERE id=?", (ADZUNA_LEAD, j.id))
                continue
        if (len(j.description or "") < 300 or (len(j.description or "") < 1500 and is_aggregator(j))) and (is_aggregator(j) or not j.ats):
            ck = norm_company(j.company)
            over = ck not in rcache and len(looked_up) >= budget
            looked_up.add(ck)
            hit = None if over else resolve(j, cache=rcache)   # over budget: filtered on the ad text now; its Apply link is followed later
            if hit:
                dup = con.execute("SELECT 1 FROM jobs WHERE (apply_url=? OR url=?) AND id!=?", (hit["apply_url"], hit["apply_url"], j.id)).fetchone()
                if dup:
                    con.execute("UPDATE jobs SET status='duplicate', sponsor_evidence='same employer posting already tracked' WHERE id=?", (j.id,))
                    continue
                if hit.get("description"):
                    j.description, j.apply_url, j.ats, j.ats_token = hit["description"], hit["apply_url"], hit["ats"], hit["token"]
                    con.execute("UPDATE jobs SET description=?, apply_url=?, ats=?, ats_token=? WHERE id=?",
                                (j.description, j.apply_url, j.ats, j.ats_token, j.id))
        a = assess(j, reg, company_signals, company_negatives)
        con.execute("UPDATE jobs SET status=?, sponsor_status=?, sponsor_evidence=? WHERE id=?",
                    ("filtered" if a["keep"] else "rejected", a["sponsor_status"], a["evidence"] or a["reason"], j.id))
    con.commit()
    set_learned(con, "resolve_cache", {k: list(v) if v else None for k, v in rcache.items()})
    rows = con.execute("SELECT * FROM jobs WHERE status='filtered'").fetchall()
    print(f"stage 2: scoring {len(rows)} jobs that passed the filter", flush=True)
    scored = []
    for i, r in enumerate(rows, 1):                       # pass 1: fast keyword score for every job
        if i % 200 == 0:
            con.commit(); print(f"  ...{i}/{len(rows)}", flush=True)
        j = row_to_job(r)
        v, _ = best_variant(j, fb, learned)
        sc = final_score(j, fb.resumes[v], fb, learned, use_llm=False)
        con.execute("UPDATE jobs SET score=?, score_reason=?, base_resume=?, status='scored' WHERE id=?", (sc["score"], json.dumps(sc), v, j.id))
        scored.append((sc["score"], j, v))
    con.commit()
    _fit_stage(con, cfg, fb, scored, no_llm)
    top_n = 0 if no_llm else int(cfg.get("llm_score_top", 0))
    if top_n and os.getenv("ANTHROPIC_API_KEY") and scored:   # pass 2: AI second opinion, only for the best candidates, in parallel
        from concurrent.futures import ThreadPoolExecutor
        best = sorted(scored, key=lambda x: -x[0])[:top_n]
        print(f"stage 2b: AI re-scoring the top {len(best)} jobs", flush=True)
        def one(t):
            _, j, v = t
            return j, v, final_score(j, fb.resumes[v], fb, learned, use_llm=True)
        with ThreadPoolExecutor(max_workers=8) as ex:
            for j, v, sc in ex.map(one, best):
                con.execute("UPDATE jobs SET score=?, score_reason=? WHERE id=?", (sc["score"], json.dumps(sc), j.id))
        con.commit(); print(f"  ...{i}/{len(rows)}", flush=True)
        j = row_to_job(r)
        v, _ = best_variant(j, fb, learned)
        sc = final_score(j, fb.resumes[v], fb, learned, use_llm=not no_llm)
        con.execute("UPDATE jobs SET score=?, score_reason=?, base_resume=?, status='scored' WHERE id=?",
                    (sc["score"], json.dumps(sc), v, j.id))
    con.commit()


def _fit_stage(con, cfg, fb, scored, no_llm: bool) -> None:
    ""
    th = cfg["thresholds"]
    pre = float(th.get("prefilter_min", 6.0))
    todo = [(h, j) for h, j, _v in scored if h >= pre]
    for h, j, _v in scored:
        if h < pre:
            con.execute("UPDATE jobs SET score=?, score_reason=?, status='scored' WHERE id=?",          # weak overlap: below the bar
                        (min(h, 4.0), json.dumps({"fit": None, "keyword_score": h, "reason": "too little overlap with your experience"}), j.id))
    if not todo:
        con.commit(); return
    if (no_llm or not os.getenv("ANTHROPIC_API_KEY")) and not th.get("fit_required", True):
        con.commit(); return                                   # tests / offline: keyword score stays the score
    if no_llm or not os.getenv("ANTHROPIC_API_KEY"):
        print(f"stage 2c: AI fit check unavailable (no API key / --no-llm): {len(todo)} jobs held until it can run", flush=True)
        for _h, j in todo:
            con.execute("UPDATE jobs SET status='filtered' WHERE id=?", (j.id,))
        con.commit(); return
    from concurrent.futures import ThreadPoolExecutor
    from .fit import fit_check
    P = cfg["profile"]
    stated = {k: P.get(k) for k in ("looking_for_pm", "looking_for_program", "product_types", "ai_product_level", "tech_fluency", "sql_level",
                                    "third_party_apis", "top_achievement", "people_management", "languages", "current_title", "years_experience") if P.get(k)}
    facts = fb_all_text(fb) + "\n\nWHAT THE CANDIDATE STATED (their goals and self-assessed strengths):\n" + \
        "\n".join(f"- {k}: {v}" for k, v in stated.items())
    years = str(P.get("years_experience", "5"))
    print(f"stage 2c: AI fit check on {len(todo)} jobs (real experience vs. the ad's must-haves and seniority)", flush=True)
    n_ok = n_pass = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        for (h, j), d in zip(todo, ex.map(lambda t: fit_check(t[1], facts, years), todo)):
            if d is None:
                con.execute("UPDATE jobs SET status='filtered' WHERE id=?", (j.id,))
                continue
            n_ok += 1
            n_pass += d["fit"] >= float(th.get("apply_min_score", 7.0))
            row = con.execute("SELECT score_reason FROM jobs WHERE id=?", (j.id,)).fetchone()
            try:
                reason = json.loads(row["score_reason"] or "{}")
            except Exception:  # noqa: BLE001
                reason = {}
            reason.update(fit=d["fit"], keyword_score=h, fit_detail={k: d.get(k) for k in ("role_type", "seniority", "years_required", "must_have_gaps", "strengths", "reason")})
            con.execute("UPDATE jobs SET score=?, score_reason=?, status='scored' WHERE id=?", (float(d["fit"]), json.dumps(reason), j.id))
    con.commit()
    print(f"  fit checked {n_ok}/{len(todo)}; {n_pass} are a close match (fit >= {th.get('apply_min_score', 7.0)})", flush=True)


def _ats_gate(path, resume, fb, base_variant, job, notes):
    """Parse the generated .docx back like an ATS; on hard errors fall back to the untouched base resume file, else keep it."""
    from .ats_rules import check_docx
    from .score import _terms_in, build_vocab
    try:
        vocab = build_vocab(fb)
        jd = _terms_in(f"{job.title}\n{job.description}", vocab)
        rep = check_docx(path, jd, _terms_in(" ".join(fb.skills.values()), vocab) | _terms_in(fb_all_text(fb), vocab), fb.name)
        if rep["errors"] and base_variant in fb.resumes:
            alt = write_docx(fb.resumes[base_variant], str(path).replace(".docx", "_base.docx"))
            rep2 = check_docx(alt, jd, None, fb.name)
            if len(rep2["errors"]) < len(rep["errors"]):
                print(f"  [ats] {job.company}: tailored file failed ({'; '.join(rep['errors'][:2])}); using base resume file")
                return alt
        if rep["errors"]:
            print(f"  [ats] {job.company}: {'; '.join(rep['errors'][:3])}")
    except Exception as e:  # noqa: BLE001
        print(f"  [ats] check skipped: {type(e).__name__}: {e}")
    return path


def fb_all_text(fb) -> str:
    from .coverletter import fb_text
    return fb_text(fb)
