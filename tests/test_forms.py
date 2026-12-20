""
import json

import pytest

from jobagent.answers import AnswerBank, NO_ANSWER, _range_pick, display_company
from jobagent.db import connect


@pytest.fixture
def con(tmp_path):
    return connect(tmp_path / "t.db")


PROFILE = {"first_name": "Sam", "last_name": "Rivera", "full_name": "Sam Rivera", "location": "Pune, India", "country": "India",
           "home_country": "IN", "authorized_countries": ["India"], "needs_sponsorship": True, "willing_to_relocate": True,
           "work_mode": "Work from Office", "years_experience": "5", "current_company": "Acme Bank", "current_title": "Lead Product Analyst",
           "heard_about": "Company careers page", "consent_all": True, "start_date": "Immediately", "notice_period": "Immediate",
           "salary_expectations": {"EUR": 70000, "USD": 120000, "GBP": 75000}, "expected_ctc_india_lpa": 35, "address": {"city": "Pune", "state": "Maharashtra", "country": "India"},
           "languages": {"English": "proficient", "Dutch": "basic", "German": "basic"}, "shifts_ok": "Yes",
           "eeo": {"orientation": "Prefer not to say", "disability": "No"}}

# Greenhouse 'job-boards' form: a hidden phone-country list (role=option) is always in the DOM; each question is a

GH_HTML = """<form>
<div class="iti"><input id="iti-0__search-input" role="combobox" aria-controls="iti-0__country-listbox" aria-expanded="true" style="display:none">
<ul id="iti-0__country-listbox" class="iti__country-list" style="display:none">
  <li role="option">Afghanistan+93</li><li role="option">Norway+47</li><li role="option">India+91</li></ul></div>
<div class="field"><label id="q1-label" for="q1">Will you now or in the future require visa sponsorship?*</label>
 <div class="select__control"><input id="q1" class="select__input" role="combobox" aria-labelledby="q1-label" aria-required="true" value=""></div>
 <div class="select__single-value" id="q1-val"></div></div>
<script>
 const inp = document.getElementById('q1');
 inp.addEventListener('click', () => {
   if (document.getElementById('lb')) return;
   const lb = document.createElement('div'); lb.id = 'lb'; lb.setAttribute('role', 'listbox');
   for (const t of ['Yes', 'No']) { const o = document.createElement('div'); o.setAttribute('role', 'option'); o.className = 'select__option'; o.textContent = t;
     o.addEventListener('click', () => { document.getElementById('q1-val').textContent = t; inp.dataset.picked = t; lb.remove(); inp.setAttribute('aria-expanded', 'false'); inp.removeAttribute('aria-controls'); });
     lb.appendChild(o); }
   inp.parentElement.appendChild(lb); inp.setAttribute('aria-controls', 'lb'); inp.setAttribute('aria-expanded', 'true');
 });
 inp.addEventListener('input', () => { const lb = document.getElementById('lb'); if (!lb) return;
   for (const o of lb.children) o.style.display = o.textContent.toLowerCase().includes(inp.value.toLowerCase()) ? '' : 'none'; });
</script></form>"""

# Ashby: the Location label points at an id the input doesn't have; 'required' is only a class on the label;
# suggestions appear only after typing, asynchronously, and must be clicked.
ASHBY_HTML = """<form>
<div class="_fieldEntry_x"><label class="_heading_x _required_x ashby-application-form-question-title" for="_systemfield_location">Location</label>
 <div><input placeholder="Start typing..." role="combobox" aria-autocomplete="list" aria-expanded="false" id="" value=""></div></div>
<div class="_fieldEntry_y"><label class="_heading_y _required_y ashby-application-form-question-title" for="hear">How did you hear about 9fin?</label>
 <div><input id="hear" placeholder="Start typing..." role="combobox" aria-autocomplete="list" value=""></div></div>
<script>
 function wire(inp, source, isLoc) {
   inp.addEventListener('input', () => {
     const v = inp.value.toLowerCase(); const old = document.getElementById(inp.id + 'lb' + (isLoc ? 'L' : '')); if (old) old.remove();
     if (!v) return;
     setTimeout(() => {
       const lb = document.createElement('ul'); lb.id = inp.id + 'lb' + (isLoc ? 'L' : ''); lb.setAttribute('role', 'listbox');
       for (const t of source(v)) { const li = document.createElement('li'); li.setAttribute('role', 'option'); li.textContent = t;
         li.addEventListener('mousedown', () => { inp.value = t; inp.dataset.picked = t; lb.remove(); }); li.addEventListener('click', () => { inp.value = t; inp.dataset.picked = t; lb.remove(); }); lb.appendChild(li); }
       inp.parentElement.appendChild(lb); inp.setAttribute('aria-controls', lb.id);
     }, 700);
   });
 }
 const cities = ['Pune, Maharashtra, India', 'Mangalore, Victoria, Australia', 'Punalur, Kerala, India'];
 wire(document.querySelector('input[placeholder="Start typing..."]'), v => v.startsWith('pun') ? cities : [], true);
 const src = ['Recruitment agency', 'Flexa', 'Glassdoor', 'Internet search', 'Otta/Welcome to the Jungle', '9fin careers page', 'Other'];
 wire(document.getElementById('hear'), v => src.filter(s => s.toLowerCase().includes(v)), false);
</script></form>"""


class _Job:
    company, title, id, country, description, ats = "9fin", "Senior Product Manager", "j1", "GB", "", "ashby"


def _page(html):
    from playwright.sync_api import sync_playwright
    p = sync_playwright().start()
    b = p.chromium.launch()
    pg = b.new_page()
    pg.set_content(html)
    return p, b, pg


def test_greenhouse_dropdown_ignores_hidden_country_list(con):
    from jobagent.apply import fill_form
    p, b, pg = _page(GH_HTML)
    try:
        bank = AnswerBank(con, PROFILE, None, use_llm=False)
        rep = fill_form(pg, bank, _Job(), "r.pdf")
        assert pg.get_attribute("#q1", "data-picked") == "Yes", rep
        assert not rep["unanswered"], rep
        row = con.execute("SELECT options FROM pending_questions").fetchone()
        assert row is None or "Afghanistan" not in row["options"]
    finally:
        b.close(); p.stop()


def test_ashby_unlinked_location_and_typeahead_options(con):
    from jobagent.apply import FIELD_JS, fill_form
    p, b, pg = _page(ASHBY_HTML)
    try:
        f = {x["label"]: x for x in pg.evaluate(FIELD_JS)}
        assert f["Location"]["required"] and f["Location"]["combo"]          # used to be skipped as 'Start typing...'
        bank = AnswerBank(con, PROFILE, None, use_llm=False)
        rep = fill_form(pg, bank, _Job(), "r.pdf")
        assert pg.get_attribute('input[placeholder="Start typing..."] >> nth=0', "data-picked") == "Pune, Maharashtra, India", rep
        assert pg.get_attribute("#hear", "data-picked") == "9fin careers page", rep
        assert not rep["unanswered"], rep
    finally:
        b.close(); p.stop()


def test_fill_by_label_finds_unlinked_field(con):
    from jobagent.apply import _fill_by_label
    p, b, pg = _page(ASHBY_HTML)
    try:
        bank = AnswerBank(con, PROFILE, None, use_llm=False)
        rep = {"filled": []}
        assert _fill_by_label(pg, bank, _Job(), "Missing entry for required field: Location".split(": ")[1], rep)
        assert pg.get_attribute('input[placeholder="Start typing..."] >> nth=0', "data-picked") == "Pune, Maharashtra, India"
    finally:
        b.close(); p.stop()


# ---- one AI call per form ----
class _Meta:
    title, company, dates = "Lead Product Analyst", "Acme Bank", "2026-present"


class _FB:
    role_bullets = {"r": ["Led a 0-to-1 loyalty platform reaching 60% digital adoption"]}
    role_meta = {"r": _Meta}
    education = ["MBA, EIM"]; certs = []; skills = {"sql": "SQL", "jira": "Jira"}; projects = []
    all_numbers = {"60%", "0", "1"}


def test_one_ai_call_answers_every_open_question(con, monkeypatch):
    import requests
    calls = []

    class R:
        status_code, text = 200, ""
        def json(s):
            return {"content": [{"type": "text", "text": json.dumps({

                "Q1": "I led a 0-to-1 loyalty platform that reached 60% digital adoption.",
                "Q2": "I grew revenue 45% at Globex.",   # invented number -> rejected
                "Q3": None})}], "usage": {}}

    monkeypatch.setattr(requests, "post", lambda *a, **k: (calls.append(k["json"]), R())[1])
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    b = AnswerBank(con, PROFILE, _FB(), use_llm=True)
    b.job_desc, b.job_id = "Platform PM", "j9"
    b.start_form(); b.ai_allowed = False; b.batch_only = True
    qs = [("Describe a product you took from 0 to 1", "textarea", []),
          ("Which tool do you use for backlog management?", "radio", ["Jira", "Trello"]),
          ("Which of these tools have you used? Select all that apply", "radio", ["Jira", "Asana", "Monday"]),
          ("What revenue growth did you drive?", "text", []),
          ("What's your favourite junk food?", "text", [])]
    for q, t, o in qs:
        a = b.answer(q, t, o, "Acme", "PM", "j9")

        assert a.origin == ("rule" if o else "pending"), q
    assert b.prefetch_ai("Acme", "PM", "j9") >= 1 and len(calls) == 1          # ONE call for all open questions
    b.ai_allowed = True
    got = {q: b.answer(q, t, o, "Acme", "PM", "j9") for q, t, o in qs}
    assert "60%" in got[qs[0][0]].text and got[qs[1][0]].text == "Jira" and got[qs[2][0]].text == "Jira"
    assert got[qs[3][0]].origin == "pending" and got[qs[4][0]].origin == "pending"
    assert b.prefetch_ai("Acme", "PM", "j9") == 0 and len(calls) == 1          # nothing re-asked, including the 'no answer' ones
    assert con.execute("SELECT COUNT(*) FROM answers WHERE answer=?", (NO_ANSWER,)).fetchone()[0] == 2


@pytest.mark.parametrize("q,opts,country,want", [
    ("How did you hear about Anduril?*", ["LinkedIn", "Company Website", "Referral", "Other"], "US", "Company Website"),
    ("How did you hear about us?", [], "US", "Company careers page"),
    ("What is your current country of residence?*", ["United States", "India", "Germany"], "US", "India"),
    ("Do you require a visa to work in the Netherlands?*", ["Yes", "No"], "NL", "Yes"),
    ("Do you need DEPT® to take over your existing HSM visa?*", ["Yes", "No"], "NL", "No"),
    ("Are you authorized to work in the United States?", ["Yes, without sponsorship", "I will need visa sponsorship now or in the future"], "US",
     "I will need visa sponsorship now or in the future"),
    ("Will you require Elastic's sponsorship to continue or extend your work authorization status?*", ["Yes", "No"], "US", "Yes"),
    ("In the last 24 months, what job level did most of your regular customer sponsors hold?", ["Team leads or managers", "VPs or above"], "DE", None),
    ("Do you currently hold an active U.S. Security clearance? *", ["Yes", "No"], "US", "No"),
    ("Is your Notice period Less than 30 days?*", ["Yes", "No"], "IN", "Yes"),
    ("How many years have you worked in project, programme or PMO roles?", ["Under 3", "3 to 4", "4 to 7", "Over 7"], "US", "4 to 7"),
    ("Do you have a minimum of 4 years of product management experience?", ["Yes", "No"], "US", "Yes"),
    ("Do you have 10+ years of Product Management experience?", ["Yes", "No"], "NL", "No"),
    ("Do you speak fluent French?*", ["Yes", "No"], "FR", "No"),
    ("What is your level of English proficiency?", ["A1: Beginner", "B2: Upper Intermediate", "C1: Advanced", "C2: Proficient (Native/Bilingual)"], "DE",
     "C1: Advanced"),
    ("What is your current level of proficiency in German? *", ["A1", "A2", "B1", "B2", "C1", "C2"], "DE", "A1"),
    ("Are you comfortable working in both French and English with local and international partners?",
     ["Yes, I can work both in French and in English", "No, I am not comfortable working in either French or English"], "FR", None),
    ("Are you proficient with Claude Code or database query languages? If yes, please specify.*", [], "US", None),
    ("Do you have a connection to anyone at Perk?", ["No, I don't know anyone at Perk", "Yes — Friend"], "US", "No, I don't know anyone at Perk"),
    ("Do you currently possess a PMP or an equivalent certification?*", ["Yes", "No"], "US", "No"),
    ("Are you currently subject to any non-compete or non-solicitation agreement that would impact your ability to work at Airbnb?", ["Yes", "No"], "US", "No"),
    ("Are you based in Munich or the surrounding area, or willing to relocate?*", ["Yes", "No"], "DE", "Yes"),
    ("This position requires a bachelor’s degree in Mechanical Engineering. Please confirm whether you hold a degree in that field.*", ["Yes", "No"], "IN", "No"),
    ("Please help us with your expected CTC", ["20-30 LPA INR", "30-40 LPA INR", "40-50 LPA INR", "50+ LPA INR"], "IN", "30-40 LPA INR"),
    ("What is your annual salary expectation? (Please provide a number or range)*", [], "NO", "Negotiable"),
    ("What are your salary expectations in Euro annual gross?", [], "", "70000"),
    ("This is a night shift role (9.30 PM to 5.30 AM), are you fine with this?*", ["Yes", "No"], "IN", "Yes"),
    ("Hybrid working commitment", ["3+ days per week in the office", "2 days per week in the office", "Fully remote"], "NL", "3+ days per week in the office"),
    ("question_69356382", ["Please Select", "I have never been employed by Rubrik or contracted to provide services to Rubrik"], "IN",
     "I have never been employed by Rubrik or contracted to provide services to Rubrik"),
    ("If 'other', please state below how you came across 9fin.", [], "GB", "N/A"),
    ("If you'd like to, please spell out your name how it's pronounced", [], "GB", None),
    ("Have you ever relinquished, abandoned, or lost citizenship?", ["Yes", "No"], "JP", "No"),
    ("Do you identify as a member of the LGBTIQ+ community?", ["Yes", "No", "Prefer not to say"], "NL", None),
])
def test_screening_rules(con, q, opts, country, want):
    b = AnswerBank(con, PROFILE, None, use_llm=False)
    b.job_country = country
    a = b.answer(q, "select" if opts else "text", opts, "Acme", "Senior Product Manager", "j1")
    if want is None:
        assert a.origin == "pending", (q, a)
    else:
        assert a.text == want, (q, a)


def test_range_pick_and_company_names():
    assert _range_pick(["Less than 2 years", "2 to 4 years", "4 to 6 years"], 5) == "4 to 6 years"
    assert _range_pick(["€50k - €70k", "€70k - €90k"], 70000) == "€70k - €90k"
    assert display_company("Clearscoretechnologylimited", "Why do you want to work for ClearScore?") == "ClearScore"
    assert display_company("Andurilindustries") == "Anduril"


def test_address_conviction_diversity(con):
    prof = {**PROFILE, "address": {"line1": "Pune", "city": "Pune", "state": "Maharashtra", "postal_code": "411001", "country": "India"},
            "criminal_convictions": "No", "diversity_default": "Prefer not to say"}
    b = AnswerBank(con, prof, None, use_llm=False)
    b.job_country = "IN"
    assert b.answer("Postal/Zip Code*").text == "411001" and b.answer("Province/State*").text == "Maharashtra"
    assert b.answer("Please state the name of your referrer, if any").text != "Maharashtra"
    assert b.answer("Do you have any unspent Criminal Convictions?*").text == "No"
    assert b.answer("What is your religion or belief?").text == "Prefer not to say"
    b.field_required = False
    assert b.answer("Address Line 2 (Optional)").origin == "pending"


@pytest.mark.parametrize("q,t,opts,want", [
    ("Do you have experience with MEDDIC?*", "select", ["Yes", "No"], "No"),                       # unknown experience: honest No
    ("Are you comfortable travelling 50% of the time?*", "select", ["Yes", "No"], "Yes"),         # willingness: Yes
    ("Are you comfortable working in both French and English?", "radio",
     ["Yes, I can work both in French and in English", "No, I am not comfortable working in either French or English"],
     "No, I am not comfortable working in either French or English"),                              # never claim French
    ("Which communities do you belong to?", "radio", ["Veteran", "Parent", "I prefer not to answer"], "I prefer not to answer"),
    ("Tick all options relevant to the main location of your work contract", "radio",
     ["I can be based in the UK and do not need visa support", "I want to be based in the UK but will need visa support"],
     "I want to be based in the UK but will need visa support"),
    ("Twitter URL*", "text", [], "N/A"),
    ("Describe a time you turned around a failing launch*", "textarea", [], "I'd be glad to go into this in detail during an interview. As context, the work I'm proudest of: Led a 0-to-1 platform."),
])
def test_final_pass_never_leaves_required_questions(con, q, t, opts, want):
    b = AnswerBank(con, {**PROFILE, "top_achievement": "Led a 0-to-1 platform."}, None, use_llm=False)
    b.job_country, b.final_pass, b.field_required = "GB", True, True
    a = b.answer(q, t, opts, "Acme", "PM", "j1")
    assert a.text == want, (q, a)


def test_final_pass_off_still_reports_pending(con):
    b = AnswerBank(con, PROFILE, None, use_llm=False)
    assert b.answer("Do you have experience with MEDDIC?*", "select", ["Yes", "No"]).origin == "pending"


def test_photo_field_gets_photo_not_resume(con, tmp_path, monkeypatch):
    from jobagent.apply import fill_form
    (tmp_path / "resumes").mkdir()
    (tmp_path / "resumes" / "profile_photo.jpg").write_bytes(b"\xff\xd8\xff\xe0jpg")
    res = tmp_path / "Sam_Rivera_Acme.pdf"; res.write_bytes(b"%PDF-1.4")
    monkeypatch.chdir(tmp_path)
    html = """<form><div class="field"><label for="cv">Resume*</label><input id="cv" name="candidate.cv" type="file" required></div>
    <div class="field"><label for="ph">Photo*</label><input id="ph" name="candidate.photo" type="file" required></div></form>"""
    p, b, pg = _page(html)
    try:
        rep = fill_form(pg, AnswerBank(con, PROFILE, None, use_llm=False), _Job(), str(res))
        names = {f["q"]: f["a"] for f in rep["filled"]}
        assert names["Photo*"] == "profile_photo.jpg" and names["Resume*"] == res.name, rep
        assert pg.evaluate("document.getElementById('ph').files[0].name") == "profile_photo.jpg"
        assert pg.evaluate("document.getElementById('cv').files[0].name") == res.name
    finally:
        b.close(); p.stop()


# the chosen value sits in a sibling div. The old check looked in 'select__input-container' and called every filled dropdown empty.
GH_FILLED = """<form>
<div class="select-shell remix-css-b62m3t-container"><label id="q1-label">Do you require visa sponsorship?*</label>
 <div class="select__control"><div class="select__value-container select__value-container--has-value">
  <div class="select__single-value">Yes</div>
  <div class="select__input-container"><input id="q1" role="combobox" class="select__input" aria-labelledby="q1-label" aria-required="true" value=""></div>
 </div></div></div>
<div class="select-shell remix-css-b62m3t-container"><label id="q2-label">Country*</label>
 <div class="select__control"><div class="select__value-container">
  <div class="select__placeholder">Select...</div>
  <div class="select__input-container"><input id="q2" role="combobox" class="select__input" aria-labelledby="q2-label" aria-required="true" value=""></div>
 </div></div>
 <input required tabindex="-1" aria-hidden="true" class="remix-css-requiredInput" value="" style="opacity:0;height:2px;width:50px"></div>
</form>"""


def test_missing_check_sees_filled_react_select():
    from jobagent.apply import MISSING_JS
    p, b, pg = _page(GH_FILLED)
    try:
        assert pg.evaluate(MISSING_JS) == ["Country*"]      # filled one is not missing; hidden helper input is ignored
    finally:
        b.close(); p.stop()


def test_option_matching_never_picks_a_lookalike():
    from jobagent.apply import _best_option
    assert _best_option(["British Indian Ocean Territory +246", "India +91", "Indonesia +62"], "India") == 1
    assert _best_option(["Asian (Not Hispanic or Latino)", "White (Not Hispanic or Latino)"], "Asian") == 0
    assert _best_option(["I acknowledge", "I do not acknowledge"], "Yes") == 0
    assert _best_option(["Pune, Maharashtra, India", "Mangaluru, Maharashtra, India"], "Pune, India", "Pune") == 0
    assert _best_option(["Indian Institute of Technology Delhi", "Other"], "Example Institute of Management") is None


def test_education_rules(con):
    prof = {**PROFILE, "education": {"school": "Example Institute of Management", "degree": "Master of Business Administration (MBA)",
                                     "discipline": "Business Administration", "start": "2024-03", "end": "2025-04"}}
    b = AnswerBank(con, prof, None, use_llm=False)
    assert b.answer("Degree*", "select", ["Bachelor's Degree", "Master of Business Administration (M.B.A.)", "Master's Degree"]).text.startswith("Master of Business")
    assert b.answer("Start date year*").text == "2024" and b.answer("End date month*").text == "April"
    assert b.answer("School*", "select", ["Harvard University", "Other"]).text == "Other"


PROFILE2 = {**PROFILE, "years_experience": "5", "sql_level": "Advanced", "tech_fluency": "Shipped production code",
            "ai_product_level": "I have owned an LLM-powered feature end to end", "third_party_apis": "Yes",
            "product_types": ["B2B", "SaaS", "Consumer", "B2C", "Payments", "Fintech", "Marketplace"],
            "people_management": "I have line-managed 2 direct reports.", "top_achievement": "I led a 0-to-1 loyalty platform.",
            "ai_usage": "I use an AI assistant daily, and a no-code tool to prototype ideas.", "eeo": {"ethnicity": "Asian|South Asian|Indian"}}


@pytest.mark.parametrize("q,opts,want", [
    ("Do you have professional experience partnering with Software Engineering teams? *", ["Yes", "No"], "Yes"),
    ("Do you have 5 or greater years of experience?*", ["Yes", "No"], "Yes"),
    ("Do you have 10+ years of Product Management experience, with a significant portion dedicated to AI-enabled products?*", ["Yes", "No"], "No"),
    ("Have you worked on products leveraging AI/LLM technologies?", ["No experience with AI/LLM products", "Some exposure (e.g., AI-powered features)",
     "Regular experience managing AI/LLM products", "Strong expertise in AI/LLM product development"], "Regular experience managing AI/LLM products"),
    ("What is your experience building 0-to-1 products?", ["No experience building products from scratch", "Limited experience contributing",
     "Have led the development of one or more 0-to-1 products"], "Have led the development of one or more 0-to-1 products"),
    ("Do you have hands-on experience owning end-to-end big data architectures in production, including ingestion and ML?*", ["Yes", "No"], None),
    ("Please identify your ethnicity.*", ["Hispanic or Latino", "Not Hispanic or Latino"], "Not Hispanic or Latino"),
    ("Heb je eerder in loondienst gewerkt voor RTL Nederland of DPG Media? *", ["Ja", "Nee"], "Nee"),
    ("Are you classified by the Singaporean Government as a:*", ["Singapore Citizen", "Foreigner with Dependant Pass",
     "Foreigner with no Singapore employment pass"], "Foreigner with no Singapore employment pass"),
    ("Do you currently have unrestricted work authorization in the United States?", ["Yes", "No"], "No"),
    ("Are you a third-country national?", ["Yes", "No"], "Yes"),
    ("Are you fluent in :", ["French", "English", "Both"], "English"),
    ("Do you have experience Managing Team?", ["Yes", "No"], "Yes"),
    ("Describe a product feature you've worked on that didn't perform as expected. How did you address it?", [], None),
])
def test_profile_aligned_answers(con, q, opts, want):
    b = AnswerBank(con, PROFILE2, None, use_llm=False)
    b.job_country = "US"
    a = b.answer(q, "select" if opts else "textarea", opts, "Acme", "Senior Product Manager", "j1")
    if want is None:
        assert a.origin in ("pending",) or a.text in ("No",), (q, a)     # never a false 'Yes' / never an address in a story field
        assert "411001" not in (a.text or "")
    else:
        assert a.text == want, (q, a)


def test_dec8_rules_for_no_decline_and_cant_confirm(con):
    b = AnswerBank(con, {**PROFILE, "diversity_yesno_default": "No"}, None, use_llm=False)
    b.final_pass = b.field_required = True
    assert b.answer("Do you consider yourself to be neurodivergent?", "radio", ["Yes", "No"]).text == "No"
    a = b.answer("Are you comfortable working in both French and English with partners?", "radio",
                 ["Yes, I can work both in French and in English", "No, I am not comfortable working in either French or English"])
    assert a.text.startswith("No")                                    # closest honest option, never a false Yes
    assert b.answer("Please select all the languages you speak fluently.*", "select", ["Arabic", "French", "German"]).origin == "pending"   # -> job skipped


def test_answering_never_holds_a_write_lock(tmp_path):
    ""
    import sqlite3
    path = tmp_path / "j.db"
    worker = connect(path)
    bank = AnswerBank(worker, PROFILE, None, use_llm=False)
    bank.field_required = True
    bank.answer("Do you have experience with MEDDIC?*", "select", ["Yes", "No"])        # recorded as pending
    bank.final_pass = True
    assert bank.answer("Do you have experience with MEDDIC?*", "select", ["Yes", "No"]).text == "No"   # answered -> removed
    main = sqlite3.connect(str(path), timeout=1)
    main.execute("INSERT INTO learned(key,value,updated) VALUES('x','y','z')"); main.commit()           # must not be locked
