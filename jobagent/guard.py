""
from __future__ import annotations

import re

from . import me as ME
from .answers import COUNTRY_NAMES, FALSE_OPTION


def _home() -> re.Pattern:
    ""
    words = ME.country_names() + ME.city_names() + [ME.state()] + ME.tz_names()
    words = [re.escape(w) for w in words if w]
    if ME.phone_cc():
        words.append(r"\+" + ME.phone_cc())
    return re.compile(r"(?<!\w)(" + "|".join(words) + r")(?!\w)", re.I) if words else ME.NEVER
ABROAD = re.compile(r"\b(united states|u\.s\.a?|usa|us|america|united kingdom|uk|britain|england|scotland|ireland|europe|european|eu|eea|"
                    r"schengen|germany|netherlands|holland|france|spain|portugal|italy|poland|sweden|denmark|norway|finland|switzerland|"
                    r"austria|belgium|luxembourg|canada|australia|new zealand|singapore|japan|uae|united arab emirates|dubai|"
                    r"h-?1b)\b", re.I)
GENERIC = re.compile(r"the location|this location|job location|the country|this country|where (this|the) (job|role|position)|stated location|"
                     r"advertised location|office location|in which you.re applying|where you are applying", re.I)
AUTH_Q = re.compile(r"authori[sz]|rights? to work|legal authority to work|eligible to work|legally (able|allowed|permitted|entitled)|permitted to work|work permit|"
                    r"lawfully|without (\w+ ){0,3}sponsor|werkvergunning|verblijfsvergunning|eu[- ]?paspoort|arbeitserlaubnis|aufenthaltstitel|permis de travail|"
                    r"titre de s[ée]jour|permiso de trabajo|arbetstillst[åa]nd", re.I)
SPONSOR_Q = re.compile(r"sponsor|visa|work permit|h-?1b|immigration", re.I)
NEEDS_SPONSOR_Q = re.compile(r"(require|need|requiring|will you|do you).{0,80}(sponsor|visa|h-?1b|permit)", re.I)
NEGATED_Q = re.compile(r"without\b.{0,40}\b(sponsor|visa|permit)|(do|does|will) not .{0,20}(need|require)|right to work|authori[sz]ed to work|"
                       r"legally (able|allowed|permitted|entitled|authori[sz]ed)", re.I)


CITIZEN_CLAIM = re.compile(r"\b(u\.?s\.?|us|american|uk|british|eu|eea|european|irish|german|dutch|canadian|australian) (citizen|national|passport holder)|"
                           r"permanent resident|green card|\bead\b|settled status|pre-settled|indefinite leave|any u\.?s\.? employer|"
                           r"i have (the )?right to work in (the )?(uk|us|u\.s\.|eu|united)", re.I)

NOSPONSOR_CLAIM = re.compile(r"without (the need for |needing |requiring )?(any )?(visa |employer )?sponsorship|no (visa )?sponsorship (is )?(needed|required)|"
                             r"do(n't| not|es not) (currently |now )?(need|require) (visa |a visa|sponsorship|a work permit|any)", re.I)
LOCATION_Q = re.compile(r"^\W*(current |your )?(location(?! (of|for) (this|the) (role|job|position))|city|country( of residence)?|where (are you|do you) (currently )?(live|located|based|reside))\b|"
                        r"currently (located|based|living|reside)|country of residence|place of residence|what is your current (location|city|country)|where are you (currently )?(located|based)", re.I)
LOC_OTHER = re.compile(r"\b(other|international|outside|rest of (the )?world|non-?u\.?s|abroad|global)\b", re.I)

YES = re.compile(r"^\s*(yes|y|ja|oui|s[ií]|sim|tak)\b", re.I)
NO = re.compile(r"^\s*(no|n|nee|nein|non|nej|nei|não|nie)\b", re.I)


def problems(filled: list[dict], job_country: str = "") -> list[str]:
    """Return one line per answer that would be untrue. Empty list = safe to submit."""
    out = []
    jc = (job_country or "").upper()
    HOME = _home()
    prof = ME.profile()
    needs_sponsor = bool(prof.get("needs_sponsorship", True))
    auth_cc = {k for k, v in COUNTRY_NAMES.items() if v.lower() in [str(x).lower() for x in (prof.get("authorized_countries") or [])]} | {ME.cc()}
    pc = re.escape(ME.postal()[:3]) if ME.postal() else ""
    for f in filled or []:
        q, a = str(f.get("q") or ""), str(f.get("a") or "")
        if not q or not a or a.lower() in ("checked",) or f.get("origin") in ("resume", "photo", "autofill"):
            continue
        ql, al = q.lower(), a.lower()
        bad = None
        if CITIZEN_CLAIM.search(al) and not re.search(r"(\b(not|no,? i|i do not have|i don.t have)\b|\bnon[- ]?)\W*.{0,30}(citizen|resident|right|ead)", al):
            bad = "claims a citizenship / residence status you do not have"
        if bad is None and len(a) < 200 and FALSE_OPTION.search(a) and not (HOME.search(a) or re.search(r"(?i)^\s*no\b", a)
                                                                       or (re.search(r"(?i)\bnot\b|\bnever\b|n[’']t\b|\bhave no\b", a)
                                                                           and not re.search(r"(?i)^\s*yes\b|(do|does) not (currently )?(require|need)|(don|doesn)[’']t (currently )?(require|need)", a))):
            bad = "claims you live somewhere / hold papers you don't"
        if bad is None and re.search(r"\b(cuba|iran|north korea|syria|crimea|donetsk|luhansk|russia|belarus|venezuela|sudan|myanmar)\b", al) \
                and not re.search(r"\b(no|none|not)\b", al):
            bad = "names a sanctioned country as your citizenship/location"
        reside = re.search(r"(country|place) (in |with )?which you (currently )?(reside|live)|where you (currently )?(live|reside|are (currently )?based)|"
                           r"your (current )?country of residence|currently (reside|based)|(remain|stay) in your current (location|country)", ql) \
            and not re.search(r"(where|in which) (the|this) (job|role|position)", ql)
        named = ABROAD.search(ql) and not (HOME.search(ql) and not re.search(r"\b(u\.?s|uk|eu)\b", ql))
        abroad = needs_sponsor and not reside and bool(named or (not HOME.search(ql) and jc not in auth_cc and (jc or GENERIC.search(ql))))
        if bad is None and abroad and len(a) < 300 and SPONSOR_Q.search(ql + " " + al) and NOSPONSOR_CLAIM.search(al) \
                and not re.search(r"\b(will|would) (need|require)|\bneed (visa )?sponsorship", al):
            bad = "says no sponsorship is needed abroad"
        if bad is None and abroad:
            asks_have = re.match(r"^\W*(\w+ ){0,3}?(are you|do you (currently |now )?(have|hold|possess)|would you (have|be)|have you got|is your|"
                                 r"if offered.{0,60}would you (have|be)|can you (legally )?work)\b", ql)
            asks_need = re.search(r"\b(require|need)s?\b.{0,80}(sponsor|visa|permit|h-?1b|work authori[sz]ation)", ql) and \
                not re.search(r"existing|take over|transfer|active immigration|currently (hold|have)|do not require|don.t (need|require)|i am eligible", ql)
            if asks_need and not asks_have and NO.match(al) and not re.search(r"\bi (will |would )?(need|require)", al):
                bad = "says you do NOT need sponsorship abroad"
            elif asks_have and AUTH_Q.search(ql) and (YES.match(al) or re.search(r"yes,? but", al)) \
                    and not re.search(r"hereby|consent|process (my|your) (personal )?data|verification of", ql):
                bad = "says you ARE authorised to work outside your home country"
        if bad is None and LOCATION_Q.search(ql) and len(a) < 80 and not SPONSOR_Q.search(ql) and not re.search(r"relocat|willing|prefer|open to|remote|hybrid|office", ql):
            if not (HOME.search(al) or LOC_OTHER.search(al) or (pc and re.search(r"\b" + pc + r"\d*", al))
                    or (ME.cc() and re.fullmatch(r"\s*" + re.escape(ME.cc()) + r"\s*", al, re.I))) and not NO.match(al) and not YES.match(al):
                bad = "location is not your home location"
            elif not HOME.search(al) and (ABROAD.search(al) or re.search(r"\b(quebec|ontario|california|new york|texas|london|berlin|"
                                                                         r"amsterdam|dublin|paris|toronto|sydney|singapore|tokyo)\b", al, re.I)):
                bad = "location names a place you do not live in"
        if bad:
            out.append(f"{q[:90]} -> {a[:60]}  ({bad})")
    return out
