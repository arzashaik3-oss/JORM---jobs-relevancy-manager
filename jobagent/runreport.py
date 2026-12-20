""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

GUESSY = {"guess": "best guess (nothing in your facts)", "llm-best-fit": "AI picked the closest option", "template": "fallback template"}


def _reason(notes: str) -> str:
    n = re.sub(r"^(tailored score [\d.]+; )?(after one repair: )?", "", notes or "")
    n = re.sub(r"\d+", "#", n)
    n = re.split(r"[:(|]", n, maxsplit=1)[0].strip() if not n.startswith("needs") else n[:60]
    return n[:70] or "unknown"


def build(con, since: float, out: str | Path = "queue/run_report.txt") -> str:
    rows = con.execute("SELECT a.job_id, a.state, a.notes, a.attempts, a.package_dir, j.company, j.title, j.country, j.apply_url, j.url "
                       "FROM applications a JOIN jobs j ON j.id=a.job_id").fetchall()
    by_reason: dict = defaultdict(list)
    states, guesses = Counter(), defaultdict(Counter)
    for r in rows:
        pkg = Path(r["package_dir"] or "")
        try:
            touched = pkg.exists() and pkg.stat().st_mtime >= since
        except OSError:
            touched = False
        if not touched:
            continue
        states[r["state"]] += 1
        if r["state"] != "submitted":
            by_reason[(r["state"], _reason(r["notes"]))].append(r)
        f = pkg / "answers.json"
        if f.exists():
            try:
                for a in json.loads(f.read_text(encoding="utf-8")).get("filled", []):
                    if a.get("origin") in GUESSY:
                        guesses[(a.get("origin"), a.get("q", "")[:90])][str(a.get("a", ""))[:60]] += 1
            except (ValueError, OSError):
                pass
    lines = [f"this run: {dict(states)}", ""]
    if by_reason:
        lines.append("NOT SUBMITTED, by reason (most common first):")
        for (st, why), rs in sorted(by_reason.items(), key=lambda kv: -len(kv[1])):
            lines.append(f"  {len(rs):4}  [{st}] {why}")
            for r in rs[:3]:
                lines.append(f"          e.g. {r['company']} - {r['title']} ({r['country']}) {r['apply_url'] or r['url']}")
        lines.append("")
    gave_up = con.execute("SELECT COUNT(*) FROM applications WHERE state='failed'").fetchone()[0]
    unconf = con.execute("SELECT COUNT(*) FROM applications WHERE state='unconfirmed'").fetchone()[0]
    lines.append(f"gave up after 3 tries (retried once more by each new build): {gave_up}")
    lines.append(f"clicked Submit but no confirmation seen (never re-applied; confirmed automatically if the employer emails): {unconf}")
    if guesses:
        lines += ["", "ANSWERS THAT WERE GUESSES (check these; tell Claude the right answer once and it is reused):"]
        for (origin, q), answers in sorted(guesses.items(), key=lambda kv: -sum(kv[1].values()))[:40]:
            top = ", ".join(f"'{a}' x{n}" for a, n in answers.most_common(3))
            lines.append(f"  {GUESSY[origin]:38} {q}  ->  {top}")
    text = "\n".join(lines)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(text, encoding="utf-8")
    return text
