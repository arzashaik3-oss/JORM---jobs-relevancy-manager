"""Email OTP / security-code handling, end to end with a mocked Gmail inbox and a mocked Greenhouse code step."""
import email.utils
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pytest

from jobagent import auth

GH_HTML = """<html><head><style>body{{color:#333333;width:600px}} .x{{margin:1024px}}</style></head><body>
<table width="600"><tr><td><img src="https://x/logo.png" width="120"></td></tr>
<tr><td><p>Hi Sam,</p><p>Copy and paste this code into the security code field on your application to {co}:</p>
<h1 style="letter-spacing:4px">{code}</h1><p>This code expires in 10 minutes. &copy; 2026 Greenhouse</p></td></tr></table></body></html>"""


def _msg(subject, html, sender="Greenhouse <no-reply@us.greenhouse-mail.io>", when=None, plain=None):
    m = MIMEMultipart("alternative")
    m["Subject"], m["From"] = subject, sender
    m["Date"] = email.utils.format_datetime(when or datetime.now(timezone.utc))
    if plain:
        m.attach(MIMEText(plain, "plain"))
    m.attach(MIMEText(html, "html"))
    return m.as_bytes()


class FakeIMAP:
    inbox: list = []

    def __init__(self, host): pass
    def login(self, a, p): pass
    def select(self, box): pass
    def search(self, *a): return "OK", [b" ".join(str(i + 1).encode() for i in range(len(FakeIMAP.inbox)))]
    def fetch(self, mid, what): return "OK", [(b"", FakeIMAP.inbox[int(mid) - 1])]
    def logout(self): pass


@pytest.fixture
def inbox(monkeypatch, tmp_path):
    monkeypatch.setattr(auth.imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(auth, "_USED", tmp_path / "used_codes.txt")
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    FakeIMAP.inbox = []
    return FakeIMAP.inbox


def test_code_from_html_only_greenhouse_email():
    assert auth.extract_code(GH_HTML.format(co="Acme", code="aB3dE9xZ")) == "aB3dE9xZ"


def test_numeric_otp_ignores_css_and_years():
    html = '<style>.a{width:600px;color:#112233}</style><p>&copy; 2026</p><p>Your verification code is <b>482913</b></p>'
    assert auth.extract_code(html) == "482913"


def test_wait_for_picks_this_companys_code_and_never_reuses(inbox):
    now = datetime.now(timezone.utc)
    inbox += [_msg("Security code for your application to Acme", GH_HTML.format(co="Acme", code="AcmeCd12"), when=now - timedelta(seconds=90)),
              _msg("Security code for your application to OtherCo", GH_HTML.format(co="OtherCo", code="Other123"), when=now)]
    mb = auth.Mailbox("me@gmail.com", "app-pw")
    hit = mb.wait_for(now, sender_hint="greenhouse", timeout=5, poll=0, prefer="Acme")      # Acme mail is 90 s "older": clock skew tolerated
    assert hit and hit["code"] == "AcmeCd12"
    hit2 = mb.wait_for(now, sender_hint="greenhouse", timeout=5, poll=0, prefer="OtherCo")
    assert hit2["code"] == "Other123"
    assert mb.wait_for(now, sender_hint="greenhouse", timeout=1, poll=0, prefer="Acme") is None      # both codes used up


def test_wait_for_skips_old_mail(inbox):
    now = datetime.now(timezone.utc)
    inbox.append(_msg("Security code", GH_HTML.format(co="Acme", code="OldCode1"), when=now - timedelta(hours=2)))
    assert auth.Mailbox("me@gmail.com", "pw").wait_for(now, sender_hint="greenhouse", timeout=1, poll=0) is None


CODE_PAGE = """<html><body><form id="f" onsubmit="event.preventDefault(); step();">
<input id="first_name" value="Sam"><button type="submit">Submit application</button></form>
<script>
let stage = 0;
function step(){
  if (stage === 0) {
    stage = 1;
    document.body.innerHTML = '<h2>Verify your email</h2><p>We sent an 8-character security code to your email.</p>' +
      '<form id="g">' + [...Array(8).keys()].map(i => '<input id="security-input-' + i + '" maxlength="1">').join('') +
      '<button type="submit">Submit application</button></form>';
    document.getElementById('g').onsubmit = (e) => { e.preventDefault();
      const code = [...Array(8).keys()].map(i => document.getElementById('security-input-' + i).value).join('');
      document.body.innerHTML = code === window.EXPECTED ? '<h1>Thank you for applying.</h1><p>Your application has been received.</p>'
                                                          : '<p role="alert">Incorrect security code</p>';
    };
  }
}
</script></body></html>"""


@pytest.mark.parametrize("given,expect_state", [("aB3dE9xZ", "submitted"), ("WRONG123", "queued")])
def test_greenhouse_security_code_step_end_to_end(monkeypatch, tmp_path, given, expect_state):
    from playwright.sync_api import sync_playwright
    from jobagent import apply as A

    class FakeMailbox:
        configured = True
        def wait_for(self, since, sender_hint="", timeout=0, poll=0, prefer=""):
            assert sender_hint == "greenhouse" and prefer == "Acme"
            return {"code": given, "link": None, "subject": "Security code for your application to Acme"}
    monkeypatch.setattr(auth, "Mailbox", FakeMailbox)
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(CODE_PAGE)
        page.evaluate("window.EXPECTED = 'aB3dE9xZ'")
        page._ja_company = "Acme"
        btn = A._find_submit(page)
        A._click_submit(page, btn)
        state, detail = A._after_submit(page, btn, tmp_path)
        b.close()
    assert state == expect_state, detail
    if expect_state == "submitted":
        assert "security code read from Gmail" in detail


def test_otp_selftest_loop_with_mocked_smtp_and_imap(inbox, monkeypatch):
    """The live `otp-test` command, with Gmail replaced by an in-memory inbox."""
    from jobagent import otp_selftest as T

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, a, p): pass
        def sendmail(self, frm, to, raw): inbox.append(raw.encode())
    monkeypatch.setattr(T.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("JOBAGENT_EMAIL", "me@gmail.com")
    monkeypatch.setenv("JOBAGENT_IMAP_PASSWORD", "app-pw")
    assert T.run(headless=True) is True
