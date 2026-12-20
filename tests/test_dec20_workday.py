""
import re
from tests.persona import persona
import tempfile
import pytest
import yaml

SKILLS = """<html><body><div data-automation-id="formField-skills"><label>Type to Add Skills</label>
<ul data-automation-id="selectedItemList">
 <li data-automation-id="selectedItem"><div data-automation-id="promptSelectionLabel">Product Management (Suggested)</div><div role="button" data-automation-id="DELETE_charm" onclick="this.parentElement.remove()">x</div></li>
 <li data-automation-id="selectedItem"><div data-automation-id="promptSelectionLabel">Java (Programming Language) (Suggested)</div><div role="button" data-automation-id="DELETE_charm" onclick="this.parentElement.remove()">x</div></li>
 <li data-automation-id="selectedItem"><div data-automation-id="promptSelectionLabel">Scrum</div><div role="button" data-automation-id="DELETE_charm" onclick="this.parentElement.remove()">x</div></li>
</ul><input data-automation-id="searchBox"></div></body></html>"""

BLOCKS_OUTSIDE = """<html><body>
<div role="group" aria-labelledby="Work-Experience-section"><h3 id="Work-Experience-section">Work Experience</h3><button data-automation-id="add-button">Add Another</button></div>
<h4>Work Experience 1</h4><button>Delete</button>
<div data-automation-id="formField-jobTitle"><label>Job Title</label><input value="Lead Product Analyst"></div>
<div data-automation-id="formField-currentlyWorkHere"><label for="workExperience-1--currentlyWorkHere">I currently work here</label><input type="checkbox" id="workExperience-1--currentlyWorkHere"></div>
<div role="group" aria-labelledby="Education-section"><h3 id="Education-section">Education</h3><button data-automation-id="add-button" onclick="document.body.insertAdjacentHTML('beforeend','<h4>Education 9</h4>')">Add</button></div>
<h4>Education 1</h4><button>Delete</button><div data-automation-id="formField-school"><label>School</label><input value="EIM"></div>
<h4>Education 2</h4><button>Delete</button><div data-automation-id="formField-school"><label>School</label><input value="Sample"></div>
<h3>Skills</h3></body></html>"""


def _browser():
    sp = pytest.importorskip("playwright.sync_api")
    return sp


def test_suggested_skills_removed_own_kept():
    sp = _browser()
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = b.new_page(); pg.set_content(SKILLS)
        A._TRACE_PKG[0] = None
        assert A._wd_drop_suggested(pg) == 2
        body = pg.inner_text("body")
        assert "Suggested" not in body and "Scrum" in body
        b.close()


def test_blocks_found_outside_group_none_added_current_ticked():
    sp = _browser()
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = b.new_page(); pg.set_content(BLOCKS_OUTSIDE)
        A._TRACE_PKG[0] = None
        bank = type("B", (), {"profile": {"work_history": [{"end": "present"}, {}, {}], "education_bachelor": {"school": "x"}}})()
        A._wd_add_blocks(pg, bank)
        assert pg.evaluate(A.WD_BLOCKS_JS, "Education-section")["n"] == 2       # nothing added on top of the two
        assert pg.evaluate(A.WD_BLOCKS_JS, "Work-Experience-section")["n"] == 1
        assert pg.is_checked("#workExperience-1--currentlyWorkHere")
        b.close()


def test_workday_confirmation_wording():
    pat = (r"application (has )?(been )?(successfully )?(been )?submitted|thank you for applying|successfully (been )?submitted|"
           r"congratulations!?\s+your application")
    assert re.search(pat, "Congratulations!\nYour application has successfully been submitted.", re.I)
    assert re.search(pat, "Your application has been submitted", re.I)


def bank(cc="SE"):
    from jobagent import db
    from jobagent.answers import AnswerBank
    b = AnswerBank(db.connect(tempfile.mktemp()), persona(), None, use_llm=False)
    b.job_country = cc
    return b


def test_previous_been_employed_and_current_location():
    q = "Have you previous been employed or are you currently employed as external consultant with Husqvarna Group?*"
    assert bank().answer(q, "radio", ["Yes", "No"], "Husqvarna AB", "PM", "x").text == "No"
    assert bank("GB").answer("Employment block 0: Location*", "text", []).text == "Pune, India"
    assert bank("GB").answer("Employment block 1: Location*", "text", []).origin == "pending"


def test_salary_bands_with_currency_signs_and_student():
    from jobagent.answers import _range_pick
    o = ["- €40,000", "€41,000 - €50,000", "€71,000 - €80,000", "€81,000 - €90,000", "€101,000+"]
    assert _range_pick(o, 76000) == "€71,000 - €80,000"
    assert _range_pick(o, 30000) == "- €40,000"
    b = bank("AT"); b.profile = dict(b.profile, salary_expectations={"EUR": 76000})
    assert b.answer("What are your salary expectations?*", "select", o, "Bitpanda", "PM", "x").text == "€71,000 - €80,000"
    assert bank("IN").answer("Still Student?", "select", ["Yes", "No"], "Tekion", "PM", "x").text == "No"


def test_ey_question_no_and_skills_and_role_description(tmp_path):
    from jobagent.factbank import FactBank
    b = bank("US")
    q = "Do you currently work for, or have you in the past two years worked for, Capital One's independent accounting firm, Ernst & Young?"
    assert b.answer(q, "radio", ["Yes", "No"], "Capital One", "PM", "x").text == "No"
    fb = FactBank.__new__(FactBank)
    fb.skills = {"agile": "Agile", "sql": "SQL"}
    fb.role_bullets = {"acme|2026–Present": ["Own the product roadmap.", "Launched a self-service product experience."]}
    b.fb = fb
    assert b.answer("Type to Add Skills", "text", [], "Target", "PM", "x").text == "Agile|SQL"
    assert b.answer("Employment block 0: Role Description*", "text", []).text == "Own the product roadmap. Launched a self-service product experience."


NO_ITEMS = """<html><body><div data-automation-id="formField-school"><label>School or University<abbr>*</abbr></label>
<div data-automation-id="multiSelectContainer"><input data-automation-id="searchBox" id="s"></div></div>
<div id="list"><div data-automation-id="promptOption">No Items.</div></div>
<script>document.getElementById('s').addEventListener('keydown', e => { if (e.key === 'Enter') {
  document.getElementById('list').innerHTML = '<div data-automation-id="promptOption">Example Institute of Management</div>'; } });</script>
</body></html>"""


def test_no_items_placeholder_is_searched():
    sp = _browser()
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            br = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = br.new_page(); pg.set_content(NO_ITEMS)
        A._TRACE_PKG[0] = None

        class Bank:
            field_required = True
            def answer(self, q, *a):
                return type("A", (), {"text": "Example Institute of Management|Other", "origin": "rule"})()
        job = type("J", (), {"company": "C", "title": "T", "id": "x"})()
        pg.click("#s")
        got = A._wd_choose(pg, "prompt", "Education block 0: School or University", Bank(), job, True, "#s")
        assert got == "Example Institute of Management"
        br.close()
