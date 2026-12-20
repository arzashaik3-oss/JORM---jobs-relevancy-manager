""
import tempfile
from tests.persona import persona
import yaml
from jobagent import db
from jobagent.answers import AnswerBank, pick_option


def bank(cc):
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = cc
    return b


YN = ["Yes", "No"]


def test_authorised_without_being_sponsored_is_no():
    assert bank("US").answer("Are you authorized to work in the United States, without being sponsored?*", "select", YN).text == "No"
    assert bank("GB").answer("Are you authorized to work in the UK, without being sponsored?*", "select", YN).text == "No"
    assert bank("US").answer("Are you legally authorized to work in the location you are applying without future sponsorship?", "select", YN).text == "No"


def test_yes_but_sponsorship_option_not_chosen():
    a = bank("US").answer("Are you legally authorised to work full-time in the country where this job is based?", "select",
                          ["Yes", "Yes, but I will need sponsorship in the future.", "No"])
    assert a.text == "No"


def test_never_claims_us_work_rights():
    a = bank("IN").answer("Will you now or in the future require sponsorship or a visa transfer for employment visa status (ie: H-1B visa)?*", "select",
                          ["Yes, I require sponsorship or a visa transfer (eg: H-1B)",
                           "No, I can work for any US employer without sponsorship (eg: US citizen, permanent resident, EAD, etc.)"])
    assert a.text.startswith("Yes")


def test_india_is_not_indiana():
    assert pick_option(["US - Indiana", "US - Iowa"], "India") is None
    assert bank("US").answer("Current Location*", "select", ["US - Indiana", "US - Iowa", "Other", "International"]).text in ("Other", "International")


def test_employment_dates_are_current_job():
    b = bank("US")
    assert b.answer("Employment Start date year*", "text", []).text == "2026"
    assert b.answer("Employment Start date month*", "text", []).text == "July"
    assert b.answer("Employment End date year*", "text", []).origin == "pending"


def test_no_is_not_north_korea():
    assert pick_option(["North Korea", "Cuba", "None of these"], "No") == "None of these"
    assert pick_option(["Norway", "No", "Yes"], "No") == "No"


def test_guard_blocks_untrue_answers():
    from jobagent.guard import problems
    F = lambda q, a: {"q": q, "a": a, "origin": "rule"}  # noqa: E731
    bad = [("US", "Are you authorized to work in the United States, without being sponsored?*", "Yes"),
           ("DE", "Are you legally authorised to work full-time in the country where this job is based?", "Yes, but I will need sponsorship in the future."),
           ("NL", "Do you need a work visa?", "No"),
           ("IN", "Will you require sponsorship (H-1B)?", "No, I can work for any US employer without sponsorship (eg: US citizen, permanent resident, EAD)"),
           ("IN", "Current Location*", "US - Indiana"),
           ("GB", "Are you a citizen of, or located in, any of the following countries?", "North Korea")]
    ok = [("US", "Will you require Stripe to sponsor you for a work permit now or in the future?", "Yes"),
          ("DE", "Do you have a valid Working Permit for Germany?", "No"),
          ("IN", "Do you require sponsorship?", "No"),
          ("DE", "Are you legally authorized to work in the country which you reside?", "Yes"),
          ("US", "Can you provide verification of both your identity and authorization to work in the United States?", "Yes"),
          ("DE", "I hereby authorize ASM to contact references", "Yes"),
          ("US", "Are you a citizen of Cuba, Iran, North Korea?", "No"),
          ("DE", "Country", "India"), ("DE", "Country code", "+91"), ("DE", "City", "Pune")]
    for cc, q, a in bad:
        assert problems([F(q, a)], cc), q
    for cc, q, a in ok:
        assert not problems([F(q, a)], cc), q


def test_guard_generic_country_follows_job():
    from jobagent.guard import problems
    F = lambda q, a: {"q": q, "a": a, "origin": "rule"}  # noqa: E731
    assert not problems([F("Are you legally authorized to work in the country in which you are applying?*", "Yes")], "IN")
    assert problems([F("Are you legally authorized to work in the country in which you are applying?*", "Yes")], "GB")
    assert problems([F("Are you legally authorized to work in the country in which you are applying?*", "Yes")], "")


def test_audit_round2_options():
    b = bank("US")
    assert b.answer("Are you able to work from a Sierra office listed for this role?", "select",
                    ["Yes, I am based in one of Sierra's office locations", "Yes, I am willing to relocate", "No"]).text == "Yes, I am willing to relocate"
    assert b.answer("Do you currently live in, or plan to relocate to, the specified location?", "select",
                    ["Yes, I live here", "Yes, I plan to relocate", "No"]).text == "Yes, I plan to relocate"
    assert b.answer("Are you located within 120 miles of the New York, Atlanta or London office?", "select",
                    ["New York", "Atlanta", "London", "No"]).text == "No"
    assert b.answer("How did you learn about this job?", "select", ["College Careers Page / Event", "Company Website", "Other"]).text == "Company Website"
    b.job_country = "PL"
    assert b.answer("Do you have the right to stay in Poland based on one of the following options?", "select",
                    ["Polish citizenship", "EU citizenship", "Other Legal Basis", "I do not have the right"]).text == "I do not have the right"
    b.job_country = "GB"
    assert b.answer("Preferred locations (with existing right to work)", "select",
                    ["UK - Cambridge (I have the right to work in the UK)", "None"]).text == "None"
    assert b.answer("Please list all countries of which you are a citizen", "text", []).text == "India"
    assert b.answer("Please list any additional countries of which you are a lawful permanent resident", "text", []).text == "None"
    b.job_country = "DE"
    assert b.answer("What country are you based in?*", "text", []).text == "India"


def test_guard_blocks_false_residence_options():
    from jobagent.guard import problems
    assert problems([{"q": "Do you currently live in the location?", "a": "Yes, I live here", "origin": "rule"}], "US")
    assert problems([{"q": "Preferred locations", "a": "UK - Cambridge (I have the right to work in the UK)", "origin": "rule"}], "GB")
    assert not problems([{"q": "Where do you live?", "a": "I am based in Pune, India", "origin": "rule"}], "GB")


def test_hold_permit_and_this_country_options():
    b = bank("DE")
    assert b.answer("Do you require a visa/work permit to work in the EU?*", "select",
                    ["Yes, I require a visa/work permit", "No, because I hold a valid work permit (Normal work permit (Germany))",
                     "No, because I hold a EU citizenship."]).text.startswith("Yes")
    b.job_country = "PL"
    assert b.answer("Do you currently have, and will you continue to have, the legal right to work in the country where you are applying?", "select",
                    ["Yes, I am legally authorized to work in this country and do not require sponsorship",
                     "Yes, but I will require sponsorship in the future", "No, I require sponsorship"]).text.startswith("No")


def test_single_statement_option_counts_as_agreeing():
    b = bank("US")
    a = b.answer("Please read the arbitration agreement below*", "select", ["I will read the arbitration agreement below."])
    assert a.text == "I will read the arbitration agreement below."


def test_school_alternatives_end_with_other():
    b = AnswerBank(db.connect(tempfile.mktemp()), {**persona(),
                   "education": {"school": "Example Institute of Management (EIM)", "school_search": ["Example"]}}, None, use_llm=False)
    t = b.answer("School*", "text", []).text
    assert t.startswith("Example Institute of Management") and t.endswith("0 - Other|Other")
    assert b.answer("School*", "select", ["Harvard University", "0 - Other"]).text == "0 - Other"


def test_ack_boxes_never_claim_facts():
    from jobagent.apply import ACK_BOX, CLAIM_BOX, MARKETING_BOX
    ok = lambda l: bool(ACK_BOX.search(l)) and not MARKETING_BOX.search(l) and not CLAIM_BOX.search(l)  # noqa: E731
    assert ok("I have read and accept the privacy policy*")
    assert ok("By submitting I certify the information is true and complete")
    assert not ok("I confirm I have the right to work in the UK*")
    assert not ok("I am not a robot")
    assert not ok("I agree to receive marketing emails")


def test_ai_none_is_an_answer():
    b = bank("US")
    b.fb = type("F", (), {"all_numbers": set()})()
    assert b._vet("None", "Please list any other countries of permanent residence", []) == "None"
    assert b._vet(None, "x", []) is None


def test_dec13_stated_answers():
    p = {**persona(), "gpa_bachelor": "8.1/10", "gpa_mba": "3.6/4", "financial_adverse_history": "No",
         "dismissed_from_employment": "No", "b2b_portal_roadmap": "Yes", "hardware_software_programs": "Yes",
         "experimentation_tools": "In-house experimentation tools only", "adjustments": "No"}
    b = AnswerBank(db.connect(tempfile.mktemp()), p, None, use_llm=False)
    assert b.answer("If you're less than 3 years out of school, what is your undergraduate GPA?*", "text", []).text == "8.1/10"
    assert b.answer("What was your MBA GPA?", "text", []).text == "3.6/4"
    assert b.answer("In the last 5 years, have you had any CCJs, IVAs, bankruptcies or debt management plans?", "select", ["Yes", "No"]).text == "No"
    assert b.answer("Have you been dismissed from any employment in the past five years?", "select", ["Yes", "No"]).text == "No"
    assert b.answer("Have you coordinated programs involving both hardware and software teams?", "select", ["Yes", "No"]).text == "Yes"
    assert b.answer("¿Has trabajado con plataformas de experimentación y feature flags (Optimizely, VWO o similares)?", "select", ["Sí", "No"]).text == "Sí"


def test_skipped_questions_dec13():
    b = bank("FR")
    assert b.answer("Es-tu autorisé à travailler en France ? *", "select", ["Oui", "Non"]).text == "Non"
    b.job_country = "US"
    assert b.answer("Have we met you at one of our events? If so, which one(s)? *", "text", []).text == "No"
    assert b.answer("What funding stages (if any) do you have experience in?", "select", ["Seed", "Series A", "Public company"]).text == "Public company"


def test_laptop_and_learning():
    p = {**persona(), "laptop_preference": "Mac"}
    b = AnswerBank(db.connect(tempfile.mktemp()), p, None, use_llm=False)
    assert b.answer("If we end up being a match, what kind of laptop would you prefer?", "select", ["Windows", "Mac (macOS)", "Linux"]).text == "Mac (macOS)"
    from types import SimpleNamespace
    from jobagent.apply import _learn_from_you
    job = SimpleNamespace(company="Joko")
    saved = _learn_from_you(b, job, {"Notice period": ""}, {"Notice period": "Immediately", "Why Joko?": "I love Joko", "Email": "x@y.z",
                                                             "Which tools do you use for roadmapping?": "Jira, Confluence"})
    assert "Which tools do you use for roadmapping?" in saved and "Why Joko?" not in saved and "Email" not in saved
    assert b.answer("Which tools do you use for roadmapping?", "text", []).text == "Jira, Confluence"


def test_swedish_and_other_language_basics():
    b = AnswerBank(db.connect(tempfile.mktemp()), {**persona(),
                   "why_pm": "I'm drawn to {company} and to this {role} role."}, None, use_llm=False)
    b.job_country = "SE"
    P = b.profile
    assert b.answer("Förnamn*", "text", []).text == P["first_name"]
    assert b.answer("Efternamn*", "text", []).text == P["last_name"]
    assert b.answer("E-post*", "text", []).text == P["email"]
    assert b.answer("Skriv några rader varför just du vill bli vår nya kollega!*", "textarea", []).text
    assert b.answer("Write a few lines about why you want to become our new colleague!", "textarea", []).text


def test_greenhouse_extra_employment_and_education_blocks():
    prof = {**persona(),
            "education_bachelor": {"degree": "Bachelor of Engineering (B.E.)", "discipline": "Computer Science"}}
    b = AnswerBank(db.connect(tempfile.mktemp()), prof, None, use_llm=False)
    b.job_country = "US"
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
    assert b.answer("Employment block 1: Company name*", "text", []).text == "Globex"
    assert b.answer("Employment block 1: Start date month*", "select", months).text == "August"
    assert b.answer("Employment block 1: End date year*", "text", []).text == "2026"
    assert b.answer("Employment block 2: Company name*", "text", []).text == "Initech"
    assert b.answer("Employment block 2: Start date year*", "text", []).text == "2020"
    assert b.answer("Employment block 3: Company name*", "text", []).origin == "pending"     # no fourth job: never invented
    assert b.answer("Education block 1: Degree*", "select", ["Bachelor's Degree", "Master's Degree"]).text == "Bachelor's Degree"


def test_business_location_and_emea_salary():
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = "PL"
    assert b.answer("Do you run a business and are you able to issue invoices? *", "radio", ["Yes", "No"]).text == "No"
    b.job_country, b.job_location = "", "Yerevan, Erevan, Armenia; Remote"
    b.profile = {**b.profile, "work_from": "job office"}
    a = b.answer("What is your preferred work location? *", "checkbox",
                 ["Armenia (Yerevan, Erevan, Armenia)", "Ireland (Dublin, Leinster, Ireland)", "Netherlands (Amsterdam, North Holland, Netherlands)"])
    assert a.text.startswith("Netherlands")
    b.job_title = "Senior Product Manager - 100% Remote - EMEA"
    b.profile = {**b.profile, "salary_expectations": {"EUR": "68000"}}
    assert b.answer("What is your expected annual total compensation range (excluding equity)? Please specify a minimum and maximum. *", "text", []).text


def test_marketing_optins_no_and_recent_employer_title():
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = "ES"
    assert b.answer("Do you consent to receiving text messages from us regarding career opportunities?", "radio", ["Yes", "No"]).text == "No"
    assert b.answer("Who was your most recent employer/title?", "text", []).text.startswith("Acme Bank, ")
    assert b.answer("I have read and agree to the privacy policy", "checkbox", []).text      # consent boxes still ticked


def test_residence_sponsorship_and_employer_support_option():
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = "SG"
    assert b.answer("Will you require employer sponsorship for a work visa or work permit in the country where you currently reside or are currently based?*",
                    "select", ["Yes", "No"]).text == "No"
    assert b.answer("Will you require sponsorship to work in Singapore?", "select", ["Yes", "No"]).text == "Yes"
    b.job_country = "PL"
    a = b.answer("Do you have the legal right to work in the country where this role is based without the need for employer support?*", "select",
                 ["Yes, I am legally authorized to work in this country and do not require employer support (e.g., visa or work permit) now or in the future",
                  "No, I will require employer support (e.g., visa or work permit) now or in the future"])
    assert a.text.startswith("No")


def test_rights_to_work_variants_abroad_are_no():
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = "SE"
    for q in ("Do you hold a valid work permit in Sweden or are you an EU/EEA citizen? We currently do not offer visa sponsorship.",
              "Do you hold the legal authority to work in the country where this role is based NOT requiring Sponsorship /VISA?",
              "Do you have the relevant rights to work in the location where the role is based?*"):
        assert b.answer(q, "select", ["Yes", "No"]).text == "No", q


def test_need_sponsorship_long_options_and_based_plus_office():
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = "CA"
    a = b.answer("Will you now or in the future require sponsorship for work authorization?*", "select",
                 ["No, I can work for any employer in the offer location without sponsorship", "Yes, I will require sponsorship now or in the future"])
    assert a.text.startswith("Yes")
    b.job_country = "NL"
    assert "Pune" in b.answer("Where are you currently based, and are you comfortable with a hybrid setup at our HQ office?", "text", []).text


def test_ai_context_hides_current_pay_and_spells_out_statements():
    prof = {**persona(), "b2b_portal_roadmap": "Yes"}
    b = AnswerBank(db.connect(tempfile.mktemp()), prof, None, use_llm=False)
    from jobagent.factbank import FactBank
    b.fb = FactBank([]); b.fb.skills = {"sql": "SQL", "jira": "Jira"}
    ctx = b._context()
    assert "30 LPA" not in ctx and "B2B / SaaS product" in ctx


def test_confirm_current_location_free_text():
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = "GB"
    assert b.answer("Please can you confirm your current location?", "text", []).text == "Pune, India"
