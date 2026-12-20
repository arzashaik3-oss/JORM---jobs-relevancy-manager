""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import me as ME

QUEUE = Path("queue")

# answers that need a look: each is (name, test on question, test on answer, applies to these origins or None = any)
CHECKS = [
    ("location not your home", r"^(?!.*(authori[sz]ed|right to work|eligible|permit|sponsor)).*(where .{0,30}(located|based|live|reside)|current (location|city|country)|country of residence|preferred (work )?location)",
     "HOME_NOT", None),
    ("claims right to work", r"authori[sz]ed|right to work|work permit|eligible to work|legally (able|allowed)",
     r"^\s*yes\b(?!.*sponsor)", None),
    ("says no sponsorship needed", r"sponsor", "NO_NOT_HOME", None),
    ("business / invoices", r"run a business|issue invoices|self-employed|freelanc|sole trader|business entity", r"^\s*yes\b", None),
    ("AI picked a yes/no", r".", r"^\s*(yes|no)\b", ("llm",)),
    ("AI free text: check relevance", r".", r".{120,}", ("llm",)),
    ("left blank", r".", r"^\s*$", None),
]


def _flags(q: str, a: str, origin: str) -> list[str]:
    out = []
    for name, qp, ap, origins in CHECKS:
        if origins and origin not in origins:
            continue
        if not re.search(qp, q or "", re.I):
            continue
        if ap == "HOME_NOT":
            hit = not (ME.home_rx().search(a or "") or re.search(r"relocat|netherlands|ireland|germany|united kingdom|denmark|sweden|switzerland", a or "", re.I))
        elif ap == "NO_NOT_HOME":
            hit = bool(re.match(r"\s*no\b", a or "", re.I)) and not ME.home_rx().search(a or "")
        else:
            hit = bool(re.search(ap, a or "", re.I | re.S))
        if hit and (a or "").strip():
            out.append(name)
    return out


def record(job, res: dict, state: str, build: str = "") -> None:
    ""
    try:
        QUEUE.mkdir(exist_ok=True)
        pkg = Path(res.get("package") or "")
        rep = {}
        if pkg and (pkg / "answers.json").exists():
            try:
                rep = json.loads((pkg / "answers.json").read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                rep = {}
        qa, flagged = [], []
        for x in rep.get("filled") or []:
            q, a, o = str(x.get("q", "")), str(x.get("a", "")), str(x.get("origin", ""))
            fl = _flags(q, a, o)
            qa.append({"q": q, "a": a, "origin": o, "conf": x.get("conf"), "flags": fl})
            if fl:
                flagged.append((q, a, o, fl))
        labels = " ".join(x["q"].lower() for x in qa)
        form_flags = []
        if rep and not rep.get("uploaded") and state != "closed":
            form_flags.append("no resume uploaded")
        if re.search(r"\bcompany name\b", labels) and "employment block" not in labels and re.search(r"\btitle\b", labels):
            form_flags.append("only one job entered (employment section)")
        for u in rep.get("unanswered") or []:
            form_flags.append(f"unanswered: {u}")
        line = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "build": build, "job": getattr(job, "id", ""),
                "company": getattr(job, "company", ""), "title": getattr(job, "title", ""), "country": getattr(job, "country", ""),
                "ats": getattr(job, "ats", ""), "url": getattr(job, "apply_url", "") or getattr(job, "url", ""),
                "state": state, "detail": str(res.get("detail", ""))[:300], "package": str(pkg), "answers": qa, "form_flags": form_flags}
        with open(QUEUE / "run_log.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        if flagged or form_flags:
            with open(QUEUE / "run_flags.txt", "a", encoding="utf-8") as fh:
                fh.write(f"\n[{line['t']}] {state} | {line['company']} - {line['title']} ({line['country']}, {line['ats']})\n  {line['url']}\n")
                for f in form_flags:
                    fh.write(f"  FORM: {f}\n")
                for q, a, o, fl in flagged:
                    fh.write(f"  [{', '.join(fl)}] ({o}) Q: {q[:160]}\n      A: {a[:300]}\n")
    except Exception:  # noqa: BLE001
        pass
