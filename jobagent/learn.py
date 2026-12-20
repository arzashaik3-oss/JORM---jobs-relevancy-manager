"""Outcome-driven learning. Inputs: applications.outcome ('interview','offer','rejected','ghosted') and scores.

Learns (stored in the `learned` table, consumed by score.py):
  variant_prior   per resume variant: shrunk success rate minus the global rate, scaled to +-1 score points
  keyword_weights per JD keyword: log-odds of positive outcome when present (shrunk), clipped
  family_bias     per role family (+-0.7 score points)
  threshold       tailoring/apply threshold (raised when many applies at the current one go nowhere)
Needs a minimum sample before anything moves; below that the priors stay neutral.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict

from .db import get_learned, now, set_learned
from .filter import role_family
from .score import _terms_in, build_vocab

POSITIVE = {"interview", "offer", "screen", "recruiter_call"}
NEGATIVE = {"rejected", "ghosted"}
MIN_SAMPLES = 8
MIN_EACH = 5


def record_outcome(con, job_id: str, outcome: str, notes: str = "") -> None:
    con.execute("UPDATE applications SET outcome=?, outcome_at=?, notes=COALESCE(notes,'')||? WHERE job_id=?",
                (outcome, now(), (" " + notes) if notes else "", job_id))
    con.commit()


def _rows(con):
    return con.execute(
        "SELECT a.job_id, a.outcome, j.title, j.description, j.base_resume FROM applications a JOIN jobs j ON j.id=a.job_id "
        "WHERE a.outcome IS NOT NULL AND a.outcome != ''").fetchall()


def learn(con, fb) -> dict:
    rows = [r for r in _rows(con) if r["outcome"] in POSITIVE | NEGATIVE]
    n = len(rows)
    summary = {"samples": n, "updated": False}
    if n < MIN_SAMPLES:
        summary["note"] = f"need {MIN_SAMPLES} outcomes before learning (have {n})"
        return summary
    pos = [r for r in rows if r["outcome"] in POSITIVE]
    if len(pos) < MIN_EACH or n - len(pos) < MIN_EACH:
        summary["note"] = f"need {MIN_EACH} interviews and {MIN_EACH} rejections before learning (have {len(pos)} and {n - len(pos)})"
        return summary
    base = (len(pos) + 1) / (n + 2)
    # variants
    byv = defaultdict(lambda: [0, 0])
    for r in rows:
        byv[r["base_resume"] or ""][0] += r["outcome"] in POSITIVE
        byv[r["base_resume"] or ""][1] += 1
    variant_prior = {v: round(max(-1.0, min(1.0, 5 * ((p + 1) / (t + 2) - base))), 2) for v, (p, t) in byv.items() if v}
    # families
    byf = defaultdict(lambda: [0, 0])
    for r in rows:
        f = role_family(r["title"]) or "other"
        byf[f][0] += r["outcome"] in POSITIVE
        byf[f][1] += 1
    family_bias = {f: round(max(-0.7, min(0.7, 3 * ((p + 1) / (t + 2) - base))), 2) for f, (p, t) in byf.items() if t >= 3}
    # keywords: log-odds with +1 smoothing
    vocab = build_vocab(fb, None)
    cnt = defaultdict(lambda: [0, 0])    # term -> [pos_with, neg_with]
    for r in rows:
        for t in _terms_in(f"{r['title']}\n{r['description'] or ''}", vocab):
            cnt[t][0 if r["outcome"] in POSITIVE else 1] += 1
    npos, nneg = len(pos), n - len(pos)
    kw = {}
    for t, (p, g) in cnt.items():
        if p + g < 4:
            continue
        lo = math.log(((p + 1) / (npos + 2)) / ((g + 1) / (nneg + 2)))
        kw[t] = round(max(-1.0, min(1.0, lo / 2)), 2)
    cur = get_learned(con, "learned_model", {}) or {}
    cur.update({"variant_prior": variant_prior, "family_bias": family_bias, "keyword_weights": kw, "samples": n,
                "base_rate": round(base, 3)})
    set_learned(con, "learned_model", cur)
    summary.update(updated=True, base_rate=round(base, 3), variant_prior=variant_prior, family_bias=family_bias,
                   top_keywords=sorted(kw.items(), key=lambda x: -x[1])[:8])
    return summary


def load_model(con) -> dict:
    return get_learned(con, "learned_model", {}) or {}
