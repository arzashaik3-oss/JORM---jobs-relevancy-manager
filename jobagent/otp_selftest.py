""
from __future__ import annotations

import email.utils
import os
import random
import smtplib
import string
import time
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

PAGE = """<html><body style="font-family:sans-serif;padding:40px">
<h2>jobagent OTP self-test ({kind})</h2><p>We sent a {n}-character security code to your email. Enter it below.</p>
<form id="g">{boxes}<br><br><button type="submit">Submit application</button></form>
<script>
document.getElementById('g').onsubmit = (e) => {{ e.preventDefault();
  const code = [...document.querySelectorAll('input[id^=security-input]')].map(x => x.value).join('');
  document.body.innerHTML = code === '{code}' ? '<h1>Thank you for applying.</h1><p>Your application has been received.</p>'
                                              : '<p role="alert">Incorrect security code: ' + code + '</p>';
}};
</script></body></html>"""

GH_MAIL = """<html><head><style>body{{color:#333333;width:600px}} td{{padding:24px}}</style></head><body>
<table width="600"><tr><td><p>Hi,</p><p>Copy and paste this code into the security code field on your application to {co}:</p>
<h1 style="letter-spacing:4px">{code}</h1><p>This code expires in 10 minutes. &copy; 2026 jobagent self-test</p></td></tr></table></body></html>"""
NUM_MAIL = """<html><head><style>.a{{width:600px;color:#112233}}</style></head><body><p>&copy; 2026</p>
<p>Welcome to {co} careers. Your verification code is <b>{code}</b>. It expires in 15 minutes.</p></body></html>"""


def _send(addr: str, pw: str, subject: str, html: str) -> None:
    m = MIMEMultipart("alternative")
    m["Subject"], m["From"], m["To"] = subject, addr, addr
    m["Date"] = email.utils.format_datetime(datetime.now(timezone.utc))
    m["Message-ID"] = email.utils.make_msgid()
    m.attach(MIMEText(html, "html"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(addr, pw)
        s.sendmail(addr, [addr], m.as_string())


def _one(kind: str, code: str, company: str, mail_html: str, sender_hint: str, headless: bool) -> bool:
    from playwright.sync_api import sync_playwright
    from . import apply as A
    from .auth import Mailbox
    addr, pw = os.getenv("JOBAGENT_EMAIL", ""), os.getenv("JOBAGENT_IMAP_PASSWORD", "")
    t0 = datetime.now(timezone.utc)
    print(f"\n[{kind}] 1/4 sending a test email with code {code} to {addr} ...", flush=True)
    try:
        _send(addr, pw, f"Security code for your application to {company}", mail_html.format(co=company, code=code))
    except Exception as e:  # noqa: BLE001
        print(f"[{kind}] FAIL at sending: {type(e).__name__}: {e}\n  -> JOBAGENT_EMAIL / JOBAGENT_IMAP_PASSWORD (Gmail app password) in .env")
        return False
    print(f"[{kind}] 2/4 sent. Opening the code form in Chrome ...", flush=True)
    boxes = "".join(f'<input id="security-input-{i}" maxlength="1" size="1" style="font-size:20px;width:28px">' for i in range(len(code)))
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=headless, channel="chrome")
        except Exception:  # noqa: BLE001
            b = p.chromium.launch(headless=True)
        page = b.new_page()
        page.set_content(PAGE.format(kind=kind, n=len(code), boxes=boxes, code=code))
        print(f"[{kind}] 3/4 reading Gmail over IMAP (waits up to 2 min) ...", flush=True)
        t1 = time.time()
        hit = Mailbox().wait_for(t0, sender_hint=sender_hint, timeout=120, poll=5, prefer=company)
        if not hit or not hit.get("code"):
            print(f"[{kind}] FAIL at reading: no matching email found in INBOX within 2 min "
                  "(check JOBAGENT_IMAP_PASSWORD, IMAP enabled in Gmail settings, and that the mail didn't land in Spam)")
            b.close()
            return False
        print(f"[{kind}]     found '{hit['subject']}' after {time.time() - t1:.0f}s; code read = {hit['code']}", flush=True)
        if hit["code"] != code:
            print(f"[{kind}] FAIL: read {hit['code']!r} but the email contained {code!r}")
            b.close()
            return False
        A._fill_security_code(page, hit["code"])
        A._click_submit(page, A._find_submit(page))
        page.wait_for_timeout(1000)
        ok = "Thank you for applying" in page.inner_text("body")
        print(f"[{kind}] 4/4 typed into the form and submitted -> {'PASS: form accepted the code' if ok else 'FAIL: ' + page.inner_text('body')[:120]}")
        page.wait_for_timeout(2500 if not headless else 0)
        b.close()
        return ok


def run(headless: bool = False) -> bool:
    if not (os.getenv("JOBAGENT_EMAIL") and os.getenv("JOBAGENT_IMAP_PASSWORD")):
        print("JOBAGENT_EMAIL and JOBAGENT_IMAP_PASSWORD must be set in .env")
        return False
    gh = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(8))
    num = "".join(random.choice(string.digits[1:]) for _ in range(6))
    r1 = _one("Greenhouse-style 8-char code", gh, "SelfTest Greenhouse", GH_MAIL, "greenhouse", headless)
    r2 = _one("account-style 6-digit code", num, "SelfTest Careers", NUM_MAIL, "selftest", headless)
    print(f"\nRESULT: {'PASS' if r1 and r2 else 'FAIL'}  (8-char: {'ok' if r1 else 'failed'}, 6-digit: {'ok' if r2 else 'failed'})")
    print("The two test emails are in your inbox (subject 'Security code for your application to SelfTest ...'); you can delete them.")
    return r1 and r2
