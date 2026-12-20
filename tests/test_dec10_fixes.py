""
import os
import sys
import tempfile

import pytest

from jobagent.answers import AnswerBank
from jobagent.db import connect

sys.path.insert(0, os.path.dirname(__file__))
from test_forms import PROFILE  # noqa: E402


def bank(cc="GB", required=True):
    b = AnswerBank(connect(tempfile.mktemp()), PROFILE, None, use_llm=False)
    b.job_country, b.field_required = cc, required
    return b


@pytest.mark.parametrize("q", [
    "I am eligible to work in the US and do not require a work permit or visa sponsorship.",
    "I am eligible to work in the UK and do not require a work permit or visa sponsorship.",
    "I have the right to work in the UK and don't need sponsorship",
    "Are you eligible to work in the UK without visa sponsorship?",
    "Do you have the right to work in this job location without sponsorship?",
    "I will not now or in the future require sponsorship for employment visa status",
])
def test_no_sponsorship_statements_are_false_for_you(q):
    assert bank("GB").answer(q, "radio", ["YES", "NO"], "Acme", "PM").text == "NO"


def test_same_statement_true_in_india():
    assert bank("IN").answer("I am eligible to work in India and do not require visa sponsorship.", "radio", ["Yes", "No"], "Acme", "PM").text == "Yes"


@pytest.mark.parametrize("opts,want", [
    (["Native", "Fluent", "Intermediate", "Basic"], "Fluent"),
    (["C2: Proficient (Native/Bilingual)", "C1: Advanced", "B2: Upper intermediate"], "C1: Advanced"),
    (["Native or bilingual", "Full professional proficiency", "Limited working proficiency"], "Full professional proficiency"),
])
def test_english_level_never_native(opts, want):
    assert bank().answer("English Level", "select", opts, "Acme", "PM").text == want


def test_optional_current_salary_left_empty():
    assert bank(required=False).answer("Current Salary", "text", [], "Acme", "PM").origin == "pending"


HTML = """<form>
<div><span id="lab1"><strong>*</strong> Experience Remote working</span>
<fieldset role="radiogroup" aria-labelledby="lab1">
 <div role="radio" aria-checked="false" aria-required="true" class="opt" onclick="this.querySelector('input').checked=true;this.setAttribute('aria-checked','true')">
  <label><input type="radio" name="CA_1" value="true" required style="opacity:0;width:13px;height:13px"><span>YES</span></label></div>
 <div role="radio" aria-checked="false" aria-required="true" class="opt" onclick="this.querySelector('input').checked=true;this.setAttribute('aria-checked','true')">
  <label><input type="radio" name="CA_1" value="false" required style="opacity:0;width:13px;height:13px"><span>NO</span></label></div>
</fieldset></div>
<label><span id="lab2">How did you hear about us?</span><input id="h" aria-labelledby="lab2" required></label>
</form>"""


@pytest.fixture
def page():
    pw = pytest.importorskip("playwright.sync_api")
    try:
        p = pw.sync_playwright().start()
        b = p.chromium.launch()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no browser: {e}")
    pg = b.new_page()
    pg.set_content(HTML)
    yield pg
    b.close(); p.stop()


def test_workable_style_groups(page):
    from jobagent.apply import FIELD_JS, _check_radio, _group_radios, _required_empty
    radios = [f for f in _group_radios(page.evaluate(FIELD_JS)) if f["type"] == "radio"]
    assert radios[0]["groupLabel"] == "* Experience Remote working" and radios[0]["options"] == ["YES", "NO"]
    assert set(_required_empty(page)) == {"* Experience Remote working", "How did you hear about us?"}
    _check_radio(page, f'[data-ja="{radios[0]["idxs"][0]}"]')
    page.fill("#h", "Company careers page")
    assert _required_empty(page) == []


@pytest.mark.parametrize("cc,q,want", [
    ("US", "Do you need a work visa?", "Yes"),
    ("IN", "Do you need a work visa?", "No"),
    ("DE", "Do you currently, or will you in the future, require our support with work authorization in the country where this job is located?", "Yes"),
    ("NL", "Do you need DEPT® to support you in obtaining a visa?", "Yes"),
    ("GB", "Are you legally authorised to work full-time in the country where this job is based?", "No"),
    ("US", "ACKNOWLEDGMENT OF RECEIPT AND REVIEW I acknowledge that I received a copy of the questionnaire", "Yes"),
])
def test_visa_audit_cases(cc, q, want):
    assert bank(cc).answer(q, "radio", ["Yes", "No"], "Acme", "PM").text == want


def test_sensitive_needs_whole_words():
    from jobagent.answers import SENSITIVE
    assert not SENSITIVE.search("Thought Machine embraces a modern, hybrid working model")
    assert not SENSITIVE.search("Are you a podcaster?")
    assert SENSITIVE.search("What is your race?") and SENSITIVE.search("Racial identity") and SENSITIVE.search("Gender")


def test_hybrid_salary_social_mobility():
    b = bank("GB")
    assert b.answer("Thought Machine embraces a modern, hybrid working model and we expect employees to be in the office 2 days a week. "
                    "Are you happy with this?", "radio", ["Yes", "No"], "Acme", "PM").text == "Yes"
    assert b.answer("What type of school did you attend for the most time between ages 11 and 16?", "select",
                    ["State-run", "Independent/fee-paying", "Attended school outside the UK", "Prefer not to say"], "Acme", "PM").text == "Attended school outside the UK"
    assert b.answer("Education (Highest level achieved by your parents/guardians)*", "select",
                    ["University degree", "A-levels", "Prefer not to say"], "Acme", "PM").text == "Prefer not to say"
    d = bank("DE")
    assert d.answer("Gehaltsvorstellung*", "text", [], "Acme", "PM").origin == "rule"
    assert d.answer("If no, please identify your most recent country of citizenship or permanent residency", "text", [], "Acme", "PM").text.startswith("India")


PHONE_HTML = """<div class="PhoneInput"><select class="PhoneInputCountrySelect" aria-label="Country"><option value="FR">France</option>
<option value="IN">India</option></select><input type="tel" id="ph" aria-label="Phone"></div>
<div class="PhoneInput"><button type="button" role="combobox" aria-label="Sélectionner l'indicatif du pays: France" id="cc2"
 onclick="document.getElementById('lb').style.display='block'">FR</button><input type="tel" id="ph2">
 <ul id="lb" role="listbox" style="display:none"><li role="option" onclick="document.getElementById('cc2').setAttribute('aria-label','Pays: Inde');this.parentElement.style.display='none'">Inde (+91)</li>
 <li role="option">France (+33)</li></ul></div>
<div class="PhoneInput"><button type="button" role="combobox" aria-label="Select country calling code: Netherlands" id="cc3">NL</button>
 <input type="tel" id="ph3" oninput="if(this.value.startsWith('+91')) document.getElementById('cc3').setAttribute('aria-label','Select country calling code: India')"></div>"""


def test_phone_country_picker(page):
    from jobagent.apply import _fill_phone
    page.set_content(PHONE_HTML)
    _fill_phone(page, "#ph", "+91 9000012345")
    assert page.eval_on_selector("select", "s => s.value") == "IN" and page.input_value("#ph") == "9000012345"
    _fill_phone(page, "#ph2", "+91 9000012345")
    assert "Inde" in page.get_attribute("#cc2", "aria-label") and page.input_value("#ph2") == "9000012345"
    _fill_phone(page, "#ph3", "+91 9000012345")          # Recruitee: typing the international number switches the country itself
    assert "India" in page.get_attribute("#cc3", "aria-label") and page.input_value("#ph3") == "+91 9000012345"


WD_HTML = """<div data-automation-id="progressBarActiveStep">current step 1 of 5 My Information</div>
<div data-automation-id="formField-countryRegion"><label for="st"><span>State<abbr>*</abbr></span></label>
 <button aria-haspopup="listbox" id="st" onclick="document.getElementById('pop').style.display='block'">Select One</button></div>
<ul id="pop" role="listbox" style="display:none"><li role="option" onclick="document.getElementById('st').innerText='Maharashtra';this.parentElement.style.display='none'">Maharashtra</li>
<li role="option">Kerala</li></ul>"""


def test_workday_dropdown(page):
    from jobagent.apply import WD_FIELDS_JS, _wd_lists
    page.set_content(WD_HTML)
    f = page.evaluate(WD_FIELDS_JS)
    assert f == [{"kind": "dropdown", "sel": '[data-jawd="d0"]', "label": "State", "required": True, "empty": True, "value": "Select One"}]
    P = dict(PROFILE, address={"line1": "Pune", "city": "Pune", "state": "Maharashtra", "postal_code": "411001", "country": "India"})
    b = AnswerBank(connect(tempfile.mktemp()), P, None, use_llm=False); b.job_country = "NL"
    job = type("J", (), {"company": "Philips", "title": "PM", "id": "x"})()
    rep = {"filled": [], "unanswered": []}
    _wd_lists(page, b, job, rep)
    assert page.inner_text("#st") == "Maharashtra" and rep["unanswered"] == []


def test_no_follow_sources():
    from jobagent.runner import NO_FOLLOW, TRANSIENT
    assert {"himalayas", "weworkremotely", "eures"} <= NO_FOLLOW
    assert not TRANSIENT.search("worker timeout: a page hung") and TRANSIENT.search("worker BrokenProcessPool: a browser window crashed")


def test_confirm_email_is_the_email():
    b = AnswerBank(connect(tempfile.mktemp()), dict(PROFILE, email="me@example.com"), None, use_llm=False)
    b.job_country, b.field_required = "GB", True
    assert b.answer("Confirm your email*", "text", [], "Experian", "PM").text == "me@example.com"


SHADOW_HTML = """<div id="host"></div><script>
const r = document.getElementById('host').attachShadow({mode: 'open'});
r.innerHTML = '<label for="fn">First name*</label><input id="fn" required><label for="cv">Resume</label><input type="file" id="cv">';
</script>"""


def test_shadow_dom_fields(page):
    from jobagent.apply import FIELD_JS, _required_empty
    page.set_content(SHADOW_HTML)
    f = page.evaluate(FIELD_JS)
    assert [(x["type"], x["label"]) for x in f] == [("text", "First name*"), ("file", "Resume")]
    assert _required_empty(page) == ["First name*"]
    page.fill(f'[data-ja="{f[0]["idx"]}"]', "Sam")          # Playwright reaches into the shadow root with the same selector
    assert _required_empty(page) == []


def test_number_salary_box_never_zero(page):
    from jobagent.apply import fill_form
    page.set_content('<div class="ashby-application-form-field-entry"><label class="ashby-application-form-question-title" for="s">'
                     'What are your salary expectations?</label><input required id="s" name="s" type="number" value="undefined"></div>')
    con = connect(tempfile.mktemp())
    con.execute("INSERT INTO answers(key,question,answer,kind,origin,confidence) VALUES('what are your salary expectations',"
                "'What are your salary expectations?','Negotiable - open to discussing a range','text','user',1.0)"); con.commit()
    b = AnswerBank(con, dict(PROFILE, salary_expectations={"GBP": 75000, "EUR": 70000}), None, use_llm=False)
    job = type("J", (), {"company": "Acme", "title": "PM", "id": "x", "country": "GB", "description": "", "location": "London", "score": 8, "extra": {}})()
    rep = fill_form(page, b, job, "/tmp/x.docx")
    assert page.input_value("#s") == "75000" and not rep["unanswered"]


def test_walled_sites_go_last(tmp_path):
    from jobagent import db
    from jobagent.runner import next_candidates
    con = db.connect(tmp_path / "t.db")
    for jid, ats, sc in (("w", "workable_jobs", 10.0), ("a", "amazon", 10.0), ("l", "lever", 9.9), ("g", "greenhouse", 7.1), ("h", "ashby", 7.2)):
        con.execute("INSERT INTO jobs(id,title,company,status,score,country,ats) VALUES(?,?,?,?,?,?,?)", (jid, "PM", "Co" + jid, "scored", sc, "NL", ats))
    con.commit()
    cfg = {"thresholds": {"apply_min_score": 7}, "limits": {"max_attempts": 3, "max_per_company_30d": 3}}
    assert [r["id"] for r in next_candidates(con, cfg, 10, set(), set())] == ["h", "g", "w", "l", "a"]


def test_answers_dec11():
    b = bank("GB")
    assert b.answer("Are you commutable to either Chester or London 2 days per week", "radio", ["Yes", "No"], "Acme", "PM").text == "Yes"
    long_eeo = ("Equal Employment Opportunity Statement AEG believes in equal employment opportunities for all, regardless of race, color, "
                "religion, sex, gender, national origin, age, sexual orientation, disability, veteran status or any other legally-protected "
                "classification. It is the Company policy to hire the most qualified applicants and comply with all laws.")
    assert bank("US").answer(long_eeo, "select", ["Acknowledge"], "Acme", "PM").text == "Acknowledge"
    priv = ("At Bitpanda we protect your data. Please confirm you have read our privacy notice, which explains how we use your email address.")
    assert bank("AT").answer(priv, "select", ["Yes, I have read it", "No"], "Acme", "PM").text == "Yes, I have read it"
    P = dict(PROFILE, notice_period="Immediately")
    nb = AnswerBank(connect(tempfile.mktemp()), P, None, use_llm=False); nb.job_country, nb.field_required = "SG", True
    assert nb.answer("Notice Period (in weeks)", "text", [], "Acme", "PM").text == "0"


REACT_SELECT = """<label for="g">How would you describe your gender?*</label>
<div class="select__control"><input id="g" role="combobox" aria-expanded="false" class="select__input"
 oninput="render(this.value)" onfocus="render('')"></div><div id="lb" role="listbox"></div><div id="val"></div>
<script>
const OPTS = ['Man','Woman','I Use Another Term',"I don't wish to answer"];
function render(q){ const g=document.getElementById('g'); g.setAttribute('aria-controls','lb'); g.setAttribute('aria-expanded','true');
  const lb=document.getElementById('lb'); lb.innerHTML='';
  const hits=OPTS.filter(o=>o.toLowerCase().includes(q.toLowerCase()));
  if(!hits.length){ lb.innerHTML='<div class="select__menu-notice">No options</div>'; return; }
  hits.forEach((o,i)=>{ const d=document.createElement('div'); d.setAttribute('role','option'); d.textContent=o;
    d.onclick=()=>{document.getElementById('val').textContent=o; g.value=''; lb.innerHTML=''}; lb.appendChild(d); }); }
document.getElementById('g').addEventListener('keydown', e => { if (e.key === 'Enter') { const f = document.querySelector('#lb [role=option]'); if (f) f.click(); } });
</script>"""


def test_combo_alternatives_pick_from_full_list_and_never_guess(page):
    from jobagent.apply import _fill_combo
    page.set_content(REACT_SELECT)
    assert _fill_combo(page, "#g", "Male|Man") and page.inner_text("#val") == "Man"
    page.set_content(REACT_SELECT)
    assert not _fill_combo(page, "#g", "Female non-existent option") and page.inner_text("#val") == ""   # no Enter-guess


def test_honeypot_never_filled(page):
    from jobagent.apply import fill_form
    page.set_content('<label for="hp">Enter website. This input is for robots only, do not enter if you&#39;re human.</label><input id="hp">'
                     '<label for="fn">First name</label><input id="fn" required>')
    b = AnswerBank(connect(tempfile.mktemp()), dict(PROFILE, first_name="Sam"), None, use_llm=False)
    job = type("J", (), {"company": "Acme", "title": "PM", "id": "x", "country": "GB", "description": "", "location": "", "score": 8, "extra": {}})()
    fill_form(page, b, job, "/tmp/x.docx")
    assert page.input_value("#hp") == "" and page.input_value("#fn") == "Sam"


WD_ACCOUNT = """<div data-automation-id="progressBarActiveStep">current step 1 of 8 Create Account/Sign In</div>
<div id="acct"><input data-automation-id="email"><input type="password" data-automation-id="password">
<input type="password" data-automation-id="verifyPassword"><input type="checkbox" data-automation-id="createAccountCheckbox">
<button data-automation-id="createAccountSubmitButton">Create Account</button>
<div data-automation-id="click_filter" aria-label="Create Account" style="position:relative" onclick="
  const ok = document.querySelector('[data-automation-id=email]').value.includes('@') &&
             document.querySelector('[data-automation-id=password]').value === document.querySelector('[data-automation-id=verifyPassword]').value &&
             document.querySelector('[data-automation-id=createAccountCheckbox]').checked;
  if (ok) { document.getElementById('acct').remove();
            document.querySelector('[data-automation-id=progressBarActiveStep]').textContent = 'current step 2 of 8 My Information'; }">Create Account</div></div>"""


def test_workday_account_step(page, tmp_path, monkeypatch):
    from jobagent import apply as AP
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JOBAGENT_EMAIL", "me@example.com")
    monkeypatch.setenv("JOBAGENT_WORKDAY_PASSWORD", "Test-Pass-123!")
    page.set_content(WD_ACCOUNT)
    monkeypatch.setattr(AP, "site_key", lambda u: "acme.wd3.myworkdayjobs.com", raising=False)
    import jobagent.auth as AU
    monkeypatch.setattr(AU, "site_key", lambda u: "acme.wd3.myworkdayjobs.com")
    job = type("J", (), {"company": "Acme"})()
    ok, why = AP._wd_account(page, job)
    assert ok, why
    assert "My Information" in AP._wd_step_name(page)


def test_startup_rule(tmp_path):
    from jobagent import db
    from jobagent.filter import is_startup
    from jobagent.runner import next_candidates
    assert is_startup("greenhouse", "We are a Series A startup backed by Accel") and not is_startup("greenhouse", "A global leader with 40,000 employees")
    assert is_startup("getro", "We build tools") and not is_startup("greenhouse", "We build tools")
    con = db.connect(tmp_path / "t.db")
    rows = [("s_none", "NL", "unknown", "Seed-stage startup", 9.5), ("s_reg", "GB", "registered", "Series B startup", 9.4),
            ("big", "GB", "registered", "Fortune 500 company", 7.5), ("s_in", "IN", "not_needed", "early-stage startup", 9.0)]
    for jid, cc, sp, d, sc in rows:
        con.execute("INSERT INTO jobs(id,title,company,status,score,country,sponsor_status,description,source) VALUES(?,?,?,?,?,?,?,?,?)",
                    (jid, "PM", "Co" + jid, "scored", sc, cc, sp, d, "greenhouse"))
    con.commit()
    cfg = {"thresholds": {"apply_min_score": 7}, "limits": {"max_attempts": 3, "max_per_company_30d": 3, "country_priority": ["IN", "GB", "NL"]}}
    got = [r["id"] for r in next_candidates(con, cfg, 10, set(), set())]
    assert got == ["s_in", "big", "s_reg"]                     # no-evidence startup skipped; evidence startup after the established company
    assert con.execute("SELECT status FROM jobs WHERE id='s_none'").fetchone()[0] == "rejected"


@pytest.mark.parametrize("subject,body,want", [
    ("Thank you for applying to Benchling!", "We'll review your application. Here's what happens next in our interview process.", "acknowledged"),
    ("Thanks for your application. Curious what happens next?", "Our recruiters will review it; if there's a match we'll schedule an interview.", "acknowledged"),
    ("Invitation: Interview with Northwind @ Fri 11 Dec 2026 11am - 11:45am (CET)", "", "interview"),
    ("Congratulations – You Are Shortlisted! | Contoso", "", "interview"),
    ("An update on your application with Adyen", "Thank you for your interest. Unfortunately we have decided not to proceed.", "rejected"),
    ("Your application", "We won't be progressing your application on this occasion.", "rejected"),
    ("Next steps", "We'd love to chat - please book a time here: https://calendly.com/x", "interview"),
])
def test_reply_labels(subject, body, want):
    from jobagent.replies import classify
    assert classify(subject, body) == want


def test_reject_reason():
    from jobagent.replies import reject_reason
    cat, sent = reject_reason("Hi Sam. Thanks for applying. Unfortunately we are only able to consider candidates who already have the right to work in the UK. Best.")
    assert cat == "visa / right to work" and "right to work" in sent
