""
import json
import tempfile

import yaml

from tests.persona import persona

from jobagent import db, guard
from jobagent.answers import AnswerBank
from jobagent.filter import ad_language, lacks_hard_requirement
from jobagent.scorecard import compute, render


def bank(**extra):
    p = {**persona(),
         "education": {"degree": "Master of Business Administration", "discipline": "Business Administration"},
         "education_bachelor": {"degree": "Bachelor of Engineering", "discipline": "Computer Science"},
         "eeo": {"ethnicity": "Indian|South Asian|Asian"}, "work_from": "job office", **extra}
    b = AnswerBank(db.connect(tempfile.mktemp()), p, None, use_llm=False)
    return b


def test_discipline_list_is_his_field_not_a_loose_word_match():
    b = bank()
    b.con.execute("INSERT INTO answers(key,question,answer,kind,origin,confidence,times_used,last_used) VALUES "
                  "('discipline','Discipline','Management','select','user',0.95,0,'')")
    opts = ["Accounting", "Business Administration", "Computer Science", "Human Resources Management", "Management Information Systems"]
    assert b.answer("Discipline*", "select", opts).text == "Business Administration"


def test_race_list_takes_his_specific_wording_never_asian_other():
    b = bank()
    b.con.execute("INSERT INTO answers(key,question,answer,kind,origin,confidence,times_used,last_used) VALUES "
                  "('race','Race*','Asian','select','user',0.95,0,'')")
    opts = ["Asian - Other", "Asian - Indian", "Black", "White", "Mixed: White & Asian", "Prefer not to say"]
    assert b.answer("Race*", "select", opts).text == "Asian - Indian"


def test_how_did_you_hear_from_where_the_posting_came_from():
    b = bank()
    b.job_source = "linkedin_lead"
    assert b.answer("How Did You Hear About Us?*", "select", ["Indeed", "LinkedIn", "Glassdoor", "Employee Referral"]).text == "LinkedIn"
    b.job_source = "adzuna"
    assert b.answer("How Did You Hear About Us?*", "select", ["LinkedIn", "Job Board", "Employee Referral"]).text == "Job Board"


def test_location_preference_is_never_remote():
    b = bank()
    b.job_location = "San Mateo, CA"
    got = b.answer("Location Preference *", "select", ["Remote", "Columbus Hub", "San Mateo Hub"]).text
    assert got and got != "Remote"


def test_domain_experience_from_his_employers():
    b = bank(employer_industries={"Acme Bank": ["banking", "financial services"], "Initech": ["e-commerce", "retail"]})
    assert b.answer("Do you have experience in Payments domain or Capital Market or Banking domain?", "select",
                    ["Payments", "Capital Market", "Banking", "None of above"]).text == "Banking"
    assert b.answer("Do you have experience in the healthcare industry?", "radio", ["Yes", "No"]).text == "No"


def test_essential_functions_is_his_answer_not_the_ais():
    b = bank()
    a = b.answer("Can you perform these essential functions of the job with reasonable accommodation?", "radio", ["Yes", "No"])
    assert a.origin == "pending" or not a.text
    b2 = bank(essential_functions="Yes")
    assert b2.answer("Can you perform these essential functions of the job with reasonable accommodation?", "radio", ["Yes", "No"]).text == "Yes"


def test_guard_blocks_a_location_in_another_country():
    filled = [{"q": "What is your current location? We are unable to hire candidates based in Quebec.", "a": "Canada (outside of Quebec)"}]
    assert guard.problems(filled, "US")


def test_ad_language_and_hard_requirements():
    fr = "Nous recherchons un Product Manager pour notre équipe. Vous serez en charge de la roadmap et des " * 12
    de = "Wir suchen einen Product Owner für unser Team. Du bist verantwortlich für die Roadmap und die " * 12
    en = "We are looking for a Product Manager to join our team. You will own the roadmap and the " * 12
    assert ad_language(fr) == "fr" and ad_language(de) == "de" and ad_language(en) == "en"
    assert lacks_hard_requirement("Basic qualifications: 3+ years of software development experience")
    assert not lacks_hard_requirement("5+ years of experience working with software development teams")


def test_scorecard_definitions():
    rows = [{"t": "2026-12-19 23:50:00", "job": f"s{i}", "state": "submitted", "detail": "", "ats": "ashby", "url": f"u{i}", "company": f"C{i}", "title": "PM", "country": "GB", "answers": []} for i in range(8)]
    rows += [{"t": "2026-12-20 00:10:00", "job": "f1", "state": "failed", "detail": "required questions unanswered", "ats": "workday", "company": "X", "title": "PM", "country": "GB", "answers": []},
             {"t": "2026-12-20 00:20:00", "job": "c1", "state": "closed", "detail": "closed", "ats": "workday", "company": "Y", "title": "PM", "country": "GB", "answers": []},
             {"t": "2026-12-20 00:30:00", "job": "b1", "state": "blocked", "detail": "captcha", "ats": "lever", "company": "Z", "title": "PM", "country": "GB", "answers": []},
             {"t": "2026-12-20 00:40:00", "job": "u1", "state": "unconfirmed", "detail": "no confirmation", "ats": "greenhouse", "company": "W", "title": "PM", "country": "GB", "answers": []}]
    m = compute(rows, [{"job": "s0", "verdict": "wrong"}, {"job": "s1", "verdict": "ok"}], [{"correct": True}] * 19 + [{"correct": False}])
    assert m["human_checks"] == 1 and m["eligible"] == 10 and m["submitted"] == 8 and m["application_rate"] == 80.0
    assert m["application_rate_including_human_checks"] == round(800 / 11, 1)
    assert m["error_rate"] == 10.0 and m["reliability"] == round(100 * 11 / 12, 1)
    assert m["incorrect_answers"] == 12.5 and m["decision_accuracy"] == 95.0 and m["duplicates"] == 0
    assert "Application rate" in render(m)


def test_his_answers_of_20_dec():
    b = bank(heard_about_fallback="LinkedIn", essential_functions="Yes", employee_relationships="No")
    assert b.answer("How Did You Hear About Us?*", "select", ["Glassdoor", "Indeed", "LinkedIn", "Naukri"]).text == "LinkedIn"
    assert b.answer("How Did You Hear About Us?*", "select", ["AI", "Content", "Marketing", "Referral", "Search", "Social"]).text == "Social"
    assert b.answer("How Did You Hear About Us?*", "select", ["Company Careers Site", "LinkedIn"]).text == "Company Careers Site"
    assert b.answer("Do you have any close or intimate personal relationships, or shared financial interests, with a Globex Corp employee?",
                    "radio", ["Yes", "No"]).text == "No"
    assert b.answer("Are you able to perform the essential functions of the job with or without reasonable accommodation?", "radio", ["Yes", "No"]).text == "Yes"


def test_captcha_list_one_sheet_per_run(tmp_path, monkeypatch):
    import openpyxl
    from jobagent import captcha_list as cl
    run1 = [{"t": "2026-12-19 23:50:00", "job": "a1", "state": "blocked", "detail": "hCaptcha on submit", "ats": "lever", "company": "Acme",
             "title": "PM", "country": "GB", "url": "https://jobs.lever.co/acme/1", "answers": [{"q": "Name", "a": "x"}]},
            {"t": "2026-12-19 23:55:00", "job": "a2", "state": "error", "detail": "blank page: the site refused the automated browser", "ats": "workable_jobs",
             "company": "Beta", "title": "PO", "country": "DE", "url": "https://apply.workable.com/beta/j/1", "answers": []},
            {"t": "2026-12-19 23:58:00", "job": "a3", "state": "submitted", "detail": "", "ats": "ashby", "company": "C", "title": "PM", "country": "GB", "url": "u", "answers": []}]
    monkeypatch.setattr(cl, "load_attempts", lambda: run1)
    p = str(tmp_path / "captcha_jobs.xlsx")
    path, n = cl.write(None, path=p)
    assert n == 2
    run2 = [{**run1[0], "t": "2026-12-21 23:50:00", "job": "b1"}]
    monkeypatch.setattr(cl, "load_attempts", lambda: run2)
    cl.write(None, path=p)
    wb = openpyxl.load_workbook(p)
    assert wb.sheetnames == ["Run 2026-12-21 23-50", "Run 2026-12-19 23-50"]
    ws = wb["Run 2026-12-19 23-50"]
    assert [c.value for c in ws[1]][:3] == ["#", "Company", "Role"] and ws.max_row == 3
    kinds = {ws.cell(row=r, column=7).value for r in (2, 3)}
    assert kinds == {"CAPTCHA", "site bot check"}
