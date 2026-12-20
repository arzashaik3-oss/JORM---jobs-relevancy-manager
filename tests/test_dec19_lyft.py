""
from jobagent.answers import pick_option
from tests.persona import persona

VET = ["I am not a protected veteran", "I identify as one or more of the classifications of a protected veteran", "I don't wish to answer"]


def test_saved_no_fits_veteran_statements():
    assert pick_option(VET, "No") == "I am not a protected veteran"
    assert pick_option(VET, "Yes") == "I identify as one or more of the classifications of a protected veteran"
    assert pick_option(["I have previously worked here", "I have not previously worked here"], "No") == "I have not previously worked here"


def test_decline_choice_alone_is_never_a_no():
    assert pick_option(["Yes", "I don't wish to answer"], "No") != "I don't wish to answer"


def test_certify_text_box_gets_e_signature():
    import datetime, tempfile, yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    prof = persona()
    prof["full_name"] = "Sam Rivera"
    b = AnswerBank(db.connect(tempfile.mktemp()), prof, None, use_llm=False)
    b.job_country = "US"
    q = ("I certify that the facts set forth in this Application for Employment are true and complete to the best of my knowledge. "
         "I authorize the Employer to make an investigation of any of the facts set forth in this application.*")
    d = datetime.date.today().strftime('%d %B %Y').lstrip('0')
    assert b.answer(q, "text", []).text == f"Sam Rivera, {d}"
    assert b.answer(q, "select", ["Yes", "No"]).text == "Yes"
    assert b.answer("Are you authorized to work in the United States without sponsorship?", "text", []).text != f"Sam Rivera, {d}"


def test_worked_for_hiring_company_in_the_past():
    import tempfile, yaml
    from jobagent import db
    from jobagent.answers import AnswerBank
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = "FI"
    q = "Have you worked for Sandvik in the past? (If yes, additional questions will appear. Please complete any information you can.)*"
    assert b.answer(q, "radio", ["Yes", "No"], "Sandvik Aktiebolag", "PM", "x").text == "No"
    assert b.answer("Have you worked for Initech in the past?", "radio", ["Yes", "No"], "Initech", "PM", "x").text == "Yes"
