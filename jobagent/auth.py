""
from __future__ import annotations

import contextlib
import email
import imaplib
import json
import os
import re
import secrets
import string
import time
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from pathlib import Path
from urllib.parse import urlparse

VAULT = Path("data/vault.json")
OTP_RE = re.compile(r"(?<![\w.])(\d{4,8})(?![\w.])")
LINK_RE = re.compile(r"https?://[^\s\"'<>]+")
VERIFY_HINT = re.compile(r"verif|confirm|activate|validate|magic|sign[-_]?in|login|token|code", re.I)


def site_key(url: str) -> str:
    host = urlparse(url).netloc.lower().split(":")[0]
    parts = host.split(".")
    # keep vendor subdomain for ATS-hosted tenants (company.myworkdayjobs.com), else registrable domain
    return host if len(parts) >= 3 and parts[-2] in ("myworkdayjobs", "icims", "taleo", "successfactors", "workable", "bamboohr", "teamtailor") \
        else ".".join(parts[-2:])


def env_password_for(site: str) -> str:
    ""
    host = (site or "").lower()
    for k, v in os.environ.items():
        if k.startswith("JOBAGENT_PASSWORD_") and v and k != "JOBAGENT_PASSWORD_":
            name = k[len("JOBAGENT_PASSWORD_"):].lower()
            if name and name not in ("workday",) and name in host:
                return v
    return ""


def gen_password(n: int = 20) -> str:
    sets = [string.ascii_lowercase, string.ascii_uppercase, string.digits, "!@#$%*-_"]
    pw = [secrets.choice(s) for s in sets] + [secrets.choice("".join(sets)) for _ in range(n - 4)]
    secrets.SystemRandom().shuffle(pw)
    return "".join(pw)


@contextlib.contextmanager
def _file_lock(path: str):
    """Cross-platform exclusive lock (fcntl on Linux/macOS, msvcrt on Windows)."""
    with open(path, "a+") as lk:
        try:
            import fcntl
            fcntl.flock(lk, fcntl.LOCK_EX)
            unlock = lambda: fcntl.flock(lk, fcntl.LOCK_UN)  # noqa: E731
        except ImportError:
            import msvcrt
            while True:
                try:
                    lk.seek(0); msvcrt.locking(lk.fileno(), msvcrt.LK_LOCK, 1); break
                except OSError:
                    time.sleep(0.05)
            unlock = lambda: (lk.seek(0), msvcrt.locking(lk.fileno(), msvcrt.LK_UNLCK, 1))  # noqa: E731
        try:
            yield
        finally:
            unlock()


class Vault:
    """Per-site credentials. Writes re-read the file under an exclusive lock so parallel workers never lose each other's updates."""

    def __init__(self, path: Path = VAULT):
        self.path = Path(path)
        self.data = self._read()

    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        except json.JSONDecodeError:
            return {}

    def _update(self, site: str, fn):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _file_lock(str(self.path) + ".lock"):
            data = self._read()
            rec = fn(data.get(site))
            data[site] = rec
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            self.data = data
            return rec

    def get(self, site: str) -> dict | None:
        self.data = self._read()
        return self.data.get(site)

    def create(self, site: str, email_addr: str) -> dict:
        # JOBAGENT_PASSWORD (from .env) is used for every site when set; otherwise a unique random one per site.

        # an account and is used for every new one, so all Workday sites share it.
        wd = os.getenv("JOBAGENT_WORKDAY_PASSWORD") if ".myworkdayjobs.com" in site or site.endswith("myworkdayjobs.com") else ""
        pw = env_password_for(site) or wd or os.getenv("JOBAGENT_PASSWORD") or gen_password()
        return self._update(site, lambda r: r or {"email": email_addr, "password": pw, "verified": False})

    def mark(self, site: str, **kw) -> None:
        self._update(site, lambda r: {**(r or {}), **kw})


def html_to_text(text: str) -> str:
    """Emails are often HTML only: drop <style>/<script>, tags and entities so CSS numbers and markup can't be mistaken for codes."""
    import html as _h
    t = re.sub(r"(?is)<(style|script|head)\b.*?</\1>", " ", text or "")
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return _h.unescape(t)


def extract_code(text: str) -> str | None:
    """Pick the most plausible verification code from an email body (prefers numbers near 'code'/'otp')."""
    t = re.sub(r"\s+", " ", html_to_text(text) if re.search(r"<[a-zA-Z][^>]*>", text or "") else (text or ""))
    g = re.search(r"(?:security code|paste this code|this code)\b[^:]{0,120}:\s*([A-Za-z0-9]{8})\b", t, re.I)   # Greenhouse: 8 letters/digits
    if g:
        return g.group(1)
    m = re.search(r"(?:code|otp|pin|passcode|verification)[^\d]{0,40}(\d{4,8})(?!\d)", t, re.I) or \
        re.search(r"(?<!\d)(\d{4,8})(?!\d)[^\d]{0,30}(?:is your|as your)", t, re.I)
    if m:
        return m.group(1)
    nums = [n for n in OTP_RE.findall(t) if not (len(n) == 4 and 1990 <= int(n) <= 2100)]
    return nums[0] if nums else None


def extract_link(text: str) -> str | None:
    for u in LINK_RE.findall(text):
        u = u.rstrip(").,;")
        if VERIFY_HINT.search(u) and not re.search(r"unsubscribe|privacy|terms|\.(png|jpg|gif)", u, re.I):
            return u
    return None


_USED = Path("data/used_codes.txt")


def _code_used(code: str | None) -> bool:
    try:
        return bool(code) and code in _USED.read_text(encoding="utf-8").split()
    except OSError:
        return False


def _mark_used(code: str | None) -> None:
    if not code:
        return
    try:
        _USED.parent.mkdir(parents=True, exist_ok=True)
        with _USED.open("a", encoding="utf-8") as f:
            f.write(code + "\n")
    except OSError:
        pass


class Mailbox:
    def __init__(self, addr: str | None = None, password: str | None = None, host: str = "imap.gmail.com"):
        self.addr = addr or os.getenv("JOBAGENT_EMAIL", "")
        self.password = password or os.getenv("JOBAGENT_IMAP_PASSWORD", "")
        self.host = host

    @property
    def configured(self) -> bool:
        return bool(self.addr and self.password)

    @staticmethod
    def _body(msg) -> str:
        parts = []
        for p in msg.walk() if msg.is_multipart() else [msg]:
            if p.get_content_type() in ("text/plain", "text/html"):
                try:
                    parts.append(p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", "replace"))
                except Exception:  # noqa: BLE001
                    pass
        return "\n".join(parts)

    def wait_for(self, since: datetime, sender_hint: str = "", timeout: int = 120, poll: int = 6, prefer: str = "") -> dict | None:
        ""
        if not self.configured:
            return None
        since = since - timedelta(minutes=3)            # tolerate a PC clock that runs ahead of the mail server
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                im = imaplib.IMAP4_SSL(self.host)
                im.login(self.addr, self.password)
                im.select("INBOX")
                day = (since - timedelta(days=1)).strftime("%d-%b-%Y")
                _, ids = im.search(None, f'(SINCE "{day}")')
                fallback = None
                for mid in reversed(ids[0].split()[-25:]):
                    _, data = im.fetch(mid, "(RFC822)")
                    msg = email.message_from_bytes(data[0][1])
                    try:
                        when = email.utils.parsedate_to_datetime(msg["Date"])
                        if when.tzinfo is None:
                            when = when.replace(tzinfo=timezone.utc)
                        if when < since:
                            continue
                    except Exception:  # noqa: BLE001
                        continue
                    subj = "".join(s.decode(c or "utf-8", "replace") if isinstance(s, bytes) else s for s, c in decode_header(msg["Subject"] or ""))
                    frm = msg.get("From", "")
                    if sender_hint and sender_hint.lower() not in (frm + subj).lower() and not re.search(r"verif|code|confirm|otp|activate", subj, re.I):
                        continue
                    body = self._body(msg)
                    code, link = extract_code(body), extract_link(body)
                    if code and _code_used(code):
                        continue
                    if code or link:
                        hit = {"code": code, "link": link, "subject": subj}
                        named = bool(prefer) and prefer.lower().split()[0] in (subj + " " + html_to_text(body)).lower()
                        if named or not prefer:
                            im.logout()
                            _mark_used(code)
                            return hit
                        fallback = fallback or hit
                im.logout()
                if fallback and time.time() > deadline - timeout / 2:      # nothing names the company after half the wait: take the newest
                    _mark_used(fallback["code"])
                    return fallback
            except Exception:  # noqa: BLE001
                pass
            time.sleep(poll)
        return None


# ---------------------------------------------------------------- browser flow
EMAIL_SEL = "input[type=email], input[name*=email i], input[id*=email i], input[autocomplete=username]"
PASS_SEL = "input[type=password]"
OTP_SEL = "input[autocomplete=one-time-code], input[name*=code i], input[id*=code i], input[name*=otp i], input[inputmode=numeric]"


def fill_code(page, code: str) -> None:
    ""
    boxes = [b for b in page.query_selector_all(OTP_SEL + ", input[maxlength='1']") if b.is_visible()]
    def narrow(b):
        try:
            bb = b.bounding_box()
            return bool(bb) and bb["width"] < 90
        except Exception:  # noqa: BLE001
            return False
    singles = [b for b in boxes if (b.get_attribute("maxlength") or "") == "1"]
    if len(singles) < 4 and len(boxes) >= 4 and all(narrow(b) for b in boxes):
        singles = boxes                                    # one narrow box per digit without a maxlength
    if len(singles) >= len(code) >= 4:
        singles[0].click()
        page.keyboard.type(code, delay=120)               # auto-advance boxes take one key each
        page.wait_for_timeout(500)
        filled = "".join((b.input_value() or "") for b in singles[:len(code)])
        if filled != code:                                 # a page that doesn't move on by itself: one box at a time
            for ch, b in zip(code, singles):
                b.fill(ch)
        return
    page.fill(OTP_SEL, code)


def _click_text(page, pattern: str) -> bool:
    for el in page.query_selector_all("a, button, [role=button], input[type=submit]"):
        try:
            txt = (el.inner_text() or el.get_attribute("value") or "").strip()
            if re.fullmatch(pattern, txt, re.I) and el.is_visible():
                el.click()
                page.wait_for_timeout(2500)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def ensure_logged_in(page, apply_url: str, vault: Vault, mailbox: Mailbox, captcha_check, shots=None) -> tuple[bool, str]:
    ""
    n = [0]

    def shot(tag):
        if shots is None:
            return
        n[0] += 1
        try:
            page.screenshot(path=str(Path(shots) / f"signin_{n[0]}_{tag}.png"), timeout=8000)
        except Exception:  # noqa: BLE001
            pass
    for attempt in range(3):
        try:
            ok, why = _ensure_logged_in(page, apply_url, vault, mailbox, captcha_check, shot)
            break
        except Exception as e:  # noqa: BLE001
            ok, why = False, f"sign-in error {type(e).__name__}: {str(e)[:120]}"

            # while it was being read; wait for it to settle and read it again instead of failing the job
            if "context was destroyed" not in str(e) and "navigat" not in str(e).lower():
                break
            try:
                page.wait_for_load_state("domcontentloaded", timeout=15000); page.wait_for_timeout(2500)
            except Exception:  # noqa: BLE001
                pass
    shot("end_ok" if ok else "end_failed")
    if not ok and shots is not None:
        try:
            (Path(shots) / "signin_url.txt").write_text(page.url + "\n" + why + "\n" + page.inner_text("body")[:1500], encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    return ok, why


def _ensure_logged_in(page, apply_url: str, vault: Vault, mailbox: Mailbox, captcha_check, shot) -> tuple[bool, str]:
    site = site_key(page.url)
    addr = os.getenv("JOBAGENT_EMAIL", "")
    if not addr:
        return False, "JOBAGENT_EMAIL not set"
    started = datetime.now(timezone.utc) - timedelta(seconds=30)
    rec = vault.get(site)
    creating = rec is None
    rec = rec or vault.create(site, addr)
    own = env_password_for(site)
    if own and rec.get("password") != own:
        vault.mark(site, password=own)
        rec = {**rec, "password": own}

    # asks for the password of a known email is a sign-in to an existing account, never an account to create
    if creating and page.query_selector(PASS_SEL) and re.search(r"enter your password|forgot (your )?password", page.inner_text("body")[:1500], re.I) \
            and not re.search(r"create (your |an )?account|sign up|register", page.inner_text("body")[:1500], re.I):
        creating = False
        vault.mark(site, existed=True)
    if creating:
        _click_text(page, r"(create|sign up|register|new)( an)?( account)?|create account|sign up")
    elif not page.query_selector(PASS_SEL):
        _click_text(page, r"sign in|log in|login")
    if captcha_check(page):
        return False, "CAPTCHA on account page"
    e, p = page.query_selector(EMAIL_SEL), page.query_selector_all(PASS_SEL)
    shot("start")
    if e and not p:                     # two-step sign-in (Amazon jobs, Microsoft...): email first, password on the next screen
        e.fill(rec["email"])
        if not _click_text(page, r"continue|next|weiter|suivant|sign in|log in"):
            page.keyboard.press("Enter")
        try:
            page.wait_for_selector(f"{PASS_SEL}, {OTP_SEL}", timeout=12000)
        except Exception:  # noqa: BLE001
            pass
        shot("after_email")
        if captcha_check(page):
            return False, "CAPTCHA on account page"
        e, p = page.query_selector(EMAIL_SEL), page.query_selector_all(PASS_SEL)
        body0 = page.inner_text("body").lower()
        if re.search(r"create (your |an )?account|new to|sign up|set (a |your )?password|choose a password", body0) and not rec.get("existed"):
            creating = True
    if e:
        try:
            if e.is_editable() and not e.input_value():
                e.fill(rec["email"])
            elif e.is_editable() and e.input_value() != rec["email"]:
                e.fill(rec["email"])
        except Exception:  # noqa: BLE001
            pass
    for pw in p:
        pw.fill(rec["password"])
    for box in page.query_selector_all("input[type=checkbox]"):
        try:
            if box.is_visible() and not box.is_checked() and re.search(r"terms|privacy|agree|consent", box.evaluate("e=>e.closest('label,div')?.innerText||''"), re.I):
                box.check()
        except Exception:  # noqa: BLE001
            pass
    if not (_click_text(page, r"(create|sign up|register|sign in|log in|login|continue|next|submit)( account)?")):
        page.keyboard.press("Enter"); page.wait_for_timeout(2500)
    shot("after_submit")
    if captcha_check(page):
        return False, "CAPTCHA after account submit"
    body = page.inner_text("body").lower()


    if not creating and re.search(r"incorrect|invalid|wrong password|does not match|password.{0,30}(not|isn.t) (correct|right)", body):
        for env_pw in dict.fromkeys(x for x in (env_password_for(site), os.getenv("JOBAGENT_PASSWORD"), os.getenv("JOBAGENT_WORKDAY_PASSWORD")) if x and x != rec["password"]):
            fields = page.query_selector_all(PASS_SEL)
            if not fields:
                break
            for pw_ in fields:
                pw_.fill(env_pw)
            if not _click_text(page, r"(sign in|log in|login|continue|next|submit)"):
                page.keyboard.press("Enter")
            page.wait_for_timeout(3000)
            shot("env_password")
            body = page.inner_text("body").lower()
            if not re.search(r"incorrect|invalid|wrong password|does not match", body):
                vault.mark(site, password=env_pw)
                rec["password"] = env_pw
                break
    # account already exists -> sign in with the stored/shared credentials, else reset the password through the mailbox
    if creating and re.search(r"already (exists|registered|in use|have an account)|account with this email|email.{0,30}(taken|exists)", body):
        vault.mark(site, existed=True)
        _click_text(page, r"sign in|log in|login")
        for pw in page.query_selector_all(PASS_SEL):
            pw.fill(rec["password"])
        e = page.query_selector(EMAIL_SEL)
        if e and not e.input_value():
            e.fill(rec["email"])
        if not _click_text(page, r"(sign in|log in|login|continue|next|submit)"):
            page.keyboard.press("Enter"); page.wait_for_timeout(2500)
        body = page.inner_text("body").lower()
        if re.search(r"incorrect|invalid|wrong|does not match|try again", body) and mailbox.configured:
            ok2, why2 = reset_password(page, rec, mailbox, started)
            if not ok2:
                return False, why2
            body = page.inner_text("body").lower()

    if page.query_selector(OTP_SEL) or re.search(r"verify your email|check your (e-?mail|inbox)|verification (code|link)|we.ve sent", body):
        if not mailbox.configured:
            return False, "site needs email verification but JOBAGENT_IMAP_PASSWORD not set"
        try:
            from .apply import _trace
            _trace("sign-in: waiting for the emailed code")
        except Exception:  # noqa: BLE001
            pass
        got = mailbox.wait_for(started, sender_hint=site.split(".")[0])
        if not got:
            return False, "verification email not received within 2 minutes"
        if page.query_selector(OTP_SEL) and got["code"]:
            fill_code(page, got["code"])
            if not _click_text(page, r"verify|confirm|continue|submit|next"):
                page.keyboard.press("Enter"); page.wait_for_timeout(2500)
        elif got["link"]:
            page.goto(got["link"], wait_until="domcontentloaded", timeout=45000); page.wait_for_timeout(2500)
        else:
            return False, "verification email had no usable code/link"
        vault.mark(site, verified=True)
        shot("after_code")
    # back to the job
    if page.url.rstrip("/") != apply_url.rstrip("/") and not page.query_selector("input[type=file]"):
        page.goto(apply_url, wait_until="domcontentloaded", timeout=45000); page.wait_for_timeout(2500)
    still = (page.query_selector(PASS_SEL) or (page.query_selector(EMAIL_SEL) and re.search(r"log ?in|sign ?in|create (an )?account",
             page.inner_text("body")[:1500], re.I))) and not page.query_selector("input[type=file]")
    if still:
        return False, "login did not complete (wrong state or extra step)"
    vault.mark(site, last_ok=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return True, "logged in" if not creating else "account created"


def reset_password(page, rec: dict, mailbox: Mailbox, since: datetime) -> tuple[bool, str]:
    """Existing account with unknown password: use the site's 'forgot password' mail, then set our password."""
    if not _click_text(page, r"forgot( your)?( password)?\??|reset( your)? password"):
        return False, "account exists, password unknown, no reset link found"
    e = page.query_selector(EMAIL_SEL)
    if e:
        e.fill(rec["email"])
    _click_text(page, r"(send|reset|submit|continue|next)( (reset )?(link|email|instructions))?")
    got = mailbox.wait_for(since, sender_hint="", timeout=150)
    if not got or not got.get("link"):
        return False, "password reset email not received"
    page.goto(got["link"], wait_until="domcontentloaded", timeout=45000); page.wait_for_timeout(2500)
    pws = page.query_selector_all(PASS_SEL)
    if not pws:
        return False, "reset page had no password field"
    for pw in pws:
        pw.fill(rec["password"])
    if not _click_text(page, r"(reset|save|update|submit|continue|set)( password)?"):
        page.keyboard.press("Enter"); page.wait_for_timeout(2500)
    return True, "password reset"
