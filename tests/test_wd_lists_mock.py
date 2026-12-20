""
import pytest

HTML = """<html><body>
<div data-automation-id="formField-countryPhoneCode"><label>Country Phone Code<abbr>*</abbr></label>
 <div data-automation-id="multiselectInputContainer"><ul data-automation-id="selectedItemList"><li><div data-automation-id="promptSelectionLabel">India (+91)</div></li></ul>
 <input data-automation-id="searchBox" aria-required="true" placeholder="Search"></div></div>
<div data-automation-id="formField-source"><label>How Did You Hear About Us?<abbr>*</abbr></label>
 <div data-automation-id="multiselectInputContainer"><input data-automation-id="searchBox" aria-required="true" placeholder="Search"></div></div>
</body></html>"""


def test_workday_new_list_markup():
    sp = pytest.importorskip("playwright.sync_api")
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = b.new_page(); pg.set_content(HTML)
        f = {x["label"]: x for x in pg.evaluate(A.WD_FIELDS_JS)}
        assert f["Country Phone Code"]["empty"] is False and f["How Did You Hear About Us?"]["empty"] is True
        A._TRACE_PKG[0] = None
        assert A._wd_still_open(pg, ["Country Phone Code*", "How Did You Hear About Us?*"]) == ["How Did You Hear About Us?*"]
        b.close()


BLOCKS = """<html><body><h3>Education</h3><h4>Education 1</h4>
<div data-automation-id="formField-school"><label>School or University<abbr>*</abbr></label>
 <div data-automation-id="multiselectInputContainer"><input data-automation-id="searchBox" aria-required="true"></div></div>
<div data-automation-id="formField-degree"><label>Degree<abbr>*</abbr></label><button aria-haspopup="listbox">Masters</button></div>
<h4>Education 2</h4>
<div data-automation-id="formField-degree"><label>Degree<abbr>*</abbr></label><button aria-haspopup="listbox">Masters</button></div>
<h3>Languages</h3>
<div data-automation-id="formField-lang"><label>Language</label><button aria-haspopup="listbox">Select One</button></div>
</body></html>"""


def test_workday_block_labels():
    sp = pytest.importorskip("playwright.sync_api")
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = b.new_page(); pg.set_content(BLOCKS)
        labels = [(x["label"], x.get("value")) for x in pg.evaluate(A.WD_FIELDS_JS)]
        assert labels == [("Education block 0: School or University", None), ("Education block 0: Degree", "Masters"),
                          ("Education block 1: Degree", "Masters"), ("Language", "Select One")]
        b.close()


EMPTY_LIST = """<html><body>
<div data-automation-id="formField-source"><label>How Did You Hear About Us?<abbr>*</abbr></label>
 <div data-automation-id="multiSelectContainer"><ul data-automation-id="selectedItemList"></ul>
 <input data-automation-id="searchBox" aria-required="true" placeholder="Search"></div></div>
</body></html>"""


def test_empty_selected_item_list_is_not_an_answer():
    ""
    sp = pytest.importorskip("playwright.sync_api")
    from jobagent import apply as A
    with sp.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = b.new_page(); pg.set_content(EMPTY_LIST)
        f = {x["label"]: x for x in pg.evaluate(A.WD_FIELDS_JS)}
        assert f["How Did You Hear About Us?"]["empty"] is True
        b.close()
