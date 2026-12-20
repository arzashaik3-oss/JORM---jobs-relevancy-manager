"""Resume-vs-job scoring on a 0-10 scale.

Deterministic scorer (always available) + optional LLM scorer (ANTHROPIC_API_KEY). The deterministic
score is what the tailoring loop re-checks; the LLM score, when present, is blended in and carries reasons.
Learned keyword weights from past outcomes (learn.py) nudge both.
"""
from __future__ import annotations

from .models import llm_text

import json
import os
import re

from .factbank import FactBank, Resume
from .filter import needs_unavailable_language, role_family
from .models import Job

# Terms that matter for product/program/TPM roles, in addition to the skills found in the resume variants.
CURATED_TERMS = [
    "roadmap", "stakeholder management", "cross-functional", "go-to-market", "gtm", "okr", "kpi", "a/b testing", "experimentation",
    "product strategy", "product discovery", "user research", "analytics", "sql", "agile", "scrum", "jira", "prioritization", "prioritisation",
    "risk management", "dependency management", "program management", "portfolio", "governance", "change management", "launch",
    "api", "platform", "ci/cd", "aws", "cloud", "devops", "data", "machine learning", "ai", "personalization", "personalisation",
    "self-service", "automation", "integration", "migration", "transformation", "operational excellence", "cost optimization",
    "customer", "growth", "retention", "churn", "onboarding", "funnel", "pricing", "monetization", "payments", "fintech", "saas", "b2b",
    "b2c", "marketplace", "e-commerce", "technical", "engineering", "release", "sdlc", "requirements", "prd", "backlog", "csat", "nps",
    "budget", "vendor", "compliance", "regulatory", "security", "observability", "metrics", "dashboard", "tableau", "forecasting",
]


def _terms_in(text: str, vocab: list[str]) -> set[str]:
    t = " " + re.sub(r"[^\w/+&.#-]+", " ", text.lower()) + " "
    found = set()
    for v in vocab:
        vv = re.escape(v.lower())
        if re.search(rf"(?<![\w]){vv}(?![\w])", t):
            found.add(v.lower())
    return found


def build_vocab(fb: FactBank, learned: dict | None = None) -> list[str]:
    vocab = set(CURATED_TERMS) | set(fb.skills)
    if learned:
        vocab |= set(learned.get("keyword_weights", {}))
    return sorted(v for v in vocab if 1 < len(v) <= 40)


def title_match(job_title: str) -> float:
    fam = role_family(job_title)
    if fam in ("tpm", "pm"):
        return 1.0
    if fam == "strategy":
        return 0.7
    return 0.2


def heuristic_score(job: Job, resume: Resume, fb: FactBank, learned: dict | None = None) -> dict:
    vocab = build_vocab(fb, learned)
    jd = _terms_in(f"{job.title}\n{job.title}\n{job.description}", vocab)
    res = _terms_in(resume.text(), vocab)
    weights = (learned or {}).get("keyword_weights", {})
    if not jd:
        return {"score": round(10 * 0.3 * title_match(job.title), 1), "matched": [], "missing": [], "coverage": 0.0}
    w = {t: 1.0 + max(-0.5, min(1.0, weights.get(t, 0.0))) for t in jd}
    cov = sum(w[t] for t in jd & res) / sum(w.values())
    score = 10 * (0.65 * cov + 0.35 * title_match(job.title))
    if needs_unavailable_language(job.description):
        score -= 3
    score += (learned or {}).get("family_bias", {}).get(role_family(job.title) or "", 0.0)
    return {"score": round(max(0.0, min(10.0, score)), 1), "matched": sorted(jd & res), "missing": sorted(jd - res),
            "coverage": round(cov, 2)}


def best_variant(job: Job, fb: FactBank, learned: dict | None = None) -> tuple[str, dict]:
    ""
    prior = (learned or {}).get("variant_prior", {})
    best, best_s = None, None
    for name, r in fb.resumes.items():
        s = heuristic_score(job, r, fb, learned)
        key = s["score"] + prior.get(name, 0.0)
        if best_s is None or key > best_s[0]:
            best, best_s = name, (key, s)
    return best, best_s[1]


def llm_score(job: Job, resume: Resume, model: str | None = None) -> dict | None:
    """Optional LLM scorer. Returns {'score': float, 'reasons': [...], 'gaps': [...]} or None if unavailable."""
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return None
    import requests
    prompt = (
        "Score how well this resume fits the job on a 0-10 scale (10 = near-perfect match on responsibilities, skills "
        "and seniority). Be strict and do not reward keywords that are not backed by experience. Reply with JSON only: "
        '{"score": number, "reasons": [up to 3 short strings], "gaps": [up to 3 short strings]}\n\n'
        f"JOB: {job.title} at {job.company} ({job.location})\n{job.description[:6000]}\n\nRESUME:\n{resume.text()[:6000]}"
    )
    try:
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=60,
                          headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": model or os.getenv("JOBAGENT_MODEL", "claude-haiku-5-5"), "max_tokens": 400,
                                "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        txt = llm_text(r.json())
        data = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
        data["score"] = max(0.0, min(10.0, float(data["score"])))
        return data
    except Exception:  # noqa: BLE001
        return None


def final_score(job: Job, resume: Resume, fb: FactBank, learned: dict | None = None, use_llm: bool = True) -> dict:
    h = heuristic_score(job, resume, fb, learned)
    l = llm_score(job, resume) if use_llm else None
    if l:
        return {"score": round(0.4 * h["score"] + 0.6 * l["score"], 1), "heuristic": h["score"], "llm": l["score"],
                "reasons": l.get("reasons", []), "gaps": l.get("gaps", []) or h["missing"][:5], "matched": h["matched"]}
    return {"score": h["score"], "heuristic": h["score"], "llm": None, "reasons": [f"keyword coverage {h['coverage']}"],
            "gaps": h["missing"][:5], "matched": h["matched"]}
