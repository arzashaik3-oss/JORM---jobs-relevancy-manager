""
from __future__ import annotations

import json
import re

from . import llm
from . import me as ME

PROMPT = """Judge how closely this job matches the candidate in CANDIDATE FACTS (system), as a strict recruiter screening for a close match.
Candidate seniority: about {years} years of product/program experience; current title {cur_title}.
Score FIT 0-10:
 9-10 the candidate has clearly done this job: same kind of responsibilities, meets the must-haves, comparable seniority.
 7-8  strong match with small gaps (a tool, a domain that can be learned quickly).
 5-6  partial: several must-haves missing, or a different specialism (e.g. deep hardware, clinical, ad-tech buying) with only transferable skills.
 Forward-deployed / deployment strategist roles (customer-facing product + delivery work) are in scope, not 'other'.
 Judge only on what the ad says. Job sites often cut ads short: a short or truncated description is NEVER a gap or a reason to lower
 the score; score the responsibilities and requirements that are shown.
 Years: an ad asking for 1-2 years more than the candidate has is a SMALL gap (still 7-8 when the work itself matches);
 only 3+ years more, or explicit lead/staff/principal/head scope, makes it 'above'.
 Domain: a different industry or product area (payments vs. ads vs. logistics) is a small, learnable gap for a PM who has done the
 same kind of work; a deep specialist field (clinical, hardware/firmware, chip design, actuarial) is a real gap.
 0-4  different job (engineering IC, sales, ops, legal, HR, events), or far more senior (lead/staff/group scope, managing PMs, 10+ years required), or far junior.
Weigh what the candidate says they are looking for (WHAT THE CANDIDATE STATED): a job that matches both their experience AND their stated goals
(owning data, personalisation, AI-powered, platform or payments products end to end; driving cross-functional technical programs) scores higher
than one that only matches on generic PM skills.
Do NOT judge visa, location, salary or language: those are handled separately. Do not reward keywords that the facts do not back with real experience.
Reply with JSON only:
{{"fit": <integer 0-10>, "role_type": "product_manager"|"technical_program_manager"|"program_manager"|"forward_deployed_strategist"|"other",
 "seniority": "below"|"match"|"above", "years_required": <integer or null>,
 "must_have_gaps": [<up to 3 short strings>], "strengths": [<up to 3 short strings>], "reason": "<one short sentence>"}}

JOB: {title} at {company} ({location})
{desc}"""


def fit_check(job, facts: str, years: str = "5") -> dict | None:
    ""
    desc = re.sub(r"\s+", " ", job.description or "")[:6000]
    if len(desc) < 200:   # nothing to judge the match on: never applied to blind
        return {"fit": 0, "role_type": None, "seniority": None, "years_required": None, "must_have_gaps": [], "strengths": [],
                "reason": "no job description available to judge the match"}
    try:
        txt = llm.call(PROMPT.format(years=years, cur_title=ME.profile().get("current_title") or "not given", title=job.title, company=job.company, location=job.location or job.country or "", desc=desc),
                       purpose="fit_check", system_cached="CANDIDATE FACTS:\n" + facts, max_tokens=350)
        d = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
    except Exception:  # noqa: BLE001
        return None
    try:
        fit = max(0, min(10, int(round(float(d.get("fit", 0))))))
    except (TypeError, ValueError):
        return None
    # hard caps: a wrong kind of job or a much more senior one is never a close match, whatever the model's number
    if d.get("role_type") == "other":
        fit = min(fit, 4)
    if d.get("seniority") == "above":
        fit = min(fit, 5)
    yr = d.get("years_required")
    try:
        if yr is not None and int(yr) >= int(re.sub(r"\D", "", str(years)) or 5) + 4:
            fit = min(fit, 5)
    except (TypeError, ValueError):
        pass
    d["fit"] = fit
    return d
