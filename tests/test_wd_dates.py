""
import pytest

DATES = """<html><body><h4>Work Experience</h4><h5 id="Work-Experience-1-panel">Work Experience 1</h5>
<div data-automation-id="formField-startDate"><fieldset><legend><label>From<abbr>*</abbr></label></legend>
 <div data-automation-id="dateInputWrapper" role="group">
  <input data-automation-id="dateSectionMonth-input" aria-required="true" style="width:0.1px;height:0.2px;padding:0;border:0" value="">
  <input data-automation-id="dateSectionYear-input" aria-required="true" style="width:0.1px;height:0.2px;padding:0;border:0" value="">
 </div><div style="height:20px">MM/YYYY</div></fieldset></div>
<h4>Education</h4><h5 id="Education-1-panel">Education 1</h5>
<div data-automation-id="formField-firstYearAttended"><fieldset><legend><label>From</label></legend>
 <div data-automation-id="dateInputWrapper" role="group">
  <input data-automation-id="dateSectionYear-input" style="width:0.1px;height:0.2px;padding:0;border:0" value="">
 </div><div style="height:20px">YYYY</div></fieldset></div>
<script>
 const m = document.querySelector('[data-automation-id=dateSectionMonth-input]'), y = document.querySelectorAll('[data-automation-id=dateSectionYear-input]')[0];
 m.addEventListener('keydown', e => { if (/\\d/.test(e.key)) { e.preventDefault(); m.value = (m.value + e.key).replace(/^0/, ''); if ((m.dataset.n = (+(m.dataset.n || 0) + 1)) >= 2) y.focus(); } });
</script></body></html>"""


def test_answers_employment_dates():
    from jobagent.answers import AnswerBank
    b = AnswerBank.__new__(AnswerBank)
    b.profile = {"work_history": [{"company": "Acme Bank", "title": "Lead Product Analyst", "start": "2026-07", "end": "present"},
                                  {"company": "Globex", "title": "Product Manager", "start": "2025-08", "end": "2026-06"}]}
    ba = lambda q: (b._block_answer(q, []) or type("A", (), {"text": None})()).text
    assert ba("Employment block 0: From") == "07/2026"
    assert ba("Employment block 0: To") is None                  # current job: never a made-up end date
    assert ba("Employment block 1: From") == "08/2025" and ba("Employment block 1: To") == "06/2026"
    assert ba("Employment block 0: Role Description") is None    # not the job title
    assert ba("Employment block 1: Job Title") == "Product Manager"


def test_workday_date_boxes():
    sp = pytest.importorskip("playwright.sync_api")
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            br = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = br.new_page(); pg.set_content(DATES)
        f = {x["label"]: x for x in pg.evaluate(A.WD_FIELDS_JS)}
        assert f["Employment block 0: From"]["kind"] == "date" and f["Employment block 0: From"]["month"] is True
        assert f["Employment block 0: From"]["required"] and f["Employment block 0: From"]["empty"]
        assert f["Education block 0: From"]["month"] is False

        class Bank:
            def answer(self, q, *a):
                return type("A", (), {"text": {"Employment block 0: From": "07/2026", "Education block 0: From": "2024"}.get(q, ""),
                                      "origin": "rule"})()
        A._TRACE_PKG[0] = None
        job = type("J", (), {"company": "C", "title": "T", "id": "x"})()
        assert A._wd_date(pg, f["Employment block 0: From"], Bank(), job) == "07/2026"
        assert A._wd_date(pg, f["Education block 0: From"], Bank(), job) == "2024"
        f2 = {x["label"]: x for x in pg.evaluate(A.WD_FIELDS_JS)}
        assert not f2["Employment block 0: From"]["empty"] and f2["Employment block 0: From"]["value"] == "7/2026"
        br.close()


BLOCKS3 = """<html><body>
<div role="group" aria-labelledby="Education-section"><h3 id="Education-section">Education</h3>
 <h4>Education 1</h4><button onclick="this.parentElement.removeChild(this.nextElementSibling)">Delete</button>
 <div data-automation-id="formField-school"><label>School</label><input value="Example Institute of Management"></div>
 <h4>Education 2</h4><button>Delete</button>
 <div data-automation-id="formField-school"><label>School</label><input value="Sample Institute of Technology"></div>
 <h4 id="h3">Education 3</h4><button id="d3" onclick="['h3','f3','d3'].forEach(i=>document.getElementById(i).remove())">Delete</button>
 <div id="f3" data-automation-id="formField-school"><label>School</label><input value=""></div>
 <button data-automation-id="add-button">Add Another</button>
</div>
<div role="group" aria-labelledby="Work-Experience-section"><h3 id="Work-Experience-section">Work Experience</h3>
 <h4>Work Experience 1</h4><button>Delete</button><div data-automation-id="formField-jobTitle"><label>Job Title</label><input value="Lead Product Analyst"></div>
 <h4>Work Experience 2</h4><button>Delete</button><div data-automation-id="formField-jobTitle"><label>Job Title</label><input value="Product Manager"></div>
 <h4>Work Experience 3</h4><button>Delete</button><div data-automation-id="formField-jobTitle"><label>Job Title</label><input value="Senior Engineer"></div>
 <h4>Work Experience 4</h4><button>Delete</button><div data-automation-id="formField-jobTitle"><label>Job Title</label><input value="Application Engineer I"></div>
</div></body></html>"""


def test_workday_blocks_counted_and_empty_extra_deleted():
    sp = pytest.importorskip("playwright.sync_api")
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            br = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = br.new_page(); pg.set_content(BLOCKS3)
        A._TRACE_PKG[0] = None
        bank = type("B", (), {"profile": {"work_history": [{}, {}, {}], "education_bachelor": {"school": "x"}}})()
        A._wd_add_blocks(pg, bank)
        ed = pg.evaluate(A.WD_BLOCKS_JS, "Education-section")
        we = pg.evaluate(A.WD_BLOCKS_JS, "Work-Experience-section")
        assert ed["n"] == 2                     # the empty third block went, nothing was added
        assert we["n"] == 4
        br.close()


def test_current_job_box_label_with_block_prefix():
    import re
    pat = r"\s*(?:employment block (\d+):\s*)?(current (role|job|position|employer)|i (currently )?work here)\s*\*?\s*"
    m0 = re.fullmatch(pat, "Employment block 0: I currently work here", re.I)
    m1 = re.fullmatch(pat, "Employment block 1: I currently work here", re.I)
    assert m0 and m0.group(1) == "0" and m1 and m1.group(1) == "1"
    assert re.fullmatch(pat, "Current role", re.I).group(1) is None
