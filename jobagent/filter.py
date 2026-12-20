"""Cheap first-stage filter: role family, location, sponsorship evidence. No LLM calls here."""
from __future__ import annotations

import re

from .models import norm_company, Job
from .sponsors import SponsorRegistry
from . import me as ME

TARGET_COUNTRIES = {"NL", "IE", "SE", "DE", "DK", "GB", "AU", "JP", "US", "IN", "CH", "ES", "PT", "PL", "FR", "AT", "BE", "LU", "FI", "NO", "IT", "CA", "NZ", "SG", "AE"}
HOME_COUNTRY = ME.cc() or "IN"


# Program Manager on product/tech programs. Not: Lead/Staff/Principal/Group/Head/Director, project/delivery managers,
# product ops, chief of staff, or program managers of internal business functions.
ROLE_FAMILIES = {
    "tpm": r"\btechnical program(me)? manag|\btpm\b|\bprogram(me)? manag",
    "pm": r"\bproduct (manager|owner)\b|\bproduct management\b|\btechnical product\b|\bplatform product manager|\bai product manager",
    "fds": r"\bforward[- ]deployed (strategist|product|program|pm\b)|\bdeployment strategist\b",
}
ROLE_EXCLUDE = (r"\b(intern|internship|werkstudent|working student|trainee|sales|account executive|recruiter|nurse|driver|chef|teacher|accountant|lawyer|paralegal|warehouse|"
                r"cleaner|mechanic|electrician|barista|principal|(?<!chief of )staff|directors?|head|heads|vice president|vp|svp|evp|distinguished|lead|leads|group product|"
                r"chief|cpo|manager of product managers|engineer|engineering manager|consultant|analyst|specialist|coordinator|architect|scientist|designer|"
                r"product operations|product ops|project manager|delivery manager|growth manager|business operations)\b"
                r"|\(stage\)|\bstagiaire\b|\balternance\b|\bpraktik\w*|\bapprentice\w*|co-?founder|\brecruit\w*|talent acquisition|compensation program|"
                r"product marketing|people operations|customer delivery|\b[sb]dr\b|\b(sr\.?|senior) manager, product management|\bproduct lead\b|\blead product\b")

PROGRAM_FUNCTION_EXCLUDE = re.compile(
    r"\b(legal|finance|financial planning|accounting|people|hr|human resources|talent|recruiting|employer brand|marketing|events?|community|"
    r"certification|immigration|mobility|compliance|sox|grc|governance|audit|risk|procurement|sourcing|supply chain|logistics|construction|"
    r"facilities|real estate|workplace|executive (services|briefings?)|partnerships?|partners?|alliances|sales|revenue|enablement|policy|"
    r"communications|content|editorial|workforce|learning|training|benefits|payroll|tax|treasury|operational excellence|business transformation|"
    r"strategy|office of the|esg|sustainability|diversity|dei|philanthropy|grants|clinical|regulatory|quality|manufacturing|production|"
    r"maintenance|test & evaluation|flight test|site selection|power|cooling|capacity delivery|fleet|data cent(er|re) (delivery|construction|infrastructure))\b", re.I)


SPONSOR_POSITIVE = [
    r"visa sponsorship", r"sponsor(s|ing)? (a |your )?(work )?visa", r"we (can |will |do )?sponsor", r"sponsorship (is )?available",
    r"relocation (support|assistance|package)", r"relocation", r"blue card", r"aufenthaltstitel", r"skilled worker visa",
    r"highly skilled migrant", r"kennismigrant", r"critical skills (employment )?permit", r"fast[- ]track", r"work permit support",
    r"visa support", r"\bh-?1b\b", r"\bo-?1 visa", r"\bl-?1 visa", r"immigration (support|assistance|sponsorship)", r"sponsor(ship)? (is )?(available|provided|offered)", r"apply from abroad", r"sponsor(ship)? (for )?(the )?(482|skills in demand)", r"engineer/specialist in humanities",
]
SPONSOR_NEGATIVE = [
    r"(no|not (able|going|in a position) to|unable to|cannot|can't|won't|will not|do not|don't) (offer |provide )?(visa )?sponsor",
    r"without (the )?(need for )?(visa )?sponsorship", r"must (already )?(have|hold|possess) (the )?(legal )?right to work",
    r"right to work in (the )?(uk|eu|ireland|germany|netherlands|denmark|sweden|australia|japan) (is )?(required|essential|mandatory)",
    r"(eu|eea|uk|australian|irish|swiss) (citizens?|nationals?|passport) only", r"(only|solely) (eu|eea|uk) (citizens?|residents?)",
    r"sponsorship is not (available|offered)", r"no relocation", r"security clearance", r"\bsc clearance\b|\bdv clearance\b|\bnato\b",
    r"must be (a )?(citizen|permanent resident)", r"permanent resident(s)? (only|required)",
    r"(u\.?s\.?|united states) (citizens?|citizenship) (only|required)", r"must be (a )?u\.?s\.? (citizen|person)", r"green card (holder|required)",
    r"no (h-?1b|visa) (sponsorship|transfers?)", r"not (eligible|able) (for|to) (visa )?sponsor", r"\bitar\b|export control(led)? (regulations )?(require|restrict)",
    r"nur (für )?(eu|eea)", r"ohne sponsoring",
]
LANGUAGE_REQUIRED = re.compile(
    r"(fluen\w+|native|business[- ]level|c1|c2|verhandlungssicher\w*|flie(ß|ss)end\w*)\s+(in\s+)?(german|dutch|swedish|danish|japanese|french|italian|spanish|portuguese|polish|finnish|norwegian|deutsch|nederlands|svenska|dansk|español|portugués|polski|français|italiano)"
    r"|(german|dutch|swedish|danish|japanese|french|italian|spanish|portuguese|polish|finnish|norwegian|deutsch|nederlands|svenska|dansk)\s+(language\s+)?(is\s+)?(required|mandatory|a must|essential|fluent|native)"
    r"|japanese\s+(jlpt\s+)?n[12]\b|jlpt\s*n[12]", re.I)


def role_family(title: str, country: str | None = None, home: str = "") -> str | None:
    home = home or HOME_COUNTRY
    ""
    t = title.lower()
    if re.search(ROLE_EXCLUDE, t):
        return None
    fam = next((f for f, pat in ROLE_FAMILIES.items() if re.search(pat, t)), None)
    if fam is None:
        return None
    if re.search(r"\bprogram(me)? manag", t) and not re.search(r"technical program|\btpm\b", t) and PROGRAM_FUNCTION_EXCLUDE.search(t):
        return None                                   # e.g. 'Legal Program Manager', 'Program Manager, Risk Operations'
    if country and country == home and is_junior(title):
        return None
    return fam


def is_junior(title: str) -> bool:
    t = title.lower()
    return bool(re.search(r"\b(junior|jr\.?|new grad\w*|graduate|early career|entry[- ]level|associate|apm)\b|\bproduct manager i\b(?!i)|\b(pm|tpm) i\b(?!i)", t))


def posting_age_days(posted: str) -> int | None:
    """Age in days from an ISO-ish `posted` string; None when unknown."""
    from datetime import datetime, timezone
    p = (posted or "").strip()
    if not p:
        return None
    for fmt in (None, "%Y-%m-%d"):
        try:
            d = datetime.fromisoformat(p.replace("Z", "+00:00")) if fmt is None else datetime.strptime(p[:10], fmt)
            if d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)
            return max(0, (datetime.now(timezone.utc) - d).days)
        except ValueError:
            continue
    return None


def too_old(posted: str, first_seen: str, max_age: int) -> int | None:
    ""
    if not max_age:
        return None
    age = posting_age_days(posted)
    if age is None:
        age = posting_age_days(first_seen)
    return age if age is not None and age > max_age else None


NEGATION_BEFORE = re.compile(r"(\bno\b|\bnot\b|unable|cannot|can't|won't|will not|do not|don't|does not|doesn't|without|nor|neither)[^.;\n]{0,40}$")


def sponsor_signals(text: str) -> tuple[list[str], list[str]]:
    """(positive, negative) sponsorship phrases. A positive phrase inside a negative sentence ('we are unable to offer visa
    sponsorship') does NOT count as positive."""
    t = text.lower()
    neg_spans = [m.span() for p in SPONSOR_NEGATIVE for m in re.finditer(p, t)]
    neg = [p for p in SPONSOR_NEGATIVE if re.search(p, t)]
    pos = []
    for p in SPONSOR_POSITIVE:
        for m in re.finditer(p, t):
            a, b = m.span()
            if any(a < nb and na < b + 40 and na <= a + 5 for na, nb in neg_spans) or any(na <= a < nb for na, nb in neg_spans):
                continue
            if NEGATION_BEFORE.search(t[max(0, a - 60):a]):
                continue
            pos.append(p); break
    return pos, neg


STARTUP_RE = re.compile(r"\bstart-?ups?\b|\bseed\b|pre-seed|series [a-c]\b|early[- ]stage|founding (team|member|pm|product|engineer)|"
                        r"y ?combinator|\byc\b|venture[- ]backed|vc[- ]backed|backed by (sequoia|accel|index|a16z|andreessen|balderton|atomico|"
                        r"lightspeed|general catalyst|benchmark|kleiner|greylock|insight|tiger|point nine|creandum|northzone|eqt)|"
                        r"team of (\d{1,2}|[1-9]\d) |scale-?up\b", re.I)
ESTABLISHED_RE = re.compile(r"fortune 500|publicly (traded|listed)|\b(nyse|nasdaq|ftse|dax|euronext)\b|[1-9]\d{0,2},\d{3}\+? (employees|people|colleagues)|"
                            r"\b\d{2,3},?000\+? (employees|people|colleagues)|global leader", re.I)
STARTUP_SOURCES = {"getro", "wellfound", "thehub"}          # VC-portfolio and startup job boards


def is_startup(source: str, description: str) -> bool:
    ""
    d = description or ""
    return (source in STARTUP_SOURCES or bool(STARTUP_RE.search(d))) and not ESTABLISHED_RE.search(d)


_STOP = {
    "en": "the and to of in for with you our we are will is on as be your this that have",
    "de": "und der die das mit für wir sie ist ein eine zu von auf bei du dein deine unsere unser im als oder",
    "fr": "et le la les des une un pour avec vous nous dans est sur au aux du votre notre en qui",
    "nl": "en de het van een voor met je jouw wij zijn bij op naar ons onze als wat ook",
    "es": "y el la los las de del para con una un en por que tu nuestro nuestra somos",
    "it": "e il la le di del della per con una un che sono nostro nostra noi tuo",
    "pt": "e o a os as de do da para com uma um em que nosso nossa você",
    "sv": "och att det som en ett för med vi är på av till har du din dina vår",
    "da": "og at det som en et for med vi er på af til har du din dine vores",
    "no": "og at det som en et for med vi er på av til har du din dine vår",
    "pl": "i w na z do się że jest dla oraz nasz nasza jako przez",
}
_STOPSETS = {k: set(v.split()) for k, v in _STOP.items()}


def ad_language(text: str) -> str:
    ""
    words = re.findall(r"[a-zà-ÿąćęłńóśźżåæø]+", re.sub(r"<[^>]+>", " ", text or "").lower())[:1500]
    if len(words) < 80:
        return "en"
    counts = {k: sum(1 for w in words if w in st) for k, st in _STOPSETS.items()}
    best = max(counts, key=counts.get)
    if best != "en" and counts[best] >= 25 and counts[best] > 1.5 * counts["en"]:
        return best
    return "en"


_LANG_CODES = {"english": "en", "german": "de", "deutsch": "de", "french": "fr", "dutch": "nl", "spanish": "es", "italian": "it",
               "portuguese": "pt", "swedish": "sv", "danish": "da", "norwegian": "no", "polish": "pl"}


def spoken() -> set:
    """Languages the user works in: English plus any language in profile `languages` at a working level."""
    from . import me as ME
    out = {"en"}
    for name, level in ((ME.profile().get("languages") or {}).items() if isinstance(ME.profile().get("languages"), dict) else []):
        if re.search(r"(?i)native|fluent|proficient|professional|advanced|c1|c2|business", str(level)):
            code = _LANG_CODES.get(str(name).strip().lower())
            if code:
                out.add(code)
    return out


SWE_YEARS = re.compile(r"\b(\d{1,2})\+?\s*(or more )?years? (of )?(professional |hands-on |industry )?(experience (in|with) )?"
                       r"(software (development|engineering)|coding|programming|writing (production )?code)\b(?! (teams?|organi[sz]ations?|leaders?|managers?))",
                       re.I)


def needs_unavailable_language(text: str) -> bool:
    return bool(LANGUAGE_REQUIRED.search(text or "")) or ad_language(text) not in spoken()


def lacks_hard_requirement(text: str) -> str | None:
    m = SWE_YEARS.search(text or "")
    if m and int(m.group(1)) >= 2:
        return f"requires {m.group(1)}+ years of software development"
    return None


# Legal eligibility, not sponsorship: roles that need a security clearance or citizenship/"U.S. person" status cannot be
# offered to a foreign national whatever the employer's sponsorship policy, so applying only wastes effort and AI spend.
INELIGIBLE_RE = re.compile(
    r"(active|current|obtain|maintain|hold|eligib\w+ (for|to obtain)|requires?|required) (an? )?(u\.?s\.? |us |uk |government |federal )?"
    r"(security |secret |top secret |ts/sci |sc |dv |nv1 |baseline )clearance|\b(ts/sci|top secret)\b|\bitar\b|"
    r"u\.?s\.? persons?\b.{0,60}(required|status|only)|must be (a )?u\.?s\.? (citizen|person)|"
    r"(u\.?s\.?|united states|uk|british) citizenship (is )?(required|needed)|"
    r"(sc|dv|security) clearance (is )?(required|needed|essential)|eligib\w+ (for|to obtain) (sc|dv|security) clearance", re.I)


def assess(job: Job, registry: SponsorRegistry | None = None, company_signals: set | None = None,
           company_negatives: set | None = None) -> dict:
    """Decide whether a job is worth scoring.

    Returns {'keep': bool, 'reason': str, 'sponsor_status': 'registered'|'ad_signal'|'unknown'|'blocked',
             'evidence': str, 'family': str|None}
    """
    fam = role_family(job.title)
    base = {"keep": False, "family": fam, "sponsor_status": "unknown", "evidence": "", "reason": ""}
    if fam is None:
        return {**base, "reason": "title outside product/program/TPM families"}
    if job.country and job.country not in TARGET_COUNTRIES:
        return {**base, "reason": f"country {job.country} not targeted"}
    if not job.country and "remote" not in (job.location or "").lower():
        return {**base, "reason": "location not recognised"}
    text = f"{job.title}\n{job.description}"
    if job.country == HOME_COUNTRY:
        if lacks_hard_requirement(text):
            return {**base, "reason": lacks_hard_requirement(text)}
        if needs_unavailable_language(text):
            return {**base, "reason": "requires a local language the profile does not list"}
        return {**base, "keep": True, "sponsor_status": "not_needed", "evidence": f"home country ({ME.city() or ME.country()}), no sponsorship needed",
                "reason": "domestic role"}
    hard = lacks_hard_requirement(text)
    if hard:
        return {**base, "reason": hard}
    m_in = INELIGIBLE_RE.search(text)
    if m_in:
        return {**base, "reason": f"needs clearance/citizenship ('{m_in.group(0)[:60]}')"}
    pos, neg = sponsor_signals(text)          # sponsorship is judged per COMPANY: one job ad's wording never drops a role by itself
    if needs_unavailable_language(text):
        return {**base, "reason": "requires a local language the profile does not list"}
    match = registry.match(job.company, job.country) if registry else None
    if match:
        return {**base, "keep": True, "sponsor_status": "registered",
                "evidence": f"{match[0]} on {match[2]} register ({match[1]})", "reason": "registered sponsor"}
    if pos or job.visa_hint:
        return {**base, "keep": True, "sponsor_status": "ad_signal",
                "evidence": pos[0] if pos else "source flags visa sponsorship", "reason": "ad mentions sponsorship/relocation"}
    if company_signals and norm_company(job.company) in company_signals:
        return {**base, "keep": True, "sponsor_status": "company_signal",
                "evidence": "another posting by this company mentions sponsorship/relocation", "reason": "company-level sponsorship evidence"}

    if neg:
        return {**base, "sponsor_status": "blocked", "reason": f"ad says no sponsorship ('{neg[0][:60]}')"}
    if company_negatives and norm_company(job.company) in company_negatives:
        return {**base, "sponsor_status": "blocked", "reason": "this company's ads say it does not sponsor visas"}
    return {**base, "keep": True, "sponsor_status": "unknown", "evidence": "no sponsorship information either way (kept; known sponsors go first)",
            "reason": "sponsorship unknown"}
