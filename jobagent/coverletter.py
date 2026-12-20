"""Cover letters: LLM draft that must pass strict truth checks, one corrective retry, then a fact-only template fallback.

A letter is never invented: every number must exist in the fact bank / job ad / profile, every capitalised name must come from the
resumes, job ad, company or job title, and the closing only states things the profile says (notice period, name).
"""
from __future__ import annotations

from .models import llm_text

import json
import os
import re

from .factbank import numbers_in
from .score import _terms_in, build_vocab

CLICHES = re.compile(r"\b(passionate|rockstar|ninja|guru|synergy|go-getter|dynamic team player|think outside the box|leverage my)\b", re.I)
PAST = re.compile(r"^(Led|Owned|Drove|Built|Launched|Delivered|Managed|Defined|Designed|Reduced|Increased|Improved|Created|Developed|Implemented|"
                  r"Automated|Established|Partnered|Coordinated|Spearheaded|Scaled|Shipped|Optimized|Streamlined|Analyzed|Standardized|Introduced|Generated|Secured|Won|Cut|Grew)\b")


def _toks(text: str) -> set[str]:
    return {t.lower().rstrip("./-") for t in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]*", text or "")}


def problems(txt: str, fb, profile: dict, company: str, job_title: str, job_desc: str) -> list[str]:
    out = []
    n = len(txt.split())
    if n < 150 or n > 330:
        out.append(f"length {n} words (need 180-280)")
    if not txt.lstrip().lower().startswith("dear"):
        out.append("must start with 'Dear Hiring Team,'")
    name = profile.get("full_name", "")
    if name and name.split()[0].lower() not in txt.strip().splitlines()[-1].lower():
        out.append("must end with the candidate's name")
    if re.search(r"[\[\]{}<>]|lorem|\bTBD\b|your company", txt, re.I):
        out.append("contains a placeholder")
    if company and company.split()[0].lower() not in txt.lower():
        out.append("never mentions the company")
    if CLICHES.search(txt):
        out.append("uses a cliche: " + CLICHES.search(txt).group(0))
    allowed_nums = fb.all_numbers | numbers_in(job_desc or "") | numbers_in(json.dumps(profile)) | numbers_in(job_title or "")
    bad = numbers_in(txt) - allowed_nums - {"0", "1", "2"}
    if bad:
        out.append(f"numbers not in the facts: {sorted(bad)}")
    corpus = _toks(fb_text(fb)) | _toks(job_desc) | _toks(company) | _toks(job_title) | _toks(json.dumps(profile)) | _toks(
        "Dear Hiring Team Sincerely Regards Best Thank Thanks I In At My The This It As With For And")
    caps = {t.lower() for t in re.findall(r"\b[A-Z][A-Za-z0-9+#&-]{2,}", txt)}
    unknown = caps - corpus
    if unknown:
        out.append(f"names/tools not in the facts: {sorted(unknown)[:6]}")
    return out


def fb_text(fb) -> str:
    g = lambda n, d: getattr(fb, n, d)  # noqa: E731
    parts = list(g("skills", {}).values()) + list(g("projects", [])) + list(g("education", [])) + list(g("certs", [])) + list(g("summaries", {}).values())
    for k, bl in g("role_bullets", {}).items():
        m = fb.role_meta[k]
        parts += [m.title, m.company] + list(bl)
    return " ".join(str(p) for p in parts)


def template_letter(fb, profile: dict, company: str, job_title: str, job_desc: str) -> str:
    """Facts-only fallback: best-matching real resume lines slotted into a fixed structure. No AI, nothing invented."""
    vocab = build_vocab(fb)
    jd = _terms_in(f"{job_title}\n{job_desc}", vocab)
    scored = []
    for k, bl in fb.role_bullets.items():
        m = fb.role_meta[k]
        for b in bl:
            scored.append((len(_terms_in(b, vocab) & jd) + 0.01 * len(numbers_in(b)), b, m))
    scored.sort(key=lambda x: -x[0])
    picks, seen_sig = [], set()
    for _, b, m in scored:
        sig = frozenset(numbers_in(b)) or b[:30]
        if sig in seen_sig or any(m.company == p[1].company and len(picks) >= 2 for p in picks):
            continue
        seen_sig.add(sig)
        picks.append((b, m))
        if len(picks) == 3:
            break

    def sent(b, m):
        b = b.rstrip(". ")
        body = ("I " + b[0].lower() + b[1:]) if PAST.match(b) else b[0].lower() + b[1:] if False else b
        return f"At {m.company}, as {m.title}, " + (body[0].lower() + body[1:] if body.startswith("I ") is False and PAST.match(b) is None else body) + "."

    name = profile.get("full_name") or fb.name
    years = profile.get("years_experience")
    intro = (f"I am applying for the {job_title} position at {company or 'your company'}. "
             f"I work in product and program management{f', with {years} years of experience' if years else ''}.")
    mid = "The experience most relevant to this role:\n\n" + "\n\n".join(
        (f"At {m.company}, as {m.title}, I " + b.rstrip('. ')[0].lower() + b.rstrip('. ')[1:] + ".") if PAST.match(b)
        else f"At {m.company}, as {m.title}: {b.rstrip('. ')}." for b, m in picks)
    edu = fb.education[0] if fb.education else ""
    close = []
    if profile.get("notice_period", "").lower().startswith("immed"):
        close.append("I can join immediately.")
    close.append(f"I would welcome the chance to discuss how this experience fits {company or 'your team'}'s needs.")
    parts = ["Dear Hiring Team,", intro, mid, (f"I hold {edu.rstrip('. ')}." if edu else ""), " ".join(close), f"Sincerely,\n{name}"]
    return "\n\n".join(p for p in parts if p)


def build(bank, company: str, job_title: str) -> tuple[str | None, str]:
    """Returns (letter, origin) where origin is 'llm' or 'template'."""
    fb = bank.fb
    if not fb:
        return None, ""
    desc, profile = bank.job_desc or "", bank.profile
    key = os.getenv("ANTHROPIC_API_KEY")
    if key and bank.use_llm:
        import requests
        base = (f"Write a cover letter using only CANDIDATE FACTS from the system prompt (200-260 words, plain text, first person, no markdown, no placeholders) from {profile.get('full_name', 'the candidate')} "
                f"for the role '{job_title}' at {company or 'the company'}. RULES: use ONLY facts in CANDIDATE FACTS; never invent employers, titles, numbers, "
                "tools or achievements; say nothing about the company beyond what the JOB DESCRIPTION says; use the company name once or twice; choose the 2-3 most "
                "relevant real achievements for this job and tie each to a requirement in the job description; three short paragraphs; plain professional tone, "
                "no cliches (no 'passionate'). Start with 'Dear Hiring Team,' and end with the candidate's name on its own line.")
        ctx = f"\n\nJOB DESCRIPTION:\n{desc[:2500]}"
        feedback = ""
        for _ in range(2):
            try:
                from . import llm
                txt = llm.call(base + feedback + ctx, purpose="cover_letter", system_cached="CANDIDATE FACTS:\n" + bank._context(), max_tokens=700)
            except Exception:  # noqa: BLE001
                break
            bad = problems(txt, fb, profile, company, job_title, desc)
            if not bad:
                return txt, "llm"
            feedback = "\n\nYOUR PREVIOUS DRAFT WAS REJECTED FOR: " + "; ".join(bad) + ". Fix exactly these and nothing else."
    txt = template_letter(fb, profile, company, job_title, desc)
    bad = [p for p in problems(txt, fb, profile, company, job_title, desc) if not p.startswith("length")]
    return (txt, "template") if not bad else (None, "")
