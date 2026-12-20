"""Constrained resume tailoring.

Allowed moves: pick the closest base variant, choose between equivalent true wordings of the same fact,
reorder bullets and skills, trim to fit. Never allowed: new claims, new numbers, new skills, new titles.
Every output is checked by FactBank.validate before it is used.
"""
from __future__ import annotations

from .models import llm_text

import json
import os
import re
from pathlib import Path

from .factbank import FactBank, Resume, Role, numbers_in
from .models import Job
from .score import _terms_in, build_vocab, heuristic_score

MAX_BULLETS: dict = {}


def _bullet_limit(role: Role) -> int:
    k = role.key
    for pat, n in MAX_BULLETS.items():
        if k.startswith(pat.split("|")[0]) and (("|" not in pat) or pat.split("|")[1] in k):
            return n
    return 3


def _fact_signature(bullet: str) -> frozenset:
    """Bullets stating the same fact share their numbers across variants; group on that."""
    nums = frozenset(n for n in numbers_in(bullet) if len(re.sub(r"\D", "", n)) >= 1 and n not in {"0", "1"})
    return nums or frozenset({bullet[:40]})


def _relevance(text: str, jd_terms: set[str], vocab: list[str]) -> float:
    t = _terms_in(text, vocab)
    return len(t & jd_terms) + 0.01 * len(t)


def tailor(job: Job, fb: FactBank, base_variant: str, learned: dict | None = None) -> Resume:
    base = fb.resumes[base_variant]
    vocab = build_vocab(fb, learned)
    jd_terms = _terms_in(f"{job.title}\n{job.title}\n{job.description}", vocab)

    # summary: the variant summary with most JD overlap (all are true statements about the same experience)
    summaries = {v: s for v, s in fb.summaries.items() if s}
    summary = max(summaries.items(), key=lambda kv: (_relevance(kv[1], jd_terms, vocab) + (0.5 if kv[0] == base_variant else 0)))[1]

    # roles: per fact cluster pick the wording with most JD overlap, then order clusters by relevance
    roles: list[Role] = []
    for br in base.roles:
        k = br.key
        clusters: dict[frozenset, list[str]] = {}
        for b in fb.role_bullets[k]:
            clusters.setdefault(_fact_signature(b), []).append(b)
        picks = []
        for sig, variants in clusters.items():
            best = max(variants, key=lambda b: (_relevance(b, jd_terms, vocab), b in br.bullets))
            picks.append((_relevance(best, jd_terms, vocab) + (0.3 if best in br.bullets else 0), best))
        picks.sort(key=lambda x: -x[0])
        limit = _bullet_limit(br)
        chosen = [b for _, b in picks[:limit]]
        roles.append(Role(title=br.title, company=br.company, dates=br.dates, bullets=chosen))

    # skills: keep base categories; JD-matching first; add JD-matching skills the fact bank holds but base omitted
    skills: dict[str, list[str]] = {}
    union_by_cat: dict[str, list[str]] = {}
    for r in fb.resumes.values():
        for cat, items in r.skills.items():
            union_by_cat.setdefault(cat, [])
            for s in items:
                if s not in union_by_cat[cat]:
                    union_by_cat[cat].append(s)
    for cat, items in base.skills.items():
        extra = [s for s in union_by_cat.get(cat, []) if s not in items and s.lower() in jd_terms]
        merged = items + extra
        merged.sort(key=lambda s: 0 if s.lower() in jd_terms else 1)
        skills[cat] = merged

    # headline: choose the variant headline closest to the job title (they are all real positioning lines)
    headline = base.headline
    t = job.title.lower()
    for v, h in fb.headlines.items():
        if any(w in h.lower() for w in re.findall(r"technical program manager|program manager|product manager|product owner", t)):
            if _relevance(h, jd_terms, vocab) >= _relevance(headline, jd_terms, vocab):
                headline = h
                break

    # projects: AI/dashboard project ordering by relevance
    projects = sorted(fb.projects[:2] if len(fb.projects) > 2 else fb.projects, key=lambda p: -_relevance(p, jd_terms, vocab))
    out = Resume(variant=f"{base_variant}+tailored", name=fb.name, headline=headline, contact=fb.contact, summary=summary,
                 skills=skills, roles=roles, projects=base.projects or projects, education=base.education,
                 certs=base.certs)
    problems = fb.validate(out)
    if problems:       # should never happen; fall back to the untouched base variant rather than ship an unverified one
        return base
    return out


# ---------------------------------------------------------------- evidence selection (LLM picks, never writes)
def select_evidence(job: Job, fb: FactBank, resume: Resume) -> tuple[Resume, list[str]]:
    ""
    if not os.getenv("ANTHROPIC_API_KEY") or not (job.description or "").strip() or os.getenv("JOBAGENT_AI_SELECT") == "0":
        return resume, []
    cands: dict[str, str] = {}
    per_role: list[tuple[int, list[str], int]] = []
    for ri, r in enumerate(resume.roles):
        k = next((rk for rk in fb.role_bullets if all(b in fb.role_bullets[rk] for b in r.bullets)), None)
        pool, seen = [], set()
        for b in (fb.role_bullets.get(k) or r.bullets):
            sig = _fact_signature(b)
            if sig in seen and b not in r.bullets:
                continue                          # one wording per fact; the tailored pick wins
            seen.add(sig)
            pool.append(b)
        ids = []
        for bi, b in enumerate(pool):
            cid = f"r{ri}b{bi}"; cands[cid] = f"[{r.title}, {r.company}] {b}"; ids.append(cid)
        per_role.append((ri, ids, len(r.bullets)))
    prompt = ("You are choosing resume evidence for one job application. For EACH role, pick the bullets that best prove the job ad's "
              "must-have requirements and main responsibilities, judged by meaning (the same kind of work, scale, domain), most convincing first. "
              "Pick exactly the number asked per role, only from the ids given; do not write or change any text. "
              'Return JSON only: {"picks": {"r0": ["r0b2", ...], ...}}\n\n'
              f"JOB: {job.title} at {job.company}\nJOB AD:\n{(job.description or '')[:3000]}\n\nNUMBER TO PICK PER ROLE: " +
              json.dumps({f"r{ri}": n for ri, _, n in per_role}) + "\n\nBULLETS:\n" + json.dumps(cands, ensure_ascii=False))
    try:
        from . import llm
        picks = json.loads(re.search(r"\{.*\}", llm.call(prompt, purpose="select", max_tokens=600, timeout=45), re.S).group(0))["picks"]
    except Exception:  # noqa: BLE001
        return resume, []
    roles, moved = [], 0
    for (ri, ids, n), r in zip(per_role, resume.roles):
        got = [i for i in (picks.get(f"r{ri}") or []) if i in ids]
        got = list(dict.fromkeys(got))[:n]
        if len(got) < n:
            roles.append(r); continue
        new = [cands[i].split("] ", 1)[1] for i in got]
        moved += new != r.bullets
        roles.append(Role(title=r.title, company=r.company, dates=r.dates, bullets=new))
    out = Resume(variant=resume.variant + "+evidence", name=resume.name, headline=resume.headline, contact=resume.contact,
                 summary=resume.summary, skills=resume.skills, roles=roles, projects=resume.projects, education=resume.education,
                 certs=resume.certs)
    if not moved or fb.validate(out):
        return resume, []
    return out, [f"bullets chosen by meaning for the ad's must-haves in {moved} role(s)"]


# ---------------------------------------------------------------- JD-wording rewrite (LLM, strictly checked)
def _tokens(text: str) -> set[str]:
    return {t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]*", text)}


def _safe_rewrite(orig: str, new: str, fb: FactBank, vocab: list[str], corpus_tokens: set[str]) -> bool:
    """A rewrite is allowed only if it changes wording, not facts."""
    if not new or new == orig or len(new) > len(orig) * 1.3 + 15:
        return False
    if numbers_in(new) != numbers_in(orig):                          # every figure kept, none added
        return False
    if _terms_in(new, vocab) - _terms_in(orig, vocab) - _terms_in(" ".join(fb.skills.values()) + " " + " ".join(corpus_tokens), vocab):
        return False                                                  # no skill/tool the resumes never mention
    caps = {t.lower() for t in re.findall(r"\b[A-Z][A-Za-z0-9+#.&-]*", new)}
    if caps - _tokens(orig) - corpus_tokens:                         # no new product / acronym names
        return False
    return True


def rephrase(job: Job, fb: FactBank, resume: Resume, learned: dict | None = None) -> tuple[Resume, list[str]]:
    """Rewrite the summary and bullets in the job ad's own wording where they describe the same thing."""
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key or not (job.description or "").strip() or os.getenv("JOBAGENT_AI_REPHRASE") == "0":
        return resume, []
    import requests
    items = [("summary", resume.summary)] + [(f"r{ri}b{bi}", b) for ri, r in enumerate(resume.roles) for bi, b in enumerate(r.bullets)]
    items = [(k, v) for k, v in items if v]
    prompt = ("Rewrite resume lines so their wording mirrors the JOB AD's terminology and phrasing, for ATS keyword matching. "
              "STRICT RULES: keep the exact same facts. Keep every number, percentage, currency amount and date unchanged and add none. "
              "Do not add any tool, technology, methodology, certification, product name, employer, team size or responsibility that the original line "
              "does not already state. Only swap in the job ad's wording where it names the SAME activity (e.g. 'stakeholder management' for "
              "'worked with stakeholders'). If the ad's wording does not fit truthfully, return the line unchanged. Keep each line about the same length. "
              'Return JSON only: {"lines": {"<id>": "<rewritten line>"}} covering every id.\n\n'
              f"JOB: {job.title} at {job.company}\nJOB AD:\n{(job.description or '')[:2500]}\n\nLINES:\n" +
              json.dumps({k: v for k, v in items}, ensure_ascii=False))
    try:
        from . import llm
        lines = json.loads(re.search(r"\{.*\}", llm.call(prompt, purpose="rephrase", max_tokens=2000, timeout=45), re.S).group(0))["lines"]
    except Exception:  # noqa: BLE001
        return resume, []
    vocab = build_vocab(fb, learned)
    corpus = _tokens(" ".join(x.text() for x in fb.resumes.values()))
    changed, notes = 0, []

    def pick(k: str, orig: str) -> str:
        nonlocal changed
        new = (lines.get(k) or "").strip()
        if _safe_rewrite(orig, new, fb, vocab, corpus):
            changed += 1
            return new
        return orig

    summary = pick("summary", resume.summary) if resume.summary else resume.summary
    roles = [Role(title=r.title, company=r.company, dates=r.dates, bullets=[pick(f"r{ri}b{bi}", b) for bi, b in enumerate(r.bullets)])
             for ri, r in enumerate(resume.roles)]
    out = Resume(variant=resume.variant + "+worded", name=resume.name, headline=resume.headline, contact=resume.contact, summary=summary,
                 skills=resume.skills, roles=roles, projects=resume.projects, education=resume.education, certs=resume.certs)
    if not changed or fb.validate(out):
        return resume, []
    return out, [f"{changed} lines reworded to the job ad's wording"]


def tailor_loop(job: Job, fb: FactBank, base_variant: str, target: float = 9.0, max_passes: int = 2,
                learned: dict | None = None) -> tuple[Resume, dict, list[str]]:
    """Tailor, rescore, repeat at most max_passes. Returns (resume, score_info, notes)."""
    notes = []
    if base_variant not in fb.resumes:        # stored name is stale (resumes re-imported under other names): re-pick
        from .score import best_variant
        base_variant, _ = best_variant(job, fb, learned)
        notes.append(f"base resume re-picked: {base_variant}")
    resume = tailor(job, fb, base_variant, learned)
    s = heuristic_score(job, resume, fb, learned)
    for i in range(1, max_passes):
        if s["score"] >= target:
            break
        # second pass: promote a different base variant if one scores better after cross-variant selection
        alt, alt_s = max(((v, heuristic_score(job, fb.resumes[v], fb, learned)) for v in fb.resumes), key=lambda x: x[1]["score"])
        if alt != base_variant and alt_s["score"] > s["score"]:
            r2 = tailor(job, fb, alt, learned)
            s2 = heuristic_score(job, r2, fb, learned)
            if s2["score"] > s["score"]:
                resume, s, base_variant = r2, s2, alt
                notes.append(f"switched base variant to {alt}")
    ev, enotes = select_evidence(job, fb, resume)            # strongest true proof of the ad's must-haves, picked by meaning
    if enotes:
        s_ev = heuristic_score(job, ev, fb, learned)
        if s_ev["score"] >= s["score"] - 0.5:                # meaning first, but not at a real cost to the keyword scan
            resume, s = ev, s_ev
            notes += enotes

    rw, rnotes = rephrase(job, fb, resume, learned)            # JD-wording pass; kept only if the score doesn't drop
    if rnotes:
        s2 = heuristic_score(job, rw, fb, learned)
        if s2["score"] >= s["score"]:
            resume, s = rw, s2
            notes += rnotes
    lint = ats_lint(resume)
    if lint:
        notes.append("ATS lint: " + "; ".join(lint))
    if s["score"] < target:
        notes.append(f"score {s['score']} after tailoring; unmet: {', '.join(s['missing'][:6])}")
    return resume, s, notes


def ats_lint(resume: Resume) -> list[str]:
    """Cheap checks for things applicant-tracking parsers choke on (rules inspired by the career-ops ATS lint list)."""
    warn = []
    text = resume.text()
    if not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", resume.contact or ""):
        warn.append("no email in contact line")
    if not re.search(r"\+?\d[\d\s()-]{7,}", resume.contact or ""):
        warn.append("no phone number in contact line")
    odd = sorted({c for c in text if ord(c) > 0x2FFF or c in "\u2022\u25CF\u25A0\u2756"})
    if odd:
        warn.append(f"unusual symbols that some parsers drop: {''.join(odd)[:10]}")
    if len(text) > 7500:
        warn.append("resume text is long (likely over 2 pages)")
    if not resume.roles or any(not r.bullets for r in resume.roles):
        warn.append("a role has no bullets")
    return warn


def write_docx(resume: Resume, path: str | Path) -> Path:
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10)
    for sec in doc.sections:
        sec.top_margin = sec.bottom_margin = Pt(36)
        sec.left_margin = sec.right_margin = Pt(42)
    h = doc.add_paragraph()
    run = h.add_run(resume.name)
    run.bold, run.font.size = True, Pt(16)
    if resume.headline:
        doc.add_paragraph(resume.headline)
    if resume.contact:
        doc.add_paragraph(resume.contact)

    def head(txt):
        p = doc.add_paragraph()
        r = p.add_run(txt.upper())
        r.bold = True
        p.paragraph_format.space_before = Pt(6)

    head("Professional Summary")
    doc.add_paragraph(resume.summary)
    head("Skills")
    for cat, items in resume.skills.items():
        p = doc.add_paragraph()
        p.add_run(f"{cat}: ").bold = True
        p.add_run(", ".join(items))
    head("Professional Experience")
    for r in resume.roles:
        p = doc.add_paragraph()
        p.add_run(f"{r.title} | {r.company} | {r.dates}").bold = True
        for b in r.bullets:
            doc.add_paragraph(b, style="List Bullet")
    if resume.projects:
        head("Key Projects")
        for b in resume.projects:
            doc.add_paragraph(b, style="List Bullet")
    head("Education")
    for e in resume.education:
        doc.add_paragraph(e)
    head("Certifications")
    doc.add_paragraph(" | ".join(resume.certs))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path
