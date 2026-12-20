""
import json
from pathlib import Path

from jobagent import db
from jobagent.handoff_claude import export_takeover, import_results, load_leads, load_library
from jobagent.resolve import is_aggregator


def test_leads_are_aggregator_leads(tmp_path):
    p = tmp_path / "leads.json"
    p.write_text(json.dumps([{"title": "Senior Product Manager", "company": "Acme", "location": "Amsterdam, Netherlands",
                              "url": "https://www.linkedin.com/jobs/view/1", "board": "linkedin"},
                             {"title": "PM", "company": "Beta", "location": "Berlin", "country": "de",
                              "url": "https://in.indeed.com/x", "employer_url": "https://boards.greenhouse.io/beta/jobs/9"},
                             {"title": "", "company": "skip"}]), encoding="utf-8")
    jobs = load_leads(p)
    assert len(jobs) == 2 and jobs[0].country == "NL" and jobs[0].source == "claude_board"
    assert is_aggregator(jobs[0])                                    # LinkedIn link: applied on the employer's site, never there
    assert jobs[1].apply_url.startswith("https://boards.greenhouse.io") and jobs[1].country == "DE"


def test_library_loads_once_per_version(tmp_path):
    con = db.connect(tmp_path / "a.db")
    lib = tmp_path / "lib.yaml"
    lib.write_text('- q: ["Current company", "Name of current employer"]\n  a: "Acme Bank"\n', encoding="utf-8")
    assert load_library(con, lib) == 2 and load_library(con, lib) == 0
    assert con.execute("SELECT answer, origin FROM answers WHERE question='Current company'").fetchone()[:] == ("Acme Bank", "user")
    lib.write_text('- q: "Current company"\n  a: "Acme Bank & Co"\n', encoding="utf-8")
    assert load_library(con, lib) == 1


def test_takeover_roundtrip(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    con = db.connect(tmp_path / "t.db")
    con.execute("INSERT INTO jobs(id,company,title,country,url,apply_url,status,score) VALUES('j1','Acme','PM','NL','u','https://a/apply','queued',9)")
    con.execute("INSERT INTO applications(job_id,state,notes,resume_path) VALUES('j1','queued','1 required questions unanswered','out/j1/r.pdf')")
    con.commit()
    (tmp_path / "queue" / "j1").mkdir(parents=True)
    (tmp_path / "queue" / "j1" / "answers.json").write_text(json.dumps({"filled": [{"q": "Email", "a": "x@y", "origin": "rule"}],
                                                                       "unanswered": ["Visa?"]}), encoding="utf-8")
    assert export_takeover(con) == 1
    t = json.loads(Path("queue/takeover.json").read_text(encoding="utf-8"))[0]
    assert t["link"] == "https://a/apply" and t["unanswered"] == ["Visa?"] and t["filled"][0]["q"] == "Email"
    Path("queue/takeover_results.json").write_text(json.dumps([{"job_id": "j1", "state": "submitted", "time": "2026-12-15T01:00",
                                                                  "answers": [{"q": "Why us?", "a": "Because."}]}]), encoding="utf-8")
    assert import_results(con)["submitted"] == 1
    assert con.execute("SELECT state FROM applications WHERE job_id='j1'").fetchone()[0] == "submitted"
    assert con.execute("SELECT status FROM jobs WHERE id='j1'").fetchone()[0] == "applied"
    assert import_results(con)["submitted"] == 0                          # read once
    assert export_takeover(con) == 0


def test_linkedin_listing_parsed_as_leads():
    from jobagent.sources.linkedin import parse
    page = ('<!DOCTYPE html><li><div class="base-card base-search-card"><a class="base-card__full-link absolute" '
            'href="https://nl.linkedin.com/jobs/view/senior-product-manager-at-adyen-4500975461?position=1&amp;x=y"></a>'
            '<h3 class="base-search-card__title">\n Senior Product Manager - Risk &amp; Fraud\n</h3>'
            '<h4 class="base-search-card__subtitle"><a>Adyen</a></h4>'
            '<span class="job-search-card__location">Amsterdam, North Holland, Netherlands</span>'
            '<time class="job-search-card__listdate" datetime="2026-12-14">1 day ago</time></div></li>'
            '<li><div><h3 class="base-search-card__title">Product Owner</h3><h4 class="base-search-card__subtitle">Kroll</h4>'
            '<span class="job-search-card__location">Pune, Maharashtra, India</span></div></li>')
    jobs = parse(page, "NL")
    assert [j.company for j in jobs] == ["Adyen", "Kroll"]
    assert jobs[0].title == "Senior Product Manager - Risk & Fraud" and jobs[0].ext_id == "4500975461" and jobs[0].posted == "2026-12-14"
    assert jobs[0].country == "NL" and jobs[0].extra["aggregator"] and jobs[0].source == "linkedin_lead"
    assert parse(page, "IN")[1].country == "IN"


def test_autocommit_connection_never_holds_the_database(tmp_path):
    ""
    bg = db.connect(tmp_path / "l.db", autocommit=True)
    bg.execute("INSERT INTO jobs(id,company,title) VALUES('a','A','PM')")        # no commit() call
    fg = db.connect(tmp_path / "l.db")
    fg.execute("PRAGMA busy_timeout=500")
    fg.execute("INSERT INTO jobs(id,company,title) VALUES('b','B','PM')"); fg.commit()
    assert fg.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2


def test_linkedin_errors_do_not_stop_other_pages(monkeypatch):
    from jobagent import http
    from jobagent.sources import linkedin
    calls = []

    def fake_get(u, **k):
        calls.append(u)
        if "Netherlands" in u:
            raise ConnectionError("reset")
        return '<li><h3 class="base-search-card__title">PM</h3><h4 class="base-search-card__subtitle">Acme</h4></li>'
    monkeypatch.setattr(http, "get", fake_get)
    jobs = linkedin.fetch_linkedin(["product manager"], ["NL", "IE", "DE"])
    assert [j.country for j in jobs] == ["IE", "DE"]
    monkeypatch.setattr(http, "get", lambda u, **k: (_ for _ in ()).throw(http.RateLimited("429")))
    assert linkedin.fetch_linkedin(["pm"], ["NL", "IE"]) == []


def test_ai_preflight_reports_the_api_reason(monkeypatch, tmp_path):
    from jobagent import llm

    class R:
        status_code = 400
        text = '{"error":{"message":"Your credit balance is too low to access the Anthropic API."}}'
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(llm, "USAGE_LOG", tmp_path / "u.jsonl")
    monkeypatch.setattr(llm, "_session_off", {"reason": ""})
    import requests
    monkeypatch.setattr(requests, "post", lambda *a, **k: R())
    why = llm.preflight()
    assert "credit balance is too low" in why
    assert "credit balance" in (tmp_path / "ai_errors.log").read_text()
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert llm.preflight() == ""
