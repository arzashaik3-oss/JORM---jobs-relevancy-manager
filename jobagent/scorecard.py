"""Benchmarks of a run, computed from what the run recorded (queue/run_log.jsonl) and the database.

    application rate    >= 85%   submitted / eligible attempts
    error rate          <  10%   attempts that ended in an agent failure (failed / error) / eligible attempts
    incorrect answers   <  10%   submitted applications with at least one answer found wrong in an audit
    reliability         >= 95%   attempts that ended in a definite, correctly recorded outcome / all attempts
    decision accuracy   >= 95%   audited apply/skip decisions that were right
    duplicates          == 0     the same posting submitted twice

Eligible = every attempted job except postings that turned out closed, the company's own application limit, truthful
knockout answers, and jobs stopped by a CAPTCHA / 'verify you are human' / bot-check page (those are still applied to:
they go to your finish list and are counted on their own as the human-touch rate).

Audits live in queue/bench/: answer_audit.jsonl ({"job", "verdict": "wrong"|"ok", "note"}) and decision_audit.jsonl
({"job", "decision": "apply"|"skip", "correct": true|false, "note"}). A benchmark with no audit is shown as not measured.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter
from pathlib import Path

TARGETS = {"application_rate": (">=", 85.0), "error_rate": ("<", 10.0), "incorrect_answers": ("<", 10.0),
           "reliability": (">=", 95.0), "decision_accuracy": (">=", 95.0), "duplicates": ("==", 0.0)}

OUT_OF_SCOPE = re.compile(r"closed|no longer (open|available|accepting)|not available|expired|company limit|already applied|maximum of \d+ applications?|"
                          r"screened out|knockout|requirements to be able to apply", re.I)


HUMAN_CHECK = re.compile(r"captcha|verify you are human|human check|robot|challenge|cloudflare|not serving|refus(ed|es) the (page|automated browser|browser)|"
                         r"unusual activity|slide right", re.I)
UNRELIABLE = re.compile(r"timeout|timed out|hung|worker (died|crash)|crash|traceback|execution context was destroyed", re.I)


def _t(s: str) -> dt.datetime:
    return dt.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")


def load_attempts(path: str = "queue/run_log.jsonl") -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def last_run(rows: list[dict], gap_minutes: int = 90) -> list[dict]:
    ""
    if not rows:
        return []
    rows = sorted(rows, key=lambda r: r.get("t", ""))
    start = 0
    for i in range(1, len(rows)):
        try:
            if (_t(rows[i]["t"]) - _t(rows[i - 1]["t"])).total_seconds() > gap_minutes * 60:
                start = i
        except (KeyError, ValueError):
            continue
    return rows[start:]


def _audit(path: str) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def compute(rows: list[dict], answer_audit: list[dict] | None = None, decision_audit: list[dict] | None = None,
            db_states: dict | None = None) -> dict:
    final: dict[str, dict] = {}
    for r in rows:
        final[r["job"]] = r                                   # a job tried twice counts once, by how it ended
    # an 'unconfirmed' / timed-out submission that the employer's email later confirmed counts as submitted (the database
    # holds the confirmed state: the inbox step updates it)
    for j, r in list(final.items()):
        if (db_states or {}).get(j) == "submitted" and r["state"] != "submitted":
            final[j] = {**r, "state": "submitted", "detail": (r.get("detail") or "") + " | confirmed by email"}
    attempts = len(final)
    states = Counter(r["state"] for r in final.values())
    out_scope = [r for r in final.values() if r["state"] in ("closed", "skipped", "failed", "queued") and OUT_OF_SCOPE.search(r.get("detail") or "")
                 or r["state"] == "closed"]
    oos = {r["job"] for r in out_scope}
    hc = {r["job"] for r in final.values() if r["job"] not in oos and r["state"] != "submitted"
          and (r["state"] == "blocked" or HUMAN_CHECK.search(r.get("detail") or ""))}
    elig_all = [r for r in final.values() if r["job"] not in oos]
    elig = [r for r in elig_all if r["job"] not in hc]
    sub = [r for r in elig if r["state"] == "submitted"]
    late = sum(1 for r in sub if "confirmed by email" in (r.get("detail") or ""))
    err = [r for r in elig if r["state"] in ("failed", "error")]
    human = [r for r in elig if r["state"] in ("blocked", "queued")]

    # employer confirmed it, a hang, a timeout or a crash all count against it
    unrel = [r for r in final.values() if r["state"] == "unconfirmed" or UNRELIABLE.search(r.get("detail") or "")
             or "confirmed by email" in (r.get("detail") or "")]
    # duplicates: the same posting (job id / link) submitted more than once in the window

    seen = Counter((r.get("url") or r["job"]).split("#")[0] for r in rows if r["state"] == "submitted")
    dup = sum(n - 1 for n in seen.values() if n > 1)
    hours = 0.0
    if rows:
        try:
            hours = max((_t(rows[-1]["t"]) - _t(rows[0]["t"])).total_seconds() / 3600, 0.01)
        except (KeyError, ValueError):
            pass
    pct = lambda a, b: round(100.0 * a / b, 1) if b else None       # noqa: E731
    sub_ids = {r["job"] for r in sub}
    aa = [a for a in (answer_audit or []) if a.get("job") in sub_ids]
    wrong_jobs = {a["job"] for a in aa if a.get("verdict") == "wrong"}
    audited_jobs = {a["job"] for a in aa}
    da = decision_audit or []
    n_answers = sum(len(r.get("answers") or []) for r in sub)
    guard = sum(1 for r in final.values() if re.search(r"pre-submit|would be untrue|truth check", r.get("detail") or "", re.I))
    return {
        "attempts": attempts, "eligible": len(elig), "out_of_scope": len(oos), "human_checks": len(hc), "states": dict(states),
        "submitted": len(sub), "confirmed_later": late, "errors": len(err), "needs_you": len(human), "unreliable": len(unrel),
        "application_rate": pct(len(sub), len(elig)),
        "application_rate_including_human_checks": pct(len(sub), len(elig_all)),
        "error_rate": pct(len(err), len(elig)),
        "reliability": pct(attempts - len(unrel), attempts),
        "incorrect_answers": (pct(len(wrong_jobs), len(sub)) if audited_jobs else None),
        "incorrect_answers_audited": f"{len(audited_jobs)}/{len(sub)} applications",
        "incorrect_answer_lines": f"{sum(1 for a in aa if a.get('verdict') == 'wrong')}/{n_answers} answers",
        "decision_accuracy": (pct(sum(1 for d in da if d.get("correct")), len(da)) if da else None),
        "decision_audited": len(da),
        "human_touch_rate": pct(len(human) + len(hc), len(elig_all)),
        "throughput_per_hour": round(len(sub) / hours, 1) if hours else None,
        "duplicates": dup, "truth_check_holds": guard,
        "error_causes": Counter(_cause(r) for r in err).most_common(8),
        "needs_you_causes": Counter(_cause(r) for r in human + [x for x in final.values() if x["job"] in hc]).most_common(6),
    }


def _cause(r: dict) -> str:
    d = r.get("detail") or ""
    for k, p in (("captcha / human check", r"captcha|verify you are human|human check|robot"), ("question left open", r"unanswered|no truthful|pending|still blank|questions? (still )?(blank|open)"),
                 ("sign-in / account", r"sign-?in|login|account step|password|verification"), ("timeout / hang", r"timeout|hung|timed out"),
                 ("form not understood", r"no resume upload|no next|no submit|upload|button"), ("site refused the page", r"not serving|blank page|cloudflare|refused the"),
                 ("truth check held it", r"pre-submit|untrue")):
        if re.search(p, d, re.I):
            return f"{r.get('ats') or '?'}: {k}"
    return f"{r.get('ats') or '?'}: other"


def _verdict(name: str, val) -> str:
    if val is None:
        return "not measured"
    op, tgt = TARGETS[name]
    ok = {">=": val >= tgt, "<": val < tgt, "==": val == tgt}[op]
    return "PASS" if ok else "MISS"


def render(m: dict, title: str = "") -> str:
    def row(label, key, unit="%"):
        v = m.get(key)
        op, tgt = TARGETS[key]
        shown = "-" if v is None else f"{v}{unit}"
        return f"  {label:<22}{shown:>10}   target {op} {tgt:g}{unit}   {_verdict(key, v)}"
    lines = [f"SCORECARD {title}".rstrip(), "",
             f"  attempts {m['attempts']}  eligible {m['eligible']}  (left out: closed / company limit / truthful knockout {m['out_of_scope']}, "
             f"CAPTCHA / human checks {m['human_checks']})",
             f"  submitted {m['submitted']} ({m['confirmed_later']} of them confirmed only by the employer's email)  errors {m['errors']}  left for you {m['needs_you']}  unreliable endings {m['unreliable']}", "",
             row("Application rate", "application_rate"),
             row("Error rate", "error_rate"),
             row("Incorrect answers", "incorrect_answers") + f"   (audited {m['incorrect_answers_audited']}; {m['incorrect_answer_lines']} wrong)",
             row("Reliability", "reliability"),
             row("Decision accuracy", "decision_accuracy") + f"   ({m['decision_audited']} decisions audited)",
             row("Duplicates", "duplicates", unit=""), "",
             f"  Application rate counting CAPTCHA jobs too: {m['application_rate_including_human_checks']}%",
             f"  Human-touch rate: {m['human_touch_rate']}%    Throughput: {m['throughput_per_hour']} submitted/hour    Truth-check holds: {m['truth_check_holds']}",
             "", "  Biggest error causes:"] + [f"    {n:>4}  {c}" for c, n in m["error_causes"]] + \
            ["  Left for you:"] + [f"    {n:>4}  {c}" for c, n in m["needs_you_causes"]]
    return "\n".join(lines)


def scorecard(since: str | None = None, out: str = "queue/scorecard.txt", con=None) -> str:
    rows = load_attempts()
    rows = [r for r in rows if r.get("t", "") >= since] if since else last_run(rows)
    states = {}
    if con is not None:
        try:
            states = dict(con.execute("SELECT job_id, state FROM applications").fetchall())
        except Exception:  # noqa: BLE001
            states = {}
    m = compute(rows, _audit("queue/bench/answer_audit.jsonl"), _audit("queue/bench/decision_audit.jsonl"), states)
    title = f"({rows[0]['t'][:16]} to {rows[-1]['t'][:16]})" if rows else "(no attempts recorded)"
    txt = render(m, title)
    try:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(txt + "\n", encoding="utf-8")
    except OSError:
        pass
    return txt
