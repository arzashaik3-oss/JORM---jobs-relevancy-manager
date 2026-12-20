"""SQLite persistence: jobs, applications, learned answers, outcomes."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, source TEXT, company TEXT, title TEXT, location TEXT, country TEXT,
  url TEXT, apply_url TEXT, ats TEXT, ats_token TEXT, description TEXT, posted TEXT,
  sponsor_status TEXT, sponsor_evidence TEXT, score REAL, score_reason TEXT,
  base_resume TEXT, status TEXT DEFAULT 'new', first_seen TEXT, extra TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS applications (
  job_id TEXT PRIMARY KEY, mode TEXT, state TEXT, resume_path TEXT, package_dir TEXT,
  submitted_at TEXT, outcome TEXT, outcome_at TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS answers (
  key TEXT PRIMARY KEY, question TEXT, answer TEXT, kind TEXT, origin TEXT,
  confidence REAL, times_used INTEGER DEFAULT 0, last_used TEXT
);
CREATE TABLE IF NOT EXISTS pending_questions (
  key TEXT PRIMARY KEY, question TEXT, field_type TEXT, options TEXT, job_id TEXT, first_seen TEXT
);
CREATE TABLE IF NOT EXISTS learned (key TEXT PRIMARY KEY, value TEXT, updated TEXT);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _local_path(path: str | Path) -> Path:
    ""
    p = Path(path).resolve()
    synced = re.search(r"onedrive|dropbox|icloud|google ?drive", str(p), re.I)
    if not synced or os.getenv("JOBAGENT_DB_IN_PLACE") == "1" or str(path) == ":memory:":
        return Path(path)
    base = Path(os.getenv("LOCALAPPDATA") or (Path.home() / ".local" / "share")) / "jobagent"
    base.mkdir(parents=True, exist_ok=True)
    new = base / p.name
    if not new.exists() and p.exists():
        src = sqlite3.connect(str(p), timeout=120)
        dst = sqlite3.connect(str(new))
        src.backup(dst)                                  # consistent copy, WAL included
        dst.close(); src.close()
        try:
            (p.parent / "DATABASE_MOVED.txt").write_text(
                f"The live job database is now at:\n{new}\n(moved out of OneDrive so syncing can't lock it mid-run).\n"
                f"{p.name} here is the old copy and is no longer updated.\n", encoding="utf-8")
        except OSError:
            pass
        print(f"  job database moved out of OneDrive to {new} (sync was locking it)", flush=True)
    return new


def connect(path: str | Path = "data/jobagent.db", autocommit: bool = False) -> sqlite3.Connection:
    ""
    if str(path) != ":memory:":
        path = _local_path(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=600, isolation_level=None if autocommit else "")
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=600000")
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    try:
        con.execute("ALTER TABLE applications ADD COLUMN attempts INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    return con


def upsert_job(con: sqlite3.Connection, job) -> bool:
    """Insert a Job if unseen. Returns True when it is new."""
    d = job.to_dict()
    if con.execute("SELECT 1 FROM jobs WHERE id=?", (d["id"],)).fetchone():
        return False
    con.execute(
        "INSERT INTO jobs (id,source,company,title,location,country,url,apply_url,ats,ats_token,"
        "description,posted,first_seen,extra) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (d["id"], d["source"], d["company"], d["title"], d["location"], d["country"], d["url"],
         d["apply_url"], d["ats"], d["ats_token"], d["description"], d["posted"], now(),
         json.dumps({"visa_hint": d["visa_hint"], **(d.get("extra") or {})})),
    )
    return True


def get_learned(con, key: str, default=None):
    row = con.execute("SELECT value FROM learned WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_learned(con, key: str, value) -> None:
    con.execute("INSERT INTO learned(key,value,updated) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated",
                (key, json.dumps(value), now()))
    con.commit()
