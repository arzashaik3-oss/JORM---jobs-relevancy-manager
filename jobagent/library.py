""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .factbank import Resume, Role

FOLDER = Path("resumes") / "tailored"


def _slug(s: str, n: int = 40) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")[:n]


def save(resume: Resume, job, score: float, pdf_path: str | Path | None, folder: Path = FOLDER) -> Path | None:
    ""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{_slug(job.company, 30)}__{_slug(job.title, 50)}"
        meta = {"company": job.company, "title": job.title, "country": getattr(job, "country", ""), "score": score,
                "saved": date.today().isoformat(), "resume": asdict(resume)}
        (folder / f"{stem}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        if pdf_path and Path(pdf_path).exists() and str(pdf_path).lower().endswith(".pdf"):
            shutil.copyfile(pdf_path, folder / f"{stem}.pdf")
        return folder / f"{stem}.json"
    except OSError:
        return None


def _load(p: Path) -> tuple[Resume, dict] | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        r = dict(d["resume"])
        r["roles"] = [Role(**x) for x in r.get("roles", [])]
        return Resume(**r), d
    except Exception:  # noqa: BLE001
        return None


def best(job, fb, learned=None, min_score: float = 9.0, folder: Path = FOLDER):
    ""
    from .score import heuristic_score
    if not folder.exists():
        return None
    top = None
    for p in folder.glob("*.json"):
        got = _load(p)
        if not got:
            continue
        res, meta = got
        if fb.validate(res):
            continue
        s = heuristic_score(job, res, fb, learned)
        if s["score"] >= min_score and (top is None or s["score"] > top[1]["score"]):
            top = (res, s, p.stem)
    return top
