from tests.persona import persona
import json
import pytest
from jobagent import db
from jobagent.answers import AnswerBank, question_key, pick_option
from jobagent.filter import assess, role_family
from jobagent.learn import learn, record_outcome
from jobagent.models import Job
from jobagent.resolve import resolve, slug_candidates
from jobagent.sponsors import SponsorRegistry
import glob, os
from jobagent.factbank import FactBank
from jobagent.score import best_variant, heuristic_score
from jobagent.tailor import tailor, tailor_loop

PDFS = sorted(glob.glob("/mnt/user-data/uploads/*.pdf")) or sorted(glob.glob(os.path.expanduser("~/uploads/*.pdf")))
PROFILE = {"first_name": "A", "email": "a@x.com", "needs_sponsorship": True, "willing_to_relocate": True}


def J(title="Technical Program Manager", company="Acme Ltd", country="GB", desc="roadmap stakeholder management sql", **kw):
    return Job(source="t", company=company, title=title, location="London", country=country, url="u", description=desc, **kw)


@pytest.fixture
def con(tmp_path):
    return db.connect(tmp_path / "t.db")


def test_role_family():
    assert role_family("Senior Product Manager") == "pm"
    assert role_family("Sales Intern") is None
    assert role_family("Software Engineer") is None


def test_filter_registry_and_blocks():
    reg = SponsorRegistry(); reg.add("GB", ["Acme Limited"])
    assert assess(J(), reg)["sponsor_status"] == "registered"
    assert assess(J(desc="We do not offer visa sponsorship"), reg)["sponsor_status"] == "registered"   # company-level: one ad does not drop a registered sponsor
    a0 = assess(J(company="Nobody Inc"), reg)
    assert a0["keep"] and a0["sponsor_status"] == "unknown"
    assert not assess(J(company="Nobody Inc", desc="Unfortunately we are unable to offer visa sponsorship for this role."), reg)["keep"]
    assert not assess(J(company="Nobody Inc"), reg, set(), {"nobody"})["keep"]        # company's other ads say no sponsorship
    assert assess(J(company="Nobody Inc", desc="visa sponsorship available"), reg)["sponsor_status"] == "ad_signal"
    assert not assess(J(country="BR"), reg)["keep"]
    a = assess(J(company="Nobody Inc"), reg, {"nobody"})
    assert a["keep"] and a["sponsor_status"] == "company_signal"


def test_answers_rules_and_learning(con):
    b = AnswerBank(con, PROFILE, None, use_llm=False)
    assert b.answer("Will you require visa sponsorship?", "select", ["Yes", "No"]).text == "Yes"
    assert b.answer("Email *").text == "a@x.com"
    assert b.answer("Gender", "select", ["Male", "Female", "Decline to self-identify"]).text.startswith("Decline")
    assert b.answer("Gender", "text").origin == "pending"
    a = b.answer("Why do you want to work at Acme?", "textarea", company="Acme")
    assert a.origin == "pending"
    b.remember("Why do you want to work at Acme?", "Because platforms.", "textarea", origin="user", company="Acme")
    assert b.answer("Why do you want to work at Globex?", "textarea", company="Globex").text == "Because platforms."
    assert con.execute("SELECT COUNT(*) FROM pending_questions WHERE key LIKE '%work at%'").fetchone()[0] == 0


def test_pick_option():
    assert pick_option(["Yes, I do", "No"], "yes") == "Yes, I do"
    assert pick_option(["A", "B"], "zzz") is None


def test_resolve_from_ad_text():
    j = J(desc="Apply at https://boards.greenhouse.io/acme/jobs/123 now")
    assert resolve(j, probe=False)["ats"] == "greenhouse"
    assert slug_candidates("Acme Ltd")[0] == "acme"


@pytest.mark.skipif(not PDFS, reason="resume PDFs not present")
def test_tailoring_never_violates_factbank():
    fb = FactBank.from_pdfs(PDFS)
    for title, desc in [("Technical Program Manager", "aws devops ci/cd roadmap risk management"),
                        ("Product Manager", "a/b testing growth funnel retention sql analytics")]:
        j = J(title=title, desc=desc)
        v, s = best_variant(j, fb)
        r, sc, notes = tailor_loop(j, fb, v)
        assert fb.validate(r) == []
        assert sc["score"] >= heuristic_score(j, fb.resumes[v], fb)["score"] - 0.01


def _seed(con, fb_title, outcome, i):
    con.execute("INSERT INTO jobs(id,title,description,base_resume,status) VALUES(?,?,?,?, 'applied')", (f"j{i}", fb_title, "sql roadmap", "v1"))
    con.execute("INSERT INTO applications(job_id,state) VALUES(?, 'submitted')", (f"j{i}",))
    record_outcome(con, f"j{i}", outcome)


@pytest.mark.skipif(not PDFS, reason="resume PDFs not present")
def test_learning_needs_samples_then_updates(con):
    fb = FactBank.from_pdfs(PDFS)
    assert learn(con, fb)["updated"] is False
    for i in range(10):
        _seed(con, "Product Manager", "interview" if i < 5 else "rejected", i)
    out = learn(con, fb)
    assert out["updated"] and out["samples"] == 10


def test_runner_boundaries(con, tmp_path, monkeypatch):
    from jobagent import runner
    monkeypatch.chdir(tmp_path)
    cfg = {"thresholds": {"apply_min_score": 7.0}, "limits": {"max_attempts": 3, "max_per_company_30d": 2}}
    def seed(i, company="Acme", score=8.0, state=None, att=0, ats="greenhouse"):
        con.execute("INSERT INTO jobs(id,company,title,score,status,ats) VALUES(?,?,?,?,'scored',?)", (f"r{i}", company, "PM", score, ats))
        if state:
            con.execute("INSERT INTO applications(job_id,state,attempts,submitted_at) VALUES(?,?,?,datetime('now'))", (f"r{i}", state, att))
    seed(1, state="submitted"); seed(2, state="submitted")       # company cap hit for Acme
    seed(3)                                                       # blocked by company cap
    seed(4, "Globex"); seed(5, "Globex", state="failed"); seed(6, "Initech", att=0, state="error", att_=0) if False else None
    seed(7, "Initech", state="error", att=3)                      # attempt cap
    seed(8, "Hooli", score=6.0)                                   # below threshold
    seed(9, "Pied", ats="ashby")
    got = {r["id"] for r in runner.next_candidates(con, cfg, 50, skip_ats={"ashby"}, skip_ids=set())}
    assert got == {"r4"}
    assert runner.submitted_today(con) == 2
    assert runner.classify({"state": "queued", "detail": "CAPTCHA present: left for you"}) == "blocked"
    (tmp_path / "STOP").write_text("")
    assert runner.stop_requested()
    con.execute("UPDATE jobs SET status='applying' WHERE id='r4'"); assert runner.recover_stale(con) == 1


def test_otp_and_vault(tmp_path):
    from jobagent.auth import extract_code, extract_link, Vault, site_key, gen_password
    assert extract_code("Your verification code is 482913. Valid 10 min, sent 2026.") == "482913"
    assert extract_code("Use 7731 as your code") == "7731"
    assert extract_link("hi https://x.com/unsubscribe and https://jobs.acme.com/verify?token=abc.") == "https://jobs.acme.com/verify?token=abc"
    v = Vault(tmp_path / "v.json"); r = v.create("acme.com", "a@x.com")
    assert Vault(tmp_path / "v.json").get("acme.com")["password"] == r["password"] and len(r["password"]) == 20
    assert site_key("https://acme.wd3.myworkdayjobs.com/en/x") == "acme.wd3.myworkdayjobs.com" or site_key("https://jobs.acme.com/x") == "acme.com"
    assert gen_password() != gen_password()


def test_us_support(tmp_path):
    from jobagent.models import infer_country
    from jobagent.sponsors import load_us_csv
    assert infer_country("San Francisco, CA") == "US" and infer_country("Tokyo, Japan") == "JP"
    f = tmp_path / "us.csv"; f.write_text("CASE_NUMBER,EMPLOYER_NAME\n1,Acme Corporation\n2,Globex Inc.\n")
    reg = SponsorRegistry(); assert load_us_csv(reg, f) == 2
    j = J(company="Acme Corp", country="US", desc="roadmap sql")
    assert assess(j, reg)["sponsor_status"] == "registered"
    assert not assess(J(company="Zed", country="US", desc="must be a U.S. citizen"), reg)["keep"]
    assert assess(J(company="Zed", country="US", desc="we sponsor H-1B visas"), reg)["sponsor_status"] == "ad_signal"


def test_discover_uses_cache(con, monkeypatch):
    from jobagent import discover as d
    reg = SponsorRegistry(); reg.add("GB", ["Acme Limited", "Globex Ltd"])
    calls = []
    def fake(slug):
        calls.append(slug); return [J()] if slug == "acme" else []
    monkeypatch.setitem(d.FETCHERS, "greenhouse", fake)
    for k in d.PROBE_ORDER[1:]: monkeypatch.setitem(d.FETCHERS, k, lambda s: [])
    out = d.discover(con, reg, limit=10)
    assert out["found"] == 1 and ("greenhouse", "acme") in [b[:2] for b in d.known_boards(con)]
    n = len(calls); d.discover(con, reg, limit=10); assert len(calls) == n    # negatives cached


def test_vault_parallel_writes(tmp_path):
    from jobagent.auth import Vault
    a, b = Vault(tmp_path / "v.json"), Vault(tmp_path / "v.json")      # two stale in-memory copies, like two workers
    a.create("one.com", "x@y.z"); b.create("two.com", "x@y.z"); a.mark("one.com", verified=True)
    d = Vault(tmp_path / "v.json").data
    assert set(d) == {"one.com", "two.com"} and d["one.com"]["verified"] is True


LI_HTML = """<html><body><table><tr><td>
<a href="https://www.indeed.com/viewjob?jk=123456">Senior Product Manager</a><p>Acme GmbH · Berlin, Germany</p></td></tr>
<tr><td><a href="https://www.indeed.com/viewjob?jk=999&t=y">Technical Program Manager</a><p>Globex · Dublin, Ireland</p></td></tr>
<tr><td><a href="https://www.indeed.com/viewjob?jk=999&t=z">Technical Program Manager</a><p>Globex · Dublin, Ireland</p></td></tr>
<tr><td><a href="https://www.indeed.com/settings">Unsubscribe</a><a href="https://www.indeed.com/viewjob?jk=ab12">Product Owner</a><div>Initech - Austin, TX</div></td></tr></table></body></html>"""


def test_alert_email_parsing():
    from jobagent.sources.alerts import parse_alert_html
    jobs = parse_alert_html(LI_HTML, "indeed")
    got = {(j.title, j.company, j.country) for j in jobs}
    assert ("Senior Product Manager", "Acme GmbH", "DE") in got and ("Technical Program Manager", "Globex", "IE") in got
    assert len([j for j in jobs if j.company == "Globex"]) == 1            # deduped
    assert all(j.extra["aggregator"] for j in jobs) and not any("Unsubscribe" == j.title for j in jobs)


def test_personio_and_serp(monkeypatch):
    from jobagent import http
    from jobagent.sources import ats, serp
    xml = """<workzag-jobs><position><id>7</id><office>Berlin</office><name>Product Manager</name><createdAt>2026-01-01</createdAt>
    <jobDescriptions><jobDescription><name>Tasks</name><value>&lt;p&gt;roadmap sql&lt;/p&gt;</value></jobDescription></jobDescriptions></position></workzag-jobs>"""
    monkeypatch.setattr(http, "get", lambda url, **k: xml)
    j = ats.fetch_personio("acme")[0]
    assert j.title == "Product Manager" and "roadmap" in j.description and j.url.endswith("/job/7") and j.ats == "personio"
    assert ats.detect_ats("https://acme.jobs.personio.de/job/7") == ("personio", "acme")
    monkeypatch.setenv("SERPAPI_KEY", "k")
    monkeypatch.setattr(http, "get", lambda url, **k: {"jobs_results": [{"title": "PM", "company_name": "Acme", "location": "Tokyo, Japan",
        "description": "d", "job_id": "abc", "apply_options": [{"link": "https://www.indeed.com/viewjob?jk=2"}, {"link": "https://acme.com/careers/1"}]}]})
    s = serp.fetch_google_jobs("product manager", "JP", pages=1)[0]
    assert s.apply_url == "https://acme.com/careers/1" and s.extra["aggregator"] is False and s.country == "JP"


def test_thin_alert_job_gets_description_from_employer_board(con, monkeypatch):
    from jobagent import resolve as R, runner
    from jobagent.models import Job
    board = [Job(source="greenhouse", company="Acme", title="Senior Product Manager", location="Berlin, Germany", country="DE",
                 url="https://boards.greenhouse.io/acme/jobs/1", description="roadmap sql " * 40, ats="greenhouse", ats_token="acme")]
    monkeypatch.setitem(R.FETCHERS, "greenhouse", lambda s: board if s == "acme" else [])
    for k in R.PROBE_ORDER[1:]: monkeypatch.setitem(R.FETCHERS, k, lambda s: [])
    alert = Job(source="indeed_alert", company="Acme GmbH", title="Senior Product Manager", location="Berlin, Germany", country="DE",
                url="https://www.indeed.com/viewjob?jk=1", extra={"aggregator": True})
    hit = R.resolve(alert, cache={})
    assert hit and hit["ats"] == "greenhouse" and "roadmap" in hit["description"]


JOB_PAGE = """<html><head><script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting","title":"Senior Product Manager",
"description":"<p>roadmap sql visa sponsorship available</p>","datePosted":"2026-11-01","hiringOrganization":{"@type":"Organization","name":"Initech"},
"jobLocation":{"@type":"Place","address":{"addressLocality":"Amsterdam","addressCountry":"Netherlands"}},"url":"http://x/jobs/1"}</script></head><body>x</body></html>"""
LIST_PAGE = '<html><body><a href="/jobs/1">PM</a><a href="/about">About</a><a href="https://other.com/jobs/2">ext</a></body></html>'


def test_career_site_jsonld_and_robots(monkeypatch):
    from jobagent import http
    from jobagent.sources import careers
    careers._robots.clear()
    pages = {"https://c.example.com/robots.txt": "User-agent: *\nDisallow: /private\n", "https://c.example.com/careers": LIST_PAGE,
             "https://c.example.com/jobs/1": JOB_PAGE, "https://c.example.com/private/jobs/9": JOB_PAGE}
    monkeypatch.setattr(http, "get", lambda url, **k: pages.get(url))
    jobs = careers.fetch_career_site("https://c.example.com/careers")
    assert len(jobs) == 1 and jobs[0].company == "Initech" and jobs[0].country == "NL" and jobs[0].extra["direct"]
    assert not careers.allowed("https://c.example.com/private/jobs/9")


def test_company_site_priority(con, tmp_path, monkeypatch):
    from jobagent import runner
    monkeypatch.chdir(tmp_path)
    cfg = {"thresholds": {"apply_min_score": 7.0}, "limits": {"max_attempts": 3, "max_per_company_30d": 5}}
    con.execute("INSERT INTO jobs(id,company,title,score,status,ats,source,url) VALUES('a','A','PM',9.5,'scored','','indeed_alert','https://www.indeed.com/viewjob?jk=1')")
    con.execute("INSERT INTO jobs(id,company,title,score,status,ats,source,url) VALUES('b','B','PM',7.5,'scored','greenhouse','greenhouse','https://boards.greenhouse.io/b/jobs/1')")
    order = [r["id"] for r in runner.next_candidates(con, cfg, 10, set(), set())]
    assert order == ["b", "a"]


def test_pune_jobs():
    from jobagent.models import infer_country
    assert infer_country("Pune, Maharashtra") == "IN"
    a = assess(J(company="Nobody Inc", country="IN", desc="roadmap sql"), None)
    assert a["keep"] and a["sponsor_status"] == "not_needed"


def test_answers_domestic(con):
    prof = {**PROFILE, "home_country": "IN", "authorized_countries": ["India"]}
    b = AnswerBank(con, prof, None, use_llm=False)
    b.job_country = "IN"
    assert b.answer("Will you require visa sponsorship?", "select", ["Yes", "No"]).text == "No"
    assert b.answer("Are you legally authorized to work in India?", "select", ["Yes", "No"]).text == "Yes"
    b.job_country = "DE"
    assert b.answer("Will you require visa sponsorship?", "select", ["Yes", "No"]).text == "Yes"
    assert b.answer("Are you legally authorized to work in Germany?", "select", ["Yes", "No"]).text == "No"


def test_pune_threshold_and_exclusion(con, tmp_path, monkeypatch):
    from jobagent import runner
    monkeypatch.chdir(tmp_path)
    cfg = {"thresholds": {"apply_min_score": 7.0, "apply_min_score_in": 0.0}, "limits": {"max_attempts": 3, "max_per_company_30d": 5}}
    for i, (c, cc, sc) in enumerate([("A", "IN", 2.0), ("B", "GB", 2.0), ("C", "GB", 7.5)]):
        con.execute("INSERT INTO jobs(id,company,title,score,status,country) VALUES(?,?,?,?,'scored',?)", (f"b{i}", c, "PM", sc, cc))
    assert {r["id"] for r in runner.next_candidates(con, cfg, 10, set(), set())} == {"b0", "b2"}


def test_bundesagentur_v6_parsing(monkeypatch):
    from jobagent import http
    from jobagent.sources import boards
    item = {"stellenangebotsTitel": "Product Manager (m/w/d)", "firma": "KRAHN CHEMIE GmbH", "referenznummer": "10001-1003866364-S",
            "stellenlokationen": [{"adresse": {"ort": "Hamburg", "region": "HAMBURG", "land": "DEUTSCHLAND"}}],
            "datumErsteVeroeffentlichung": "2026-10-16", "alleBerufe": ["Produktmanager/in"], "hauptberuf": "Produktmanager/in"}
    monkeypatch.setattr(http, "get", lambda url, **k: {"ergebnisliste": [item], "maxErgebnisse": 1, "page": 1, "size": 50})
    j = boards.fetch_bundesagentur("product manager", max_pages=2)[0]
    assert (j.company, j.title, j.country) == ("KRAHN CHEMIE GmbH", "Product Manager (m/w/d)", "DE") and "Hamburg" in j.location
    assert j.extra["aggregator"] and j.url.endswith("10001-1003866364-S")


def test_board_must_belong_to_company():
    from jobagent.resolve import board_belongs, slug_candidates
    mk = lambda name: [J(company=name)]
    assert not board_belongs(mk("Deutsche"), "Deutsche Telekom AG", "deutsche")
    assert board_belongs(mk("Primegate"), "Primegate Consulting GmbH", "primegate")
    assert board_belongs(mk("Acme"), "Acme Ltd", "acme")
    assert not board_belongs(mk("Acme Rockets"), "Acme Bank", "acme")
    assert "deutsche" not in slug_candidates("Deutsche Telekom AG") and "primegate" in slug_candidates("Primegate Consulting GmbH")


RADIO_HTML = """<form>
<fieldset><legend>Which function best describes your background?</legend>
 <label><input type="radio" name="f" value="a"> Engineering Management</label><label><input type="radio" name="f" value="b"> Product Management</label></fieldset>
<ul><li class="application-question"><div class="application-label">Are you open to relocation?</div>
 <ul><li><label><input type="radio" name="r" value="y"> Yes</label></li><li><label><input type="radio" name="r" value="n"> No</label></li></ul></li></ul></form>"""


def test_radio_group_gets_real_question_text(con):
    from playwright.sync_api import sync_playwright
    from jobagent.apply import FIELD_JS, _group_radios
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(); pg.set_content(RADIO_HTML)
        fields = _group_radios(pg.evaluate(FIELD_JS)); b.close()
    labels = {f["groupLabel"]: f["options"] for f in fields}
    assert labels["Which function best describes your background?"] == ["Engineering Management", "Product Management"]
    assert labels["Are you open to relocation?"] == ["Yes", "No"]


def test_company_placeholder_substitution(con):
    b = AnswerBank(con, PROFILE, None, use_llm=False)
    b.remember("Why do you want to work at Acme?", "I like {company}.", "textarea", origin="user", company="Acme")
    assert b.answer("Why do you want to work at Globex?", "textarea", company="Globex").text == "I like Globex."



class _Meta:
    title, company, dates = "Lead Product Analyst", "Bank", "2021-2024"


class _FB:
    role_bullets = {"r": ["Led payments roadmap for 12 teams"]}
    role_meta = {"r": _Meta}
    education = ["MBA"]; certs = ["CSPO"]; skills = {"sql": "SQL"}; projects = ["Built a ledger"]
    all_numbers = {"12"}


def _mock_llm(monkeypatch, answers):
    import requests
    calls = []

    class R:
        status_code, text = 200, ""
        def __init__(s, a): s.a = a
        def raise_for_status(s): pass
        def json(s): return {"content": [{"type": "text", "text": '{"answer": %s}' % s.a}]}

    def post(*a, **k):
        calls.append(json.dumps(k["json"]))
        return R(answers.pop(0))
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    return calls


def _llm_bank(con):
    b = AnswerBank(con, {"full_name": "A B", "email": "a@x.com"}, _FB(), use_llm=True)
    b.job_desc, b.job_id = "We need payments roadmap experience", "j1"
    return b


def test_llm_draft_grounded_and_cached_per_job(con, monkeypatch):
    calls = _mock_llm(monkeypatch, ['"I led the payments roadmap across 12 teams."', '"Second job draft."'])
    b = _llm_bank(con)
    q = "Why do you want this role?"
    a = b.answer(q, "textarea", company="Acme", job_title="PM")
    assert a.origin == "llm" and "12 teams" in a.text and "payments roadmap" in calls[0] and '"disabled"' in calls[0]
    assert b.answer(q, "textarea", company="Acme", job_title="PM").text == a.text and len(calls) == 1
    b.job_id = "j2"
    assert b.answer(q, "textarea", company="Acme", job_title="PM").text == "Second job draft." and len(calls) == 2  # job-specific: redrafted
    _mock_llm(monkeypatch, ['"I have run SQL analyses for 12 teams."'])
    g = b.answer("Describe your SQL experience", "textarea", company="Acme", job_title="PM")
    b.job_id = "j3"
    assert b.answer("Describe your SQL experience", "textarea", company="Beta", job_title="PM").text == g.text   # generic: reused, no new call


def test_llm_rejects_invented_numbers_and_null(con, monkeypatch):
    _mock_llm(monkeypatch, ['"I grew revenue by 340%."', "null"])
    b = _llm_bank(con)
    assert b.answer("Describe your impact", "textarea").origin == "pending"
    assert b.answer("Anything else to add?", "textarea").origin == "pending"


def test_llm_option_must_be_verbatim_and_sensitive_skipped(con, monkeypatch):
    calls = _mock_llm(monkeypatch, ['"Intermediate"', '"Expert level"', '"Male"'])
    b = _llm_bank(con)
    assert b.answer("SQL proficiency", "select", ["Beginner", "Intermediate", "Advanced"]).text == "Intermediate"
    assert b.answer("Python proficiency", "select", ["Beginner", "Advanced"]).origin == "pending"   # not verbatim
    n = len(calls)
    assert b.answer("Gender", "text").origin == "pending" and len(calls) == n                        # never sent to the LLM


def test_notice_and_salary_rules(con):
    prof = {"notice_period": "Immediate", "current_salary": "30 LPA base + 3 LPA bonus", "median_salary": {"NL": "EUR 80,000"}}
    b = AnswerBank(con, prof, None, use_llm=False)
    assert b.answer("Notice period", "select", ["30 days", "Immediately", "60 days"]).text == "Immediately"
    assert b.answer("Current CTC", "text").text.startswith("30 LPA")
    b.job_country, b.job_desc = "GB", "Salary: £70,000 - £90,000 per year"
    assert b.answer("Expected salary", "text").text == "£80,000"
    b.job_country, b.job_desc = "NL", "no pay info"
    assert b.answer("Expected salary", "text").text == "EUR 80,000"
    b.job_country = "DE"
    assert b.answer("Expected salary", "text").text == "Negotiable"


@pytest.mark.skipif(not PDFS, reason="needs resume PDFs")
def test_tailor_loop_survives_stale_base_variant():
    fb = FactBank.from_pdfs(PDFS)
    r, s, notes = tailor_loop(J(), fb, "Resume (does-not-exist)", 9.0)
    assert r and any("re-picked" in n for n in notes)


@pytest.mark.skipif(not PDFS, reason="needs resume PDFs")
def test_rephrase_accepts_wording_rejects_new_facts(monkeypatch):
    import json, requests
    from jobagent.tailor import rephrase
    fb = FactBank.from_pdfs(PDFS)
    res = tailor(J(), fb, next(iter(fb.resumes)))
    r0 = res.roles[0].bullets
    good = r0[0].replace("stakeholders", "cross-functional stakeholders") if "stakeholders" in r0[0] else r0[0] + " "
    lines = {"summary": res.summary, "r0b0": good + " (aligned to roadmap prioritisation)" if False else good,
             "r0b1": r0[1] + " reducing cost by 73.4%", "r0b2": r0[2] + " using Snowflake and Kubernetes"} if len(r0) > 2 else {}
    if not lines:
        pytest.skip("not enough bullets")

    class R:
        status_code, text = 200, ""
        def raise_for_status(s): pass
        def json(s): return {"content": [{"text": json.dumps({"lines": lines})}]}
    monkeypatch.setattr(requests, "post", lambda *a, **k: R())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    out, notes = rephrase(J(), fb, res)
    got = out.roles[0].bullets
    assert got[1] == r0[1] and got[2] == r0[2]            # invented number / invented tools rejected
    assert not fb.validate(out)


def test_switzerland_supported():
    from jobagent.models import infer_country
    assert infer_country("Zürich") == "CH"
    reg = SponsorRegistry()
    assert assess(J(country="CH", company="Acme", desc="we offer visa sponsorship"), reg)["keep"]
    assert assess(J(country="CH", company="Nobody"), reg)["sponsor_status"] == "unknown"


def test_more_countries():
    from jobagent.models import infer_country
    for loc, cc in [("Madrid, Spain", "ES"), ("Lisboa", "PT"), ("Kraków", "PL"), ("Toronto, ON", "CA"), ("Singapore", "SG"), ("Dubai", "AE"), ("Oslo", "NO")]:
        assert infer_country(loc) == cc, loc
    assert not assess(J(country="ES", desc="Spanish fluent required, visa sponsorship"), SponsorRegistry())["keep"]
    assert assess(J(country="PT", desc="visa sponsorship and relocation provided"), SponsorRegistry())["keep"]


def test_title_exclusions_and_greenhouse_url():
    from jobagent.apply import canonical_url
    for t in ["(Stage) Assistant Project Manager Hackathons", "Junior Product Manager - Apprenticeship", "AI Co-Founder / Head of Product",
              "Recruiting Program Manager", "Compensation Program Manager"]:
        assert role_family(t) is None, t
    assert role_family("Junior Product Manager") == "pm"
    j = J(); j.ats, j.ats_token, j.apply_url = "greenhouse", "stripe", "https://stripe.com/jobs/search?gh_jid=7777"
    assert canonical_url(j) == ["https://job-boards.greenhouse.io/stripe/jobs/7777",
                                "https://boards.greenhouse.io/embed/job_app?for=stripe&token=7777"]   # Greenhouse's own form only


def test_yaml_export_handles_unicode_on_any_locale(con, tmp_path):
    b = AnswerBank(con, PROFILE, None, use_llm=False)
    b.answer("Please tick ✱ required", "text")
    p = tmp_path / "a.yaml"
    assert b.export_pending(p) >= 1
    assert "✱" in p.read_text(encoding="utf-8")


def test_middle_name_and_conflict_rules(con):
    b = AnswerBank(con, {**PROFILE, "middle_name": "Rivera"}, None, use_llm=False)
    assert b.answer("Middle Name").text == "Rivera"
    for q in ["Are you currently employed by a client, partner, or competitor of Addepar?*", "CONFLICT OF INTEREST*",
              "Have you previously worked at or consulted for GitLab?*", "Have you ever been employed by Anduril?"]:
        assert b.answer(q).text == "No", q
    assert b.answer("Conflict?", "radio", ["Yes", "No"]).origin in ("pending", "rule")


def test_office_location_picks_first_real_option(con):
    b = AnswerBank(con, PROFILE, None, use_llm=False)
    assert b.answer("Are you interested in working out of any of the following office locations?", "select", ["Select...", "Stockholm", "London"]).text == "Stockholm"


# ---- career-ops-inspired features ----
def test_reply_classification_and_matching():
    from jobagent.replies import classify, match_application
    assert classify("Next steps for your application", "We would like to schedule a call with you") == "interview"
    assert classify("Update on your application", "Unfortunately we will not be moving forward") == "rejected"
    assert classify("Thanks for applying", "We have received your application") == "acknowledged"
    assert classify("Your verification code", "123456 interview") == ""
    apps = [{"job_id": "1", "company": "Stripe, Inc.", "outcome": ""}, {"job_id": "2", "company": "Notion Labs", "outcome": ""}]
    assert match_application(apps, "recruiting@stripe.com", "Interview with Stripe", "")["job_id"] == "1"
    assert match_application(apps, "x@y.com", "Hello", "nothing relevant") is None


def test_stale_posting_age():
    from datetime import datetime, timedelta, timezone
    from jobagent.filter import posting_age_days
    old = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()
    assert 195 <= posting_age_days(old) <= 205
    assert posting_age_days("") is None and posting_age_days("not a date") is None
    assert posting_age_days("2020-01-01") > 1000


def test_ats_lint_flags_problems():
    from jobagent.factbank import Resume, Role
    from jobagent.tailor import ats_lint
    r = Resume(variant="v", name="A", contact="Pune", roles=[Role("t", "c", "2020", [])], summary="x ❖")
    w = " ".join(ats_lint(r))
    assert "email" in w and "phone" in w and "no bullets" in w and "unusual symbols" in w


def test_getro_parsing():
    from jobagent.sources.getro import extract_collection_id, parse_jobs
    html = '<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"network":{"id":"123"}}}}</script>'
    assert extract_collection_id(html) == "123" and extract_collection_id("<html></html>") is None
    jobs = parse_jobs({"results": {"jobs": [{"title": "Product Manager", "url": "https://boards.greenhouse.io/acme/jobs/5",
                                              "organization": {"name": "Acme"}, "locations": ["Berlin, Germany"], "created_at": 1700000000}]}}, "b2v")
    assert jobs[0].company == "Acme" and jobs[0].country == "DE" and jobs[0].ats == "greenhouse" and jobs[0].posted.startswith("2023")


def test_cover_letter_grounded(con, monkeypatch):
    import requests
    b = _llm_bank(con)
    b.job_desc, b.job_id = "We need a product manager to run payments roadmaps.", "j1"
    name = b.profile.get("full_name", "A B")
    good = ("Dear Hiring Team,\n\n" + "At Acme I led the payments roadmap and want to bring that experience to this role at Acme. " * 9 + f"\n\nSincerely,\n{name}")
    bad = good.replace("payments roadmap", "payments roadmap across 99 teams")
    seq = {"calls": iter([good, bad, bad])}

    class R:
        status_code, text = 200, ""
        def __init__(s, t): s.t = t
        def raise_for_status(s): pass
        def json(s): return {"content": [{"text": s.t}]}
    monkeypatch.setattr(requests, "post", lambda *a, **k: R(next(seq["calls"])))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    t1 = b.cover_letter("Acme", "PM")
    assert t1.startswith("Dear Hiring Team") and b.cover_origin == "llm"
    b.job_id = "j2"
    t2 = b.cover_letter("Acme", "PM")                    # invented number rejected twice -> fact-only template
    assert b.cover_origin == "template" and "99" not in t2 and t2.startswith("Dear Hiring Team") and t2.rstrip().endswith(name)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    b.job_id = "j3"
    assert b.cover_letter("Acme", "PM").startswith("Dear Hiring Team") and b.cover_origin == "template"


def test_ats_rules(tmp_path):
    from docx import Document
    from jobagent.ats_rules import check_docx
    d = Document()
    d.add_paragraph("Sam Rivera"); d.add_paragraph("a@b.com | +91 98765 43210")
    for h in ("Professional Summary", "Skills", "Professional Experience", "Education"):
        d.add_paragraph(h.upper()); d.add_paragraph("word " * 80)
    p = tmp_path / "ok.docx"; d.save(p)
    r = check_docx(p, name="Sam Rivera")
    assert not r["errors"], r
    d.add_table(rows=1, cols=2); p2 = tmp_path / "bad.docx"; d.save(p2)
    assert any("table" in e for e in check_docx(p2, name="Sam Rivera")["errors"])
    d2 = Document(); d2.add_paragraph("Sam"); p3 = tmp_path / "thin.docx"; d2.save(p3)
    e3 = check_docx(p3, name="Sam")["errors"]
    assert any("email" in e for e in e3) and any("heading" in e for e in e3)


def test_eu_boards_parsers():
    import json
    from jobagent.sources import eu_boards as E
    j, ps = E.parse_solidjobs({"pageSize": 2, "jobs": [
        {"title": "Product Manager", "url": "https://solid.jobs/offer/1/pm", "company": "Acme", "locations": ["Warszawa", "Remote"]},
        {"title": "", "url": "https://x", "company": "B"}]})
    assert len(j) == 1 and j[0].country == "PL" and j[0].extra["aggregator"] and ps == 2
    j = E.parse_justjoin({"data": [{"slug": "acme-pm-warszawa", "title": "PM", "companyName": "Acme", "workplaceType": "hybrid",
                                    "locations": [{"city": "Warszawa"}], "publishedAt": "2026-12-01T10:00:00Z"}, {"title": "no slug"}]})
    assert len(j) == 1 and j[0].url.endswith("acme-pm-warszawa") and j[0].posted.startswith("2026-12-01") and j[0].country == "PL"
    j = E.parse_nofluff({"postings": [
        {"title": "TPM", "name": "Acme", "url": "tpm-acme-krakow", "reference": "r1", "location": {"places": [{"city": "Kraków"}]}, "posted": 1764547200000},
        {"title": "TPM", "name": "Acme", "url": "aaa-tpm", "reference": "r1", "location": {"places": [{"city": "Gdańsk"}]}}]})
    assert len(j) == 1 and "aaa-tpm" in j[0].url
    nd = {"props": {"pageProps": {"totalCount": 1, "jobs": [{"id": "abc", "position": "PM", "city": "Warszawa", "remote": True, "company": {"name": "Acme"}}]}}}
    html = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(nd) + "</script>"
    j, raw, total = E.parse_bulldog(html)
    assert len(j) == 1 and raw == 1 and total == 1 and "Remote" in j[0].location
    card = ('<article class="SearchResultCard x" data-jobad-id="123" data-test-ad-title="Product Manager"><span translate="no">Acme s.r.o.</span>'
            '<li data-test="serp-locality">Praha</li></article> Našli jsme 1 nabídek')
    j, total = E.parse_jobscz(card)
    assert len(j) == 1 and j[0].url.endswith("/rpd/123/") and total == 1
    items = [{"advert": {"title": "PM", "workLocation": {"type": "FULL_REMOTE", "places": [{"city": "Brno"}]}}, "metadata": {"advertId": 9, "publishedAt": "2026-12-01T00:00:00Z"}, "company": {"publicName": "Acme"}}]
    chunk = json.dumps(['x', '{"totalItems":1,"currentPageItems":' + json.dumps(items) + '}'])
    total, got = E.extract_prace(f"self.__next_f.push({chunk})</script>")
    j = E.parse_prace(got)
    assert total == 1 and len(j) == 1 and j[0].location.startswith("Remote")


def test_more_boards_parsers():
    import json
    from jobagent.sources import eu_boards as E
    rss = ('<rss><channel><item><title><![CDATA[Product Manager @ Acme AG [100k CHF]]]></title><link>https://swissdevjobs.ch/jobs/x</link>'
           '<pubDate>Mon, 01 Dec 2026 10:00:00 +0000</pubDate></item></channel></rss>')
    j = E.parse_devrss(rss, "swissdevjobs.ch", "swissdevjobs.ch")
    assert len(j) == 1 and j[0].company == "Acme AG" and j[0].country == "CH" and j[0].title == "Product Manager"
    card = '<div class="PaidJob"><h4>Product Manager</h4></div>'
    jx = ('<rss><channel><item><title>Product Manager, Novo</title><link>https://www.jobindex.dk/jobannonce/1/x</link>'
          f'<description>{card.replace("<", "&lt;").replace(">", "&gt;")}</description></item></channel></rss>')
    j = E.parse_jobindex(jx)
    assert len(j) == 1 and j[0].company == "Novo" and j[0].country == "DK"
    it = ('<rss><channel><item><title>Product Owner</title><link>https://www.itjobs.pt/oferta/1/x?utm=1</link><description>'
          '&lt;b&gt;Empresa:&lt;/b&gt; Acme&lt;br&gt;Localidade: Lisboa&lt;br&gt;Modelo de trabalho: Remoto</description></item></channel></rss>')
    j = E.parse_itjobs(it)
    assert len(j) == 1 and j[0].company == "Acme" and "Remote" in j[0].location and j[0].country == "PT" and "utm" not in j[0].url
    j = E.parse_landing([{"title": "PM", "url": "https://landing.jobs/at/acme-co/pm", "locations": [{"city": "Lisbon", "country_code": "PT"}], "remote": True}])
    assert j[0].company == "Acme Co" and j[0].country == "PT"
    j = E.parse_vdab({"resultaten": [{"id": {"id": "abc"}, "vacaturefunctie": {"naam": "Product owner"}, "vacatureBedrijfsnaam": "Acme", "tewerkstellingsLocatieRegioOfAdres": "Gent"}]})
    assert j[0].country == "BE" and j[0].url.endswith("/abc")
    j = E.parse_thehub({"jobs": {"docs": [{"id": "1", "title": "PM", "company": {"name": "Acme"}, "location": {"locality": "Copenhagen", "country": "Denmark"}, "isRemote": True}]}})
    assert j[0].country == "DK" and "Remote" in j[0].location
    atom = ('<feed><entry><title>Product Manager</title><link rel="alternate" href="https://www.jobbank.gc.ca/jobsearch/jobposting/1"/>'
            '<summary>Employer: Acme&lt;br&gt;Location: Toronto (ON)</summary><updated>2026-12-01T00:00:00Z</updated></entry></feed>')
    j = E.parse_jobbank(atom)
    assert j[0].company == "Acme" and j[0].country == "CA"
    j = E.parse_mcf({"results": [{"title": "PM", "metadata": {"jobDetailsUrl": "https://www.mycareersfuture.gov.sg/job/x", "newPostingDate": "2026-12-01"},
                                  "hiringCompany": {"name": "Acme"}}]})
    assert j[0].country == "SG"
    j = E.parse_japandev({"data": [{"title": "PM", "company": {"name": "Acme KK", "slug": "acme"}, "slug": "pm-1", "location": "Tokyo"}]})
    assert j[0].country == "JP" and j[0].url.endswith("/acme/pm-1")
    flight = json.dumps('{"pages":[[{"id":"123e4567-e89b-12d3-a456-426614174000","title":"Product Manager","company":"Acme","locationLabel":"Zürich"}]]}')
    html = f'<script>self.__next_f.push([1,{flight}])</script>'
    j = E.parse_joinup(html)
    assert j[0].country == "CH" and j[0].url.endswith("426614174000")


def test_greenhouse_security_code_and_llm_text():
    from jobagent.auth import extract_code
    from jobagent.models import llm_text
    assert extract_code("Copy and paste this code into the security code field on your application: aB3dE9xZ  Thanks") == "aB3dE9xZ"
    assert extract_code("Your verification code is 482913") == "482913"
    assert llm_text({"content": [{"type": "thinking", "thinking": "x"}, {"type": "text", "text": "hello"}]}) == "hello"


def test_exclude_principal_staff_director():
    from jobagent.filter import role_family
    for t in ("Principal Product Manager - Audio", "Staff Technical Program Manager", "Director of Product", "Senior Director, Product", "Head of Product", "VP Product"):
        assert role_family(t) is None, t
    assert role_family("Senior Product Manager") == "pm"
    assert role_family("Technical Program Manager") == "tpm"


def test_checkbox_groups_use_question_heading():
    from jobagent.apply import _group_radios
    f = [{"idx": i, "type": "checkbox", "tag": "input", "label": o, "name": f"cb{i}", "required": False, "options": [], "value": "",
          "checked": False, "groupLabel": "Have you worked at Spotify before?"} for i, o in enumerate(["No", "Yes - Intern", "Yes - Full Time Employment"])]
    f.append({"idx": 9, "type": "checkbox", "tag": "input", "label": "I agree to the privacy policy *", "name": "agree", "required": True,
              "options": [], "value": "", "checked": False, "groupLabel": ""})
    g = _group_radios(f)
    grp = [x for x in g if x["type"] == "checkgroup"][0]
    assert grp["label"] == "Have you worked at Spotify before?" and grp["options"] == ["No", "Yes - Intern", "Yes - Full Time Employment"]
    assert any(x["type"] == "checkbox" and x["name"] == "agree" for x in g)


def test_office_attendance_and_yes_prefix(con):
    from jobagent.answers import AnswerBank, pick_option
    b = AnswerBank(con, {"work_mode": "Work from Office"}, None, use_llm=False)
    assert b.answer("Will you be able to attend our office in Vauxhall, 2-3 days per week?*", "radio", ["Yes", "No"], "C", "PM", "j").text == "Yes"
    assert b.answer("We work from our offices on Mondays, Tuesdays, and Thursdays (Anchor Days). Can you?", "radio", ["Yes", "No"], "N", "PM", "j").text == "Yes"
    assert pick_option(["Yes", "No"], "Yes - I am willing to relocate to London") == "Yes"


def test_clearance_roles_skipped():
    from jobagent.filter import assess
    from jobagent.models import Job
    j = Job(source="greenhouse", company="Anduril", title="Senior Technical Program Manager", location="Costa Mesa, CA", url="https://x",
            description="U.S. Person status is required as this position needs to access export controlled data.")
    j.country = "US"
    r = assess(j, None, {"anduril"})
    assert not r["keep"] and "clearance/citizenship" in r["reason"]


def test_stated_answers_need_no_ai(con, monkeypatch):
    from jobagent.answers import AnswerBank
    prof = {"current_company": "Acme Bank", "start_date": "Immediately", "consent_all": True, "closing_note": "Thanks.",
            "why_pm": "I'm drawn to {company} for {role}.", "why_program": "Programs at {company}.", "salary_expectations": {"EUR": 70000},
            "eeo": {"gender": "Male", "ethnicity": "Asian", "age": 30, "pronouns": "They/them"}}
    b = AnswerBank(con, prof, None, use_llm=False)
    b.job_country = "NL"
    assert b.answer("Why Anthropic?*", "textarea", [], "Anthropic", "Product Manager").text == "I'm drawn to Anthropic for Product Manager."
    assert b.answer("Lastly, Why Contoso?", "textarea", [], "Contoso", "Technical Program Manager").text == "Programs at Contoso."
    assert b.answer("Most Recent Employer*", "text").text == "Acme Bank"
    assert b.answer("What is your expected yearly salary?", "text").text == "70000"
    assert b.answer("Agreement to Arbitrate*", "select", ["I agree", "I do not agree"]).text == "I agree"
    assert b.answer("Race*", "select", ["Asian (Not Hispanic or Latino)", "White", "Decline"]).text.startswith("Asian")
    assert b.answer("What is your age?", "select", ["18-24", "25-34"]).text == "25-34"


def test_fit_check_caps_and_parsing(monkeypatch):
    from jobagent import fit as F
    j = J(desc="We need a senior product manager to own the roadmap for our payments platform. " * 10)
    replies = iter(['{"fit": 9, "role_type": "product_manager", "seniority": "match", "years_required": 5, "reason": "close"}',
                    '{"fit": 9, "role_type": "product_manager", "seniority": "above", "years_required": 12, "reason": "lead scope"}',
                    '{"fit": 8, "role_type": "other", "seniority": "match", "years_required": null, "reason": "engineering IC"}'])
    monkeypatch.setattr(F.llm, "call", lambda *a, **k: next(replies))
    assert F.fit_check(j, "facts")["fit"] == 9
    assert F.fit_check(j, "facts")["fit"] == 5
    assert F.fit_check(j, "facts")["fit"] == 4          # not a PM/program job
    assert F.fit_check(J(desc="short"), "facts")["fit"] == 0   # no description: never applied to blind


def test_title_scope_dec8():
    for t in ["Lead Product Manager, Landing Pages", "Product Lead, Payments", "Group Product Manager", "Legal Program Manager",
              "Senior Construction Project Manager", "Operational Excellence Engineer", "Chief of Staff", "Product Operations Manager"]:
        assert role_family(t) is None, t
    assert role_family("Senior Product Manager") == "pm" and role_family("Technical Program Manager, Inference") == "tpm"
    assert role_family("Associate Technical Program Manager", "IN") is None and role_family("Associate Technical Program Manager", "NL") == "tpm"


def test_forward_deployed_strategist_in_scope():
    assert role_family("Forward Deployed Strategist") == "fds" and role_family("Deployment Strategist") == "fds"
    assert role_family("Forward Deployed Engineer") is None and role_family("Lead Forward Deployed Strategist") is None


def test_db_moves_out_of_synced_folder(tmp_path, monkeypatch):
    import sqlite3
    from jobagent import db as DB
    od = tmp_path / "OneDrive" / "Projects" / "jobagent" / "data"
    od.mkdir(parents=True)
    old = od / "jobagent.db"
    c = DB.connect(str(tmp_path / "seed.db")); c.execute("INSERT INTO learned(key,value,updated) VALUES('k','v','t')"); c.commit(); c.close()
    sqlite3.connect(str(tmp_path / "seed.db")).backup(sqlite3.connect(str(old)))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    con = DB.connect(str(old))
    assert con.execute("SELECT value FROM learned WHERE key='k'").fetchone()[0] == "v"          # data carried over
    assert (tmp_path / "local" / "jobagent" / "jobagent.db").exists() and (od / "DATABASE_MOVED.txt").exists()
    con.execute("INSERT INTO learned(key,value,updated) VALUES('k2','v2','t')"); con.commit(); con.close()
    assert DB.connect(str(old)).execute("SELECT COUNT(*) FROM learned").fetchone()[0] == 2        # same local db on reopen


def test_go_runs_every_step_in_order(monkeypatch, tmp_path, capsys):
    from jobagent import cli
    calls = []
    import yaml
    cfg = yaml.safe_load(open("config.yaml")); cfg["profile"] = persona(); cfg["mode"] = "live"
    monkeypatch.setattr(cli, "cfg_load", lambda: cfg)
    fbp = tmp_path / "fb.json"; fbp.write_text("{}"); monkeypatch.setattr(cli, "FB_PATH", str(fbp))
    monkeypatch.setattr(cli, "cmd_fetch", lambda a, c, con: (calls.append("fetch"), (_ for _ in ()).throw(RuntimeError("board down"))))
    monkeypatch.setattr(cli, "cmd_run", lambda a, c, con: calls.append(("run", a.mode, a.workers)))
    monkeypatch.setattr(cli, "cmd_finish", lambda a, c, con: calls.append(("finish", a.limit)))
    real = db.connect
    monkeypatch.setattr(cli.db, "connect", lambda *a, **k: real(tmp_path / "g.db"))
    con = real(tmp_path / "g.db")
    con.execute("INSERT INTO jobs(id,title,status) VALUES('j','PM','blocked')")
    con.execute("INSERT INTO applications(job_id,state) VALUES('j','blocked')"); con.commit()
    cli.main(["go"])
    out = capsys.readouterr().out
    assert sorted(map(str, calls)) == sorted(map(str, ["fetch", ("run", "live", 8)]))
    assert "background fetch finished" in out
    assert "1 jobs put back in the queue" in out and "nothing needs you" in out and "5/5" in out


def test_go_dry_run_from_config_never_submits(monkeypatch, tmp_path, capsys):
    from jobagent import cli
    calls = []
    import yaml
    cfg = yaml.safe_load(open("config.yaml")); cfg["profile"] = persona(); cfg["mode"] = "dry-run"
    monkeypatch.setattr(cli, "cfg_load", lambda: cfg)
    fbp = tmp_path / "fb.json"; fbp.write_text("{}"); monkeypatch.setattr(cli, "FB_PATH", str(fbp))
    monkeypatch.setattr(cli, "cmd_fetch", lambda a, c, con: calls.append("fetch"))
    monkeypatch.setattr(cli, "cmd_run", lambda a, c, con: calls.append(("run", a.mode)))
    monkeypatch.setattr(cli, "cmd_finish", lambda a, c, con: calls.append("finish"))
    real = db.connect
    monkeypatch.setattr(cli.db, "connect", lambda *a, **k: real(tmp_path / "g.db"))
    cli.main(["go"])
    assert ("run", "dry-run") in calls and "finish" not in calls
    assert "DRY RUN" in capsys.readouterr().out


def test_negated_sponsorship_is_not_positive():
    from jobagent.filter import sponsor_signals
    assert sponsor_signals("Unfortunately we are unable to offer visa sponsorship for this role.") == ([], sponsor_signals("Unfortunately we are unable to offer visa sponsorship for this role.")[1])
    assert not sponsor_signals("We do not offer visa sponsorship")[0]
    assert sponsor_signals("Visa sponsorship is available for this role")[0] and not sponsor_signals("Visa sponsorship is available")[1]


def test_fetch_groups_run_in_parallel_and_all_land(monkeypatch, tmp_path):
    ""
    import threading, time as _tm
    from types import SimpleNamespace
    from jobagent import cli, discover
    from jobagent.models import Job
    from jobagent.sources import ats as A, boards as B, careers, eu_boards, getro, global_search
    for n in ("discover_seeds", "discover_registers", "discover_companies"):
        monkeypatch.setattr(discover, n, lambda *a, **k: {})
    monkeypatch.setattr(discover, "known_boards", lambda con: [])
    monkeypatch.setattr(discover, "learn_workday_boards", lambda con: 0)
    live, peak, lock = [0], [0], threading.Lock()

    def slow(name):
        def f(*a, **k):
            with lock:
                live[0] += 1; peak[0] = max(peak[0], live[0])
            _tm.sleep(0.3)
            with lock:
                live[0] -= 1
            return [Job(source=name, company=f"Co {name} {a}", title="Product Manager", location="Berlin", country="DE",
                        url=f"https://x/{name}/{a}", apply_url=f"https://x/{name}/{a}", description="d", posted="")]
        return f
    monkeypatch.setattr(A, "fetch_board", slow("board"))
    monkeypatch.setattr(B, "fetch_arbeitnow", slow("arbeitnow"))
    monkeypatch.setattr(B, "fetch_bundesagentur", slow("ba"))
    monkeypatch.setattr(B, "fetch_jobtech", slow("jt"))
    monkeypatch.setattr(careers, "fetch_career_site", slow("cs"))
    monkeypatch.setattr(getro, "fetch_getro", lambda *a, **k: [])
    monkeypatch.setattr(eu_boards, "fetch_eu_boards", lambda cfg: [])
    monkeypatch.setattr(eu_boards, "fetch_more_boards", lambda cfg: [])
    monkeypatch.setattr(global_search, "fetch_global_searches", lambda cfg: [])
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.setattr("jobagent.auth.Mailbox.configured", property(lambda self: False), raising=False)
    cfg = {"limits": {"fetch_threads": 8, "board_threads": 4, "linkedin": False}, "search_queries": ["product manager", "product owner"],
           "career_sites": ["a"], "boards": [{"ats": "greenhouse", "token": "t1"}, {"ats": "greenhouse", "token": "t2"}],
           "probe_leads": False, "register_probe_limit": 0, "max_posting_age_days": 30}
    con = db.connect(tmp_path / "f.db")
    cli.cmd_fetch(SimpleNamespace(), cfg, con)
    n = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    assert n == 1 + 2 + 1 + 2 * 2          # career site, 2 boards, arbeitnow (both calls give the same stub posting), (ba + jt) x 2 queries
    assert peak[0] >= 3                    # groups really ran at the same time
