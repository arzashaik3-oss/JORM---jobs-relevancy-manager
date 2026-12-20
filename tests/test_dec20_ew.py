import tempfile

import yaml

from tests.persona import persona

from jobagent import db
from jobagent.answers import AnswerBank


def bank():
    p = {**persona(), "sql_level": "Advanced", "analytics_tools": ["Tableau"],
         "stated_tools": {"VBA": "Advanced"}, "topic_years": {"data analysis": 5, "process improvement": 2}}
    b = AnswerBank(db.connect(tempfile.mktemp()), p, None, use_llm=False)
    b.job_country = "JP"
    return b


def test_his_stated_skills_and_topic_years():
    b = bank()
    assert b.answer("Do you have 5+ years of data analysis experience?", "radio", ["Yes", "No"]).text == "Yes"
    assert b.answer("Do you have 2+ years of experience in process improvements?", "radio", ["Yes", "No"]).text == "Yes"
    assert b.answer("Do you have 8+ years of data analysis experience?", "radio", ["Yes", "No"]).text == "No"
    assert b.answer("Do you have knowledge of SQL and VBA at an advanced level?", "radio", ["Yes", "No"]).text == "Yes"

    assert b.answer("Do you have knowledge of SQL and Python at an advanced level?", "radio", ["Yes", "No"]).text != "Yes"
    assert b.answer("Do you have 5+ years of supply chain experience?", "radio", ["Yes", "No"]).text != "Yes"
