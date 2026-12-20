""
import os, sys, glob, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from jobagent.cli import load_env
load_env()
from jobagent import http
from jobagent.sources import ats, boards, careers

def t(name, fn):
    t0 = time.time()
    try:
        r = fn(); n = len(r) if hasattr(r, "__len__") else r
        sample = f"  e.g. {r[0].company} | {r[0].title} | {r[0].location} | country={r[0].country}" if r and hasattr(r[0], "title") else ""
        print(f"[{'OK ' if n else 'EMPTY'}] {name}: {n} ({time.time()-t0:.1f}s){sample}")
    except Exception as e:
        print(f"[FAIL] {name}: {type(e).__name__}: {str(e)[:140]}")

t("greenhouse stripe", lambda: ats.fetch_board("greenhouse", "stripe"))
t("lever (spotify)", lambda: ats.fetch_board("lever", "spotify"))
t("ashby (notion)", lambda: ats.fetch_board("ashby", "notion"))
t("smartrecruiters (Visa)", lambda: ats.fetch_board("smartrecruiters", "Visa"))
t("recruitee (bunq)", lambda: ats.fetch_board("recruitee", "bunq"))
t("workable (workable)", lambda: ats.fetch_board("workable", "workable"))
t("personio (personio)", lambda: ats.fetch_board("personio", "personio"))
t("arbeitnow (DE visa)", lambda: boards.fetch_arbeitnow(visa_only=True, max_pages=1))
t("bundesagentur (DE)", lambda: boards.fetch_bundesagentur("product manager", max_pages=1, size=10))
t("jobtech (SE)", lambda: boards.fetch_jobtech("product manager", limit=10, max_pages=1))
for var, fn in [("ADZUNA_APP_ID", lambda: boards.fetch_adzuna("product manager", "GB", pages=1)), ("REED_API_KEY", lambda: boards.fetch_reed("product manager", 10))]:
    t(var.split("_")[0].lower(), fn) if os.getenv(var) else print(f"[SKIP] {var} not set")
if os.getenv("SERPAPI_KEY"):
    from jobagent.sources.serp import fetch_google_jobs
    t("google jobs (serpapi)", lambda: fetch_google_jobs("product manager", "NL", pages=1))
else: print("[SKIP] SERPAPI_KEY not set")
t("career site JSON-LD (set CAREER_URL)", lambda: careers.fetch_career_site(os.environ["CAREER_URL"], 8)) if os.getenv("CAREER_URL") else print("[SKIP] CAREER_URL not set (any company careers page)")
print("\n-- local setup")
print("sponsor files:", [os.path.basename(p) for p in glob.glob("data/sponsors/*") if not p.endswith(".gitkeep")] or "NONE (uk.csv nl.html dk.html ie.xlsx us.csv)")
print("resume PDFs for init:", len(glob.glob("resumes/*.pdf")), "(put them in ./resumes)")
for v in ("JOBAGENT_EMAIL", "JOBAGENT_PASSWORD", "JOBAGENT_IMAP_PASSWORD", "ANTHROPIC_API_KEY"):
    print(f"{v}: {'set' if os.getenv(v) else 'MISSING'}")
if os.getenv("JOBAGENT_IMAP_PASSWORD"):
    import imaplib
    try:
        m = imaplib.IMAP4_SSL("imap.gmail.com"); m.login(os.environ["JOBAGENT_EMAIL"], os.environ["JOBAGENT_IMAP_PASSWORD"]); m.logout(); print("gmail IMAP login: OK")
    except Exception as e: print("gmail IMAP login: FAIL", str(e)[:100])
try:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p: p.chromium.launch().close()
    print("playwright chromium: OK")
except Exception as e: print("playwright chromium: FAIL", str(e)[:100], "-> run: playwright install chromium")
