""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import db
from .models import Job

LEADS = Path("queue/claude_leads.json")
TAKEOVER = Path("queue/takeover.json")
RESULTS = Path("queue/takeover_results.json")
LIBRARY = Path("data/answer_library.yaml")
LEAD_SOURCE = "claude_board"


def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def load_leads(path: Path = LEADS) -> list[Job]:
    """Postings Claude collected in Chrome. Board links are kept only as the posting's address; applying goes through the
    employer's own site (the aggregator flag makes resolve() look it up)."""
    out = []
    for d in _read_json(path) or []:
        if not isinstance(d, dict) or not d.get("title") or not d.get("company"):
            continue
        board = str(d.get("board") or "")
        out.append(Job(source=LEAD_SOURCE, company=str(d["company"]).strip(), title=str(d["title"]).strip(),
                       location=str(d.get("location") or ""), country=str(d.get("country") or "").upper(),
                       url=str(d.get("url") or ""), apply_url=str(d.get("employer_url") or d.get("url") or ""),
                       description=str(d.get("description") or ""), posted=str(d.get("posted") or ""),
                       extra={"aggregator": not d.get("employer_url"), "board": board, "found_by": "claude"}))
    return out


def _sig(p: Path) -> str:
    try:
        return hashlib.sha1(p.read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


def load_library(con, path: Path = LIBRARY, force: bool = False) -> int:
    ""
    import yaml
    from .answers import question_key
    sig = _sig(path)
    if not sig or (not force and db.get_learned(con, "answer_library_sig", "") == sig):
        return 0
    n = 0
    for item in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
        qs = item.get("q") if isinstance(item.get("q"), list) else [item.get("q")]
        a = str(item.get("a") or "").strip()
        if not a:
            continue
        for q in qs:
            if not q:
                continue
            k = question_key(str(q), "")
            if not k:
                continue
            con.execute("INSERT INTO answers(key,question,answer,kind,origin,confidence,times_used,last_used) VALUES(?,?,?,?,?,?,0,?) "
                        "ON CONFLICT(key) DO UPDATE SET answer=excluded.answer, origin=excluded.origin, confidence=excluded.confidence",
                        (k, str(q).strip(), a, item.get("type", "text"), "user", 1.0, db.now()))
            n += 1
    db.set_learned(con, "answer_library_sig", sig)
    con.commit()
    return n


def export_takeover(con, path: Path = TAKEOVER, limit: int = 200) -> int:
    ""
    rows = con.execute("SELECT a.job_id, a.state, a.notes, a.resume_path, j.company, j.title, j.country, j.url, j.apply_url, j.score "
                       "FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.state IN ('queued','blocked','failed','error','retry') "
                       "ORDER BY j.score DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        pkg = Path("queue") / r["job_id"]
        link = (pkg / "link.txt").read_text(encoding="utf-8").strip() if (pkg / "link.txt").exists() else (r["apply_url"] or r["url"])
        ans = _read_json(pkg / "answers.json") or {}
        cover = next((str(p.resolve()) for p in (Path("out") / r["job_id"]).glob("cover_letter.*")), "")
        out.append({"job_id": r["job_id"], "company": r["company"], "title": r["title"], "country": r["country"], "link": link,
                    "state": r["state"], "notes": r["notes"] or "", "fit_score": r["score"],
                    "resume": str(Path(r["resume_path"]).resolve()) if r["resume_path"] else "", "cover_letter": cover,
                    "filled": [{"q": f.get("q"), "a": f.get("a")} for f in ans.get("filled", []) if f.get("origin") not in ("resume", "photo")],
                    "unanswered": ans.get("unanswered", [])})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(out)


def import_results(con, path: Path = RESULTS) -> dict:
    ""
    from .answers import question_key
    stats = {"submitted": 0, "closed": 0, "other": 0, "answers": 0}
    done = set(db.get_learned(con, "takeover_done", []) or [])
    for r in _read_json(path) or []:
        jid, st, t = r.get("job_id"), str(r.get("state") or ""), str(r.get("time") or "")
        if not jid or f"{jid}|{t}" in done:
            continue
        done.add(f"{jid}|{t}")
        note = "claude: " + str(r.get("note") or st)
        if st == "submitted":
            con.execute("UPDATE applications SET state='submitted', submitted_at=?, notes=? WHERE job_id=?", (db.now(), note, jid))
            con.execute("UPDATE jobs SET status='applied' WHERE id=?", (jid,)); stats["submitted"] += 1
        elif st == "closed":
            con.execute("UPDATE applications SET state='closed', notes=? WHERE job_id=?", (note, jid))
            con.execute("UPDATE jobs SET status='closed' WHERE id=?", (jid,)); stats["closed"] += 1
        else:
            con.execute("UPDATE applications SET notes=? WHERE job_id=?", (note, jid)); stats["other"] += 1
        for a in r.get("answers") or []:
            q, ans = str(a.get("q") or "").strip(), str(a.get("a") or "").strip()
            k = question_key(q, "") if q and ans else ""
            if k and len(ans) <= 2000:
                con.execute("INSERT INTO answers(key,question,answer,kind,origin,confidence,times_used,last_used) VALUES(?,?,?,?,?,?,0,?) "
                            "ON CONFLICT(key) DO UPDATE SET answer=excluded.answer, origin=excluded.origin",
                            (k, q, ans, "text", "user", 0.95, db.now())); stats["answers"] += 1
    db.set_learned(con, "takeover_done", sorted(done)[-5000:])
    con.commit()
    return stats
