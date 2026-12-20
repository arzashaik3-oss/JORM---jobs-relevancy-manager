""
from __future__ import annotations

import email
import email.utils
import imaplib
import re
from datetime import datetime, timedelta, timezone
from email.header import decode_header

from .learn import record_outcome
from .models import norm_company

OFFER = re.compile(r"pleased to offer|extend (you )?an offer|offer letter|job offer", re.I)
REJECT = re.compile(r"unfortunately|not (be )?(moving|proceeding|progressing) (forward|further)|will not be (moving|proceeding|progressing)|"
                    r"(won.t|will not|not) be (taking|progressing) (your application|this) (any )?further|decided (not to|to not) (proceed|progress|move|continue)|"
                    r"decided to (pursue|move forward with|progress with|proceed with) (other|another)|move forward with (other|another) (candidate|applicant)|"
                    r"regret to (inform|tell|let you know)|other candidates (whose|who)|position (has been|was|is now) filled|no longer (considering|under consideration)|"
                    r"not (been )?(selected|successful|shortlisted)|unable to (offer|move|progress|proceed)|on this occasion|not (the right|a) (fit|match)|"
                    r"keep (your|you) (details|cv|resume|profile) on (file|record)|not (to )?(progress|proceed with) your application|"
                    r"we will not be (inviting|moving)|not able to (move|progress|proceed|offer)|chosen (to proceed with|another)|decline your application", re.I)
# an invitation, not a 'thanks for applying' that describes the interview process
INTERVIEW = re.compile(r"invit(e|ation)[^.\n]{0,40}(interview|call|chat|conversation|screen)|interview invitation|^invitation:|"
                       r"schedule (a|an|your|the|some) [^.\n]{0,25}(call|interview|chat|time|meeting|conversation)|book (a|your) (call|time|slot|interview)|"
                       r"calendly\.com|goodtime\.io|cal\.com/|your availability|when (are|would) you (be )?(free|available)|"
                       r"would (love|like) to (chat|talk|speak|meet|invite|move you forward|set up)|phone screen|first[- ]round|recruiter (call|screen)|"
                       r"\bshortlisted\b|take[- ]home|case study|online assessment|coding challenge|hackerrank|codility|next round", re.I)
ACK_ONLY = re.compile(r"thank(s| you) for (applying|your (application|interest))|we.?ve received|received your application|application (has been )?(received|submitted)|"
                      r"(what|here.?s what) happens next|our (hiring|interview|recruitment) process", re.I)
ACK = re.compile(r"received your application|thank you for (applying|your (application|interest))|application (has been )?(received|submitted)|"
                 r"we.?ve received", re.I)
SKIP = re.compile(r"verif|one[- ]time|security code|your code|confirm your e-?mail|activate|reset (your )?password|sign[- ]?in|alert|digest|newsletter|recommended jobs|new jobs", re.I)
RANK = {"": 0, "acknowledged": 1, "rejected": 2, "interview": 3, "offer": 4}


def classify(subject: str, body: str) -> str:
    if SKIP.search(subject or ""):
        return ""
    text = f"{subject}\n{(body or '')[:1800]}"
    if OFFER.search(text):
        return "offer"
    if REJECT.search(text):
        return "rejected"
    if INTERVIEW.search(subject or "") or (INTERVIEW.search(text) and not ACK_ONLY.search(subject or "")):
        return "interview"
    if ACK.search(text) or ACK_ONLY.search(text):
        return "acknowledged"
    return ""


def reject_reason(body: str) -> tuple[str, str]:
    """(category, the sentence that says it) for a rejection email."""
    b = re.sub(r"\s+", " ", body or "")
    m = REJECT.search(b)
    if not m:
        return "generic", ""
    start = max(0, b.rfind(".", 0, m.start()) + 1)
    end = b.find(".", m.end())
    end = len(b) if end < 0 else min(len(b), end + 1)
    nxt = b.find(".", end)
    sent = b[start:(nxt + 1 if 0 < nxt < end + 250 else end)].strip()
    cats = (("visa / right to work", r"right to work|work (permit|authori[sz]ation)|visa|sponsor|eligib|relocat|based in|located in|time ?zone"),
            ("experience / seniority", r"experience|seniority|years|background|skills?|requirements?|qualif"),
            ("location / office", r"location|on-?site|office|commut|hybrid|remote"),
            ("role filled / closed", r"filled|closed|no longer (open|available)|on hold|paused"),
            ("high volume", r"high (number|volume)|many (applications|candidates)|competitive"))
    window = b[max(0, m.start() - 600): m.end() + 900]
    for cat, pat in cats:
        if re.search(pat, window, re.I):
            return cat, sent[:400]
    return "generic (no reason given)", sent[:400]


def match_application(apps: list[dict], sender: str, subject: str, body: str) -> dict | None:
    """Pick the application whose company name appears in the sender / subject / start of the message."""
    hay = f"{sender} {subject} {(body or '')[:1500]}".lower()
    hay_norm = re.sub(r"[^a-z0-9 ]+", " ", hay)
    best, best_len = None, 0
    for a in apps:
        name = norm_company(a["company"])
        if not name:
            continue
        cands = [name] + ([name.split()[0]] if len(name.split()[0]) >= 5 else [])
        for c in cands:
            if re.search(rf"(?<![a-z0-9]){re.escape(c)}(?![a-z0-9])", hay_norm) and len(c) > best_len:
                best, best_len = a, len(c)
    return best


def _decode(s) -> str:
    return "".join(p.decode(c or "utf-8", "replace") if isinstance(p, bytes) else p for p, c in decode_header(s or ""))


def scan_replies(con, mailbox, days: int = 14) -> dict:
    if not mailbox.configured:
        return {"error": "mailbox not configured (JOBAGENT_EMAIL / JOBAGENT_IMAP_PASSWORD in .env)"}
    apps = [dict(r) for r in con.execute(
        "SELECT a.job_id, a.outcome, a.state, j.company, j.title FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.state IN ('submitted','unconfirmed')")]
    stats = {"checked": 0, "matched": 0, "interview": 0, "rejected": 0, "offer": 0, "acknowledged": 0, "updated": 0, "confirmed": 0}
    if not apps:
        return {**stats, "note": "no submitted applications to match yet"}
    im = imaplib.IMAP4_SSL(mailbox.host)
    im.login(mailbox.addr, mailbox.password)
    im.select("INBOX")
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
    _, ids = im.search(None, f'(SINCE "{since}")')
    for mid in ids[0].split()[-400:]:
        _, data = im.fetch(mid, "(RFC822)")
        msg = email.message_from_bytes(data[0][1])
        sender, subject = msg.get("From", ""), _decode(msg.get("Subject", ""))
        if mailbox.addr.lower() in sender.lower():
            continue
        stats["checked"] += 1
        label = classify(subject, mailbox._body(msg))
        if not label:
            continue
        app = match_application(apps, sender, subject, mailbox._body(msg))
        if not app:
            continue
        stats["matched"] += 1
        stats[label] += 1
        if app.get("state") == "unconfirmed":          # the employer wrote back, so the application did go through
            con.execute("UPDATE applications SET state='submitted', submitted_at=COALESCE(submitted_at, datetime('now')), "
                        "notes=notes || ' | confirmed by email' WHERE job_id=?", (app["job_id"],))
            con.execute("UPDATE jobs SET status='applied' WHERE id=?", (app["job_id"],))
            con.commit()
            app["state"] = "submitted"; stats["confirmed"] += 1
        cur = app.get("outcome") or ""
        if RANK.get(label, 0) > RANK.get(cur, 0):
            record_outcome(con, app["job_id"], label, notes=f"[auto] {subject[:80]}")
            app["outcome"] = label
            stats["updated"] += 1
    im.logout()
    return stats


def inbox_report(con, mailbox, days: int = 30, out: str = "queue/inbox_report.txt", max_msgs: int = 2500) -> dict:
    """Re-read the last `days` of mail, re-label every application from scratch (the old rules called most 'thanks for applying'
    emails interviews), and write a report: every rejection with the sentence that says it, plus what the rejected applications
    have in common (country, visa evidence, fit score, how fast they came back)."""
    from collections import Counter, defaultdict
    from pathlib import Path
    if not mailbox.configured:
        return {"error": "mailbox not configured (JOBAGENT_EMAIL / JOBAGENT_IMAP_PASSWORD in .env)"}
    con.execute("UPDATE applications SET outcome=NULL, outcome_at=NULL WHERE outcome IS NOT NULL AND notes LIKE '%[auto]%'")
    con.commit()
    apps = [dict(r) for r in con.execute(
        "SELECT a.job_id, a.outcome, a.state, a.submitted_at, j.company, j.title, j.country, j.sponsor_status, j.score, j.ats, j.source "
        "FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.state IN ('submitted','unconfirmed')")]
    im = imaplib.IMAP4_SSL(mailbox.host)
    im.login(mailbox.addr, mailbox.password)
    im.select("INBOX")
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
    _, ids = im.search(None, f'(SINCE "{since}")')
    events = []
    for mid in ids[0].split()[-max_msgs:]:
        _, data = im.fetch(mid, "(RFC822)")
        msg = email.message_from_bytes(data[0][1])
        sender, subject = msg.get("From", ""), _decode(msg.get("Subject", ""))
        if mailbox.addr.lower() in sender.lower():
            continue
        body = mailbox._body(msg)
        label = classify(subject, body)
        if not label:
            continue
        app = match_application(apps, sender, subject, body)
        if not app:
            continue
        try:
            when = email.utils.parsedate_to_datetime(msg["Date"])
        except Exception:  # noqa: BLE001
            when = None
        cat, sent = reject_reason(body) if label == "rejected" else ("", "")
        events.append({"app": app, "label": label, "subject": subject, "when": when, "cat": cat, "sent": sent})
        if RANK.get(label, 0) > RANK.get(app.get("outcome") or "", 0):
            record_outcome(con, app["job_id"], label, notes=f"[auto] {subject[:80]}")
            app["outcome"] = label
    im.logout()
    # ---------------------------------------------------------------- report
    def days_to(e):
        try:
            sub = datetime.fromisoformat((e["app"]["submitted_at"] or "").replace("Z", "+00:00"))
            if sub.tzinfo is None:
                sub = sub.replace(tzinfo=timezone.utc)
            return max(0.0, (e["when"] - sub).total_seconds() / 86400) if e["when"] else None
        except Exception:  # noqa: BLE001
            return None
    final = Counter(a.get("outcome") or "no reply yet" for a in apps)
    rej = [e for e in events if e["label"] == "rejected" and e["app"].get("outcome") == "rejected"]
    seen, rej_u = set(), []
    for e in sorted(rej, key=lambda e: e["when"] or datetime.min.replace(tzinfo=timezone.utc)):
        if e["app"]["job_id"] not in seen:
            seen.add(e["app"]["job_id"]); rej_u.append(e)
    lines = [f"Inbox report, last {days} days: {len(apps)} applications submitted",
             "outcomes: " + ", ".join(f"{k} {v}" for k, v in final.most_common()), ""]
    def share(key):
        tot, bad = Counter(), Counter()
        for a in apps:
            k = key(a); tot[k] += 1; bad[k] += a.get("outcome") == "rejected"
        return ", ".join(f"{k}: {bad[k]}/{tot[k]}" for k, _ in tot.most_common(12))
    lines += ["rejected / applied, by country: " + share(lambda a: a["country"] or "?"),
              "by visa evidence: " + share(lambda a: a["sponsor_status"] or "?"),
              "by fit score: " + share(lambda a: f"{int(a['score'] or 0)}"),
              "by site: " + share(lambda a: a["ats"] or "?"), ""]
    speed = Counter()
    for e in rej_u:
        d = days_to(e)
        speed["within 1 day (an automatic screen)" if d is not None and d < 1 else "1-3 days" if d is not None and d < 3 else "later"] += 1
    lines += ["how fast rejections came: " + ", ".join(f"{k}: {v}" for k, v in speed.most_common()),
              "reasons given: " + ", ".join(f"{k}: {v}" for k, v in Counter(e["cat"] for e in rej_u).most_common()), "",
              "REJECTIONS (oldest first):"]
    for e in rej_u:
        a, d = e["app"], days_to(e)
        lines.append(f"- {a['company']} | {a['title']} | {a['country']} | visa evidence: {a['sponsor_status']} | fit {a['score']} | "
                     f"after {d:.1f} days | {e['cat']}" if d is not None else f"- {a['company']} | {a['title']} | {a['country']} | {e['cat']}")
        lines.append(f"    subject: {e['subject'][:120]}")
        if e["sent"]:
            lines.append(f"    says: {e['sent'][:350]}")
    lines += ["", "INTERVIEWS / NEXT STEPS:"] + [f"- {e['app']['company']} | {e['app']['title']} | {e['subject'][:120]}"
                                                 for e in events if e["label"] in ("interview", "offer")]
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text("\n".join(lines), encoding="utf-8")
    return {"applications": len(apps), "rejected": final.get("rejected", 0), "interview": final.get("interview", 0),
            "acknowledged": final.get("acknowledged", 0), "report": out}
