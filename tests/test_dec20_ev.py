""
import re
from tests.persona import persona
import tempfile

import pytest
import yaml


def bank(cc="US", **extra):
    from jobagent import db
    from jobagent.answers import AnswerBank
    prof = dict(persona())
    prof.update({"years_experience": "5", "willing_to_relocate": True, "work_mode": "Work from Office",
                 "education": {"degree": "Master of Business Administration", "discipline": "Business Administration"},
                 "education_bachelor": {"degree": "Bachelor of Engineering", "discipline": "Computer Science"},
                 "eeo": {"disability": "No, I do not have a disability|No, I don't have a disability|No"},
                 "address": {"city": "Pune", "state": "Maharashtra", "postal_code": "411001", "country": "India"},
                 "current_salary": "30 LPA base + 3 LPA bonus", "salary_expectations": {"AUD": 120000, "GBP": 65000},
                 "sql_level": "Advanced"})
    prof.update(extra)
    b = AnswerBank(db.connect(tempfile.mktemp()), prof, None, use_llm=False)
    b.job_country = cc
    b.field_required = True
    return b


YN = ["Yes", "No"]


def test_years_of_a_named_topic_are_not_his_total():
    assert bank("JP").answer("Do you have 5+ years of data analysis experience?", "radio", YN).origin == "pending"
    assert bank("JP").answer("Do you have 2+ years of driving process improvements experience?", "radio", YN).origin == "pending"


def test_tools_he_never_stated_are_not_claimed():
    assert bank("AU").answer("Do you have knowledge of SQL and VBA at an advanced level?", "radio", YN).text != "Yes"
    assert bank("AU").answer("Are you advanced in Excel (Pivot, VLookUps)?", "radio", YN).text != "Yes"


def test_degree_field_named_in_question():
    b = bank()
    assert b.answer("Do you have a Bachelor's degree in accounting?", "radio", YN).text == "No"
    assert b.answer("Do you have a Bachelor's degree in Computer Science or Engineering?", "radio", YN).text == "Yes"


def test_expected_pay_never_gets_current_pay():
    t = bank("AU").answer("What is your expected total compensation? Please do not disclose current or past compensation.", "text", []).text
    assert "LPA" not in t


def test_onsite_with_exception_clause_and_relocation_and_minimum_years():
    b = bank()
    q = ("This position requires employees to work onsite at the office at least four days per week and the company provides "
         "reasonable accommodations to enable team members to meet this requirement. Other than for reasons related to your "
         "religion, a disability, or a medical condition, are you able to meet this requirement?")
    assert b.answer(q, "select", ["Select One", "Yes", "No"]).text == "Yes"
    assert b.answer("Are you willing to relocate? (National / International)", "select",
                    ["Select One", "Nationally", "Internationally", "No"]).text == "Internationally"
    mq = "Can you confirm that you meet the minimum qualification for years of professional work experience for this role?"
    assert b.answer(mq, "select", ["Select One", "Yes", "No"]).origin == "pending"
    b2 = bank(); b2.job_desc = "Minimum Qualifications: BS/BA degree\n 5&#43; years of experience building products\nPreferred Qualifications: x"
    assert b2.answer(mq, "select", ["Select One", "Yes", "No"]).text == "Yes"
    b3 = bank(); b3.job_desc = "Minimum Qualifications:\n 8+ years of experience\nPreferred: x"
    assert b3.answer(mq, "select", ["Select One", "Yes", "No"]).text == "No"


def test_capital_one_open_questions_stay_with_him():
    b = bank()
    assert b.answer("Are you able to perform the essential functions of the job for which you are applying, with or without reasonable accommodation?",
                    "select", ["Select One", "Yes", "No"], "Capital One").origin == "pending"


def test_disability_statements_and_address_parts_and_today():
    b = bank()
    opts = ["Yes, I have a disability, or have had one in the past", "No, I do not have a disability and have not had one in the past",
            "I do not want to answer"]
    assert b.answer("Please check one of the boxes below:", "checkgroup", opts).text == opts[1]
    assert b.answer(opts[1], "checkbox", []).text == "Yes"
    assert b.answer(opts[0], "checkbox", []).text == "No"
    assert b.answer("Please enter your current Address City (required)*", "text", []).text == "Pune"
    assert b.answer("Please enter your current Address State (required)*", "text", []).text == "Maharashtra"
    t = b.answer("Acknowledgement: If there are any changes ... Please acknowledge this by entering today's date.", "text", []).text
    assert re.fullmatch(r"\d{1,2} [A-Z][a-z]+ 20\d\d", t)


def test_visa_expiry_document_and_background_check_consent():
    b = bank("GB")
    assert "do not hold a visa" in b.answer("Visa expiry date", "text", []).text
    t = b.answer("Please confirm the current right to work document you hold, eg. British passport, settled status, ILR, Skilled Worker Visa", "text", []).text
    assert t.startswith("None.") and "sponsorship" in t
    q = "As a regulated bank, we require our successful candidates to go through background checks. Are you happy to proceed?"
    assert b.answer(q, "radio", YN).text == "Yes"


def test_field_of_study_choice_must_be_his_field():
    from jobagent.apply import _wd_field_ok, WD_TODAY_DATE
    assert _wd_field_ok("Business Administration/Management", ["Business Administration"])
    assert _wd_field_ok("Computer Science", ["Computer Science"])
    assert not _wd_field_ok("Computer Science and Mathematics", ["Computer Science"])
    assert not _wd_field_ok("Computer Science and Mathematics", ["Business Administration"])
    assert WD_TODAY_DATE.search("Date") and WD_TODAY_DATE.search("Please acknowledge this by entering today's date.")
    assert not WD_TODAY_DATE.search("Date of Birth") and not WD_TODAY_DATE.search("Visa expiry date")


def test_ashby_maximum_applications_is_company_limit():
    import inspect
    from jobagent import apply as A
    assert "maximum of \\\\d+ applications" in inspect.getsource(A) or "maximum of \\d+ applications" in inspect.getsource(A)


def _browser():
    return pytest.importorskip("playwright.sync_api")


DATE_BOX = """<html><body><label for="d">Visa expiry date</label><input id="d" type="date"></body></html>"""
WORKABLE_RADIO = """<html><body><fieldset role="radiogroup"><div role="radio" aria-checked="false" id="w1"><label>
<input type="radio" name="q" id="r1" value="true" style="opacity:0;position:absolute" onchange="document.getElementById('w1').setAttribute('aria-checked','true')">
<div><span>YES</span></div></label></div></fieldset></body></html>"""


def test_date_box_never_gets_a_made_up_date_and_workable_radio_ticks():
    sp = _browser()
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = b.new_page(); pg.set_content(DATE_BOX)
        assert A._fill_date(pg, "#d", {"type": "date", "placeholder": ""}, "No") == ""
        assert pg.input_value("#d") == ""
        assert A._fill_date(pg, "#d", {"type": "date", "placeholder": ""}, "Immediately")
        pg.set_content(WORKABLE_RADIO)
        A._check_radio(pg, "#r1")
        assert pg.evaluate("document.getElementById('r1').checked")
        b.close()
