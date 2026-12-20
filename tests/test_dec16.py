""
import tempfile
from tests.persona import persona
import yaml
from jobagent import db
from jobagent.answers import AnswerBank

YN = ["Yes", "No"]


def bank(cc="US"):
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = cc
    return b


def test_certification_with_authorize_investigation_is_yes():
    q = ("I certify that the facts set forth in this Application for Employment are true and complete to the best of my knowledge. "
         "I understand that if I am employed, false statements, omissions or misrepresentations may result in my dismissal. "
         "I authorize the Employer to make an investigation of any of the facts set forth in this application and release the "
         "Employer from any liability. The employer may contact any provided references. *")
    assert bank().answer(q, "select", YN).text == "Yes"


def test_work_authorisation_still_no():
    assert bank().answer("Are you authorized to work in the United States without sponsorship?", "select", YN).text == "No"


def test_single_thank_you_notice_is_picked():
    q = "Please enter your relevant employment and military service above using the + Add Another Employment link.*"
    assert bank().answer(q, "select", ["Thank you"]).text == "Thank you"


def test_school_list_ends_with_other():
    prof = persona()
    prof["education"] = {"school": "Example Institute of Management", "school_search": ["EIM"]}
    b = AnswerBank(db.connect(tempfile.mktemp()), prof, None, use_llm=False)
    b.job_country = "US"
    b.con.execute("INSERT INTO answers(key,question,answer,kind,origin,confidence) VALUES(?,?,?,?,?,?)",
                  (__import__("jobagent.answers", fromlist=["question_key"]).question_key("School*", ""), "School*",
                   "Example Institute of Management (EIM)", "text", "user", 1.0))
    t = b.answer("School*", "text", []).text
    assert t.split("|")[-2:] == ["0 - Other", "Other"]


def test_city_and_postcode_in_other_languages():
    prof = persona()
    prof["address"] = {"city": "Pune", "postal_code": "411001", "state": "Maharashtra", "country": "India"}
    b = AnswerBank(db.connect(tempfile.mktemp()), prof, None, use_llm=False)
    b.job_country = "SE"
    b.field_required = True
    assert b.answer("Ort *", "text", []).text == "Pune"
    assert b.answer("Postnummer *", "text", []).text == "411001"


def test_citizenship_country_and_accommodations():
    assert bank().answer("US Export Control laws 2026: In which country did you obtain citizenship, nationality, or permanent residency first? *", "text", []).text == "India"
    a = bank().answer("If this applies to you, can you please tell us which accommodations you need?", "text", [])
    assert a.text == "None needed."


def test_finish_prompt_never_waits_forever(monkeypatch):
    from jobagent import cli
    import io
    import sys
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))           # not a terminal (unattended): answers No at once
    assert cli.timed_input("Open it? [y/N] ", 1) == ""


def test_dec17_dutch_permit_and_offices():
    from jobagent.answers import AnswerBank
    import inspect
    assert "verblijfsvergunning" in inspect.getsource(AnswerBank)
    from jobagent.guard import AUTH_Q
    assert AUTH_Q.search("Heb je een EU-paspoort of een werk-/verblijfsvergunning?")


def test_dec17_workday_phone_autofill_goes_through_fill_phone():
    import inspect
    from jobagent import apply
    src = inspect.getsource(apply.fill_form)
    assert "_fill_phone(page, sel, want)" in src
    assert "_wd_still_open" in inspect.getsource(apply)


def test_dec17_false_options_and_knockout():
    from jobagent.answers import FALSE_OPTION
    assert FALSE_OPTION.search("Visa, no sponsorship required (authorised to work for any employer without needing sponsorship)")
    assert FALSE_OPTION.search("Australian / New Zealand Citizen or Permanent Resident")
    assert not FALSE_OPTION.search("Not currently authorised to work in Australia/New Zealand (e.g. you would require a new visa or sponsorship)")
    from jobagent.apply import KNOCKOUT_TEXT, CONFIRM_RE
    assert KNOCKOUT_TEXT.search("You have to meet these requirements to be able to apply")
    assert CONFIRM_RE.search("Success\nThank you.")


def test_dec17_years_only_for_general_experience():
    from jobagent.answers import _generic_years_q
    assert _generic_years_q("how many years of experience do you have as a product manager?")
    assert _generic_years_q("years of relevant experience")
    assert not _generic_years_q("how many years of experience do you have working with microsoft dynamics 365 (any module)?")
    assert not _generic_years_q("how many years of experience do you have with sql?")


def test_dec17_stem_and_amazon_closed():
    import inspect
    from jobagent import apply
    src = inspect.getsource(apply)
    assert "job you.re looking for is not available" in src and 'f.get("id")' in src


def test_dec18_clearbank_right_to_work():
    from jobagent.guard import problems
    q = "Please confirm your right to work status"
    assert problems([{"q": q, "a": "I am sponsored to work in the UK by another company and would need visa sponsorship to work at ClearBank"}], "GB")
    assert problems([{"q": q, "a": "I have another type of visa which gives me right to work in the UK (e.g. spousal visa)"}], "GB")
    assert not problems([{"q": q, "a": "I don't have the right to work in the UK and I would need visa sponsorship in order to work at ClearBank"}], "GB")
