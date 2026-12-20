from jobagent.runner import role_key


def test_role_key_ignores_location():
    assert role_key("Senior Product Manager - Self service cloud (Remote, Spain)") == role_key("Senior Product Manager - Self service cloud")
    assert role_key("Product Manager (f/m/d) Berlin") == role_key("Product Manager")


import glob, json, re
from tests.persona import persona
import pytest
from jobagent.factbank import FactBank
from jobagent.models import Job
from jobagent.tailor import select_evidence, tailor
from jobagent.score import best_variant

PDFS = sorted(glob.glob("/mnt/user-data/uploads/*.pdf"))


@pytest.mark.skipif(not PDFS, reason="resume PDFs not present")
def test_select_evidence_only_reorders_true_bullets(monkeypatch):
    fb = FactBank.from_pdfs(PDFS)
    job = Job(source="greenhouse", company="Acme", title="Senior Product Manager, Data Platform", country="NL",
              description="Own the roadmap for our data platform. Must have experience with personalisation, experimentation and stakeholders.")
    v, _ = best_variant(job, fb, {})
    res = tailor(job, fb, v, {})
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    from jobagent import llm

    def fake(prompt, **kw):
        cands = json.loads(prompt.split("BULLETS:\n", 1)[1])
        need = json.loads(re.search(r"NUMBER TO PICK PER ROLE: (\{.*?\})", prompt).group(1))
        picks = {}
        for r, n in need.items():
            ids = [i for i in cands if i.startswith(r + "b")]
            picks[r] = (["r9b9"] + list(reversed(ids)))[: n + 1]       # an invented id is ignored
        return json.dumps({"picks": picks})
    monkeypatch.setattr(llm, "call", fake)
    out, notes = select_evidence(job, fb, res)
    assert notes and not fb.validate(out)
    for r0, r1 in zip(res.roles, out.roles):
        assert len(r0.bullets) == len(r1.bullets)
    all_true = {b for bl in fb.role_bullets.values() for b in bl}
    assert all(b in all_true for r in out.roles for b in r.bullets)


def test_live_log_tees_output(tmp_path, capsys):
    import sys
    from jobagent import cli
    old = sys.stdout, sys.stderr
    try:
        cli._live_log(str(tmp_path / "live.log"))
        print("hello run")
        sys.stdout.flush()
    finally:
        sys.stdout, sys.stderr = old
    assert "hello run" in (tmp_path / "live.log").read_text(encoding="utf-8")


def test_paused_service_does_not_use_up_tries(monkeypatch):
    from jobagent import discover, http
    monkeypatch.setattr(http, "online", lambda: True)
    monkeypatch.setattr(discover, "_ats_strikes", {a: 5 for a in discover.PROBE_ORDER})
    monkeypatch.setattr(discover, "_ats_paused", {a: __import__("time").time() for a in discover.PROBE_ORDER})
    assert discover._probe_company("Acme GmbH", {}, {}) == "wait"


def test_dec12_short_labels(tmp_path):
    import yaml
    from jobagent import db
    con = db.connect(str(tmp_path / 't.db'))
    from jobagent.answers import AnswerBank
    prof = persona()
    b = AnswerBank(con, prof, None, use_llm=False)
    assert b.answer("First*").text == "Sam"
    assert b.answer("Title*").text == prof["current_title"]
    assert b.answer("Company name*").text == prof["current_company"]
    assert "Pune" in b.answer("Address").text
    assert b.answer("Password*").text == "" and b.answer("Verify New Password*").text == ""
    tz = ["UTC-8: Pacific Time (US West Coast)", "UTC+5:30: India", "UTC+1: Central Europe"]
    assert b.answer("What is your time zone?*", "select", tz).text == "UTC+5:30: India"
    assert b.answer("Where are you currently located?", "select", ["United States", "India", "Spain"]).text == "India"
    assert b.answer("Are you considered a business entity? *", "select", ["Yes", "No"]).text == "No"
    q = ("Do you currently reside in the Netherlands? We only accept applications from people who are already living in the Netherlands.")
    assert b.answer(q, "radio", ["Yes", "No"]).text == "No"
    assert b.answer("Quel est la durée de votre préavis ? (ou date de démarrage possible)").text == "Immédiatement"
    assert b.answer("Country Phone Code*", "select", ["United Kingdom (+44)", "India (+91)"]).text == "India (+91)"


def test_gender_male_matches_man():
    from jobagent.answers import pick_option
    assert pick_option(["Man", "Woman", "Non-binary", "I don't wish to answer"], "Male") == "Man"
    assert pick_option(["Woman", "Man"], "Female") == "Woman"


def test_dec12_more(tmp_path):
    import yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    con = db.connect(str(tmp_path / "t.db"))
    b = AnswerBank(con, persona(), None, use_llm=False)
    assert b.answer("Parental Status*", "select", ["Partnered Parent/Legal Guardian", "Single Parent/Legal Guardian", "I don't wish to answer"]).text == "I don't wish to answer"
    assert b.answer("Education (Highest level achieved yourself)*", "select", ["PHD", "MA/MSc", "A-Level / B-Tech", "GCSE", "I don't wish to answer"]).text == "MA/MSc"
    assert b.answer("Are you comfortable working from our Eindhoven HQ at least 3 days per week?* Required", "radio", ["Yes", "No"]).text == "Yes"
    assert "Initech" in b.answer("Work history", "textarea").text
    assert b.answer("DPG Media verwerkt jouw persoonsgegevens in overeenstemming met het DPG Media privacybeleid", "checkbox").text


def test_dec12_stated_answers(tmp_path):
    import yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    con = db.connect(str(tmp_path / "t.db"))
    prof = persona()
    prof["salary_expectations"] = {"GBP": 62000, "EUR": 68000}
    b = AnswerBank(con, prof, None, use_llm=False)
    assert b.answer("Education (Highest level achieved by your parents/guardians)*", "select", ["PHD", "MA/MSc", "Degree"]).text == "MA/MSc"
    assert b.answer("Which type of work environment have you primarily been employed in?*", "select",
                    ["Digital agency", "Product development company", "Startup environment"]).text == "Startup environment"
    assert b.answer("Do you have reverse logistics/returns experience?* Required", "radio", ["Yes", "No"]).text == "Yes"
    con.execute("INSERT INTO answers(key, question, answer, origin) VALUES(?,?,?,?)",
                ("what are your salary expectations", "What are your salary expectations?", "Negotiable - open", "user")) if False else None
    b.job_country = "GB"
    assert b.answer("What are your salary expectations?").text == "62000"
    b.job_country = "SE"
    assert b.answer("What are your salary expectations?").text == "Negotiable"


def test_monthly_aed_from_annual_figure(tmp_path):
    import yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    con = db.connect(str(tmp_path / "t.db"))
    prof = persona(); prof["salary_expectations"] = {"AED": 360000}
    b = AnswerBank(con, prof, None, use_llm=False); b.job_country = "AE"
    assert b.answer("What is your expected monthly salary in AED?").text == "30000"


def test_dec12_round3(tmp_path):
    import yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    con = db.connect(str(tmp_path / "t.db"))
    b = AnswerBank(con, persona(), None, use_llm=False)
    assert b.answer("Are you currently residing within the European Union?*", "select", ["Yes", "No"]).text == "No"
    assert b.answer("Tell us who you are! Please select one. *", "radio",
                    ["I am an employee at Trustpilot.", "I am not an employee at Trustpilot."]).text == "I am not an employee at Trustpilot."
    a = b.answer("Spend 10 minutes in the Wikipedia app on Android or iOS. Name one screen you'd change.", "textarea")
    assert a.text == "" and a.origin == "pending"
    assert "Sam" in b.answer("Please type your full name to electronically sign this application*", "text").text


def test_required_empty_ignores_filled_react_select():
    from playwright.sync_api import sync_playwright
    from jobagent.apply import REQUIRED_EMPTY_JS
    html = """<div class="field"><label id="l1">Gender*</label><div class="select__container">
      <div class="select__control"><div class="select__value-container"><div class="select__single-value">Man</div>
      <div class="select__input-container"><input role="combobox" aria-labelledby="l1" aria-required="true" required value=""></div></div></div></div></div>
      <div class="field"><label id="l2">Race*</label><div class="select__container">
      <div class="select__control"><div class="select__value-container"><div class="select__placeholder">Select...</div>
      <div class="select__input-container"><input role="combobox" aria-labelledby="l2" aria-required="true" required value=""></div></div></div></div></div>"""
    with sync_playwright() as p:
        br = p.chromium.launch(); pg = br.new_page(); pg.set_content(html)
        out = pg.evaluate(REQUIRED_EMPTY_JS); br.close()
    assert out == ["Race*"], out


def test_communities_none(tmp_path):
    import yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    b = AnswerBank(db.connect(str(tmp_path / "t.db")), persona(), None, use_llm=False)
    opts = ["Person with disability", "Neurodiverse", "Veteran", "Parent", "Refugee or immigrant", "None of the above"]
    assert b.answer("Which of the following communities do you belong to? Please select all that apply.", "radio", opts).text == "None of the above"


def test_registers_interleaved_nl_first(tmp_path, monkeypatch):
    from jobagent import db, discover
    from jobagent.sponsors import SponsorRegistry
    reg = SponsorRegistry()
    reg.add("GB", [f"UK Tech {i} Ltd" for i in range(50)])
    reg.add("NL", [f"Dutch Software {i} B.V." for i in range(50)])
    seen = []
    monkeypatch.setattr(discover, "_probe_company", lambda original, boards, reasons=None: seen.append(original) or None)
    discover.discover(db.connect(str(tmp_path / "t.db")), reg, limit=9, workers=1)
    assert sum("Dutch" in x for x in seen) == 6 and sum("UK" in x for x in seen) == 3, seen


def test_nl_register_page_parses(tmp_path):
    from jobagent.sponsors import SponsorRegistry, load_nl_html
    p = tmp_path / "nl.html"
    p.write_text("<table><tr><th>Organisation</th><th>KvK number</th></tr><tr><td>3M Nederland B.V.</td><td>28020725</td></tr>"
                 "<tr><td>Adyen N.V.</td><td>34259528</td></tr></table>")
    r = SponsorRegistry()
    assert load_nl_html(r, p) == 2


def test_ie_workbook_parses(tmp_path):
    import openpyxl
    from jobagent.sponsors import SponsorRegistry, load_ie_xlsx
    wb = openpyxl.Workbook(); ws = wb.active
    for r in (["Employer Name", "Permits"], ["Stripe Payments Europe Limited", 40], ["Workhuman Limited", 12], ["Total", 52]):
        ws.append(r)
    p = tmp_path / "ie.xlsx"; wb.save(p)
    assert load_ie_xlsx(SponsorRegistry(), p) == 2


def test_internal_only_questions(tmp_path):
    import yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    b = AnswerBank(db.connect(str(tmp_path / "t.db")), persona(), None, use_llm=False)
    assert b.answer("(Internal applicants only) Have you spoken to your current manager about your application to this role?", "select", ["Yes", "No"]).text == "No"
    assert "external" in b.answer("(Internal applicants only) Please indicate the name of your manager:").text


def test_years_state_identify(tmp_path):
    import yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    b = AnswerBank(db.connect(str(tmp_path / "t.db")), persona(), None, use_llm=False)
    assert b.answer("Hvor mange års erfaring har du som produktleder?*", "radio", ["0-2 år", "3-5 år", "6-9 år", "10 år +"]).text == "3-5 år"
    assert b.answer("State*").text == "Maharashtra"
    assert b.answer("Which state or province do you currently live in?*", "select", ["California", "New York"]).text == ""
    assert b.answer("I identify as:*", "select", ["Woman", "Man", "Prefer not to say"]).text in ("Man", "Prefer not to say")


@pytest.mark.skipif(not PDFS, reason="resume PDFs not present")
def test_resume_pdf_one_page_in_template(tmp_path):
    import subprocess
    from jobagent.resume_pdf import write_pdf
    fb = FactBank.from_pdfs(PDFS)
    out = write_pdf(next(iter(fb.resumes.values())), tmp_path / "r.pdf")
    info = subprocess.run(["pdfinfo", str(out)], capture_output=True, text=True).stdout
    assert re.search(r"Pages:\s+1\b", info) and "A4" in info
    txt = subprocess.run(["pdftotext", str(out), "-"], capture_output=True, text=True).stdout
    assert "PROFESSIONAL EXPERIENCE" in txt and fb.name in txt


@pytest.mark.skipif(not PDFS, reason="resume PDFs not present")
def test_tailored_library_save_and_reuse(tmp_path):
    from jobagent import library
    fb = FactBank.from_pdfs(PDFS)
    job = Job(source="greenhouse", company="Adyen", title="Product Manager - Platform", country="NL",
              description="Own the roadmap for our seller onboarding platform. APIs, integrations, self-service, stakeholder management, SQL.")
    v, _ = best_variant(job, fb, {})
    res = tailor(job, fb, v, {})
    pdf = tmp_path / "x.pdf"; pdf.write_bytes(b"%PDF-1.4 test")
    p = library.save(res, job, 9.5, pdf, folder=tmp_path / "lib")
    assert p.exists() and (tmp_path / "lib" / (p.stem + ".pdf")).exists()
    hit = library.best(job, fb, {}, min_score=0.0, folder=tmp_path / "lib")
    assert hit and hit[0].roles[0].bullets == res.roles[0].bullets
    assert library.best(job, fb, {}, min_score=11.0, folder=tmp_path / "lib") is None


def test_discovery_moves_on_past_waiting_companies(tmp_path, monkeypatch):
    from jobagent import db, discover
    from jobagent.sponsors import SponsorRegistry
    reg = SponsorRegistry(); reg.add("NL", [f"Dutch Software {i} B.V." for i in range(20)])
    con = db.connect(str(tmp_path / "t.db"))
    seen = []
    monkeypatch.setattr(discover, "_probe_company", lambda original, boards, reasons=None: seen.append(original) or "wait")
    discover.discover(con, reg, limit=5, workers=1)
    first = list(seen); seen.clear()
    discover.discover(con, reg, limit=5, workers=1)
    assert not set(first) & set(seen)


def test_board_breaker_after_refusals(monkeypatch):
    from jobagent import http
    from jobagent.sources import ats as A
    calls = []
    def refuse(token):
        calls.append(token); raise http.RateLimited("429 Too Many Requests: apply.workable.com")
    monkeypatch.setitem(A.FETCHERS, "workable", refuse)
    monkeypatch.setattr(A, "_board_refusals", {})
    for i in range(10):
        try:
            A.fetch_board("workable", f"c{i}")
        except http.RateLimited:
            pass
    assert len(calls) == 6


def test_dec12_evening(tmp_path):
    import yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    b = AnswerBank(db.connect(str(tmp_path / "t.db")), persona(), None, use_llm=False)
    assert b.answer("Your Citizenship(s) (select all that apply)*", "select", ["Germany", "India", "Indonesia"]).text == "India"
    assert b.answer("Numéro de téléphone *").text.startswith("+91")
    assert b.answer("Teléfono* Obligatorio").text.startswith("+91")
    assert b.answer("Nom complet *").text != b.profile.get("last_name")
    assert b.answer("Do you require sponsorship based on your citizenship?", "radio", ["Yes", "No"]).text in ("Yes", "No")
