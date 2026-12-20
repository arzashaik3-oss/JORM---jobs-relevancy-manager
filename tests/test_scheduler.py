""
import os
import time
from types import SimpleNamespace

import pytest

from jobagent import runner


def test_rolling_scheduler_hang_costs_one_window(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBAGENT_FAKE_WORKER", "1")
    monkeypatch.chdir(tmp_path)
    rows = [{"id": f"j{i}", "company": f"Co{i}", "title": ("HANG " if i == 0 else "") + f"PM {i}", "ats": "greenhouse",
             "apply_url": "https://x", "ats_token": "t", "base_resume": "a", "source": "greenhouse", "url": "https://x",
             "country": "GB", "score": 9.0, "extra": "{}", "location": "London", "description": "", "posted": "", "sponsor_status": "", "sponsor_evidence": "", "first_seen": "", "status": "scored", "score_reason": ""} for i in range(12)]
    served = set()

    def fake_next(con, cfg, limit, skip_ats, skip_ids, inflight_co=None, inflight_roles=None):
        out = [r for r in rows if r["id"] not in skip_ids and r["id"] not in served][:limit]
        served.update(r["id"] for r in out)
        return out

    recorded = []
    monkeypatch.setattr(runner, "next_candidates", fake_next)
    monkeypatch.setattr(runner, "prepare", lambda *a, **k: None)
    monkeypatch.setattr(runner, "recover_stale", lambda *a, **k: None)
    monkeypatch.setattr(runner, "submitted_today", lambda con: 0)
    monkeypatch.setattr(runner, "row_to_job_safe", None, raising=False)
    monkeypatch.setattr(runner.FactBank, "load", staticmethod(lambda p: SimpleNamespace(name="A B", resumes={})))
    monkeypatch.setattr(runner, "tailor_loop", lambda j, fb, b, t, learned=None: ({}, {"score": 9.0}, []))
    monkeypatch.setattr(runner, "write_docx", lambda resume, path: path)
    monkeypatch.setattr(runner, "_ats_gate", lambda path, *a: path)
    monkeypatch.setattr(runner, "_record_impl", lambda f, res, ctx: recorded.append((ctx[0][f][0].company, res["state"], res["detail"])))
    import jobagent.library as lib
    monkeypatch.setattr(lib, "best", lambda *a, **k: None)
    monkeypatch.setattr(lib, "save", lambda *a, **k: None)
    import jobagent.resolve as rs
    monkeypatch.setattr(rs, "is_aggregator", lambda j: False)
    import jobagent.learn as ln
    monkeypatch.setattr(ln, "load_model", lambda con: None)
    cfg = {"limits": {"workers": 4, "daily_target": 100, "per_job_timeout_s": 8, "max_attempts": 3, "max_per_company_30d": 2,
                      "tailor_threads": 4, "pace_seconds": 0},
           "thresholds": {"tailor_target": 9, "apply_min_score": 7}, "resume_format": "docx", "profile": {}}
    t0 = time.time()
    stats = runner.run(cfg, db_path=str(tmp_path / "t.db"), mode="live")
    took = time.time() - t0
    states = {k: (s, d) for k, s, d in recorded}
    assert len(recorded) == 12
    assert states["Co0"] == ("error", "worker timeout: a page hung")
    assert all(states[f"Co{i}"][0] == "submitted" for i in range(1, 12))
    assert took < 40, took        # the hung window did not hold the others up


def test_amazon_entities_recognised():
    from jobagent.runner import is_amazon
    assert is_amazon({"company": "ADCI - Maharashtra", "ats": "", "apply_url": "", "url": ""})
    assert is_amazon({"company": "Amazon Japan G.K.", "ats": "", "apply_url": "", "url": ""})
    assert not is_amazon({"company": "Zalando", "ats": "greenhouse", "apply_url": "", "url": ""})


def test_site_password_from_env(monkeypatch):
    from jobagent.auth import env_password_for, site_key
    monkeypatch.setenv("JOBAGENT_PASSWORD_AMAZON", "pw-test")
    assert env_password_for(site_key("https://account.amazon.jobs/en/login")) == "pw-test"
    assert env_password_for(site_key("https://boards.greenhouse.io/x")) == ""


def test_only_recent_jobs():
    from datetime import datetime, timedelta, timezone
    from jobagent.filter import too_old
    d = lambda n: (datetime.now(timezone.utc) - timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731
    assert too_old(d(10), "", 30) is None
    assert too_old(d(45), "", 30) == 45
    assert too_old("", d(5), 30) is None            # no date: when the agent first saw it
    assert too_old("", d(40), 30) == 40
    assert too_old(d(45), "", 0) is None             # 0 = off


def test_upload_only_once_per_page(tmp_path):
    from jobagent.apply import _upload
    f = tmp_path / "Sam_Rivera_Mway.pdf"; f.write_text("x")

    class P:
        def __init__(self): self.n, self.body = 0, ""
        def set_input_files(self, sel, path): self.n += 1; self.body += " Sam_Rivera_Mway.pdf"
        def inner_text(self, _): return self.body
        def wait_for_timeout(self, _): pass
    p = P()
    for _ in range(5):
        _upload(p, "input", str(f))
    assert p.n == 1


def test_tick_falls_back_to_direct_click():
    from jobagent.apply import _tick

    class L:
        def __init__(self): self.checked = False
        def check(self, timeout=0, force=False): raise TimeoutError("hidden 1x1 input")
        def evaluate(self, js):
            if "click" in js:
                self.checked = True
            return self.checked
    class P:
        def __init__(self): self.l = L()
        def locator(self, sel): return type("X", (), {"first": self.l})()
    assert _tick(P(), "input")


def _sim_run(monkeypatch, tmp_path, bg_autocommit: bool):
    ""
    import sqlite3
    import threading
    from jobagent import db
    monkeypatch.setenv("JOBAGENT_FAKE_WORKER", "1")
    monkeypatch.chdir(tmp_path)
    path = str(tmp_path / "t.db")
    db.connect(path).close()
    rows = [{"id": f"j{i}", "company": f"Co{i}", "title": f"PM {i}", "ats": "greenhouse", "apply_url": "https://x", "ats_token": "t",
             "base_resume": "a", "source": "greenhouse", "url": "https://x", "country": "GB", "score": 9.0, "extra": "{}",
             "location": "London", "description": "", "posted": "", "sponsor_status": "", "sponsor_evidence": "", "first_seen": "",
             "status": "scored", "score_reason": ""} for i in range(10)]
    served = set()
    late = []          # postings the background fetch adds while applying runs

    def fake_next(con, cfg, limit, skip_ats, skip_ids, inflight_co=None, inflight_roles=None):
        out = [r for r in rows + late if r["id"] not in skip_ids and r["id"] not in served][:limit]
        served.update(r["id"] for r in out)
        return out

    recorded, errors, stamps, bg_end = [], [], [], []

    def record(f, res, ctx):                       # a real write, like recording an application, with a short wait
        c = sqlite3.connect(db._local_path(path) if hasattr(db, "_local_path") else path, timeout=3)
        try:
            c.execute("INSERT INTO jobs(id,company,title,status) VALUES(?,?,?,'applied')", ("rec" + ctx[0][f][0].company, "x", "y"))
            c.commit()
            recorded.append(ctx[0][f][0].company); stamps.append(time.time())
        except sqlite3.OperationalError as e:
            errors.append(str(e))
        finally:
            c.close()
    monkeypatch.setattr(runner, "next_candidates", fake_next)
    monkeypatch.setattr(runner, "prepare", lambda *a, **k: None)
    monkeypatch.setattr(runner, "recover_stale", lambda *a, **k: None)
    monkeypatch.setattr(runner, "submitted_today", lambda con: 0)
    monkeypatch.setattr(runner.FactBank, "load", staticmethod(lambda p: SimpleNamespace(name="A B", resumes={})))
    monkeypatch.setattr(runner, "tailor_loop", lambda j, fb, b, t, learned=None: ({}, {"score": 9.0}, []))
    monkeypatch.setattr(runner, "write_docx", lambda resume, path: path)
    monkeypatch.setattr(runner, "_ats_gate", lambda path, *a: path)
    monkeypatch.setattr(runner, "_record_impl", record)
    import jobagent.library as lib
    monkeypatch.setattr(lib, "best", lambda *a, **k: None)
    monkeypatch.setattr(lib, "save", lambda *a, **k: None)
    import jobagent.resolve as rs
    monkeypatch.setattr(rs, "is_aggregator", lambda j: False)
    import jobagent.learn as ln
    monkeypatch.setattr(ln, "load_model", lambda con: None)

    def bg_fetch():                                # writes, then 'waits on a website' with whatever it has not committed
        c2 = db.connect(path, autocommit=bg_autocommit)
        try:
            for i in range(25):
                c2.execute("INSERT INTO jobs(id,company,title,status) VALUES(?,?,?,'scored')", (f"bg{i}", "B", "PM"))
                time.sleep(1.0)
                if i == 3:
                    late.append(dict(rows[0], id="late1", company="Late1"))
            c2.commit()
            bg_end.append(time.time())
        finally:
            runner.FETCHING.clear()
    runner.FETCHING.set()
    t = threading.Thread(target=bg_fetch, daemon=True); t.start()
    cfg = {"limits": {"workers": 4, "daily_target": 100, "per_job_timeout_s": 30, "max_attempts": 3, "max_per_company_30d": 1000,
                      "tailor_threads": 4, "pace_seconds": 0, "prepare_every_s": 1},
           "thresholds": {"tailor_target": 9, "apply_min_score": 7}, "resume_format": "docx", "profile": {}}
    monkeypatch.setattr(runner.time, "sleep", lambda s, _sl=time.sleep: _sl(min(s, 1.0)))   # 'wait for new postings' quickly
    runner.run(cfg, db_path=path, mode="live")
    t.join(40)
    return recorded, errors, stamps, bg_end[0]


def test_applying_while_fetching_never_hits_a_locked_database(monkeypatch, tmp_path):
    recorded, errors, stamps, bg_end = _sim_run(monkeypatch, tmp_path, bg_autocommit=True)
    assert errors == []
    assert len(recorded) == 11 and "Late1" in recorded
    assert sum(t < bg_end for t in stamps) >= 8              # applications were recorded while the fetch was still going


def test_old_behaviour_reproduces_the_lock(monkeypatch, tmp_path):
    ""
    recorded, errors, stamps, bg_end = _sim_run(monkeypatch, tmp_path, bg_autocommit=False)
    assert errors or all(t >= bg_end - 0.5 for t in stamps)
