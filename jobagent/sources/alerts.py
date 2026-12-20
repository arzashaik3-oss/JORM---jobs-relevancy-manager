""
from __future__ import annotations

import email
import imaplib
import re
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

from ..models import Job, infer_country

SENDERS = {
    "indeed": ("indeed.com", "indeedemail.com"),
    "glassdoor": ("glassdoor.com",),
    "google": ("jobs-noreply@google.com", "googlealerts-noreply@google.com"),
    "jooble": ("jooble.org",), "adzuna": ("adzuna.",), "reed": ("reed.co.uk",), "stepstone": ("stepstone.",), "jobindex": ("jobindex.dk",),
    "seek": ("seek.com.au",), "wellfound": ("wellfound.com",), "otta": ("welcometothejungle", "otta.com"),
}
JOB_LINK = re.compile(r"(indeed\.[a-z.]+/(viewjob|rc/clk|pagead|m/viewjob)|glassdoor\.[a-z.]+/(job-listing|partner/jobListing)|"
                      r"google\.com/(search|about/careers)|jooble\.|adzuna\.|reed\.co\.uk/jobs|stepstone\.|jobindex\.dk|seek\.com\.au/job|wellfound\.com/jobs)", re.I)
SKIP_TEXT = re.compile(r"^(view|see|apply|unsubscribe|manage|edit|more|jobs?|settings|help|privacy|learn|premium|try)\b|^$", re.I)


def parse_alert_html(html: str, source: str = "alert") -> list[Job]:
    soup = BeautifulSoup(html, "html.parser")
    jobs, seen = [], set()
    for a in soup.find_all("a", href=True):
        href, title = a["href"], " ".join(a.get_text(" ").split())
        if not JOB_LINK.search(href) or SKIP_TEXT.search(title) or len(title) < 4 or len(title) > 140:
            continue
        # company / location sit in the same card: collect nearby short text lines
        card = a

        def distinct_jobs(node):
            return {x["href"] for x in node.find_all("a", href=True) if JOB_LINK.search(x["href"])}
        for _ in range(6):
            par = card.parent
            if par is None or len(par.get_text(" ").strip()) > 600 or len(distinct_jobs(par) - {href}) > 0:
                break
            card = par
        lines = [" ".join(t.split()) for t in card.get_text("\n").split("\n")]
        lines = [l for l in lines if l and l != title and not SKIP_TEXT.search(l) and len(l) < 100]
        company = location = ""
        for l in lines:
            if " · " in l or " | " in l or " - " in l and not company:
                parts = re.split(r"\s+[·|]\s+|\s+-\s+", l)
                company, location = parts[0], (parts[1] if len(parts) > 1 else "")
                break
        if not company and lines:
            company = lines[0]; location = lines[1] if len(lines) > 1 else ""
        key = (title.lower(), company.lower())
        if key in seen or not company:
            continue
        seen.add(key)
        jobs.append(Job(source=f"{source}_alert", company=company, title=title, location=location, country=infer_country(location),
                        url=href, extra={"aggregator": True, "alert": source}))
    return jobs


def _source_of(frm: str) -> str:
    f = frm.lower()
    for name, doms in SENDERS.items():
        if any(d in f for d in doms):
            return name
    return ""


def fetch_alert_jobs(addr: str, password: str, days: int = 3, host: str = "imap.gmail.com") -> list[Job]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out: list[Job] = []
    im = imaplib.IMAP4_SSL(host)
    im.login(addr, password)
    im.select("INBOX", readonly=True)
    _, ids = im.search(None, f'(SINCE "{since.strftime("%d-%b-%Y")}")')
    for mid in ids[0].split():
        _, data = im.fetch(mid, "(RFC822)")
        msg = email.message_from_bytes(data[0][1])
        src = _source_of(msg.get("From", ""))
        if not src:
            continue
        for p in msg.walk() if msg.is_multipart() else [msg]:
            if p.get_content_type() == "text/html":
                html = p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", "replace")
                out.extend(parse_alert_html(html, src))
    im.logout()
    return out
