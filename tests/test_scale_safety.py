""
import json
import os
import sys
import time

import pytest

from jobagent import db
from jobagent.answers import AnswerBank

sys.path.insert(0, os.path.dirname(__file__))
from test_forms import PROFILE  # noqa: E402


@pytest.fixture
def con(tmp_path):
    return db.connect(tmp_path / "t.db")


def _app(con, jid, state, notes="", attempts=1, status="queued"):
    con.execute("INSERT INTO jobs(id,title,company,status) VALUES(?,?,?,?)", (jid, "PM", "Acme", status))
    con.execute("INSERT INTO applications(job_id,state,notes,attempts) VALUES(?,?,?,?)", (jid, state, notes, attempts))
    con.commit()


def test_retry_keeps_attempts_and_never_reapplies_unconfirmed(con, tmp_path, monkeypatch):
    from jobagent import cli
    monkeypatch.chdir(tmp_path)
    _app(con, "a", "queued", "tailored score 9; 2 required questions unanswered", attempts=2)
    _app(con, "b", "queued", "tailored score 9; clicked submit but no confirmation seen: verify manually")
    _app(con, "c", "error", "Error: net::ERR_INTERNET_DISCONNECTED", attempts=1)
    _app(con, "d", "failed", "gave up", attempts=3, status="failed")
    n = cli.cmd_retry_blocked(con, 3)
    st = {r["job_id"]: (r["state"], r["attempts"]) for r in con.execute("SELECT * FROM applications")}
    assert st["a"] == ("retry", 2)                    # history kept: one try left
    assert st["b"][0] == "unconfirmed"                # may be submitted already: never re-applied
    assert con.execute("SELECT status FROM jobs WHERE id='b'").fetchone()[0] == "unconfirmed"
    assert st["d"] == ("retry", 2)                    # new build: one more chance
    assert n == 3
    cli.cmd_retry_blocked(con, 3)                     # same build again: no extra chance for jobs that fail again
    con.execute("UPDATE applications SET state='failed', attempts=3 WHERE job_id='d'"); con.commit()
    cli.cmd_retry_blocked(con, 3)
    assert con.execute("SELECT state FROM applications WHERE job_id='d'").fetchone()[0] == "failed"


def test_next_candidates_skip_unconfirmed_and_used_up(con):
    from jobagent.runner import next_candidates
    for jid, state, att in (("ok", "retry", 2), ("unc", "unconfirmed", 1), ("used", "retry", 3)):
        con.execute("INSERT INTO jobs(id,title,company,status,score,country) VALUES(?,?,?,?,?,?)", (jid, "PM", "Co" + jid, "scored", 9.0, "NL"))
        con.execute("INSERT INTO applications(job_id,state,attempts) VALUES(?,?,?)", (jid, state, att))
    con.commit()
    cfg = {"thresholds": {"apply_min_score": 7}, "limits": {"max_attempts": 3, "max_per_company_30d": 100}}
    assert [r["id"] for r in next_candidates(con, cfg, 10, set(), set())] == ["ok"]


def test_classify_unconfirmed_and_transient():
    from jobagent.runner import TRANSIENT, classify
    assert classify({"state": "queued", "detail": "clicked submit but no confirmation seen: verify manually"}) == "unconfirmed"
    assert classify({"state": "queued", "detail": "3 required questions unanswered"}) == "queued"
    assert TRANSIENT.search("Error: Page.goto: net::ERR_INTERNET_DISCONNECTED at https://x")
    assert TRANSIENT.search("There was a problem with the network connection.")
    assert not TRANSIENT.search("no resume upload field found")


@pytest.mark.parametrize("q,t,opts,want", [
    ("German level", "radio", ["C1 or Native", "B2 or below"], "B2 or below"),
    ("Deutschkenntnisse", "select", ["Muttersprache", "C1", "B2", "B1", "A2", "A1"], "A1"),
    ("Niveau de français", "select", ["Natif", "Courant (C1)", "Débutant"], "Débutant"),
    ("How did you get to know about this role?", "select", ["Select...", "Linkedin", "Naukri", "Others"], "Others"),
])
def test_last_resort_answers_are_honest(con, q, t, opts, want):
    b = AnswerBank(con, PROFILE, None, use_llm=False); b.job_country = "DE"; b.final_pass = True
    assert b.answer(q, t, opts, company="Acme", job_title="Product Manager").text == want


def test_last_resort_never_yes_no_for_requests_and_no_placeholder(con):
    P = dict(PROFILE, why_pm="I like it. I'd bring 5+ years at Acme Bank, Globex and Amazon building data products.",
             current_title="Lead Product Analyst", closing_note="I can join immediately.")
    b = AnswerBank(con, P, None, use_llm=False); b.job_country = "NL"; b.final_pass = True
    intro = b.answer("Can you briefly introduce yourself?", "text", [], company="Acme", job_title="PM").text
    assert intro.startswith("I'm a Lead Product Analyst, bringing 5+ years at Acme Bank")
    assert b.answer("Do you wish to add something?", "textarea", [], company="Acme").text == "I can join immediately."
    assert b.answer("Start Date", "select", ["Month...", "January", "February"], company="Acme").origin == "pending"   # never guessed
    g = b.answer("Which industry best describes the bulk of your PM experience?", "radio", ["B2C", "B2B SaaS"], company="Acme")
    assert g.origin == "guess" and g.needs_review


def test_run_report(con, tmp_path):
    from jobagent.runreport import build
    t0 = time.time() - 5
    for jid, st, notes in (("1", "submitted", "ok"), ("2", "queued", "tailored score 9.1; 2 required questions unanswered"),
                           ("3", "queued", "tailored score 8.0; 1 required questions unanswered")):
        pkg = tmp_path / jid; pkg.mkdir()
        (pkg / "answers.json").write_text(json.dumps({"filled": [{"q": "Industry?", "a": "B2C", "origin": "guess"}]}))
        con.execute("INSERT INTO jobs(id,title,company,country,apply_url) VALUES(?,?,?,?,?)", (jid, "PM", "Co" + jid, "NL", "https://x/" + jid))
        con.execute("INSERT INTO applications(job_id,state,notes,package_dir) VALUES(?,?,?,?)", (jid, st, notes, str(pkg)))
    con.commit()
    txt = build(con, t0, tmp_path / "r.txt")
    assert "   2  [queued] # required questions unanswered" in txt
    assert "Industry?" in txt and "'B2C' x3" in txt


def test_missing_address_is_a_no_not_a_retry(monkeypatch):
    import requests
    from jobagent import discover, http
    def boom(*a, **k):
        raise requests.ConnectionError("HTTPSConnectionPool(host='acme.jobs.personio.de'): Max retries exceeded (Caused by "
                                       "NameResolutionError(\"Failed to resolve 'acme.jobs.personio.de' ([Errno 11001] getaddrinfo failed)\"))")
    monkeypatch.setattr(http._session, "get", boom)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    monkeypatch.setattr(http, "_pace", lambda h: None)
    monkeypatch.setattr(http, "online", lambda: True)
    with pytest.raises(http.HostNotFound):
        http.get("https://acme.jobs.personio.de/xml")
    monkeypatch.setattr(discover, "PROBE_ORDER", ["personio"])
    monkeypatch.setattr(discover, "FETCHERS", {"personio": lambda slug: http.get(f"https://{slug}.jobs.personio.de/xml")})
    assert discover._probe_company("Acme GmbH", {}) is None          # settled: not on Personio
    monkeypatch.setattr(http, "online", lambda: False)                 # Wi-Fi down: everything fails to resolve
    assert discover._probe_company("Acme GmbH", {}) == "retry"


def test_priority_countries_first_and_company_cap(con):
    from jobagent.runner import next_candidates
    rows = [("us1", "US", "Bigco", 10.0), ("nl1", "NL", "Dutchco", 7.5), ("de1", "DE", "Bigco", 8.0), ("xx", "BR", "Other", 9.0),
            ("de2", "DE", "Capped", 9.0)]
    rows += [("de3", "DE", "Dutchco", 7.4)]
    for jid, cc, co, sc in rows:
        title = {"us1": "Senior PM", "de3": "PM (Berlin)"}.get(jid, "PM")
        con.execute("INSERT INTO jobs(id,title,company,status,score,country) VALUES(?,?,?,?,?,?)", (jid, title, co, "scored", sc, cc))
    for i in range(3):
        con.execute("INSERT INTO jobs(id,title,company,status,score,country) VALUES(?,?,?,?,?,?)", (f"c{i}", "PM", "Capped", "applied", 9, "DE"))
        con.execute("INSERT INTO applications(job_id,state,submitted_at) VALUES(?, 'submitted', datetime('now'))", (f"c{i}",))
    con.commit()
    cfg = {"thresholds": {"apply_min_score": 7}, "limits": {"max_attempts": 3, "max_per_company_30d": 3, "country_priority": ["NL", "DE"], "one_per_role": True}}
    assert [r["id"] for r in next_candidates(con, cfg, 10, set(), set())] == ["de1", "nl1", "xx", "us1"]   # de3: same role as nl1 at the same company
    cfg["limits"]["one_per_role"] = False
    assert "de3" in [r["id"] for r in next_candidates(con, cfg, 10, set(), set())]


def test_one_busy_service_does_not_void_the_company(monkeypatch):
    from jobagent import discover, http
    monkeypatch.setattr(http, "online", lambda: True)
    monkeypatch.setattr(discover, "_ats_strikes", {})
    calls = []

    def busy(slug):
        calls.append(slug)
        raise http.RateLimited("429 Too Many Requests: apply.workable.com")

    def ssl_err(slug):
        raise Exception("HTTPSConnectionPool(host='x.jobs.personio.de'): Max retries exceeded (Caused by SSLError(certificate verify failed))")
    monkeypatch.setattr(discover, "PROBE_ORDER", ["workable", "personio"])
    monkeypatch.setattr(discover, "FETCHERS", {"workable": busy, "personio": ssl_err})
    reasons = {}
    assert discover._probe_company("Acme GmbH", {}, reasons) == "retry"           # Workable couldn't be checked
    assert reasons.get("workable: rate limit")
    monkeypatch.setattr(discover, "FETCHERS", {"workable": lambda s: [], "personio": ssl_err})
    assert discover._probe_company("Acme GmbH", {}, {}) is None                   # a certificate error is a plain 'no', not 'retry later'
