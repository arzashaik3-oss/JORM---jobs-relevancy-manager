""
import pytest

HTML = """<main><form>
<fieldset><legend>Do you have experience owning/driving roadmap strategy and definition?*</legend>
 <div><label><div><div><input type="radio" name="a" value="1" style="width:0;height:0;opacity:0">Yes</div></div></label>
      <label><div><div><input type="radio" name="a" value="2" style="width:0;height:0;opacity:0">No</div></div></label></div></fieldset>
<label id="x-label">What is the highest level of education that you have completed?*</label>
<button type="button" id="x-toggle-button" aria-haspopup="listbox" aria-labelledby="x-label x-toggle-button">Select an option</button>
<ul id="x-menu" role="listbox"><li role="option" onclick="document.getElementById('x-toggle-button').innerText=this.innerText">Bachelor's degree or equivalent</li>
<li role="option" onclick="document.getElementById('x-toggle-button').innerText=this.innerText">Master's degree or equivalent</li></ul>
<button>Job-specific questions
incomplete</button>
</form></main>"""


class Bank:
    field_required = False

    def answer(self, q, kind, opts, *a):
        from jobagent.answers import Answer
        return Answer("Yes", 0.9, "rule") if "roadmap" in q else Answer("Master's degree or equivalent", 0.9, "rule")


class Job:
    company, title, id = "Amazon", "PM", "x"


def test_atoz_fill():
    sp = pytest.importorskip("playwright.sync_api")
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = b.new_page(); pg.set_content(HTML)
        assert [s["name"] for s in pg.evaluate(A.ATOZ_STEPS_JS)] == ["Job-specific questions"]
        rep = {"filled": [], "unanswered": []}
        assert A._atoz_fill(pg, Bank(), Job(), rep) == []
        assert pg.evaluate("document.querySelector('input[value=\"1\"]').checked")
        assert pg.inner_text("#x-toggle-button") == "Master's degree or equivalent"
        b.close()
