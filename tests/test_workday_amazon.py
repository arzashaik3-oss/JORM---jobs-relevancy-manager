import sqlite3, json
from jobagent.sources import ats as A
from jobagent.sources import global_search as G


def test_detect_workday():
    assert A.detect_ats("https://philips.wd3.myworkdayjobs.com/en-US/jobs-and-careers/job/Amsterdam/Senior-PM_596309-1") == \
        ("workday", "philips/wd3/jobs-and-careers")
    assert A.detect_ats("https://clio.wd3.myworkdayjobs.com/ClioCareerSite") == ("workday", "clio/wd3/ClioCareerSite")
    assert A.detect_ats("https://philips.wd3.myworkdayjobs.com/wday/cxs/philips/x/jobs") is None


def test_fetch_workday(monkeypatch):
    posts = {"jobPostings": [
        {"title": "Senior Global Product Manager", "externalPath": "/job/Amsterdam/Senior-Global-Product-Manager_596309-1", "locationsText": "Amsterdam"},
        {"title": "Field Service Engineer", "externalPath": "/job/Best/FSE_1"},
        {"title": "Product Manager", "externalPath": "/job/Hyderabad/PM_2"}]}
    detail = {"/job/Amsterdam/Senior-Global-Product-Manager_596309-1": {"jobPostingInfo": {
        "title": "Senior Global Product Manager", "location": "Amsterdam", "country": {"descriptor": "Netherlands"},
        "jobDescription": "<p>Own the roadmap</p>", "externalUrl": "https://philips.wd3.myworkdayjobs.com/jobs-and-careers/job/x", "jobReqId": "596309"}},
        "/job/Hyderabad/PM_2": {"jobPostingInfo": {"title": "Product Manager", "location": "Hyderabad", "country": {"descriptor": "India"}, "jobDescription": "x"}}}
    calls = []
    monkeypatch.setattr(A.http, "post_json", lambda url, body, **k: (calls.append(body["searchText"]), posts if body["offset"] == 0 else {})[1])
    monkeypatch.setattr(A.http, "get", lambda url, **k: detail.get(url.split("/jobs-and-careers")[1]))
    jobs = A.fetch_board("workday", "philips/wd3/jobs-and-careers", "Philips")
    assert len(jobs) == 1
    j = jobs[0]
    assert (j.company, j.country, j.ats, j.description) == ("Philips", "NL", "workday", "Own the roadmap")
    assert j.apply_url.endswith("/job/x") and "product manager" in calls


def test_learn_workday_boards(tmp_path):
    from jobagent import db
    from jobagent.discover import learn_workday_boards, known_boards
    con = db.connect(str(tmp_path / "t.db"))
    con.execute("INSERT INTO jobs (id, source, company, title, url, apply_url, description, extra) VALUES "
                "('1','adzuna','Clio','PM','https://adzuna/x','https://clio.wd3.myworkdayjobs.com/en-US/ClioCareerSite/job/London/PM_1','', '{}')")
    con.commit()
    assert learn_workday_boards(con) == 1
    assert ("workday", "clio/wd3/ClioCareerSite", "Clio") in known_boards(con)
    assert learn_workday_boards(con) == 0


def test_amazon(monkeypatch):
    data = {"jobs": [
        {"title": "Sr. Product Manager - Technical, Alexa", "job_path": "/en/jobs/123/sr-pm", "country_code": "DEU", "normalized_location": "Berlin, Berlin, DEU",
         "description": "Own it", "basic_qualifications": "- 5+ years", "url_next_step": "https://account.amazon.jobs/jobs/123/apply", "id_icims": "123",
         "company_name": "Amazon Development Center Germany GmbH"},
        {"title": "Area Manager", "job_path": "/en/jobs/9/am", "country_code": "DEU"},
        {"title": "Product Manager", "job_path": "/en/jobs/7/pm", "country_code": "IND", "normalized_location": "Hyderabad, Telangana, IND", "id_icims": "7"}]}
    monkeypatch.setattr(G.http, "get", lambda url, params=None, **k: data if params["offset"] == 0 else {})
    jobs = G.fetch_amazon(["DE", "IN"], keywords=("product manager",))
    assert [(j.title, j.country, j.ats) for j in jobs] == [("Sr. Product Manager - Technical, Alexa", "DE", "amazon")]
    assert "5+ years" in jobs[0].description and jobs[0].apply_url.endswith("/apply")


def test_account_command(tmp_path, monkeypatch):
    import builtins, getpass, json
    from jobagent import cli
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "cfg_load", lambda: {"profile": {"email": "me@example.com"}})
    monkeypatch.setattr(builtins, "input", lambda *a: "")
    monkeypatch.setattr(getpass, "getpass", lambda *a: "s3cret-test")
    cli.main(["account", "amazon.jobs"])
    v = json.loads((tmp_path / "data" / "vault.json").read_text())
    assert v["amazon.jobs"]["email"] == "me@example.com" and v["amazon.jobs"]["password"] == "s3cret-test"


def test_workday_password(tmp_path, monkeypatch):
    from jobagent.auth import Vault, site_key
    monkeypatch.setenv("JOBAGENT_WORKDAY_PASSWORD", "wd-test-pw")
    monkeypatch.setenv("JOBAGENT_PASSWORD", "general-test-pw")
    v = Vault(tmp_path / "v.json")
    wd = site_key("https://philips.wd3.myworkdayjobs.com/jobs-and-careers/job/x/apply")
    assert wd == "philips.wd3.myworkdayjobs.com"
    assert v.create(wd, "me@example.com")["password"] == "wd-test-pw"
    assert v.create("greenhouse.io", "me@example.com")["password"] == "general-test-pw"


def test_workday_polite(monkeypatch):
    from jobagent import http
    assert http._pace_key("philips.wd3.myworkdayjobs.com") == http._pace_key("ing.wd3.myworkdayjobs.com") == "myworkdayjobs.com"
    h = http.workday_headers("https://ing.wd3.myworkdayjobs.com/wday/cxs/ing/ICSNLGEN/jobs")
    assert h["Origin"] == "https://ing.wd3.myworkdayjobs.com" and h["Referer"] == "https://ing.wd3.myworkdayjobs.com/ICSNLGEN"
    calls = []

    def refuse(url, body, **k):
        calls.append(url)
        raise http.RateLimited("429 Too Many Requests: x")
    monkeypatch.setattr(A.http, "post_json", refuse)
    monkeypatch.setattr(A, "_wd_refusals", {"n": 0, "pauses": 0})
    slept = []
    monkeypatch.setattr("time.sleep", lambda s: slept.append(s))
    for t in ("a/wd1/s", "b/wd1/s", "c/wd1/s", "d/wd1/s", "e/wd1/s", "f/wd1/s", "g/wd1/s", "h/wd1/s", "i/wd1/s", "j/wd1/s", "k/wd1/s"):
        assert A.fetch_board("workday", t, "X") == []

    assert len(calls) == 18 and slept.count(A.WD_PAUSE_S) == 2
