""
import pytest

HTML = """<form><div class="question" data-question-mandatory="true" data-question-multiple-choice="false">
<label for="r1">How many years of experience do you have as a Product Manager?<sup>*</sup><span class="sr-only">Required</span></label>
<input type="range" id="r1" name="candidate[answers_attributes][1][range]" min="0" max="20" value="0" style="display:none"></div>
<div class="question" data-question-mandatory="true" data-question-multiple-choice="false">
<label for="r2">Maîtrise de l'anglais</label><input type="range" id="r2" name="candidate[answers_attributes][2][range]" min="0" max="5" value="0" style="display:none"></div>
<div class="question" data-question-mandatory="true" data-question-multiple-choice="true"><fieldset><legend>Which agile methodologies have you worked with? (Select all that apply)</legend>
<input type="checkbox" id="c1" name="candidate[answers_attributes][3][choices][]" value="1" style="display:none"><label for="c1">Scrum</label>
<input type="checkbox" id="c2" name="candidate[answers_attributes][3][choices][]" value="2" style="display:none"><label for="c2">Kanban</label></fieldset></div></form>"""


class Bank:
    profile = {"languages": {"English": "proficient"}}

    def answer(self, q, kind, opts, *a):
        from jobagent.answers import Answer
        if "years" in q:
            return Answer("5 years", 0.9, "rule")
        if "agile" in q:
            return Answer("Scrum", 0.9, "rule")
        return Answer("", 0, "pending")


class Job:
    company, title, id = "Truvio", "PM", "x"


def test_hidden_widgets():
    sp = pytest.importorskip("playwright.sync_api")
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = b.new_page(); pg.set_content(HTML)
        rep = {"filled": [], "unanswered": []}
        A._hidden_widgets(pg, Bank(), Job(), rep)
        assert pg.eval_on_selector("#r1", "e => e.value") == "5"
        assert pg.eval_on_selector("#r2", "e => e.value") == "4"
        assert pg.eval_on_selector("#c1", "e => e.checked") and not pg.eval_on_selector("#c2", "e => e.checked")
        assert rep["unanswered"] == []
        b.close()
