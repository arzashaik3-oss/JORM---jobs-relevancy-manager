""
from __future__ import annotations

import argparse
import json
import re
import time
import os
import sys
from pathlib import Path

import yaml

from . import db
from .answers import AnswerBank
from .factbank import FactBank
from .filter import assess
from .models import Job
from .score import best_variant, final_score
from .sponsors import SponsorRegistry, load_all, refresh_downloads
from .tailor import tailor_loop, write_docx
from . import me as ME

FB_PATH = "data/factbank.json"


def load_env(path=".env"):
    p = Path(path)
    if p.exists():
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                v = v.strip()
                if v.startswith("#") or " #" in v and not v.startswith(("'", '"')):
                    v = v.split(" #")[0].strip() if not v.startswith("#") else ""      # a note after the value is not the value
                v = v.strip("'\"") if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"" else v
                if v:
                    os.environ.setdefault(k.strip(), v)


def cfg_load(path="config.yaml") -> dict:
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    priv = Path("profile_private.yaml")
    if priv.exists():
        extra = yaml.safe_load(priv.read_text(encoding="utf-8")) or {}
        # questions left blank in profile_private.yaml don't wipe a value set in config.yaml
        cfg.setdefault("profile", {}).update({k: v for k, v in extra.items() if v not in (None, "", [], {})})
    return cfg


def row_to_job(r) -> Job:
    extra = json.loads(r["extra"] or "{}")
    j = Job(source=r["source"], company=r["company"], title=r["title"], location=r["location"] or "", country=r["country"] or "",
               url=r["url"] or "", apply_url=r["apply_url"] or "", description=r["description"] or "", posted=r["posted"] or "",
               ats=r["ats"] or "", ats_token=r["ats_token"] or "", visa_hint=bool(extra.get("visa_hint")), extra=extra)
    try:
        j.score = float(r["score"] or 0)          # the AI fit score once checked
    except (IndexError, KeyError, TypeError, ValueError):
        j.score = 0.0
    return j


def cmd_fetch(args, cfg, con):
    from .sources import ats as A, boards as B
    new = total = 0

    from .filter import posting_age_days as _age
    _max_age = int(cfg.get("max_posting_age_days", 30) or 0)
    old_skipped = [0]

    def add(jobs):
        nonlocal new, total
        for j in jobs:
            total += 1
            a = _age(getattr(j, "posted", "") or "") if _max_age else None
            if a is not None and a > _max_age:
                old_skipped[0] += 1
                continue
            new += db.upsert_job(con, j)
        con.commit()


    from .discover import discover_seeds, discover_registers
    try:
        print("seed companies:", discover_seeds(con, cfg.get("seed_companies") or {}, cfg.get("seed_probe_limit", 900)))
    except Exception as e: print(f"seed companies: {e}", file=sys.stderr)
    if cfg.get("register_probe_limit", 300):
        try: print("sponsor-register companies:", discover_registers(con, cfg.get("register_probe_limit", 300)))
        except Exception as e: print(f"sponsor-register probing: {e}", file=sys.stderr)
    # leads -> employer boards: companies seen only via aggregators get their own board probed for next time
    from .discover import discover_companies

    leads = [r[0] for r in con.execute(
        "SELECT company, SUM((CASE WHEN status='lead' THEN 3 ELSE 1 END) * (CASE WHEN country IN ('NL','IE','SE','DE','DK','CH','ES','PT','PL','FR',"
        "'AT','BE','LU','FI','NO','IT','GB') THEN 3 ELSE 1 END)) n FROM jobs WHERE company!='' AND (source LIKE '%alert' OR source IN "
        "('adzuna','reed','arbeitnow','bundesagentur','google_jobs','workable_search','eures','himalayas','remotive','jobicy','remoteok',"
        "'weworkremotely','jobbankca','mycareersfuture','vdab','jobindex','thehub','jobtech','claude_board','linkedin_lead')) AND status NOT IN ('rejected','duplicate') "
        "AND (LOWER(title) LIKE '%product manag%' OR LOWER(title) LIKE '%product owner%' OR LOWER(title) LIKE '%program manag%' "
        "OR LOWER(title) LIKE '%programme manag%' OR LOWER(title) LIKE '%technical product%' OR LOWER(title) LIKE '%tpm%' "
        "OR LOWER(title) LIKE '%deployment strateg%' OR LOWER(title) LIKE '%forward deployed%') "
        "AND company NOT LIKE '%recruit%' AND company NOT LIKE '%staffing%' AND company NOT LIKE '%talent%' GROUP BY company ORDER BY n DESC")]
    if leads and cfg.get("probe_leads", True):
        try: print("lead boards:", discover_companies(con, leads, limit=cfg.get("lead_probe_limit", 800)))
        except Exception as e: print(f"lead probing: {e}", file=sys.stderr)
    from .discover import known_boards, learn_workday_boards
    try: print("Workday career sites learned from job links:", learn_workday_boards(con))
    except Exception as e: print(f"workday learning: {e}", file=sys.stderr)
    for w in cfg.get("workday_boards", []) or []:          # big employers' Workday sites (url + company)
        from .sources.ats import detect_ats as _det
        d = _det(w.get("url", ""))
        if d: cfg.setdefault("boards", []).append({"ats": d[0], "token": d[1], "company": w.get("company", "")})
    seen_b = {(b["ats"], b["token"]) for b in cfg.get("boards", [])}
    for ats_, tok, comp in known_boards(con):
        if (ats_, tok) not in seen_b:
            cfg.setdefault("boards", []).append({"ats": ats_, "token": tok, "company": comp if ats_ == "workday" else ""})


    # connection, one writer). Adzuna stays one call at a time inside its own group (its rate limit).
    import queue as _queue
    from concurrent.futures import ThreadPoolExecutor
    inbox_q: _queue.Queue = _queue.Queue()

    def emit(label, jobs):
        inbox_q.put((label, jobs))

    def g_career_sites():
        from .sources.careers import fetch_career_site
        for site in cfg.get("career_sites", []):
            try: emit("", fetch_career_site(site))
            except Exception as e: print(f"career site {site}: {type(e).__name__}: {e}", file=sys.stderr)

    def g_getro():
        from .sources.getro import fetch_getro
        for g in cfg.get("getro_boards", []):
            try: emit("", fetch_getro(g["url"], max_age_days=g.get("max_age_days", int(cfg.get("max_posting_age_days", 30) or 90)), max_pages=g.get("max_pages", 40), name=g.get("name", "")))
            except Exception as e: print(f"getro {g.get('name', g['url'])}: {type(e).__name__}: {e}", file=sys.stderr)

    def g_eu():
        from .sources.eu_boards import fetch_eu_boards, fetch_more_boards
        for name, res in fetch_eu_boards(cfg) + fetch_more_boards(cfg):
            if isinstance(res, Exception): print(f"eu board {name}: {type(res).__name__}: {res}", file=sys.stderr)
            else: emit(f"eu board {name}: {len(res)} postings", res)

    def g_global():
        from .sources.global_search import fetch_global_searches
        for name, res in fetch_global_searches(cfg):
            if isinstance(res, Exception): print(f"{name}: {type(res).__name__}: {res}", file=sys.stderr)
            else: emit(f"{name}: {len(res)} postings", res)

    def g_boards():               # company boards: several at once (one slow board doesn't hold up the rest)
        def _board(b):
            try: return b, A.fetch_board(b["ats"], b["token"], b.get("company", "")), None
            except Exception as e: return b, [], e  # noqa: BLE001
        with ThreadPoolExecutor(max_workers=int(cfg["limits"].get("board_threads", 8))) as pool:
            for b, jobs, err in pool.map(_board, cfg.get("boards", [])):
                if err: print(f"board {b}: {type(err).__name__}: {err}", file=sys.stderr)
                else: emit("", jobs)
        print(f"company boards read: {len(cfg.get('boards', []))}", flush=True)

    def g_arbeitnow():
        for fn, kw in [(B.fetch_arbeitnow, {"visa_only": True}), (B.fetch_arbeitnow, {"visa_only": False, "uk": True})]:
            try: emit("", fn(**kw))
            except Exception as e: print(f"arbeitnow: {e}", file=sys.stderr)

    def g_public_search(q):
        for fn, a_ in [(B.fetch_bundesagentur, (q,)), (B.fetch_jobtech, (q,))]:
            try: emit("", fn(*a_))
            except Exception as e: print(f"{fn.__name__} {q}: {e}", file=sys.stderr)
        if os.getenv("SERPAPI_KEY"):
            from .sources.serp import fetch_google_jobs
            for cc in cfg["countries"]:
                try: emit("", fetch_google_jobs(q, cc))
                except Exception as e: print(f"google_jobs {cc}: {e}", file=sys.stderr)
        if os.getenv("REED_API_KEY"):
            try: emit("", B.fetch_reed(q))
            except Exception as e: print(f"reed: {e}", file=sys.stderr)

    def g_adzuna():
        if not os.getenv("ADZUNA_APP_ID"):
            return
        adz = {"fails": 0}
        for q in cfg.get("search_queries", []):
            # one country at a time, 3 s apart; when Adzuna says it is unavailable, wait 2 minutes and try that country again,

            for cc in ("GB", "NL", "DE", "AU", "US", "IN", "CH", "ES", "PL", "FR", "AT", "BE", "IT", "CA", "NZ", "SG"):
                if adz["fails"] >= 3:
                    return
                for attempt in (1, 2):
                    try:
                        emit("", B.fetch_adzuna(q, cc, where=ME.city().lower() if cc == ME.cc() else ""))
                        adz["fails"] = 0
                        break
                    except Exception as e:  # noqa: BLE001
                        busy = bool(re.search(r"\b(429|500|502|503|504)\b", str(e)))
                        print(f"adzuna {cc}: {str(e)[:120]}", file=sys.stderr)
                        if not busy:
                            break
                        adz["fails"] += 1
                        if adz["fails"] >= 3:
                            print("adzuna: unavailable 3 times in a row: left for the next run", flush=True)
                            break
                        if attempt == 1:
                            print("adzuna: unavailable, waiting 2 minutes before trying again", flush=True)
                            time.sleep(120)

    def g_alerts():
        from .auth import Mailbox
        mb = Mailbox()
        if mb.configured:
            try:
                from .sources.alerts import fetch_alert_jobs
                emit("", fetch_alert_jobs(mb.addr, mb.password, days=cfg.get("alert_days", 3)))
            except Exception as e: print(f"job-alert emails: {type(e).__name__}: {e}", file=sys.stderr)

    def g_claude_leads():
        from .handoff_claude import load_leads
        jobs = load_leads()
        if jobs:
            emit(f"found by Claude in Chrome: {len(jobs)} postings (applied on the employers' own sites)", jobs)

    def g_linkedin():
        if not cfg["limits"].get("linkedin", True):
            return
        from .sources.linkedin import fetch_linkedin
        ccs = [c for c in (cfg["limits"].get("country_priority") or []) if c != "US"]
        jobs = fetch_linkedin(cfg.get("search_queries", []), ccs, hours=int(cfg["limits"].get("linkedin_hours", 24)))
        emit(f"linkedin (leads, applied on employers' own sites): {len(jobs)} postings", jobs)

    groups = [g_linkedin, g_claude_leads, g_career_sites, g_getro, g_eu, g_global, g_boards, g_arbeitnow, g_adzuna, g_alerts]
    groups += [(lambda q=q: g_public_search(q)) for q in cfg.get("search_queries", [])]
    with ThreadPoolExecutor(max_workers=int(cfg["limits"].get("fetch_threads", 8))) as gpool:
        futs = [gpool.submit(g) for g in groups]
        while True:
            try:
                label, jobs = inbox_q.get(timeout=1.0)
            except _queue.Empty:
                if all(f.done() for f in futs) and inbox_q.empty():
                    break
                continue
            if label:
                print(label, flush=True)
            add(jobs)
        for f in futs:
            if f.exception():
                print(f"fetch group failed: {type(f.exception()).__name__}: {f.exception()}", file=sys.stderr)
    print(f"fetched {total} postings, {new} new" + (f" ({old_skipped[0]} older than {_max_age} days left out)" if old_skipped[0] else ""))


def timed_input(prompt: str, seconds: int = 90) -> str:
    ""
    import sys
    import time as _tt
    print(prompt, end="", flush=True)
    if not sys.stdin or not sys.stdin.isatty():
        print("", flush=True)
        return ""
    try:
        import msvcrt                                   # Windows
        buf, end = "", _tt.time() + seconds
        while _tt.time() < end:
            if msvcrt.kbhit():
                ch = msvcrt.getwche()
                if ch in ("\r", "\n"):
                    print("", flush=True)
                    return buf
                buf += ch
            else:
                _tt.sleep(0.1)
        print("  (no answer: No)", flush=True)
        return ""
    except ImportError:
        import select
        r, _, _ = select.select([sys.stdin], [], [], seconds)
        if r:
            return sys.stdin.readline().strip()
        print("  (no answer: No)", flush=True)
        return ""


def cmd_finish(args, cfg, con):
    ""
    from . import BUILD
    from .answers import AnswerBank
    from .apply import apply_job
    from .factbank import FactBank
    from .runner import FB_PATH
    print(f"jobagent build {BUILD}", flush=True)
    claude_sync(con)
    rows = con.execute("SELECT a.job_id, a.resume_path, a.notes, j.* FROM applications a JOIN jobs j ON j.id=a.job_id "
                       "WHERE a.state IN ('queued','blocked','failed') ORDER BY j.score DESC LIMIT ?", (args.limit,)).fetchall()
    if not rows:
        print("nothing waiting: every attempted application is submitted or closed"); return
    fb = FactBank.load(FB_PATH)
    bank = AnswerBank(con, cfg["profile"], fb)
    from .filter import role_family
    idle = 0
    for r in rows:
        job = row_to_job(r)
        if role_family(job.title, job.country) is None:                # e.g. principal/staff/director titles excluded since the attempt
            con.execute("UPDATE applications SET state='skipped', notes='title now excluded' WHERE job_id=?", (job.id,)); con.commit()
            continue
        print(f"\n[{job.company}] {job.title} ({job.country}) - last note: {r['notes']}", flush=True)
        res = apply_job(job, r["resume_path"], bank, cfg, mode="live", handoff=True)
        st = res["state"]
        con.execute("UPDATE applications SET state=?, submitted_at=?, notes=? WHERE job_id=?",
                    (st, db.now() if st == "submitted" else None, f"finish: {res.get('detail','')}", job.id))
        con.execute("UPDATE jobs SET status=? WHERE id=?", ({"submitted": "applied", "closed": "closed"}.get(st, "queued"), job.id))
        con.commit()
        print(f"  -> {st}: {res.get('detail','')}", flush=True)
        try:
            from .runlog import record
            record(job, res, st, BUILD)
        except Exception:  # noqa: BLE001
            pass
        idle = idle + 1 if "handoff timed out" in str(res.get("detail", "")) else 0
        if idle >= 2:

            print("  two windows in a row got no answer: you seem to be away. The rest stay for `python -m jobagent.cli finish`.", flush=True)
            break
        if st != "submitted" and not getattr(args, "no_fallback", False):

            pkg = Path(res.get("package") or "")
            try:
                ans = timed_input("  Site still not done? Open it in your normal browser with the answer sheet? [y/N] ").strip().lower()
            except EOFError:
                ans = ""
            if ans.startswith("y"):
                import os, webbrowser
                link = (pkg / "link.txt").read_text(encoding="utf-8").strip() if (pkg / "link.txt").exists() else (job.apply_url or job.url)
                webbrowser.open(link)
                if (pkg / "answers.txt").exists() and hasattr(os, "startfile"):
                    os.startfile(str((pkg / "answers.txt").resolve()))       # Notepad: copy answers from here
                print(f"  Resume to upload: {Path(r['resume_path']).resolve()}", flush=True)
                done = timed_input("  Submitted it? [y/N] ", 1800).strip().lower()
                if done.startswith("y"):
                    con.execute("UPDATE applications SET state='submitted', submitted_at=?, notes='submitted by you in your browser' WHERE job_id=?", (db.now(), job.id))
                    con.execute("UPDATE jobs SET status='applied' WHERE id=?", (job.id,)); con.commit()
                    print("  -> submitted (recorded)", flush=True)
    bank.export_pending()
    claude_sync(con, export=True)


def print_ai_usage(days: float) -> None:
    from .llm import usage_summary
    tot = usage_summary(days)
    if not tot:
        print("no AI calls logged in that period")
    for k, v in sorted(tot.items(), key=lambda kv: -(kv[1]["in"] + kv[1]["cache_read"] + kv[1]["cache_write"] + 5 * kv[1]["out"])):
        print(f"{k:13} calls {v['calls']:5} (failed {v['failed']})  input {v['in']:>9,}  cached-read {v['cache_read']:>9,}  "
              f"cache-write {v['cache_write']:>9,}  output {v['out']:>8,}")
    print("Cached reads are billed at a small fraction of normal input. Compare with your Anthropic console for the exact cost.")


def cmd_retry_blocked(con, max_attempts: int = 3) -> int:
    """Put stuck applications back in the queue WITHOUT forgetting how often each was tried (3 tries, then it's reported, not
    retried forever). Submissions that may already have gone through are never re-applied. A new build gives jobs that used up
    their tries one more chance, since the fix for them may be in it."""
    from . import BUILD
    from .db import get_learned, set_learned
    con.execute("UPDATE applications SET state='unconfirmed' WHERE state='queued' AND (notes LIKE '%no confirmation seen%' OR notes LIKE '%handoff timed out%')")
    con.execute("UPDATE jobs SET status='unconfirmed' WHERE id IN (SELECT job_id FROM applications WHERE state='unconfirmed') AND status!='applied'")
    if get_learned(con, "retry_build", "") != BUILD:
        con.execute("UPDATE applications SET state='retry', attempts=? WHERE state='failed'", (max(0, max_attempts - 1),))
        set_learned(con, "retry_build", BUILD)
    n = con.execute("UPDATE jobs SET status='scored' WHERE status NOT IN ('applied','closed','rejected','duplicate','unconfirmed','skipped') AND "
                    "(id IN (SELECT job_id FROM applications WHERE state IN ('blocked','queued','error','retry')) OR status='applying')").rowcount
    con.execute("UPDATE applications SET state='retry' WHERE state IN ('blocked','queued','error')")
    con.execute("DELETE FROM pending_questions")
    Path("queue/answers_needed.yaml").unlink(missing_ok=True)
    con.commit()
    return n


class _Tee:
    ""
    def __init__(self, stream, fh):
        self.stream, self.fh = stream, fh
        self.bol = True

    def write(self, s):
        try:
            self.stream.write(s)
        except Exception:  # noqa: BLE001
            pass
        try:
            from datetime import datetime as _d
            out = []
            for part in s.splitlines(keepends=True):
                out.append((_d.now().strftime("%H:%M:%S ") if self.bol and part.strip() else "") + part)
                self.bol = part.endswith("\n")
            self.fh.write("".join(out)); self.fh.flush()
        except Exception:  # noqa: BLE001
            pass
        return len(s)

    def flush(self):
        for x in (self.stream, self.fh):
            try:
                x.flush()
            except Exception:  # noqa: BLE001
                pass

    def __getattr__(self, name):
        return getattr(self.stream, name)


def _live_log(path: str = "queue/live.log") -> None:
    import sys
    if isinstance(sys.stdout, _Tee):
        return
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "w", encoding="utf-8", buffering=1)
    except OSError:
        return
    from datetime import datetime as _dt
    fh.write(f"live log started {_dt.now().isoformat(timespec='seconds')}\n")
    sys.stdout, sys.stderr = _Tee(sys.stdout, fh), _Tee(sys.stderr, fh)


def cmd_go(args, cfg, con):
    """One command, every step in order. Each step runs even if an earlier one had a problem (e.g. a job board was down)."""
    import time as _t, traceback
    from . import BUILD
    t0 = _t.time()
    _live_log()

    def step(n, title, fn):
        print(f"\n========== {n}/5  {title} ==========", flush=True)
        try:
            fn()
        except KeyboardInterrupt:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"  step failed ({type(e).__name__}: {e}); carrying on with the next step", flush=True)
            traceback.print_exc(limit=2)

    args.mode = args.mode or cfg.get("mode", "dry-run")
    if args.mode == "dry-run":
        args.no_finish = True                       # a dry run never submits, so the hands-on finish step is skipped
        print("DRY RUN: forms are filled but never submitted (set `mode: live` in config.yaml to apply for real)", flush=True)
    print(f"jobagent build {BUILD}: full run ({args.mode}, {args.workers} browser windows)", flush=True)
    def fetch_all(con_=None):
        from .sponsors import ensure_fresh
        st = ensure_fresh()
        for cc, msg in st.items():
            print(f"  sponsor register {cc}: {msg}", flush=True)
        cmd_fetch(args, cfg, con_ or con)

    # application; it runs in the background with its own database connection while the browsers apply to jobs already
    # found, and the applying step takes in new postings as they arrive. `limits.fetch_while_applying: false` = old order.
    overlap = not args.skip_fetch and bool(cfg["limits"].get("fetch_while_applying", True))
    fetch_thread = None
    if not args.skip_fetch and not overlap:
        step(1, "fetch new postings (and refresh the visa-sponsor registers monthly)", fetch_all)
    def requeue():
        from .auth import Mailbox
        mb = Mailbox()
        if mb.configured:               # employer emails first: they confirm 'unconfirmed' submissions and record replies
            try:
                from .db import get_learned as _gl, set_learned as _sl
                if not _gl(con, "relabel_v2", False):

                    # the old rules; re-read 30 days of mail once and label every application again with the current rules
                    from .replies import inbox_report
                    rr = inbox_report(con, mb, 30)
                    _sl(con, "relabel_v2", True); con.commit()
                    print(f"  inbox: every reply of the last 30 days re-read and labelled again ({json.dumps(rr)[:200]})", flush=True)
                from .replies import scan_replies
                r = scan_replies(con, mb, 14)
                print(f"  inbox: {r.get('confirmed', 0)} unconfirmed submissions confirmed by email, {r.get('updated', 0)} replies recorded", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"  inbox check skipped ({type(e).__name__}: {str(e)[:120]})", flush=True)
        try:
            from .learn import learn
            lr = learn(con, FactBank.load(FB_PATH))
            print(f"  learning from replies: {lr.get('note') or ('updated from ' + str(lr.get('samples')) + ' replies')}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"  learning skipped ({type(e).__name__}: {str(e)[:120]})", flush=True)
        print(f"{cmd_retry_blocked(con, cfg['limits'].get('max_attempts', 3))} jobs put back in the queue")
    from .llm import preflight
    why_ai = preflight()
    if why_ai:
        bar = "!" * 70
        print(f"\n{bar}\n  THE AI IS NOT WORKING: {why_ai}\n  Without it there is no fit check, no cover letters and no answers to free-text questions,\n"
              f"  so most forms fail. Fix the API key / credits (console.anthropic.com), then start `go` again.\n{bar}\n", flush=True)
        if not getattr(args, "no_llm", False):
            return
    step(2, "check the inbox and put stuck jobs back in the queue", requeue)
    if overlap:
        import threading
        from . import runner as _runner

        def _bg_fetch():
            try:
                c2 = db.connect(autocommit=True)
                step(1, "fetch new postings in the background (and refresh the visa-sponsor registers monthly)", lambda: fetch_all(c2))
            finally:
                _runner.FETCHING.clear()
                print("  background fetch finished", flush=True)
        _runner.FETCHING.set()
        fetch_thread = threading.Thread(target=_bg_fetch, name="fetch", daemon=True)
        fetch_thread.start()
    step(3, "filter, fit-check and apply" + (" (while fetching)" if overlap else ""), lambda: cmd_run(args, cfg, con))
    if fetch_thread is not None and fetch_thread.is_alive():
        print("  waiting for the background fetch to finish...", flush=True)
        fetch_thread.join()
    if args.no_finish:
        print("\n========== 4/5  finish: skipped (--no-finish) ==========")
    else:
        def fin():
            n = con.execute("SELECT COUNT(*) FROM applications WHERE state IN ('blocked','queued')").fetchone()[0]
            if not n:
                print("nothing needs you"); return
            print(f"{n} applications need you (CAPTCHA / anti-bot / no Submit button). A browser opens for each:"
                  " finish it and press Submit. Press Ctrl+C here to stop and keep the rest for later.", flush=True)
            args.limit = args.finish_limit
            cmd_finish(args, cfg, con)
        step(4, "finish what needs you (CAPTCHAs)", fin)
    def summary():
        rows = dict(con.execute("SELECT state, COUNT(*) FROM applications GROUP BY state").fetchall())
        today = con.execute("SELECT COUNT(*) FROM applications WHERE state='submitted' AND submitted_at >= ?",
                            (_t.strftime("%Y-%m-%dT%H:%M:%S", _t.gmtime(t0)),)).fetchone()[0]
        print(f"submitted in this run: {today}   all time: {rows}")
        try:
            from .runreport import build
            rep = build(con, t0)
            print(rep if len(rep) < 6000 else rep[:6000] + "\n  ... (full list in queue/run_report.txt)")
            print("full report: queue/run_report.txt")
        except Exception as e:  # noqa: BLE001
            print(f"run report failed: {e}")
        print("AI use in this run:")
        print_ai_usage((_t.time() - t0) / 86400 + 1e-4)
        print(f"took {int((_t.time() - t0) // 60)} min")
        try:
            from .scorecard import scorecard
            try:                                  # employers' confirmation emails arrive within minutes: read them first
                from .auth import Mailbox
                from .replies import scan_replies
                if Mailbox().configured:
                    scan_replies(con, Mailbox(), 2)
            except Exception:  # noqa: BLE001
                pass
            print(scorecard(since=_t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(t0)), con=con))
        except Exception as e:  # noqa: BLE001
            print(f"scorecard failed: {e}")
        try:
            from .captcha_list import summary_line, write as _cl_write
            print(summary_line(*_cl_write(con, since=_t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(t0)))))
        except Exception as e:  # noqa: BLE001
            print(f"CAPTCHA list failed: {e}")
    step(5, "summary and AI cost", summary)


def claude_sync(con, export: bool = False) -> None:
    ""
    from .handoff_claude import export_takeover, import_results, load_library
    try:
        st = import_results(con)
        if st["submitted"] or st["closed"] or st["other"]:
            print(f"  from Claude: {st['submitted']} submitted, {st['closed']} closed, {st['other']} other; {st['answers']} answers saved", flush=True)
        n = load_library(con)
        if n:
            print(f"  answer library: {n} answers loaded", flush=True)
        if export:
            print(f"  {export_takeover(con)} unsubmitted forms listed for Claude in queue\\takeover.json", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"  Claude handoff files: {type(e).__name__}: {e}", flush=True)


def cmd_run(args, cfg, con):
    from . import runner, BUILD
    print(f"jobagent build {BUILD}", flush=True)
    claude_sync(con)
    mode = args.mode or cfg.get("mode", "dry-run")
    if mode == "dry-run":
        cfg["limits"]["max_attempts"] = 10**6
    import time as _t
    t0 = _t.time()
    print(runner.run(cfg, mode=mode, workers=args.workers, no_llm=args.no_llm, max_jobs=getattr(args, "limit", None)))
    claude_sync(con, export=True)
    from .llm import usage_summary
    u = usage_summary((_t.time() - t0) / 86400 + 1e-4)
    if u:
        print("AI calls this run: " + ", ".join(f"{k} {v['calls']} ({v['failed']} failed)" for k, v in u.items()) +
              "  -> details: python -m jobagent.cli ai-usage")


def main(argv=None):
    load_env()
    ap = argparse.ArgumentParser(prog="jobagent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("pdfs", nargs="+")
    p = sub.add_parser("sponsors"); p.add_argument("--download", action="store_true")
    sub.add_parser("fetch")
    p = sub.add_parser("discover"); p.add_argument("--limit", type=int, default=500); p.add_argument("--reset", action="store_true")
    p = sub.add_parser("run"); p.add_argument("--mode", choices=["dry-run", "live"]); p.add_argument("--no-llm", action="store_true"); p.add_argument("--workers", type=int); p.add_argument("--limit", type=int)
    p = sub.add_parser("answers"); p.add_argument("--import", dest="imp", action="store_true"); p.add_argument("--reset-pending", action="store_true")
    p = sub.add_parser("outcome"); p.add_argument("job_id"); p.add_argument("what")
    sub.add_parser("learn"); sub.add_parser("status")
    sub.add_parser("retry-blocked")
    sub.add_parser("why")
    sub.add_parser("check-ai")
    p = sub.add_parser("replies"); p.add_argument("--days", type=int, default=14)
    p = sub.add_parser("report"); p.add_argument("--max", type=int, default=40)
    p = sub.add_parser("reset"); p.add_argument("--hard", action="store_true")
    p = sub.add_parser("go", help="everything in order: fetch, retry-blocked, run (live), finish, ai-usage")
    p.add_argument("--mode", choices=["dry-run", "live"], default=None, help="default: `mode` in config.yaml"); p.add_argument("--workers", type=int, default=8)
    p.add_argument("--no-llm", action="store_true"); p.add_argument("--finish-limit", type=int, default=60)
    p.add_argument("--no-finish", action="store_true", help="skip the hands-on CAPTCHA step (for scheduled/unattended runs)")
    p.add_argument("--skip-fetch", action="store_true")
    p = sub.add_parser("daily"); p.add_argument("--mode", choices=["dry-run", "live"]); p.add_argument("--workers", type=int); p.add_argument("--no-llm", action="store_true")
    p = sub.add_parser("otp-test"); p.add_argument("--headless", action="store_true")
    p = sub.add_parser("ai-usage"); p.add_argument("--days", type=float, default=1.0)
    sub.add_parser("takeover-export", help="list unsubmitted forms for Claude (queue/takeover.json); read Claude's results and answer library")
    p = sub.add_parser("finish"); p.add_argument("--limit", type=int, default=10)
    p = sub.add_parser("set-apply-url"); p.add_argument("job_id"); p.add_argument("url")
    p = sub.add_parser("captcha-list", help="write the last run's CAPTCHA / human-check jobs to queue/captcha_jobs.xlsx (new sheet)")
    p.add_argument("--since", default=None)
    p = sub.add_parser("scorecard", help="benchmarks of the last run (or --since 'YYYY-MM-DD HH:MM'): queue/scorecard.txt")
    p.add_argument("--since", default=None)
    p = sub.add_parser("inbox-report", help="re-read your inbox, re-label every application and write queue/inbox_report.txt")
    p.add_argument("--days", type=int, default=30)
    sub.add_parser("setup", help="first-time setup: asks for your API keys, profile answers and resume PDFs")
    p = sub.add_parser("account", help="save your own login for a careers site (password typed hidden, kept only in data/vault.json)")
    p.add_argument("site", help="e.g. amazon.jobs or philips.wd3.myworkdayjobs.com or a job link")
    args = ap.parse_args(argv)
    if args.cmd == "setup":
        from .setup_wizard import main as _setup
        _setup()
        return
    cfg = cfg_load()
    if args.cmd in ("go", "run", "daily", "fetch", "finish"):
        prof = cfg.get("profile") or {}
        missing = [k for k in ("full_name", "email", "phone", "location", "home_country") if not str(prof.get(k) or "").strip()]
        if missing or not Path(FB_PATH).exists():
            raise SystemExit("Setup is not finished (" + (", ".join(missing) or "no resume fact bank yet") +
                             "). Run:  python -m jobagent.cli setup")
    from . import me as _me
    _me.use(cfg.get("profile") or {})
    con = db.connect()
    for k, v in (cfg.get("ai") or {}).items():          # worker processes inherit these
        os.environ[f"JOBAGENT_AI_{k.upper()}"] = ("1" if v else "0") if isinstance(v, bool) else str(v)
    if args.cmd == "init":
        import glob
        pdfs = sorted({f for pat in args.pdfs for f in (glob.glob(pat) or [pat])})      # Windows does not expand *.pdf itself
        fb = FactBank.from_pdfs(pdfs); fb.save(FB_PATH)
        print(f"fact bank: {len(fb.resumes)} variants, {len(fb.skills)} skills")
    elif args.cmd == "sponsors":
        if args.download: print(refresh_downloads())
        reg = SponsorRegistry(); print(load_all(reg) or "no register files in data/sponsors")
    elif args.cmd == "fetch": cmd_fetch(args, cfg, con)
    elif args.cmd == "discover":
        from .discover import discover
        reg = SponsorRegistry(); load_all(reg); print(discover(con, reg, args.limit, reset=args.reset))
    elif args.cmd == "run": cmd_run(args, cfg, con)
    elif args.cmd == "finish":
        cmd_finish(args, cfg, con)
        try:
            from .captcha_list import refresh
            n = refresh(con)
            if n:
                print(f"queue/captcha_jobs.xlsx: {n} rows updated")
        except Exception:  # noqa: BLE001
            pass
    elif args.cmd == "takeover-export": claude_sync(con, export=True)
    elif args.cmd == "captcha-list":
        from .captcha_list import summary_line, write as _cl_write
        print(summary_line(*_cl_write(con, since=args.since)))
    elif args.cmd == "scorecard":
        from .scorecard import scorecard
        print(scorecard(since=args.since, con=con))
    elif args.cmd == "inbox-report":
        from .auth import Mailbox
        from .replies import inbox_report
        print(inbox_report(con, Mailbox(), args.days))
        print(open("queue/inbox_report.txt", encoding="utf-8").read()[:4000])
    elif args.cmd == "account":
        import getpass
        from .auth import Vault, site_key
        site = site_key(args.site if "://" in args.site else "https://" + args.site)
        default = (cfg.get("profile") or {}).get("email", "")
        em = input(f"email for {site} [{default}]: ").strip() or default
        pw = getpass.getpass(f"password for {site} (hidden): ")
        if not (em and pw):
            print("nothing saved")
        else:
            Vault().mark(site, email=em, password=pw, verified=True, existed=True, own=True)
            print(f"saved for {site} in data/vault.json (this file stays on your laptop and is not in git)")
    elif args.cmd == "report":
        from pathlib import Path as _P
        out, n = [], 0
        for d in sorted(_P("queue").glob("*/"), key=lambda p: p.stat().st_mtime, reverse=True):
            f = d / "answers.json"
            if not f.exists():
                continue
            n += 1
            if n > args.max:
                break
            try:
                rep = json.loads(f.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            row = con.execute("SELECT company,title,country,score,apply_url FROM jobs WHERE id=?", (d.name,)).fetchone()
            a = con.execute("SELECT state,notes FROM applications WHERE job_id=?", (d.name,)).fetchone()
            out.append(f"=== {row['company'] if row else d.name} | {row['title'] if row else ''} | {row['country'] if row else ''} | score {row['score'] if row else ''}")
            out.append(f"url: {(d / 'link.txt').read_text(encoding='utf-8').strip() if (d / 'link.txt').exists() else ''}")
            out.append(f"state: {a['state'] if a else '?'} | {(a['notes'] or '')[:150] if a else ''} | resume uploaded: {rep.get('uploaded')}")
            if rep.get("unanswered"): out.append("UNANSWERED: " + "; ".join(x[:80] for x in rep["unanswered"]))
            if rep.get("low_conf"): out.append("LOW CONFIDENCE: " + "; ".join(x[:60] for x in rep["low_conf"]))
            for x in rep.get("filled", []):
                out.append(f"  [{x.get('origin','')}] {x['q'][:70]} -> {str(x['a'])[:200]}")
            out.append("")
        p = _P("queue") / "report.txt"
        p.write_text("\n".join(out), encoding="utf-8")
        print(f"wrote {p} with {min(n, args.max)} jobs: attach this one file in the chat")
    elif args.cmd == "replies":
        from .auth import Mailbox
        from .replies import scan_replies
        from .learn import learn
        print(json.dumps(scan_replies(con, Mailbox(), args.days), indent=1))
        try: print("learn:", json.dumps(learn(con, FactBank.load(FB_PATH))))
        except Exception as e: print(f"learn skipped: {e}")
    elif args.cmd == "otp-test":
        from .otp_selftest import run as otp_run
        otp_run(headless=args.headless)
    elif args.cmd == "ai-usage":
        print_ai_usage(args.days)
    elif args.cmd == "check-ai":
        import requests
        key, model = os.getenv("ANTHROPIC_API_KEY", ""), os.getenv("JOBAGENT_MODEL", "claude-haiku-5-5")
        print(f"key present: {bool(key)}; key starts with: {key[:10]}...; length: {len(key)}; model: {model}")
        if not key:
            print("ANTHROPIC_API_KEY is empty: check .env sits in this folder and has no space or quotes around the value")
        else:
            r = requests.post("https://api.anthropic.com/v1/messages", timeout=60,
                              headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                              json={"model": model, "max_tokens": 20, "messages": [{"role": "user", "content": "Say OK"}]})
            print("HTTP", r.status_code, "->", (r.text[:300] if r.status_code != 200 else "OK, AI drafting will work"))
    elif args.cmd == "why":
        from collections import Counter
        from .filter import TARGET_COUNTRIES, role_family
        from .models import norm_company
        excl = [norm_company(x) for x in cfg.get("exclude_companies", [])]
        c = Counter(); samples: dict = {}
        for r in con.execute("SELECT title, company, country, location, status, sponsor_evidence FROM jobs").fetchall():
            if r["status"] in ("submitted", "queued", "applying", "closed", "blocked", "error"):
                k = "applied / in progress"
            elif role_family(r["title"]) is None:
                k = "1. title is not product / program / TPM"
            elif r["country"] and r["country"] not in TARGET_COUNTRIES:
                k = "2. country not in your list"
            elif not r["country"] and "remote" not in (r["location"] or "").lower():
                k = "3. location not recognised (no country found)"
            elif any(x in norm_company(r["company"]) for x in excl):
                k = "4. excluded company (your employer)"
            elif r["status"] == "rejected" and (r["sponsor_evidence"] or "").startswith("stale"):
                k = "4b. stale posting (older than max_posting_age_days)"
            elif r["status"] == "rejected":
                k = "5. no sponsorship evidence for the company: " + (r["sponsor_evidence"] or "")[:55]
            elif r["status"] == "new":
                k = "6. waiting (employer lookup not done yet)"
            else:
                k = "7. passed the filter"
            c[k] += 1
            samples.setdefault(k, []).append(f"{r['company']} | {r['title']} | {r['country']}")
        print(f"total jobs fetched: {sum(c.values())}\n")
        for k, n in sorted(c.items()):
            print(f"{n:7}  {k}")
            for s_ in samples[k][:3]: print(f"           e.g. {s_[:100]}")
        print()
        print("jobs by status:", dict(con.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall()))
        print("\nwhy jobs were rejected:")
        for ev, n in con.execute("SELECT COALESCE(sponsor_evidence,'?'), COUNT(*) c FROM jobs WHERE status='rejected' GROUP BY 1 ORDER BY c DESC LIMIT 8"):
            print(f"  {n:6}  {ev[:110]}")
        print("\nrejected jobs that looked relevant (role matched, country in scope):")
        for n, c in con.execute("SELECT COUNT(*), country FROM jobs WHERE status='rejected' AND sponsor_evidence NOT LIKE 'outside role%' GROUP BY country ORDER BY 1 DESC LIMIT 10"):
            print(f"  {n:6}  {c or '?'}")
        reg = SponsorRegistry(); print("\nsponsor register entries loaded:", load_all(reg) or "NONE (put the lists in data\\sponsors)")
    elif args.cmd == "reset":
        keep = "SELECT job_id FROM applications"
        n = con.execute(f"UPDATE jobs SET status='new', score=NULL, score_reason=NULL, base_resume=NULL, sponsor_status=NULL, sponsor_evidence=NULL "
                        f"WHERE status IN ('rejected','filtered','scored','duplicate','new') AND id NOT IN ({keep})").rowcount
        con.execute("DELETE FROM learned WHERE key='resolve_cache'")
        if args.hard:
            con.execute(f"DELETE FROM jobs WHERE status='new' AND id NOT IN ({keep})")
            con.execute("DELETE FROM learned WHERE key IN ('boards','boards_tried')")
        con.commit()
        print(f"reset {n} jobs to 'new' (applied/queued jobs untouched); lookup cache cleared" + ("; unapplied jobs and discovered boards deleted, run `fetch` next" if args.hard else "; run `run` next"))
    elif args.cmd == "answers":
        if args.reset_pending:
            con.execute("DELETE FROM pending_questions"); con.commit(); print("pending questions cleared; run `retry-blocked` then `run` to regenerate")
            return
        bank = AnswerBank(con, cfg["profile"], None)
        print(bank.import_answers() if args.imp else bank.export_pending(), "questions")
    elif args.cmd == "outcome":
        from .learn import record_outcome; record_outcome(con, args.job_id, args.what)
    elif args.cmd == "learn":
        from .learn import learn; print(json.dumps(learn(con, FactBank.load(FB_PATH)), indent=1))
    elif args.cmd == "set-apply-url":
        from .sources.ats import detect_ats
        d = detect_ats(args.url)
        con.execute("UPDATE jobs SET apply_url=?, ats=?, ats_token=?, status='scored' WHERE id=?",
                    (args.url, d[0] if d else "", d[1] if d else "", args.job_id)); con.commit()
    elif args.cmd == "daily":
        from .discover import discover
        reg = SponsorRegistry(); load_all(reg)
        if reg.by_country:
            print("discover:", discover(con, reg, cfg.get("daily_discover_limit", 300)))
        cmd_fetch(args, cfg, con)
        cmd_run(args, cfg, con)
        from .learn import learn
        try: print("learn:", json.dumps(learn(con, FactBank.load(FB_PATH))))
        except Exception as e: print("learn skipped:", e)
        for r in con.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status"): print(f"  {r['status']:14}{r['n']}")
        from .answers import AnswerBank as _AB
        n = _AB(con, cfg["profile"], None).export_pending()
        print(f"{n} questions waiting in queue\\answers_needed.yaml" if n else "no unanswered questions")
    elif args.cmd == "go":
        cmd_go(args, cfg, con)
    elif args.cmd == "retry-blocked":
        print(f"{cmd_retry_blocked(con)} jobs put back in the queue")
    elif args.cmd == "status":
        for r in con.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status"): print(f"{r['status']:14}{r['n']}")


if __name__ == "__main__":
    main()
