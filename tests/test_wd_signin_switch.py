""
import pytest

PAGE = """<html><body><div data-automation-id="progressBarActiveStep">Create Account/Sign In</div>
<div id="form">
 <h2>Create Account</h2>
 <input data-automation-id="email"><input data-automation-id="password" type="password"><input data-automation-id="verifyPassword" type="password">
 <input type="checkbox" data-automation-id="createAccountCheckbox">
 <button data-automation-id="createAccountSubmitButton">Create Account</button>
 <div>Already have an account?<button data-automation-id="signInLink" id="sil">Sign In</button></div>
</div>
<script>
 let clicks = 0;
 document.getElementById('sil').addEventListener('click', () => {
   clicks++; if (clicks < 2) return;                 // the first click doesn't take (as on Visa)
   document.getElementById('form').innerHTML = '<h2>Sign In</h2><input data-automation-id="email"><input data-automation-id="password" type="password">'
     + '<button data-automation-id="signInSubmitButton" id="go">Sign In</button>';
   document.getElementById('go').addEventListener('click', () => {
     const ok = document.querySelector('[data-automation-id=email]').value === 'me@x.com';
     document.body.innerHTML = ok ? '<div data-automation-id="progressBarActiveStep">My Information</div>' : '<div>Wrong email address or password</div>';
   });
 });
</script></body></html>"""


def test_sign_in_link_retried_until_form_switches(tmp_path, monkeypatch):
    sp = pytest.importorskip("playwright.sync_api")
    from jobagent import apply as A, auth
    monkeypatch.setattr(auth, "VAULT", tmp_path / "vault.json")
    monkeypatch.setenv("JOBAGENT_EMAIL", "me@x.com")
    monkeypatch.delenv("JOBAGENT_EMAIL_APP_PASSWORD", raising=False)
    v = auth.Vault(tmp_path / "vault.json")
    site = auth.site_key("https://visa.wd5.myworkdayjobs.com/Visa/job/x/apply")
    v.create(site, "me@x.com"); v.mark(site, existed=True)
    monkeypatch.setattr(auth.Vault.__init__, "__defaults__", (tmp_path / "vault.json",))
    with sp.sync_playwright() as p:
        try:
            br = p.chromium.launch()
        except Exception:  # noqa: BLE001
            pytest.skip("no browser")
        pg = br.new_page()
        pg.route("https://visa.wd5.myworkdayjobs.com/**", lambda r: r.fulfill(status=200, content_type="text/html", body=PAGE))
        pg.goto("https://visa.wd5.myworkdayjobs.com/Visa/job/x/apply")
        A._TRACE_PKG[0] = None
        job = type("J", (), {"id": "t_wd_switch", "company": "Visa"})()
        monkeypatch.chdir(tmp_path)
        ok, why = A._wd_account(pg, job)
        assert ok, why
        assert "My Information" in pg.inner_text("body")
        br.close()
