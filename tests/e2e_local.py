""
import glob, json, os, shutil, sys, tempfile, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"): os.environ.pop(k, None)
os.environ["JOBAGENT_EMAIL"] = "test.agent@example.com"; os.environ["JOBAGENT_PASSWORD"] = "TestPw!123"
os.environ.pop("ANTHROPIC_API_KEY", None)
import yaml, requests
import mock_site
from jobagent import http, db, auth, cli, runner
from jobagent.factbank import FactBank

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
work = tempfile.mkdtemp(prefix="e2e_"); os.chdir(work); os.makedirs("data"); os.makedirs("queue")
shutil.copy(f"{root}/config.yaml", "config.yaml")
srv, port = mock_site.start()
PDFS = sorted(glob.glob("/mnt/user-data/uploads/*.pdf"))
fb = FactBank.from_pdfs(PDFS); fb.save("data/factbank.json")
terms = " ".join(sorted(fb.skills)[:60])
good = f"Visa sponsorship available. roadmap stakeholder management cross-functional agile {terms}"

def feed(host):
    return f"http://{host}:{port}/job/1"
GH = {"meta": {"name": "Acme"}, "jobs": [
  {"id": 1, "title": "Senior Product Manager", "location": {"name": "London, UK"}, "absolute_url": feed("localhost"), "content": good},
  {"id": 2, "title": "Technical Program Manager", "location": {"name": "Dublin, Ireland"}, "absolute_url": feed("127.0.0.2"), "content": good},
  {"id": 3, "title": "Product Manager", "location": {"name": "Berlin, Germany"}, "absolute_url": feed("127.0.0.3"), "content": good},
  {"id": 4, "title": "Program Manager", "location": {"name": "Amsterdam, Netherlands"}, "absolute_url": feed("127.0.0.4"), "content": good},
  {"id": 5, "title": "Account Executive", "location": {"name": "London, UK"}, "absolute_url": feed("localhost"), "content": good},
  {"id": 6, "title": "Product Manager", "location": {"name": "Paris, France"}, "absolute_url": feed("localhost"), "content": good},
  {"id": 7, "title": "Product Manager", "location": {"name": "Tokyo, Japan"}, "absolute_url": feed("localhost"), "content": "We do not offer visa sponsorship. " + good},
  {"id": 8, "title": "Product Owner", "location": {"name": "Stockholm, Sweden"}, "absolute_url": feed("localhost"), "content": "Visa sponsorship available. coffee"},
]}
GH_GLOBEX = {"meta": {"name": "Globex"}, "jobs": [{"id": 10, "title": "Product Operations Lead", "location": {"name": "Dublin, Ireland"},
  "absolute_url": feed("127.0.0.5"), "content": good}]}
real_get = http.get
def fake_get(url, **kw):
    if "boards-api.greenhouse.io/v1/boards/acme/" in url: return GH
    if "boards-api.greenhouse.io/v1/boards/globex/" in url: return GH_GLOBEX
    return None
http.get = fake_get

# mailbox: patch to read the code the mock site "emailed"
def wait_for(self, since, sender_hint="", timeout=120, poll=6):
    return {"code": requests.get(f"http://localhost:{port}/_otp").text, "link": None, "subject": "code"}
auth.Mailbox.wait_for = wait_for
auth.Mailbox.configured = property(lambda s: True)

cfg = yaml.safe_load(open("config.yaml"))
cfg["boards"] = [{"ats": "greenhouse", "token": "acme"}]; cfg["search_queries"] = []
cfg["limits"].update(workers=2, pace_seconds=0.1, daily_target=2000); cfg["thresholds"].update(apply_min_score=7.0, apply_min_score_in=7.0, fit_required=False)   # offline: keyword score stands in for the fit check
cfg["profile"].update(phone="+910000000000", linkedin="https://linkedin.com/in/test", years_experience="5")
con = db.connect()
ns = types.SimpleNamespace()
print("== fetch"); cli.cmd_fetch(ns, cfg, con)
from jobagent.sources.alerts import parse_alert_html
ALERT = """<table><tr><td><a href="https://www.indeed.com/viewjob?jk=a1">Senior Product Manager</a><p>Acme · London, United Kingdom</p></td></tr>
<tr><td><a href="https://www.indeed.com/viewjob?jk=g1">Product Operations Lead</a><p>Globex · Dublin, Ireland</p></td></tr>
<tr><td><a href="https://www.indeed.com/viewjob?jk=z1">Product Manager</a><p>Unknownco · Tokyo, Japan</p></td></tr></table>"""
alerts = parse_alert_html(ALERT, "indeed"); print("alert jobs parsed:", [(a.company, a.title) for a in alerts])
for a in alerts: db.upsert_job(con, a)
con.commit()
print("== run 1 (live)"); r1 = runner.run(cfg, mode="live", no_llm=True); print(r1)
print("== statuses"); [print(dict(r)) for r in con.execute("SELECT j.source, j.company, j.title, j.country, j.status, j.score, j.sponsor_status, a.state, a.attempts, substr(a.notes,1,110) n FROM jobs j LEFT JOIN applications a ON a.job_id=j.id ORDER BY j.title")]
pend = con.execute("SELECT question FROM pending_questions").fetchall(); print("pending:", [p[0] for p in pend])
print("== answer the pending question as the user, rerun")
from jobagent.answers import AnswerBank
bank = AnswerBank(con, cfg["profile"], None); n = bank.export_pending()
data = yaml.safe_load(open("queue/answers_needed.yaml"))
for d in data: d["answer"] = "I want to build platform products at scale."
yaml.safe_dump(data, open("queue/answers_needed.yaml", "w")); print("imported", bank.import_answers())
r2 = runner.run(cfg, mode="live", no_llm=True); print(r2)
print("== final"); [print(dict(r)) for r in con.execute("SELECT j.source, j.company, j.title, j.status, a.state, a.attempts, substr(a.notes,1,100) n FROM jobs j LEFT JOIN applications a ON a.job_id=j.id WHERE j.status NOT IN ('rejected') ORDER BY j.title")]
subs = mock_site.STATE["submissions"]
print("server received submissions:", [(s["host"], s["has_resume"]) for s in subs])
for s_ in subs: print(s_["host"], s_["fields"])
print("signups:", mock_site.STATE["signups"]); print("vault:", {k: {kk: (vv if kk != 'password' else '***') for kk, vv in v.items()} for k, v in json.load(open("data/vault.json")).items()})
print("workdir", work)
