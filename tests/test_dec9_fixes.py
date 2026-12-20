""
import re
import threading
import time

import pytest

from jobagent.answers import AnswerBank
from jobagent.db import connect
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from test_forms import PROFILE, _Job, _page  # noqa: E402


@pytest.fixture
def con(tmp_path):
    return connect(tmp_path / "t.db")


@pytest.mark.parametrize("cc,q,opts,want", [
    ("US", "Will you require immigration sponsorship at any point in the future to maintain authorization to work in the United States?*", ["Yes", "No"], "Yes"),
    ("US", "Do you have any contractual obligations, agreements, relationships, or commitments to another person or entity that would impact, impede or interfere with your ability to join Axon?*", ["Yes", "No"], "No"),
    ("IE", "In what countries do you have the unrestricted right to work?*", [], "India"),
    ("US", "Which U.S. State or Canadian Province do you reside in?*", ["Alabama", "Alaska", "Ontario", "Other"], "Other"),
    ("US", "Which U.S. State or Canadian Province do you reside in?*", [], "Not applicable - I live in Pune, India|Other|Outside the US and Canada|Not applicable|N/A|None|International"),
    ("FR", "Pays*", ["France", "Inde", "Irlande"], "Inde"),
    ("GB", "How would you describe your gender?*", ["Man", "Woman", "Non-binary", "I don't wish to answer"], "Man"),
])
def test_dec9_answers(con, cc, q, opts, want):
    P = dict(PROFILE, eeo={**PROFILE["eeo"], "gender": "Male"})
    b = AnswerBank(con, P, None, use_llm=False)
    b.job_country = cc
    assert b.answer(q, "select" if opts else "text", opts, "Acme", "Senior Product Manager", "j1").text == want


def test_states_only_list_is_not_answered_with_a_state(con):
    b = AnswerBank(con, PROFILE, None, use_llm=False); b.job_country = "US"
    a = b.answer("Which U.S. State or Canadian Province do you reside in?*", "select", ["Alabama", "Alaska", "Ontario"], "Affirm", "PM", "j")
    assert a.origin == "pending"


def test_consent_acknowledgement_wins_over_a_stored_lookalike(con):
    con.execute("INSERT INTO answers(key, question, answer, kind, origin, confidence) VALUES (?,?,?,?,?,?)",
                ("by selecting i acknowledge and submitting this application you confirm that you have read the privacy statement",
                 "x", "https://www.linkedin.com/in/x", "select", "user", 1.0))
    con.commit()
    b = AnswerBank(con, PROFILE, None, use_llm=False); b.job_country = "IE"
    q = ("By selecting 'I acknowledge' and submitting this application, you confirm that you have read Elastic's Candidate Privacy Statement "
         "and understand how your data will be processed to evaluate your candidacy.*")
    assert b.answer(q, "select", ["I acknowledge"], "Elastic", "PM", "j").text == "I acknowledge"


def test_mba_discipline_never_picks_a_lookalike(con):
    P = dict(PROFILE, education={"school": "EIM", "degree": "MBA", "discipline": "Business Administration"})
    b = AnswerBank(con, P, None, use_llm=False); b.job_country = "IE"
    a = b.answer("Discipline", "select", ["Human Resources Management", "Marketing", "Other"], "Elastic", "PM", "j")
    assert a.text == "Business Administration"          # typed into the search box, then 'Other' if absent; never HR


FORM = """<form>
<div class="field"><label>Autofill from resume</label><input type="file" id="auto"></div>
<div class="field"><label for="fn">First Name*</label><input id="fn" required></div>
<div class="field"><label for="em">Email*</label><input id="em" type="email" required></div>
<div class="field"><label for="sd">What is your earliest possible starting date for this role?*</label><input id="sd" placeholder="MM/DD/YYYY" required></div>
<div class="field"><label><input type="checkbox" id="pp"> I agree to the processing of my personal data according to the privacy notice</label></div>
<div class="field"><label><input type="checkbox" id="mk"> Send me marketing newsletters</label></div>
<div class="field"><label for="r1">Resume/CV*</label><input type="file" id="r1" required></div>
<script>
 document.getElementById('auto').addEventListener('change', () => setTimeout(() => {
   document.getElementById('fn').value = 'SAM RIVERA';                       // what a resume parser might guess
   document.getElementById('em').value = 'sam.rivera@example.com'; }, 400));
</script></form>"""


def test_autofill_used_then_corrected_dates_and_consent(con, tmp_path):
    from jobagent.apply import fill_form
    r = tmp_path / "Sam_Rivera_Acme.docx"; r.write_bytes(b"x")
    P = dict(PROFILE, email="sam.rivera@example.com")
    p, b, pg = _page(FORM)
    try:
        bank = AnswerBank(con, P, None, use_llm=False)
        rep = fill_form(pg, bank, _Job(), str(r))
        assert any(x["origin"] == "autofill" for x in rep["filled"])
        assert pg.input_value("#fn") == "Sam"
        assert pg.input_value("#em") == "sam.rivera@example.com"
        import re
        assert re.fullmatch(r"\d{2}/\d{2}/\d{4}", pg.input_value("#sd")), pg.input_value("#sd")
        assert pg.is_checked("#pp") and not pg.is_checked("#mk")
        assert pg.evaluate("document.getElementById('r1').files.length") == 1
        assert not rep["unanswered"], rep
    finally:
        b.close(); p.stop()


def test_same_question_twice_is_not_unanswered(con):
    from jobagent import apply as A
    rep = {"filled": [{"q": "Please identify your race*", "a": "Asian", "origin": "bank"}],
           "unanswered": ["Please identify your race* (no matching option for 'Asian')"], "low_conf": [], "uploaded": True}
    done = {A.re.sub(r"\W+", " ", x["q"]).strip().lower() for x in rep["filled"]}
    left = [u for u in rep["unanswered"] if A.re.sub(r"\W+", " ", A.re.sub(r"\s*\((no matching option|[A-Z]\w+Error)[^)]*\)\s*$", "", u)).strip().lower() not in done]
    assert left == []


def test_one_submit_per_company_while_codes_are_pending(tmp_path, monkeypatch):
    from jobagent.apply import _code_lock
    monkeypatch.chdir(tmp_path)
    inside, peak = [0], [0]

    def worker():
        with _code_lock("Stripe"):
            inside[0] += 1; peak[0] = max(peak[0], inside[0]); time.sleep(0.3); inside[0] -= 1
    ts = [threading.Thread(target=worker) for _ in range(3)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert peak[0] == 1


ASHBY_DATE = """<form>
<div class="field"><label for="sd">What is your earliest possible starting date for this role?*</label><input id="sd" required></div>
<div class="field"><label for="x">Will you be available to join us in our Paris office for Final Interviews?*</label><input id="x" required></div>
<script>
 const sd = document.getElementById('sd');
 sd.addEventListener('focus', () => { if (document.getElementById('cal')) return;
   const c = document.createElement('div'); c.id = 'cal'; c.setAttribute('role', 'dialog');
   c.style.cssText = 'width:300px;height:300px;position:absolute;top:40px;background:#fff';
   c.innerText = 'December 2026  SU MO TU WE TH FR SA'; document.body.appendChild(c); });
 document.addEventListener('keydown', e => { if (e.key === 'Escape') { const c = document.getElementById('cal'); if (c) c.remove(); } });
 sd.addEventListener('input', () => { if (!/\\d/.test(sd.value)) sd.dataset.bad = '1'; });
</script></form>"""


def test_hidden_date_picker_gets_a_date_and_is_closed(con):
    from jobagent.apply import fill_form
    p, b, pg = _page(ASHBY_DATE)
    try:
        bank = AnswerBank(con, PROFILE, None, use_llm=False); bank.job_country = "FR"
        fill_form(pg, bank, _Job(), "r.pdf")
        import re
        assert re.search(r"\d", pg.input_value("#sd")), pg.input_value("#sd")
        assert pg.locator("#cal").count() == 0                       # closed, so it can't cover the next questions
        assert pg.input_value("#x") == "Yes"
    finally:
        b.close(); p.stop()


def test_in_person_final_interviews_prefer_video(con):
    P = dict(PROFILE, in_person_interviews="I'd prefer a video interview, and I can travel in person if needed.")
    b = AnswerBank(con, P, None, use_llm=False); b.job_country = "FR"
    q = "Will you be available to join us in our Paris office for Final Interviews?*"
    assert b.answer(q, "select", ["Yes", "No"], "Dedale", "PM", "j").text == "Yes"
    assert "video" in b.answer("Can you attend an in-person final interview in Paris? Please explain.", "textarea", [], "Dedale", "PM", "j2").text


SECTION = """<form><div class="application--questions">
 <div class="text-input-wrapper"><label for="li">LinkedIn Profile</label><input id="li"></div>
 <div class="select-wrap"><div><label>Have you previously been employed at Affirm for any length of time?*</label></div>
   <div class="select__control"><input class="select__input" role="combobox" id="" aria-required="true"></div>
   <div class="select__single-value" id="v1"></div></div>
 <div id="later"></div>
 <div class="select-wrap"><div><label>Job Applicant Data Privacy Notice*</label></div>
   <div class="select__control"><input class="select__input" role="combobox" id="" aria-required="true" data-kind="consent"></div>
   <div class="select__single-value" id="v3"></div></div>
</div>
<script>
 function wire(inp, opts, val, after) {
   inp.addEventListener('click', () => { if (inp.parentElement.querySelector('[role=listbox]')) return;
     const lb = document.createElement('div'); lb.setAttribute('role', 'listbox'); lb.id = 'lb' + Math.random().toString(36).slice(2);
     for (const t of opts) { const o = document.createElement('div'); o.setAttribute('role', 'option'); o.textContent = t;
       o.style.display = (!inp.value || t.toLowerCase().includes(inp.value.toLowerCase())) ? '' : 'none';
       o.addEventListener('click', () => { val.textContent = t; inp.dataset.picked = t; lb.remove(); inp.removeAttribute('aria-controls'); if (after) after(); });
       lb.appendChild(o); }
     inp.parentElement.appendChild(lb); inp.setAttribute('aria-controls', lb.id); });
   inp.addEventListener('input', () => { const lb = inp.parentElement.querySelector('[role=listbox]'); if (!lb) { inp.click(); return; }
     for (const o of lb.children) o.style.display = o.textContent.toLowerCase().includes(inp.value.toLowerCase()) ? '' : 'none'; });
 }
 const ins = document.querySelectorAll('.select__input');
 wire(ins[0], ['I have previously been employed at Affirm', 'I have not previously been employed at Affirm'], document.getElementById('v1'), () => {
   if (document.getElementById('q2')) return;          // a follow-up question appears only after this answer
   document.getElementById('later').innerHTML = '<div><label for="q2">Current location and relocation plans:*</label>' +
     '<select id="q2" required><option></option><option>I\\'m already based in Germany</option>' +
     '<option>I\\'m based abroad and willing to relocate to Germany</option><option>I\\'m based abroad and not planning to relocate</option></select></div>';
 });
 wire(ins[1], ['I acknowledge'], document.getElementById('v3'));
</script></form>"""


def test_shared_section_labels_conditional_questions_and_consent_lists(con):
    from jobagent.apply import fill_form
    p, b, pg = _page(SECTION)
    try:
        bank = AnswerBank(con, dict(PROFILE, linkedin="https://www.linkedin.com/in/x"), None, use_llm=False); bank.job_country = "DE"
        rep = fill_form(pg, bank, _Job(), "r.pdf")
        assert pg.input_value("#li") == "https://www.linkedin.com/in/x"
        assert pg.text_content("#v1") == "I have not previously been employed at Affirm", rep     # not the LinkedIn URL
        assert pg.eval_on_selector("#q2", "e => e.value") == "I'm based abroad and willing to relocate to Germany", rep
        assert pg.text_content("#v3") == "I acknowledge", rep
        assert not rep["unanswered"], rep
    finally:
        b.close(); p.stop()


FACTS = dict(PROFILE, phone="+91 9000012345", passport="Yes", visa_refused="No", driving_licence="Yes, I hold an international driving licence.",
             date_of_birth="1994-03-05", us_i9_verification="Yes", work_from="job office", travel_ok="any",
             education={"school": "Example Institute of Management", "degree": "MBA", "discipline": "Business Administration",
                        "start": "2024-03", "end": "2025-04"},
             education_bachelor={"school": "Sample Institute of Technology", "degree": "Bachelor of Engineering (B.E.)",
                                 "discipline": "Computer Science", "start": "2016-08", "end": "2020-09"},
             eeo={**PROFILE["eeo"], "transgender": "No", "age": 28, "gender": "Male"})


@pytest.mark.parametrize("cc,q,opts,want", [
    ("GB", "Do you hold a valid passport?", ["Yes", "No"], "Yes"),
    ("US", "Have you ever been refused a visa?", ["Yes", "No"], "No"),
    ("SE", "Do you have a valid driving licence?", ["Yes", "No"], "Yes"),
    ("DE", "Date of birth*", [], "1994-03-05"),
    ("US", "Can you provide verification of both your identity and authorization to work in the United States, to the extent required by law?*", ["Yes", "No"], "Yes"),
    ("US", "Will you now or in the future require sponsorship?", ["Yes", "No"], "Yes"),
    ("AE", "What is your expected monthly salary in AED?", [], "Negotiable"),
    ("US", "Do you identify with the same gender you were assigned at birth?", ["Yes", "No", "Prefer not to say"], "Yes"),
    ("US", "What is your current age?", [], "28"),
])
def test_dec9_stated_facts(con, cc, q, opts, want):
    b = AnswerBank(con, FACTS, None, use_llm=False); b.job_country = cc
    a = b.answer(q, "select" if opts else "text", opts, "Acme", "Senior Product Manager", "j1")
    if want is None:
        assert a.text.isdigit() and 15000 < int(a.text) < 40000, a      # monthly, not annual
    else:
        assert a.text == want, a


def test_education_history_and_work_from(con):
    b = AnswerBank(con, FACTS, None, use_llm=False); b.job_country = "DE"; b.job_location = "Berlin, Germany"
    t = b.answer("Education History", "textarea", [], "Acme", "PM", "j").text
    assert "Example" in t and "Sample" in t and "Indore" not in t
    assert "Berlin" in b.answer("Where would you like to work from?", "text", [], "Acme", "PM", "j").text
    assert b.answer("Where would you like to work from?", "select", ["Remote (EU)", "Berlin office", "Munich office"], "Acme", "PM", "j").text == "Berlin office"


RADIO_RACE = """<form><fieldset><legend>Please identify your race*</legend>
<label><input type="radio" name="race" value="1" required> Hispanic or Latino</label>
<label><input type="radio" name="race" value="2"> Asian (Not Hispanic or Latino)</label>
<label><input type="radio" name="race" value="3"> Decline to self-identify</label></fieldset>
<label for="dob">Date of birth*</label><input id="dob" placeholder="MM/DD/YYYY" required></form>"""


def test_alternatives_and_radios_never_default_to_first(con):
    from jobagent.apply import fill_form
    p, b, pg = _page(RADIO_RACE)
    try:
        bank = AnswerBank(con, dict(FACTS, eeo={**FACTS["eeo"], "ethnicity": "Asian|South Asian|Indian"}), None, use_llm=False); bank.job_country = "US"
        rep = fill_form(pg, bank, _Job(), "r.pdf")
        assert pg.is_checked("input[value='2']") and not pg.is_checked("input[value='1']"), rep
        assert pg.input_value("#dob") == "03/05/1994"
    finally:
        b.close(); p.stop()


def test_follow_apply_into_new_tab_and_interested_button():
    from jobagent.apply import _follow_apply, click_visible_apply
    p, b, pg = _page("""<h1>Listing</h1><button onclick="const w = window.open(''); w.document.write('<h2>Employer form</h2><input type=file>'); w.document.close()">Apply now</button>""")
    try:
        np = _follow_apply(pg)
        assert np.query_selector("input[type=file]") is not None
    finally:
        b.close(); p.stop()
    p, b, pg = _page("""<button onclick="document.body.insertAdjacentHTML('beforeend','<input type=file id=f>')">I'm interested</button>""")
    try:
        assert click_visible_apply(pg) and pg.query_selector("#f") is not None
    finally:
        b.close(); p.stop()


ASHBY = """<form>
<div class="_fieldEntry_x ashby-application-form-field-entry"><label class="ashby-application-form-question-title" for="_systemfield_name">Name</label>
  <input id="_systemfield_name" name="_systemfield_name" required></div>
<div class="_fieldEntry_x ashby-application-form-field-entry"><label class="ashby-application-form-question-title">GDPR*</label>
  <div><label for="g1">I agree to the processing of my data</label><input type="checkbox" id="g1" name="715ba9e5_3e26a11d" required></div></div>
<div class="_fieldEntry_x ashby-application-form-field-entry"><label class="ashby-application-form-question-title">Phone*</label>
  <input type="tel" name="phone_x" role="combobox" aria-autocomplete="list" required></div>
</form>"""


def test_ashby_labels_phone_and_consent(con):
    from jobagent.apply import fill_form
    p, b, pg = _page(ASHBY)
    try:
        bank = AnswerBank(con, FACTS, None, use_llm=False); bank.job_country = "ES"
        rep = fill_form(pg, bank, _Job(), "r.pdf")
        labels = [x["q"] for x in rep["filled"]]
        assert not any(re.match(r"^[0-9a-f]{8}", l or "") for l in labels), labels       # never an internal id as the question
        assert pg.input_value("#_systemfield_name") and pg.is_checked("#g1")
        assert pg.input_value("input[type=tel]").startswith("+")
        assert not rep["unanswered"], rep
    finally:
        b.close(); p.stop()


@pytest.mark.parametrize("q,opts,want", [
    ("Please read the arbitration agreement below*", ["I have read and agree to the arbitration agreement"], "I have read and agree to the arbitration agreement"),
    ("Please double-check all the information provided above. Ensuring accuracy is crucial.*", ["I have double-checked the information provided"],
     "I have double-checked the information provided"),
    ("Equal Employment Opportunity Statement AEG believes in equal employment opportunities for all*", ["I acknowledge", "I do not acknowledge"], "I acknowledge"),
])
def test_consent_variants(con, q, opts, want):
    b = AnswerBank(con, FACTS, None, use_llm=False); b.job_country = "US"
    assert b.answer(q, "select", opts, "Acme", "PM", "j").text == want


def test_dropdowns_without_a_readable_list_get_alternatives(con):
    P = dict(FACTS, country="India", location="Pune, India", country_aliases=["Inde", "Indien"], eeo={**FACTS["eeo"], "gender": "Male"})
    b = AnswerBank(con, P, None, use_llm=False); b.job_country = "FR"
    assert "Inde" in b.answer("Pays*", "select", [], "Decathlon", "PM", "j").text.split("|")
    assert "Man" in b.answer("How would you describe your gender?*", "select", [], "Deliveroo", "PM", "j").text.split("|")
    from jobagent.apply import _combo_alternatives
    assert "Pune, Maharashtra, India" in _combo_alternatives("Pune, India")
    assert "Inde" in _combo_alternatives("India")
    assert "India" in b.answer("1. What is your nationality?*", "select", [], "Coupang", "PM", "j").text.split("|")


def test_itar_is_a_word_not_part_of_miteinander():
    from jobagent.filter import sponsor_signals
    pos, neg = sponsor_signals("Fehlerkultur ist Teil von unserem Miteinander. Militärische Präzision.")
    assert not neg
    pos, neg = sponsor_signals("This role is subject to ITAR and requires US citizenship.")
    assert neg


def test_apply_buttons_never_negative_lookalikes():
    from jobagent.apply import click_visible_apply
    html = """<button id=n onclick="this.dataset.c=1">Not interested</button><a id=f href="#" onclick="this.dataset.c=1">Apply filters</a>
              <button id=s onclick="this.dataset.c=1">Søgning</button><a id=l href="#" onclick="this.dataset.c=1">Apply with LinkedIn</a>"""
    p, b, pg = _page(html)
    try:
        assert not click_visible_apply(pg)
        assert pg.evaluate("[...document.querySelectorAll('[data-c]')].length") == 0
    finally:
        b.close(); p.stop()
    p, b, pg = _page("""<button id=n>Not interested</button><button id=y onclick="this.dataset.c=1">Apply to this job</button>""")
    try:
        assert click_visible_apply(pg) and pg.get_attribute("#y", "data-c") == "1"
    finally:
        b.close(); p.stop()


DOB_PICKER = """<form><div class="field"><label for="dob">Date of birth*</label><input id="dob" required></div>
<script>
 const d = document.getElementById('dob');
 d.addEventListener('focus', () => { if (document.getElementById('cal')) return;
   const c = document.createElement('div'); c.id = 'cal'; c.setAttribute('role', 'dialog');
   c.style.cssText = 'width:300px;height:300px;position:absolute;top:40px;background:#fff';
   c.innerHTML = 'December 2026<br>' + [...Array(31).keys()].map(i => '<button>' + (i + 1) + '</button>').join('');
   document.body.appendChild(c); });
 d.addEventListener('input', () => { if (!/^\\d{2}\\/\\d{2}\\/\\d{4}$/.test(d.value)) {} });
</script></form>"""


def test_birth_date_is_never_replaced_by_today(con):
    import datetime
    from jobagent.apply import fill_form
    p, b, pg = _page(DOB_PICKER)
    try:
        bank = AnswerBank(con, FACTS, None, use_llm=False); bank.job_country = "DE"
        fill_form(pg, bank, _Job(), "r.pdf")
        v = pg.input_value("#dob")
        assert "1994" in v, v
        assert datetime.date.today().strftime("%Y") not in v
    finally:
        b.close(); p.stop()


def test_retry_after_parsing_is_safe():
    from jobagent.http import _retry_after
    assert _retry_after("5", 2) == 5.0
    assert _retry_after("Wed, 21 Oct 2026 07:28:00 GMT", 2) == 2.0
    assert _retry_after("3600", 2) == 30.0
    assert _retry_after(None, 4) == 4.0


def test_temporary_errors_do_not_mark_a_company_done(monkeypatch, tmp_path):
    from jobagent import db, discover as D
    from jobagent.sponsors import SponsorRegistry
    con = db.connect(str(tmp_path / "t.db"))

    def boom(slug):
        raise RuntimeError("429 Too Many Requests")
    monkeypatch.setattr(D, "FETCHERS", {a: boom for a in D.PROBE_ORDER})
    reg = SponsorRegistry(); reg.add("CA", ["Shopify"], "t")
    st = D.discover(con, reg, limit=5)
    assert st.get("retry_later") == 1
    assert "shopify" not in set(D.get_learned(con, "boards_tried", []) or [])


VISA_P = dict(FACTS, needs_sponsorship=True, home_country="IN", authorized_countries=["India"], us_i9_verification="Yes")
ABROAD = {"US": "the United States", "GB": "the UK", "DE": "Germany", "NL": "the Netherlands", "IE": "Ireland", "SG": "Singapore",
          "AU": "Australia", "CA": "Canada", "AE": "the UAE", "FR": "France", "SE": "Sweden", "CH": "Switzerland"}


@pytest.mark.parametrize("cc", list(ABROAD) + ["IN"])
def test_visa_needed_everywhere_but_india(con, cc):
    ""
    b = AnswerBank(con, VISA_P, None, use_llm=False); b.job_country = cc
    c = ABROAD.get(cc, "India"); dom = cc == "IN"
    yn = ["Yes", "No"]
    Y, N = ("No", "Yes") if dom else ("Yes", "No")
    cases = [(f"Will you now or in the future require visa sponsorship to work in {c}?", Y),
             ("Will you require immigration sponsorship at any point in the future to maintain authorization to work in this location?", Y),
             (f"Are you legally authorized to work in {c}?", N), (f"Do you have the right to work in {c}?", N),
             (f"Are you eligible to work in {c} without sponsorship?", N), (f"Do you hold a valid work permit for {c}?", N),
             (f"Do you have an existing visa that allows you to work in {c}?", N),
             (f"Are you a citizen or permanent resident of {c}?", N),
             ("Are you authorized to work in the country where this job is located?", N),
             ("Are you an EU/EEA citizen?", "No")]
    for q, want in cases:
        assert b.answer(q, "select", yn, "Acme", "PM", q[:30]).text == want, (cc, q)
    t = b.answer(f"Please describe your right to work in {c}.", "textarea", [], "Acme", "PM", "t").text
    assert ("no sponsorship needed" in t) if dom else ("sponsorship" in t and "no visa" in t), t
