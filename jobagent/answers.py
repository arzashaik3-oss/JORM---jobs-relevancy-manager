""
from __future__ import annotations

from .models import llm_text

import json
import os
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from . import me as ME
from .db import now
from .factbank import FactBank, numbers_in
from .models import norm_text

SENSITIVE = re.compile(
    r"\bgender|\bsex\b|\brace\b|\bracial|\bethnic|\bhispanic|\blatino|\bveteran|\bdisabilit|\bpronoun|sexual orientation|\breligio|\bmarital|date of birth|\bage\b|"
    r"\bcriminal|\bconvict|\bfelony|background check consent|\bnationality|\bcitizenship|national origin|\bcaste\b|"
    r"neuro ?diver|parental status|caring responsibilit|\bcarer\b|socio.?economic|parents?(/guardians?)?.{0,30}(education|occupation|job)|"
    r"(education|occupation).{0,40}parents?|free school meals|first generation|^\W*i identify as\b|"


    r"essential functions.{0,80}accommodation|(with|without) (or without )?reasonable accommodation", re.I)   # whole words: 'embraces' is not 'race'
DECLINE_OPTIONS = re.compile(r"decline|prefer not|do not wish|don't wish|not to (say|answer|disclose)|rather not", re.I)
FUZZY_THRESHOLD = 0.88
NO_ANSWER = "__no_answer__"
DEFAULT_FALLBACK = {   # override any of these under 'fallback:' in profile_private.yaml
    "short": "N/A",
    "number": "Happy to share details in an interview",
    "long": "I'd be glad to go into this in detail during an interview. As context, the work I'm proudest of: {top_achievement}",
    "exercise": "I'd be happy to complete this exercise as the next step of the process for the {role} role.",
}
AUTO_CONFIDENCE = 0.75


@dataclass
class Answer:
    text: str
    confidence: float
    origin: str            # bank | fuzzy | rule | llm | decline | pending
    needs_review: bool = False


FX_PER_EUR = {"SEK": 11.0, "NOK": 11.6, "DKK": 7.46, "PLN": 4.3, "NZD": 1.9, "AED": 4.0, "JPY": 165, "CZK": 25, "HUF": 400}
CCY_IN_TEXT = {"EUR": r"\beur\b|\beuros?\b|€", "GBP": r"\bgbp\b|£|pounds? sterling", "USD": r"\busd\b|us\$|\$\s?usd|u\.s\. dollars?", "CHF": r"\bchf\b|swiss franc",
               "SGD": r"\bsgd\b|s\$", "AUD": r"\baud\b|a\$|australian dollar", "CAD": r"\bcad\b|c\$|canadian dollar", "NZD": r"\bnzd\b",
               "SEK": r"\bsek\b|kronor", "NOK": r"\bnok\b", "DKK": r"\bdkk\b", "PLN": r"\bpln\b|z[łl]oty", "AED": r"\baed\b|dirham",
               "JPY": r"\bjpy\b|¥|\byen\b", "INR": r"\binr\b|lakh|\blpa\b|rupee"}
COUNTRY_CCY = {"NL": "EUR", "IE": "EUR", "DE": "EUR", "FR": "EUR", "ES": "EUR", "PT": "EUR", "IT": "EUR", "AT": "EUR", "BE": "EUR",
               "LU": "EUR", "FI": "EUR", "GB": "GBP", "US": "USD", "CH": "CHF", "SG": "SGD", "AU": "AUD", "CA": "CAD",
               "NZ": "NZD", "SE": "SEK", "DK": "DKK", "NO": "NOK", "PL": "PLN", "AE": "AED", "JP": "JPY"}
COUNTRY_NAMES = {"NL": "Netherlands", "IE": "Ireland", "SE": "Sweden", "DE": "Germany", "DK": "Denmark", "GB": "United Kingdom", "AU": "Australia",
                 "JP": "Japan", "US": "United States", "CH": "Switzerland", "ES": "Spain", "PT": "Portugal", "PL": "Poland", "FR": "France",
                 "AT": "Austria", "BE": "Belgium", "LU": "Luxembourg", "FI": "Finland", "NO": "Norway", "IT": "Italy", "CA": "Canada",
                 "NZ": "New Zealand", "SG": "Singapore", "AE": "United Arab Emirates", "IN": "India"}
MARKETING_Q = re.compile(r"text messages?|\bsms\b|whatsapp (messages|updates)|marketing (e-?mails?|communications?|messages)|newsletter|"
                         r"job alerts?|(future|other) (job|career) (offers|opportunities|openings)|talent (pool|community|network)|"
                         r"(send|receive|contact) me .{0,40}(offers|opportunities|updates|news)|promotional", re.I)
CONSENT_OPT = re.compile(r"^\s*(yes|i agree|agree|i accept|accept|i acknowledge|acknowledged?|i confirm|confirm(ed)?|i consent|consent|i have read|i understand|understood)", re.I)


def question_key(question: str, company: str = "") -> str:
    q = norm_text(question)
    if company:
        q = q.replace(norm_text(company), "{company}")
    q = re.sub(r"\b(required|optional)\b|\*", "", q)
    return re.sub(r"\s+", " ", q).strip()


COMMON_TOOLS = {"jira", "confluence", "smartsheet", "asana", "monday.com", "azure devops", "trello", "notion", "figma", "tableau", "power bi", "looker",
                "amplitude", "mixpanel", "salesforce", "sap", "workday", "servicenow", "postman", "github", "gitlab", "jenkins", "kubernetes",
                "terraform", "python", "sql", "excel", "aws", "gcp", "azure", "snowflake", "databricks", "dbt", "airflow", "segment", "braze"}
YES_WORDS = {"yes", "ja", "oui", "si", "sí", "sim", "tak", "jo", "kyllä", "kylla", "hai", "はい"}
NO_WORDS = {"no", "nee", "nein", "non", "nao", "não", "nie", "nej", "ei", "nei", "iie", "いいえ"}


FALSE_OPTION = re.compile(r"(?i)\b(i am|i'm|i’m) (currently )?(based|located|living|residing|local) (in|near|within|at)\b|\bi live (here|in|near|within)\b|"
                          r"\bcurrently (located|based|living|live|reside\w*) (here|in|near|within)\b|\bi (currently )?reside (in|within|near)\b|"
                          r"\b(i have|with|have) (the |an |existing |full )?(legal )?right to (work|live|stay) in\b|\b(u\.?s\.?|us|uk|british|eu|eea|european) citizen|"
                          r"permanent resident|green card|any u\.?s\.? employer|\bi have authori[sz]ation to work in\b|"
                          r"(i am|i'm) (legally )?(authori[sz]ed|eligible|permitted|allowed) to work in (the |this )?(u|e|c|a|g|s|this|my)|"
                          r"\bi (already )?(hold|have|possess) (a |an )?(valid |current )?(work permit|work visa|visa|residence permit|blue card|permit)|"
                          r"\b(hold|have) (an? )?(eu|eea|uk|us|swiss) (citizenship|passport|nationality)|"
                          r"\b(do not|don.t|does not|doesn.t) (currently )?(require|need) (visa |any |a |employer |work )*(sponsorship|visa|permit|support)|"

                          # the pre-submit check stopped it)
                          r"\bno (visa |employer )?sponsorship (is )?(required|needed)|without (needing |the need for |requiring )?(any )?(visa |employer )?sponsorship|"
                          r"authori[sz]ed to work for any employer|"


                          r"\b(i am|i.m|currently) (being )?sponsored (to work )?(in|by)|sponsored to work in .{0,40} by (another|my current|a different)|"
                          r"\bi have (a|another type of|an existing) (\w+ )?visa\b|visa that gives me|leave to remain|settlement scheme|settled status|pre-settled|"
                          r"\b(australian|new zealand|nz|canadian|swiss|singapore(an)?|irish|german|dutch|french|swedish|danish|norwegian|finnish|japanese|emirati|uae) "
                          r"(/ ?(new zealand|australian) )?(citizen|national|passport)")


def pick_option(options: list[str], wanted: str) -> str | None:
    """Choose the select/radio option that best expresses `wanted` ('yes', 'no' or free text)."""
    if not options:
        return None
    w = norm_text(wanted)
    if w in ("yes", "no"):
        for o in options:
            if re.match(rf"{w}(?![a-z0-9])", norm_text(o)):
                return o
        for o in options:
            if w in norm_text(o).split():
                return o
        if w == "no":
            o = next((o for o in options if re.match(r"none( of (the|these|those) (above|countries|options))?\b|not applicable\b", norm_text(o))), None)
            if o:
                return o
        loc = YES_WORDS if w == "yes" else NO_WORDS          # Ja/Nee, Oui/Non, Nein, Sí, Sim/Não, Tak/Nie, Nej...
        for o in options:
            if norm_text(o).split()[:1] and norm_text(o).split()[0] in loc:
                return o

        # I identify as ... a protected veteran / I don't wish to answer'; a 'decline to answer' choice is not one of the two sides
        decl = re.compile(r"wish to (answer|disclose|self.?identify)|prefer not|decline|rather not|not to (say|answer|disclose)|choose not to")
        real = [o for o in options if not decl.search(norm_text(o).replace("'", " "))]
        neg = [o for o in real if re.search(r"\b(not|never|don t|do not|haven t|have not|am not|no longer)\b", norm_text(o).replace("'", " "))]
        if len(real) == 2 and len(neg) == 1:      # 'I have / I have not previously been employed at X'
            return neg[0] if w == "no" else next(o for o in real if o is not neg[0])

    syn = {"male": r"^(male|man|men)\b|^(a )?man\b|^cis ?(gender )?(male|man)\b|^homme\b|^m[aä]nnlich\b|^mann\b|^hombre\b|^masculin",
           "female": r"^(female|woman|women)\b|^(a )?woman\b|^cis ?(gender )?(female|woman)\b|^femme\b|^weiblich\b|^frau\b|^mujer\b|^f[ée]minin"}
    if w in syn:
        for o in options:
            if re.search(syn[w], norm_text(o)) and not re.search(r"trans|non[- ]?binary", norm_text(o).split("(")[0]):
                return o
        for o in options:
            if re.search(syn[w], norm_text(o)):
                return o
    lead = w.split()[0] if w.split() else ""
    if lead in ("yes", "no") and len(w.split()) > 1:              # 'Yes - I am willing to relocate' against plain Yes/No options
        plain = [o for o in options if norm_text(o) == lead]
        if plain:
            return plain[0]
    scored = sorted(options, key=lambda o: SequenceMatcher(None, norm_text(o), w).ratio(), reverse=True)
    best = scored[0]
    if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", norm_text(best)):
        return best
    if re.search(r"(?i)\bindia\b", w) and re.search(r"(?i)indiana", best):
        return None
    return best if SequenceMatcher(None, norm_text(best), w).ratio() >= 0.6 else None


def _range_pick(options: list[str], value: int) -> str | None:
    """Option whose numeric range holds `value`: '4 to 6 years', '3-5', '50+ LPA', 'Under 3', 'Over 7', '40-50 LPA'.
    On a boundary (50 in '40-50' and '50+') the range that starts at the value wins."""
    hits = []
    for o in options:
        t = re.sub(r"(\d+)\s*k\b", lambda m: str(int(m.group(1)) * 1000), o.lower().replace(",", "").replace(".000", "000"))

        t = re.sub(r"[€£$₹¥]|\b(eur|gbp|usd|inr|chf|sek|nok|dkk|pln|aud|cad|sgd|aed)\b", "", t).strip()
        if re.match(r"^\s*[-–]\s*\d", t):
            t = "under " + re.sub(r"^\s*[-–]\s*", "", t)
        nums = [int(x) for x in re.findall(r"\d+", t)]
        if not nums:
            continue
        if re.search(r"\d+\s*(-|–|to)\s*\d+", t) and len(nums) >= 2:
            lo, hi = nums[0], nums[1]
        elif re.search(r"\+|over|above|more than|or more|plus|at least", t):
            lo, hi = nums[0], 10 ** 9
        elif re.search(r"under|less than|below|fewer|<|up to", t):
            lo, hi = -1, nums[0] - 1
        else:
            lo = hi = nums[0]
        if lo <= value <= hi:
            hits.append((lo == value, lo, o))
    if not hits:
        return None
    hits.sort(key=lambda h: (not h[0], -h[1]))
    return hits[0][2]


def display_company(slug: str, *texts: str) -> str:
    """Company as the employer writes it ('ClearScore', 'n8n') rather than the board slug ('Clearscoretechnologylimited')."""
    if not slug:
        return ""
    low = re.sub(r"[^a-z0-9]", "", slug.lower())
    for t in texts:
        for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9&.\-]{1,30}", t or ""):
            k = re.sub(r"[^a-z0-9]", "", tok.lower())
            if len(k) >= 3 and low.startswith(k) and (len(k) >= 5 or k == low):
                return tok.strip(" .")
    for suf in ("technologylimited", "technologies", "technology", "industries", "limited", "group", "inc", "gmbh", "ltd", "labs"):
        if low.endswith(suf) and len(low) > len(suf) + 2:
            return slug[: len(slug) - len(suf)].strip().title()
    return slug


PRIORITY_COUNTRY_NAMES = ["Netherlands", "Ireland", "Germany", "United Kingdom", "Denmark", "Sweden", "Switzerland", "Luxembourg",
                          "Finland", "Norway", "Austria", "Belgium", "France", "Spain", "Portugal", "Italy", "Poland", "Singapore",
                          "United Arab Emirates", "Dubai", "Australia", "New Zealand", "Canada", "Japan"]


def _generic_years_q(q: str) -> bool:
    ""
    ql = q.lower()
    m = re.search(r"experience\b(.*)$|erfahrung\b(.*)$|exp[ée]rience\b(.*)$|experiencia\b(.*)$|ervaring\b(.*)$|erfarenhet\b(.*)$|erfaring\b(.*)$|"
                  r"kokemus\w*\b(.*)$|do[śs]wiadczeni\w*\b(.*)$|esperienza\b(.*)$|experi[êe]ncia\b(.*)$", ql)
    tail = next((g for g in (m.groups() if m else ()) if g is not None), None)

    # topic can stand BEFORE 'experience' ('years of data analysis experience'); it counts like the words after it
    mh = re.search(r"(?:\byears?\b|\bhave\b|\bhas\b|\bwith\b)\s+(?:of\s+)?(.{1,80}?)\s+experience\b", ql)
    if mh and tail is not None and not re.fullmatch(r"((of|the|your|any|total|overall|relevant|professional|work|working|industry|full[- ]time|paid|related)\s*)+", mh.group(1)):
        tail = mh.group(1) + " " + tail
    if tail is None:
        m2 = re.search(r"\byears?\b(.*)$|\b(?:år|jahre|ans|años|anni|jaar|lat)\b(.*)$", ql)
        tail = next((g for g in (m2.groups() if m2 else ()) if g is not None), ql)
    tail = re.sub(r"\b(have you (been )?(worked|working)|you have (been )?(worked|working)|worked|working|been)\b", " ", tail)
    tail = re.sub(r"\(.*?\)|[?*:.]", " ", tail)
    tail = re.sub(r"\b(do you have|have you|you have|in total|overall|total|professional(ly)?|relevant|work(ing)?|full[- ]time|post[- ]graduat\w*|"
                  r"as an? |as |in |of |the |a |an |role|roles|position|positions|field|this|similar|related|industry experience|"
                  r"har du|du har|haben sie|hast du|heb je|avez-vous|vous avez|tienes|tiene|hai|som|als|comme|como|come|en|i|di|de|du|dans|im|in der)\b", " ", tail)
    tail = re.sub(r"\b(produkt\w*|chef de produit|responsable produit|gerente de producto|product\w*|programm?\w*|projekt\w*|projet\w*|proyecto\w*|"
                  r"leder|ledare|manager|ansvarlig|ansvarig|owner|eigenaar|verantwortlich\w*|produit|gestion|management|managementul|gesti[óo]n|gestione|"
                  r"producto|prodotto|zarz[aą]dzani\w*|produktem|produktu|beheer|management|ledning|styring)\b", " ", tail)
    tail = re.sub(r"\b(senior |technical |digital )?(product|program(me)?|project|delivery)( (management|manager|owner|ownership|lead|leadership))*\b|"
                  r"\bpm\b|\btpm\b|\bpo\b|\bpmo\b|\bor\b|\band\b|/|,", " ", tail)
    return not re.search(r"[a-z0-9]{2,}", tail)


class AnswerBank:
    _warned = False

    def __init__(self, con, profile: dict, fb: FactBank | None = None, use_llm: bool = True):
        self.con, self.profile, self.fb, self.use_llm = con, profile or {}, fb, use_llm
        ME.use(self.profile)        # every module reads the same person's facts (home country, city, nationality...)
        self.job_country = ""       # set per application by apply.fill_form
        self.job_source = ""
        self.job_desc = ""
        self.job_id = ""
        self.field_required = True
        self.ai_allowed = True

    # ---------------------------------------------------------------- lookup
    def answer(self, question: str, field_type: str = "text", options: list[str] | None = None,
               company: str = "", job_title: str = "", job_id: str = "") -> Answer:
        if not getattr(self, "field_required", True) and re.search(r"current (salary|ctc|compensation|pay|package|base)|present (salary|ctc)|"
                                                                     r"salary (history|currently)|aktuelles gehalt|salaire actuel", question or "", re.I):
            return Answer("", 0.0, "pending")
        if options:
            keep = [o for o in options if not FALSE_OPTION.search(o or "") or ME.home_rx().search(o or "") or re.search(r"(?i)^\s*no\b", o or "")
                    or (re.search(r"(?i)\bnot\b|\bnever\b", o or "") and not re.search(r"(?i)^\s*yes\b|(do|does) not (currently )?(require|need)", o or ""))]

            #  kept because it contains 'not'; only choices that deny something are kept now)
            if keep and len(keep) < len(options):
                options = keep
        a = self._answer(question, field_type, options, company, job_title, job_id)

        # agreement below.' / 'I acknowledge' / 'I have read the privacy policy': that one statement is the agreeing choice
        real_ = [o for o in (options or []) if o and not re.match(r"(?i)^\s*(select|choose|please select|--)", o)]
        if a.text and len(real_) in (1, 2) and re.match(r"(?i)^\s*(yes|agree|i agree|accept|i accept|i understand|acknowledged?|confirm(ed)?|ok)\b", a.text) \
                and not pick_option(real_, a.text):
            pos = [o for o in real_ if not re.search(r"(?i)^\s*no\b|\b(not|don.t|do not|decline|disagree|refuse|reject)\b", o)]
            if len(pos) == 1:
                a = Answer(pos[0], a.confidence, a.origin)
        if a.origin != "pending" and a.text:
            k = question_key(question, company)
            if k:
                self.con.execute("DELETE FROM pending_questions WHERE key=?", (k,))
                self.con.commit()          # never hold a write lock while the browser works (other workers wait on it)
                if hasattr(self, "open_questions"):
                    self.open_questions.pop(k, None)
        return a

    def _stated_facts(self, q: str, options: list[str]) -> "Answer | None":
        ""
        def pick(pat: str, text: str):
            if options:
                o = next((o for o in options if re.search(pat, o, re.I)), None)
                return Answer(o, 0.95, "user") if o else None
            return Answer(text, 0.95, "user")
        P_ = self.profile
        if P_.get("parents_education") and re.search(r"parents?|guardians?", q) and re.search(r"education|qualification|degree", q):
            v = str(P_["parents_education"])
            return pick(r"(?i)" + re.escape(v.split()[0]), v)
        if P_.get("work_environment") and re.search(r"type of (work )?(environment|company|organi[sz]ation).{0,40}(employed|worked)|(primarily|mostly) (been )?(employed|worked) in", q):
            v = str(P_["work_environment"])
            return pick(r"(?i)" + re.escape(v.split()[0]), v)
        if P_.get("reverse_logistics") and re.search(r"reverse logistics|returns experience|returns? (management|process)", q):
            v = str(P_["reverse_logistics"])
            return pick(r"(?i)^" + re.escape(v[:3]), v)
        d13 = self._stated_facts_2(q, options, pick)
        if d13 is not None:
            return d13
        if str(self.profile.get("communities") or "").lower().startswith("none") and \
                re.search(r"which (of the following |of these )?communit(y|ies)|(belong|identify) (to|with) any of (the following|these) (communities|groups)", q) and options:
            o = next((o for o in options if re.search(r"none of (the|these)|^none\b|not applicable", o, re.I)), None)
            if o:
                return Answer(o, 0.95, "user")
        return None

    def _stated_facts_2(self, q: str, options: list[str], pick) -> "Answer | None":
        ""
        P = self.profile
        g = lambda k: P.get(k)                                     # noqa: E731
        no = lambda: pick(r"^\s*(no|nee|nein|non|nej|nei|nie|não)\b|^none\b|never", "No")    # noqa: E731
        yes = lambda: pick(r"^\s*(yes|s[ií]|ja|oui|tak|sim)\b", "Yes")    # noqa: E731

        # process improvement). profile_private `topic_years` {topic: years} answers years questions about that topic only.
        ty = {str(k).lower(): v for k, v in (g("topic_years") or {}).items()}
        if ty and re.search(r"\byears?\b|\byrs?\b", q):
            hit = next((k for k in sorted(ty, key=len, reverse=True)
                        if re.search(r"\b" + r"\W*".join(re.escape(w) for w in re.sub(r"(ment|ments|s)$", "", k).split()), q)), None)
            if hit:
                have = int(re.sub(r"\D", "", str(ty[hit])) or 0)
                need = re.search(r"(\d{1,2})\s*\+|(\d{1,2})\s*(?:or more|plus|\+)?\s*(?:years?|yrs?)", q)
                n = int(next(x for x in need.groups() if x)) if need else None
                if n is not None and (not options or any(re.match(r"\s*(yes|no)\b", o, re.I) for o in options)):
                    return yes() if have >= n else no()
                if options:
                    o = _range_pick(options, have)
                    return Answer(o, 0.9, "user") if o else None
                return Answer(f"{have}+ years" if not re.search(r"number|numeric|digits", q) else str(have), 0.9, "user")
        if re.search(r"\b(c?gpa|grade point|cumulative grade)\b", q) and (g("gpa_bachelor") or g("gpa_mba")):
            under = re.search(r"under ?grad|bachelor|b\.?e\b|b\.?tech|first degree|out of (school|college)", q)
            post = re.search(r"\bmba\b|master|post ?grad|graduate school", q) and not under
            val = g("gpa_mba") if post or not (under or g("gpa_bachelor")) else g("gpa_bachelor")
            if not (under or post) and g("gpa_mba") and re.search(r"highest|most recent|latest", q):
                val = g("gpa_mba")
            val = str(val)
            if options:
                num = re.match(r"[\d.]+", val).group(0) if re.match(r"[\d.]+", val) else ""
                o = next((o for o in options if num and num in o), None)
                return Answer(o, 0.9, "user") if o else None
            return Answer(val if re.search(r"/|out of|scale", q) or not re.search(r"number|numeric|only digits", q) else val.split("/")[0], 0.95, "user")
        if g("financial_adverse_history") and re.search(r"\bccjs?\b|county court judg|\bivas?\b|bankrupt|insolven|debt (management|relief|arrangement)|"
                                                       r"defaulted|adverse (credit|financial)|financial (difficult|history)|sequestration|(credit|financial) (issues|problems)", q):
            return no()
        if g("dismissed_from_employment") and re.search(r"(been|ever been) (dismissed|terminated|fired|let go)|dismissed from|terminated from (any )?employment", q):
            return no()
        if re.search(r"(request|need|require)\w* (an? |any )?(reasonable )?(accommodation|adjustment)|describe any need for (a )?(reasonable )?accommodation", q) \
                and str(g("adjustments") or "").lower().startswith("no"):
            return pick(r"^\s*no\b|not (need|require)|none", "None needed.") if options else Answer("None needed.", 0.95, "user")
        if g("b2b_portal_roadmap") and re.search(r"(b2b|customer[- ]facing).{0,60}(portal|dashboard|saas|web app)", q) and re.search(r"have you|do you have|owned|experience", q):
            return yes()
        if g("hardware_software_programs") and re.search(r"hardware.{0,30}software|software.{0,30}hardware", q) and re.search(r"have you|experience|coordinat|managed|led", q):
            return yes()

        if re.search(r"autoris[ée]e? [àa] travailler|droit de travailler|permis de travail|arbeitserlaubnis|berechtigt.{0,30}(zu )?arbeiten|"
                     r"autorizad[oa] para trabajar|permiso de trabajo|werkvergunning|verblijfsvergunning|eu[- ]?paspoort|bevoegd om te werken|"
                     r"aufenthaltstitel|eu[- ]?pass\b|titre de s[ée]jour|passeport europ[ée]en|arbetstillst[åa]nd|uppeh[åa]llstillst[åa]nd", q) \
                and self.profile.get("needs_sponsorship") and not ME.home_rx().search(q) and (self.job_country or "") != ME.cc():
            return pick(r"^\s*(non|nein|no|nee|nej|nei)\b", "Non" if re.search(r"travailler|permis", q) else "No")

        if options and re.search(r"^\W*(phone|telephone)( device)? type\W*$|type of (phone|telephone|number)", q):
            o = next((o for o in options if re.search(r"(?i)mobile|cell|handy|portable|m[óo]vil", o)), None)
            if o:
                return Answer(o, 0.95, "rule")


        if options and re.search(r"(what|which) (cities|city|locations?|offices?)\b.{0,40}(available|willing|open|able|prepared|interested)|"
                                 r"(cities|locations|offices) .{0,20}(available|willing|open) to work", q):
            jl = ((getattr(self, "job_location", "") or "") + " " + (getattr(self, "job_title", "") or "")).lower()
            hits = [o for o in options if o.strip() and re.search(r"\b" + re.escape(o.strip().lower().split(",")[0]) + r"\b", jl)]
            if hits:
                return Answer("||".join(hits), 0.9, "rule")


        if options and re.search(r"^\W*(locaties|locations|office locations?|preferred (office|location|work location)s?|which (of our )?(office|location)s?\b.{0,60}|"
                                 r"standort(e)?|vestiging(en)?|kantoor|kantoren|bureaux?|sedes?|ubicaci[oó]n(es)?|lokalizacj[ae]|kontor)\W*$", q):
            offices = [o for o in options if o.strip() and len(o) < 40
                       and not re.search(r"(?i)remote|thuis|home|hybrid|other|anders|andere|autre|otro|select|choose|kies", o)]
            if offices and len(offices) == len([o for o in options if o.strip() and not re.search(r"(?i)select|choose|kies", o)]):
                return Answer("||".join(offices), 0.9, "rule")
        if str(self.profile.get("met_at_event") or "").lower().startswith("no") and re.search(r"(have we|did we) met you|met (you|us) at (one of )?(our|an) event", q):
            return pick(r"^\s*(no|non|nein)\b|not", "No")
        if re.search(r"funding stages?|stage of (company|companies)|company stages? .{0,20}experience", q):
            o = pick(r"public|ipo|enterprise|late[- ]stage|large", g("funding_stages") or "")
            if o is not None:
                return o
        if g("laptop_preference") and re.search(r"laptop|which (computer|machine)|mac(os| or windows| vs)|operating system .{0,20}prefer", q):
            lp = str(g("laptop_preference"))
            return pick(re.escape(lp.split()[0].lower()) if lp.strip() else r"$^", lp)
        if g("name_pronunciation") and re.search(r"pronounce your name|pronunciation of your name|name pronunciation", q):
            return Answer(str(g("name_pronunciation")), 0.95, "user")
        if g("ai_tools") and re.search(r"which ai tools|ai tools (have|do) you|tools .{0,20}\b(ai|llm|genai)\b .{0,20}(used|use)", q) and not options:
            return Answer(", ".join(g("ai_tools")), 0.95, "user")
        if g("prioritisation_frameworks") and re.search(r"prioriti[sz]ation (framework|method|technique|tool)s?|\b(moscow|rice|wsjf)\b", q) and not options \
                and re.search(r"which|what|list|name", q):
            return Answer(", ".join(g("prioritisation_frameworks")), 0.95, "user")
        if g("experimentation_tools") and re.search(r"optimizely|launchdarkly|\bvwo\b|ab tasty|growthbook|statsig|feature[- ]flag|experimentation platform", q):
            if re.search(r"or (similar|equivalent|other)|such as|e\.g\.|similar(es)?\b|similaires|o equivalentes|ähnlich", q):
                return yes() if options or re.search(r"^(have|do|did) you", q) else Answer(str(g("experimentation_tools")), 0.9, "user")
            return no() if (options or re.search(r"^(have|do|did) you", q)) else Answer(str(g("experimentation_tools")), 0.9, "user")
        if g("analytics_tools") and re.search(r"(product )?analytics tools?|amplitude|mixpanel|google analytics|quicksight|heap\b|pendo", q) and not options \
                and re.search(r"which|what|list|experience|tools", q):
            return Answer(f"Hands-on with {', '.join(g('analytics_tools'))}.", 0.9, "user")
        if g("portfolio_url") and re.search(r"^\W*(portfolio|website|personal (website|site|page)|other|personal)( profile| url| link| website| site)?\W*$|"
                                            r"portfolio (url|link|website|site)|link to (your )?(portfolio|work|website)|personal (website|site)|website url|"
                                            r"examples? of (your )?work|(share|provide) (a )?(link|url).{0,40}(portfolio|work)", q):
            return Answer(str(g("portfolio_url")), 0.9, "user")
        if g("github") and re.search(r"^\W*github( profile| url| link)?\W*$|github (url|profile|link)", q):
            return Answer(str(g("github")), 0.9, "user")
        return None

    def _answer(self, question: str, field_type: str = "text", options: list[str] | None = None,
                company: str = "", job_title: str = "", job_id: str = "") -> Answer:
        options = options or []
        self._q_orig = question
        self._company = company
        key = question_key(question, company)
        if not key:
            return Answer("", 0.0, "pending", True)
        if re.search(r"\bpass ?word\b|\bpasscode\b|\bpin\b|kennwort|mot de passe|wachtwoord|contrase[ñn]a", question or "", re.I) and len(question or "") < 60:
            return Answer("", 0.0, "pending", True)
        if re.match(r"^\W*(employment|education) block \d+:", question or "", re.I):
            return self._block_answer(question, options) or Answer("", 0.0, "pending", True)

        # the Employer to make an investigation ...' got No: 'authorize' made it look like a work-authorisation question.

        ql = question.lower()
        if options and re.search(r"\bi (hereby )?(certify|declare|attest|confirm) that (the |all )?(facts|information|statements|answers|details)|"
                                 r"(true|accurate),? (and|&) (complete|correct)|true and complete to the best", ql) \
                and not re.search(r"authori[sz]ed to work|right to work|sponsor|citizen|visa", ql):
            o = next((o for o in options if re.match(r"(?i)\s*(yes|i (agree|certify|confirm|accept|acknowledge)|agree|accept|confirm|true)\b", o)), None)
            if o:
                return Answer(o, 0.95, "rule")


        if not options and field_type not in ("checkbox", "radio", "select") and re.search(r"\bi (hereby )?(certify|declare|attest) that (the |all )?(facts|information|statements|answers|details)|"
                                     r"true and complete to the best", ql) \
                and not re.search(r"authori[sz]ed to work|right to work|sponsor|citizen|visa", ql):
            import datetime as _dt
            nm = self._p("full_name") or f'{self._p("first_name")} {self._p("last_name")}'.strip()
            if nm:
                return Answer(f"{nm}, {_dt.date.today().strftime('%d %B %Y').lstrip('0')}", 0.95, "rule")

        # text box asking for today's date gets the date (a Workday date box is typed by _wd_date)
        if not options and field_type not in ("checkbox", "radio", "select") and re.search(r"(by )?(entering|enter|type|typing|provide|providing) today.?s date", ql) \
                and not re.search(r"full name|signature", ql):
            import datetime as _dt
            return Answer(_dt.date.today().strftime('%d %B %Y').lstrip('0'), 0.95, "rule")

        if re.search(r"(which|what) country .{0,40}(citizenship|nationality)|country of (citizenship|nationality)|citizenship country", ql) \
                and not re.search(r"additional|other than|second|dual|any other", ql):
            if options:
                o = next((o for o in options if any(re.fullmatch(r"(?i)\s*" + re.escape(n) + r"\s*", o) for n in [ME.citizenship(), ME.nationality()] if n)), None)
                if o:
                    return Answer(o, 0.95, "rule")
            elif ME.citizenship():
                return Answer(ME.citizenship(), 0.95, "rule")

        # needs no adjustments; that is all the answer says (nothing about disability, which stays 'prefer not to say')
        if not options and re.search(r"(which|what|any) (accommodations?|adjustments?)\b.{0,60}(need|require)|accommodations? (do )?you (need|require)", ql):
            return Answer("None needed.", 0.95, "rule")

        if len(options) == 1 and re.match(r"(?i)\s*(thank you|thanks|ok(ay)?|understood|noted|acknowledged?|got it|i understand|confirm(ed)?)\b", options[0]):
            return Answer(options[0], 0.95, "rule")
        lf = self._legal_facts(ql, options)
        if lf is not None:
            return lf

        # saved answer for the school had no fallback; searchable school lists always end with the list's own 'Other'
        if not options and re.search(r"^\W*(school|university|college|institution)( name)?\W*$", ql) and (self.profile.get("education") or {}):
            ed = self.profile.get("education") or {}
            alts = [str(ed.get("school", ""))] + [str(x) for x in (ed.get("school_search") or [])] + ["0 - Other", "Other"]
            return Answer("|".join(dict.fromkeys(a for a in alts if a)), 0.9, "rule")

        # messages from us regarding career opportunities?' had got Yes
        if MARKETING_Q.search(question or "") and not re.search(r"(?i)privacy|process(ing)? (of )?(my|your) (personal )?data|this (application|role|position)", question or ""):
            no = next((o for o in options if re.match(r"(?i)\s*(no|non|nein|nee|nej|i do not|i don.t|do not|opt[- ]?out)\b", o)), None)
            if options:
                return Answer(no, 0.95, "rule") if no else Answer("", 0.0, "pending", True)
            return Answer("No", 0.9, "rule")
        # consent / acknowledgement boxes (privacy notice, "By selecting 'I acknowledge'..."): ticked straight away, before any
        # stored answer can be matched to them by mistake (one such match once typed a LinkedIn URL into Elastic's consent box)
        ql = question.lower()
        if self.profile.get("consent_all", True) and re.search(r"\bi (agree|acknowledge|consent|confirm|accept)|by (selecting|checking|ticking|clicking|submitting)|"
                                                              r"privacy (notice|policy|statement)|consent to|i have read|data (protection|processing)|gdpr|rgpd|processing of (my|your) personal|"
                                                              r"attestation|\bi (hereby )?attest|acknowledg|arbitration|(read|review) the .{0,40}(agreement|policy|terms|statement|notice)|"
                                                              r"double.?check|certify that|information (provided|above) is (true|accurate|correct)|"
                                                              r"equal employment opportunity statement|(collect|use|process|store|retain)\w* .{0,40}personal (information|data)|"
                                                              r"godkänner|har läst|integritetspolicy|ich habe .{0,40}gelesen|einverstanden|datenschutz|"
                                                              r"j.ai lu|j.accepte|politique de confidentialit|ik ga akkoord|privacyverklaring|he le[íi]do|acepto|"
                                                              r"pol[ií]tica de privacidad|ho letto|accetto|zgadzam si|akceptuj|"
                                                              r"privacybeleid|persoonsgegevens|verwerk\w* .{0,30}gegevens|"
                                                              r"(protect|process|handle|store)\w* (your|my) (personal )?data|control over (your|my) (personal )?data|"
                                                              r"application consent|consent for", ql) \
                and not (len(ql) < 220 and re.search(r"non-?compete|contractual|obligation|criminal|convict|sponsor|disab|veteran|gender|race|ethnic|"
                                                     r"relative|family|referr|salary|explain|describe|tell us|why|which|how many|how much|list", ql)) \
                and field_type in ("checkbox", "select", "radio"):
            if options:
                pos = [o for o in options if not re.search(r"\b(not|don.t|do not|disagree|decline|no)\b", o, re.I)]
                ok = [o for o in pos if CONSENT_OPT.search(o) or re.search(r"(?i)\b(read|reviewed|double.?checked|understand|agree|accept|acknowledge|confirm|certify|consent)", o)]
                if ok or len(pos) == 1:
                    return Answer((ok or pos)[0], 0.95, "rule")
            else:                       # checkbox, or a dropdown whose list couldn't be read yet: 'Yes' maps to I agree/acknowledge
                return Answer("Yes", 0.95, "rule")

        if re.search(r"type your (full |legal )?name|electronic(ally)? sign|e-?signature|digital signature|^\W*signature\W*$|sign (this|your|the) (document|application) by typing", ql) and not options:
            return Answer(self._p("full_name") or f'{self._p("first_name")} {self._p("last_name")}'.strip(), 0.95, "rule")
        if re.search(r"spend \d+ (minutes|mins|hours)|take[- ]home|record (a |an )?(short )?(video|loom)|(link|url) to (a |your )?(case study|portfolio piece|presentation|deck)|"
                     r"(complete|do|try) (the|this|our) (exercise|assignment|task|challenge)|in the \w+ app on (android|ios)", ql):
            return self._pending(key, question, field_type, options, job_id)
        if re.search(r"\(?internal (applicants?|candidates?|employees?) only\)?|^\W*internal (applicants?|candidates?) ?[:-]", ql):
            if options:
                o = next((o for o in options if re.search(r"(?i)not applicable|n/?a\b|external|^no\b", o)), None)
                if o:
                    return Answer(o, 0.95, "rule")
            return Answer("Not applicable - external applicant", 0.95, "rule")
        if re.search(r"(your|country of|which) (citizenship|nationalit)|^\W*(citizenship|nationality)(\(s\))?\b|citizenship\(s\)|staatsangeh|nationalit[ée]", ql) \
                and not re.search(r"\b(are|do|will|would) you\b|require|need|sponsor|authori|eligib|right to work|dual|other than|clearance", ql):
            c = self._p("citizenship") or self._p("country")
            if c:
                if options:
                    o = pick_option(options, c) or next((o for o in options if ME.home_rx().search(o) and re.search(re.escape(c[:4]), o, re.I)), None)
                    if o:
                        return Answer(o, 0.95, "rule")
                else:
                    return Answer(ME.nationality() if re.search(r"nationalit", ql) and ME.nationality() else c, 0.95, "rule")
        st = self._stated_facts(ql, options)
        if st is not None:
            return st
        if re.search(r"salary|compensation|\bcomp\b|remuneration|gehalt|salaire|salaris", ql) and re.search(r"expect|desired|wish|target|vorstellung|pr[ée]tention|wens|requirement", ql) \
                and not re.search(r"current|present|last drawn", ql):
            r_ = self._rule(question, options, company, job_title)
            if r_ is not None and r_.text:
                return r_


        dis_opts = [o for o in options if re.search(r"\bdisabilit", o, re.I)]
        if not SENSITIVE.search(question) and len(dis_opts) >= 2:
            st_ = self._eeo("disability status", options)
            if st_ is not None:
                return st_
        if field_type == "checkbox" and not options and re.match(r"(?i)\s*(yes|no|i do not|i don.t)\b.{0,30}\bdisabilit", question) \
                and (self.profile.get("eeo") or {}).get("disability"):
            mine = str(self.profile["eeo"]["disability"]).split("|")[0].strip().lower().rstrip(".")
            return Answer("Yes" if question.strip().lower().startswith(mine) else "No", 0.9, "bank")


        # not a statement about convictions
        if options and re.search(r"background (check|screening|vetting)", question, re.I) and \
                re.search(r"happy|willing|consent|agree|proceed|comfortable|ok(ay)? (with|to)|are you able|do you accept|understand", question, re.I) and \
                not re.search(r"have you (ever )?been (convicted|charged|arrested)|any (criminal )?convictions|unspent", question, re.I):
            o = pick_option(options, "Yes")
            if o:
                return Answer(o, 0.9, "rule")


        # religion / disability but the question is about office attendance, not about them
        q_sens = re.sub(r"(?i)other than (for )?(reasons? )?(related to|due to|of) .{0,120}(condition|disabilit\w*|religio\w*|belief)s?\b", "", question)
        if SENSITIVE.search(q_sens) and not re.search(r"i hereby|relinquish|renounce|release .{0,20}liability|privacy (notice|policy)|i (consent|agree|acknowledge)", question, re.I):

            # ethnicity wording (most specific first, never a choice that adds 'other'/'mixed') comes before a saved one-word answer
            if options and re.search(r"(?i)\b(race|ethnic\w*)\b", question):
                stated = self._eeo(question, options)
                if stated is not None and stated.text:
                    return stated
            row = self.con.execute("SELECT * FROM answers WHERE key=? AND origin='user'", (key,)).fetchone()
            if row:
                return self._use(row, options, "bank", company=company)
            if re.search(r"(?i)essential functions|reasonable accommodation", question) and self.profile.get("essential_functions"):
                v = str(self.profile["essential_functions"]).strip()
                return Answer(pick_option(options, v.lower()) or v, 0.95, "user") if options else Answer(v, 0.95, "user")
            stated = self._eeo(question, options)
            if stated is not None:
                return stated
            dec = next((o for o in options if DECLINE_OPTIONS.search(o)), None)
            if dec:
                return Answer(dec, 0.9, "decline")
            if getattr(self, "final_pass", False) and self.field_required:
                t = self._template(question, field_type, options, company, job_title)
                if t is not None:
                    return t
            return self._pending(key, question, field_type, options, job_id)


        if options and re.search(r"(?i)^\W*(discipline|major|field of study|area of study)\W*$", question.strip().rstrip("*")):
            rule = self._rule(question, options, company, job_title)
            if rule is not None and rule.text:
                return rule
        row = self.con.execute("SELECT * FROM answers WHERE key=?", (key,)).fetchone()
        if row:
            return self._use(row, options, "bank", company=company)
        fz = self._fuzzy(key, field_type)
        if fz:
            return self._use(fz, options, "fuzzy", conf_scale=0.9, company=company)
        rule = self._rule(question, options, company, job_title)
        if rule is not None:
            return rule
        if self.use_llm and self.ai_allowed and self.field_required and self.fb and os.getenv("JOBAGENT_AI_ANSWERS") != "0":
            ck = self._ai_key(question, key, company, job_id)
            cached = self.con.execute("SELECT * FROM answers WHERE key=?", (ck,)).fetchone()
            if cached:
                text = self._fit(cached["answer"], options)
                if text:
                    return Answer(text, cached["confidence"], "llm", needs_review=True)
                if cached["answer"] == NO_ANSWER and not (getattr(self, "final_pass", False) and self.field_required):
                    return self._pending(key, question, field_type, options, job_id)     # AI already said the facts don't answer it
            if getattr(self, "batch_only", False):          # apply.py asks the AI once per form (prefetch_ai), never per question
                return self._pending(key, question, field_type, options, job_id)
            draft = self._llm(question, company, job_title, options)
            if draft:
                self.con.execute("INSERT OR REPLACE INTO answers(key,question,answer,kind,origin,confidence,times_used,last_used) VALUES(?,?,?,?,?,?,0,?)",
                                 (ck, question.strip(), draft, field_type, "llm", 0.65, now()))
                self.con.commit()
                return Answer(draft, 0.65, "llm", needs_review=True)
        if getattr(self, "final_pass", False) and self.field_required:
            t = self._template(question, field_type, options, company, job_title)
            if t is not None:
                return t
        return self._pending(key, question, field_type, options, job_id)

    def _use(self, row, options, origin, conf_scale=1.0, company: str = "") -> Answer:
        text = row["answer"].replace("{company}", company or "your company")
        if options:
            opt = pick_option(options, text)
            if opt is None:

                # level list by its first word / the part before the brackets
                m = re.match(r"(?i)\s*(yes|no)\b[.,;:]", text)
                head = re.split(r"[(.;]", text, maxsplit=1)[0].strip()
                opt = (pick_option(options, m.group(1).lower()) if m else None) or (pick_option(options, head) if head and head != text else None)
            if opt is None:
                return Answer("", 0.0, "pending", True)
            text = opt
        self.con.execute("UPDATE answers SET times_used=times_used+1, last_used=? WHERE key=?", (now(), row["key"]))
        self.con.commit()
        return Answer(text, min(1.0, row["confidence"] * conf_scale), origin)

    def _fuzzy(self, key: str, field_type: str):
        best, best_s = None, 0.0
        for row in self.con.execute("SELECT * FROM answers WHERE kind=? AND origin!='llm'", (field_type,)).fetchall():
            s = SequenceMatcher(None, key, row["key"]).ratio()
            if s > best_s:
                best, best_s = row, s
        return best if best_s >= FUZZY_THRESHOLD else None

    def _pending(self, key, question, field_type, options, job_id) -> Answer:
        if self.field_required and hasattr(self, "open_questions"):
            self.open_questions[key] = (question, field_type, list(options or []))
        self.con.execute("INSERT OR IGNORE INTO pending_questions(key,question,field_type,options,job_id,first_seen) VALUES(?,?,?,?,?,?)",
                         (key, question.strip(), field_type, json.dumps(options), job_id, now()))
        self.con.commit()
        return Answer("", 0.0, "pending", True)

    # ---------------------------------------------------------------- learning
    def remember(self, question: str, answer: str, field_type: str = "text", origin: str = "agent",
                 confidence: float = 0.8, company: str = "") -> None:
        key = question_key(question, company)
        self.con.execute(
            "INSERT INTO answers(key,question,answer,kind,origin,confidence,times_used,last_used) VALUES(?,?,?,?,?,?,0,?) "
            "ON CONFLICT(key) DO UPDATE SET answer=excluded.answer, origin=excluded.origin, confidence=excluded.confidence",
            (key, question.strip(), answer, field_type, origin, confidence, now()))
        self.con.execute("DELETE FROM pending_questions WHERE key=?", (key,))
        self.con.commit()

    def export_pending(self, path: str | Path = "queue/answers_needed.yaml") -> int:
        import yaml
        rows = self.con.execute("SELECT * FROM pending_questions ORDER BY first_seen").fetchall()
        data = [{"key": r["key"], "question": r["question"], "type": r["field_type"],
                 "options": json.loads(r["options"] or "[]"), "answer": ""} for r in rows]
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        return len(data)

    def import_answers(self, path: str | Path = "queue/answers_needed.yaml") -> int:
        import yaml
        n = 0
        for item in yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []:
            if str(item.get("answer", "")).strip():
                self.remember(item["question"], str(item["answer"]).strip(), item.get("type", "text"), origin="user", confidence=1.0)
                n += 1
        return n

    # ---------------------------------------------------------------- rules
    def _p(self, name: str) -> str:
        v = self.profile.get(name, "")
        return "" if v is None else str(v).strip()

    def _block_answer(self, question: str, options: list[str]) -> Answer | None:
        ""
        import calendar
        m = re.match(r"^\W*(employment|education) block (\d+):\s*(.*)$", question or "", re.I | re.S)
        kind, k, rest = m.group(1).lower(), int(m.group(2)), re.sub(r"[*\s]+$", "", m.group(3).strip().lower())
        real = [o for o in options if o.strip() and not re.match(r"(?i)\s*(select|choose|please select|--)", o)]

        def out(v: str):
            if not v:
                return None
            if real:
                o = next((o for o in real if o.strip().lower() == v.lower()), None) or \
                    next((o for o in real if re.match(r"(?i)^\W*" + re.escape(v[:3]), o)), None) if re.fullmatch(r"[A-Za-z]+", v) else \
                    next((o for o in real if o.strip() == v), None)
                return Answer(o, 0.9, "rule") if o else None
            return Answer(v, 0.9, "rule")

        def ym(v: str, part: str) -> str:
            mm = re.match(r"(\d{4})-(\d{2})", str(v or ""))
            if not mm:
                return ""
            return mm.group(1) if part == "year" else calendar.month_name[int(mm.group(2))]

        if kind == "employment":
            hist = self.profile.get("work_history") or []
            if k >= len(hist):
                return None
            j = hist[k]
            if re.search(r"current", rest):

                return Answer("Yes", 0.9, "rule") if k == 0 and (not j.get("end") or str(j.get("end")).strip().lower() in ("present", "current", "now", "today")) else None
            if re.fullmatch(r"(from|to)\b.{0,30}", rest) and not re.search(r"date (month|year)", rest):


                v = str(j.get("start" if rest.startswith("from") else "end") or "")
                mm = re.match(r"(\d{4})-(\d{2})", v)
                return Answer(f"{mm.group(2)}/{mm.group(1)}", 0.9, "rule") if mm else None
            if re.fullmatch(r"(job |work )?(location|city)( of (the )?(job|role|employer))?", rest):


                return Answer(ME.location(), 0.9, "rule") if ME.location() and k == 0 and str(j.get("end") or "").strip().lower() in ("present", "current", "now", "today", "") else None
            if re.search(r"description|responsibilit|summary|duties", rest):

                rb = getattr(getattr(self, "fb", None), "role_bullets", None) or {}
                ck = re.sub(r"[^a-z]", "", str(j.get("company", "")).split()[0].lower()) if j.get("company") else ""
                key = next((k_ for k_ in rb if ck and k_.lower().startswith(ck)), None)
                if key and rb[key]:
                    return Answer(" ".join(rb[key][:3]), 0.9, "rule")
                return None                               # never the job title, never invented text
            if re.search(r"company|employer", rest):
                return out(str(j.get("company", "")))
            if re.search(r"title|position|role", rest):
                return out(str(j.get("title", "")))
            dm = re.search(r"(start|end) date (month|year)|(start|end) (month|year)", rest)
            if dm:
                se, part = (dm.group(1) or dm.group(3)), (dm.group(2) or dm.group(4))
                return out(ym(j.get(se), part))
            return None
        eds = [self.profile.get("education") or {}, self.profile.get("education_bachelor") or {}]
        if k >= len(eds) or not eds[k]:
            return None
        ed = eds[k]
        if re.search(r"school|university|college|institution", rest):
            if real:
                o = next((o for t in [ed.get("school", "")] + list(ed.get("school_search") or []) for o in real if t and t.lower() in o.lower()), None)
                return Answer(o, 0.85, "rule") if o else next((Answer(o, 0.8, "rule") for o in real if re.match(r"(?i)^\W*\d*\W*other\b", o)), None)
            alts = [str(ed.get("school", ""))] + [str(x) for x in (ed.get("school_search") or [])] + ["0 - Other", "Other"]
            return Answer("|".join(a for a in alts if a), 0.9, "rule")
        if re.search(r"degree", rest):
            d = str(ed.get("degree", ""))
            if real:
                pats = [r"bachelor", r"b\.?\s?e\b|engineering"] if re.search(r"(?i)bachelor|b\.e", d) else [r"master", r"mba|business admin"]
                o = next((o for pat in pats for o in real if re.search(pat, o, re.I)), None)
                return Answer(o, 0.85, "rule") if o else None
            return Answer(d, 0.9, "rule") if d else None

        if re.search(r"\bgpa\b|grade|overall result|cgpa", rest):
            v = self.profile.get("gpa_mba") if k == 0 else self.profile.get("gpa_bachelor")
            return Answer(str(v), 0.9, "rule") if v else None
        if re.fullmatch(r"(from|to)\b.{0,30}", rest) and not re.search(r"date (month|year)", rest):    # Workday: 'From' / 'To (Actual or Expected)'
            return out(ym(ed.get("start" if rest.startswith("from") else "end"), "year"))
        if re.search(r"discipline|major|field of study", rest):
            d = str(ed.get("discipline", ""))
            if real:
                o = next((o for o in real if o.strip().lower() == d.lower()), None) or \
                    next((o for o in real if d and d.split()[0].lower() in o.lower() and (len(d.split()) < 2 or d.split()[1].lower() in o.lower())), None)
                return Answer(o, 0.85, "rule") if o else None
            return Answer(d, 0.9, "rule") if d else None
        dm = re.search(r"(start|end) date (month|year)|(start|end) (month|year)", rest)
        if dm:
            se, part = (dm.group(1) or dm.group(3)), (dm.group(2) or dm.group(4))
            return out(ym(ed.get(se), part))
        return None

    def _rule(self, question: str, options: list[str], company: str, job_title: str) -> Answer | None:
        q = question.lower()
        p = self._p


        if options and re.search(r"(relevant )?exp(erience|\.)? (in|as an?|with) product( management| manager| owner)?\b|worked as an? product (manager|owner)|"
                                 r"product (management|manager) experience", q) and not re.search(r"years|how (many|long)", q):
            o = next((o for o in options if re.match(r"(?i)\s*yes\b", o)), None)
            if o:
                return Answer(o, 0.9, "rule")


        ecom = str(self.profile.get("ecommerce_experience") or "").strip()
        if ecom and re.search(r"e-?commerce|online retail|marketplace experience", q) and re.search(r"experience|worked|background|describe", q) \
                and not re.search(r"years|how many", q):
            if options:
                o = next((o for o in options if re.match(r"(?i)\s*yes\b", o)), None)
                return Answer(o, 0.9, "rule") if o else None
            return Answer(ecom, 0.9, "rule")

        if not options and re.search(r"(confirm|state|tell us|share|provide|let us know)\b.{0,20}\b(your )?(current )?(location|city|country of residence)\b", q) \
                and not re.search(r"relocat|willing|prefer|office|hybrid|sponsor|visa|authori", q):
            return Answer(ME.location(), 0.9, "rule") if ME.location() else None


        if not options and re.search(r"where are you (currently )?(based|located|living)|where do you (currently )?live", q) \
                and re.search(r"hybrid|office|on-?site|relocat|commut|hq|headquarters", q):
            willing = bool(self.profile.get("willing_to_relocate", True))
            tail = (" I am open to relocating and comfortable working hybrid from your office." if willing else "")
            return Answer(f"I am currently based in {ME.location()}.{tail}", 0.9, "rule") if ME.location() else None

        office_q = re.search(r"(work|attend|be|come|meet)\w*\b.{0,25}\b(from|in|into|to|at) (our|the|an?) (\w+ )?(office|offices|hq|headquarters|co-?working space|coworking)|"
                             r"co-?working space|"
                             r"anchor days|in[- ]office|in[- ]person|office.{0,30}\b\d(-\d)? days|days (per|a) week.{0,40}office|hybrid (working|work|policy|commitment)|onsite|on-site", q)

        def ans(v: str, conf: float = 0.95) -> Answer | None:
            if not v:
                return None
            if options:
                o = pick_option(options, v)
                return Answer(o, conf, "rule") if o else None
            return Answer(v, conf, "rule")

        if office_q and not re.search(r"interview", q) and re.search(r"office|any|hybrid|flexible", p("work_mode"), re.I):
            r_ = ans("Yes", 0.9)
            if r_:
                return r_
        if options and re.search(r"office location|working out of|which (office|location|city|hub)|(preferred|interested in) .{0,30}(location|office)", q):
            real = [o for o in options if o.strip() and not re.match(r"(?i)\s*(select|choose|please)\b", o) and len(o) < 60]
            reloc = [o for o in real if re.search(r"(?i)relocat", o)]
            if reloc or real:
                return Answer((reloc or real)[0], 0.8, "rule")
        r_ = self._stated_rules(q, options, company, job_title, ans)
        if r_ is not None:
            return r_
        r_ = self._more_rules(q, options, company, job_title, ans)
        if r_ is not None:
            return r_
        if re.search(r"middle name", q):
            return ans(p("middle_name"))


        # or hiring now, gets Yes. 'Previously applied to <company>' gets Yes when the agent has applied to that company before.
        mine = [str(w.get("company") or "") for w in (self.profile.get("work_history") or []) if w.get("company")]
        about = q + " " + (company or "").lower()
        if re.search(r"(previous(ly)?|ever|before|in the past)( been)? (employed|worked)|(former|current) .{0,25}employee|employed by .{0,40}(before|previously|in the past)", q) \
                and not re.search(r"client|customer|partner|competitor|vendor|government|public (sector|body)|agency", q):
            hit = next((c for c in mine if re.search(r"\b" + re.escape(c.split()[0].lower()) + r"\b", about)), None)
            if hit:
                return Answer(pick_option(options, "yes") or "Yes", 0.9, "rule") if options else ans("Yes", 0.9)
        if re.search(r"(previously|ever|before|already) (applied|submitted an application)", q) and company:
            try:
                key = (company or "").split()[0]
                n_prev = self.con.execute("SELECT COUNT(*) FROM applications a JOIN jobs j ON j.id = a.job_id WHERE a.state = 'submitted' AND j.company LIKE ?",
                                          (key + "%",)).fetchone()[0]
            except Exception:  # noqa: BLE001
                n_prev = 0
            if n_prev or any(re.search(r"\b" + re.escape(c.split()[0].lower()) + r"\b", (company or "").lower()) for c in mine):
                return Answer(pick_option(options, "yes") or "Yes", 0.9, "rule") if options else ans("Yes", 0.9)


        ck = re.sub(r"[^a-z0-9]", "", ((company or "").split() or [""])[0].lower())
        if ck and len(ck) > 2 and re.search(r"\bhave you (ever )?(worked|been employed|been working) (for|at|by|with) (?:\w+\W+){0,4}?(in the past|before|previously)\b", q) \
                and re.search(r"\b" + re.escape(ck), re.sub(r"[^a-z0-9 ]", "", q)) \
                and not re.search(r"client|customer|partner|competitor|vendor|start.?up|agency", q):
            hit = any(re.search(r"\b" + re.escape(c.split()[0].lower()) + r"\b", (company or "").lower()) for c in mine)
            return Answer(pick_option(options, "yes" if hit else "no") or ("Yes" if hit else "No"), 0.9, "rule") if options else ans("Yes" if hit else "No", 0.9)


        if re.fullmatch(r"\W*(type to add )?skills\W*", q) and self.fb and not options:
            mine_sk = [str(v) for v in (getattr(self.fb, "skills", {}) or {}).values()]
            pref = ["Product Management", "Technical Program Management", "Product Roadmap", "Agile", "Scrum", "SQL", "Stakeholder Management", "Jira"]
            pick = [x for x in pref if any(x.lower() == m.lower() for m in mine_sk)] + [m for m in mine_sk if m not in pref][:3]
            if pick:
                return Answer("|".join(pick[:8]), 0.9, "rule")


        if re.search(r"(work(ed)? for|employed by)\W.{0,60}(independent (accounting|audit\w*) firm|external auditor|ernst ?& ?young|\bey\b|deloitte|kpmg|pricewaterhouse|pwc)", q) \
                and not any(re.search(r"\b" + re.escape(c.split()[0].lower()) + r"\b", q) for c in mine):
            return Answer(pick_option(options, "no") or "No", 0.9, "rule") if options else ans("No", 0.9)

        if re.search(r"(currently|now|presently) employed by (a |an )?(client|customer|partner|competitor|vendor)|client, partner,? or competitor|conflict of interest|"
                     r"(previous(ly)?|ever)( been)? (employed|worked)|worked at or consulted for|(former|current) .{0,25}employee|"
                     r"currently employed as (an )?(external )?(consultant|contractor)|"
                     r"been employed,? or otherwise engaged|employed by .{0,40}(before|previously|in the past)|"
                     r"contractual obligations?|(obligations?|agreements?|commitments?) .{0,80}(impede|interfere|prevent|restrict|limit) .{0,40}(ability|join|work)|"
                     r"eerder .{0,60}(gewerkt|in (loon)?dienst)|zuvor .{0,60}(gearbeitet|besch[äa]ftigt|t[äa]tig)|d[ée]j[àa] (travaill[ée]|[ée]t[ée] employ)", q):
            return ans("No", 0.9)

        qs = re.sub(r"[*:]|\brequired\b", "", q).strip()
        if re.fullmatch(r"first|forename|vorname|pr[ée]nom", qs):
            return ans(p("first_name"))
        if re.fullmatch(r"last|nachname|nom( de famille)?|achternaam", qs):
            return ans(p("last_name"))
        if re.fullmatch(r"(current |your )?(job )?title|(current|present) (job )?(title|role|position|designation)|job title|position held", qs):
            return ans(p("current_title"))
        if re.fullmatch(r"(current |your )?(company|company name|employer|current employer|employer name)", qs):
            return ans(p("current_company"))
        if re.fullmatch(r"(home |street |postal |your |current )?address( line 1)?|adresse|adres|adress|direcci[óo]n|indirizzo|osoite|anschrift", qs) and not options:
            return ans(p("location") + (", " + p("country") if p("country") and p("country") not in p("location") else ""), 0.85)
        if re.search(r"available from|availability date|date (of )?availability|verf[üu]gbar ab|disponible [àa] partir|beschikbaar (vanaf|per)", q):
            return ans(p("notice_period") or "", 0.85)
        if re.search(r"\bpr[ée]avis\b|k[üu]ndigungsfrist|opzegtermijn|preaviso|periodo di preavviso|uppsägningstid|opsigelse", q):
            v = p("notice_period")
            if v and re.match(r"(?i)immediate", v) and not options:
                fr = {"pr": "Immédiatement", "k": "Sofort", "op": "Direct", "pre": "Inmediatamente"}
                for k_, t_ in fr.items():
                    if re.search(r"\b" + k_, q):
                        return Answer(t_, 0.85, "rule")
            return ans(v, 0.85)
        if re.search(r"(country )?(phone|dial(l?ing)?|calling|mobile) (country )?code|country code|indicatif|vorwahl|landesvorwahl", q):
            pc = ME.phone_cc()
            if not pc:
                return None
            if options:
                hx = re.compile(r"\+\s?" + pc + r"\b|\b(" + "|".join(re.escape(x) for x in ME.country_names()) + r")\b", re.I) \
                    if ME.country_names() else re.compile(r"\+\s?" + pc + r"\b")
                o = next((o for o in options if hx.search(o)), None)
                return Answer(o, 0.95, "rule") if o else None
            return ans("+" + pc, 0.95)
        if re.fullmatch(r"(work|employment|career|professional) (history|experience)( summary)?", qs) and not options:
            return ans(p("exact_dates"), 0.9)
        if re.search(r"(highest|level of) (level of )?education|education.{0,20}(highest|achieved yourself)|highest (degree|qualification)", q) \
                and not re.search(r"parent|guardian", q) and options:
            o = next((o for o in options if re.search(r"(?i)\bmaster|\bm\.?b\.?a\b|\bma/msc\b|\bmsc\b|\bma\b|post ?grad", o)), None)
            if o and re.search(r"(?i)master|mba", p("highest_education")):
                return Answer(o, 0.9, "rule")
        if re.fullmatch(r"(state|province|state ?/ ?province|state or province|region|county)( of residence)?", qs) or \
                re.search(r"which (state|province|state or province) do you (currently )?live", q):
            v = (self.profile.get("address") or {}).get("state") if isinstance(self.profile.get("address"), dict) else ""
            v = v or ME.state()
            if options:
                o = pick_option(options, v) if v else None
                return Answer(o, 0.9, "rule") if o else None      # a list of US states only: no true answer
            return ans(v, 0.9)
        if re.search(r"time ?zone|fuseau horaire|zeitzone", q):
            if options:
                o = next((o for o in options if ME.tz_rx().search(o)), None)
                return Answer(o, 0.9, "rule") if o else None
            return ans(str(self.profile.get("timezone") or ""), 0.9)
        if re.search(r"where are you (currently )?(located|based)|current (country|location)( of residence)?|country of residence|where do you (currently )?live|in which country (do you|are you)|"
                     r"(what|which) country (are|do) you (currently )?(based|located|living|residing|live|reside)( in)?\b", q) and not re.search(r"relocat", q):
            r_ = ans(p("country") if options else f'{p("location")}', 0.9)
            if r_ is None and options:
                o = next((o for o in options if re.search(r"(?i)\b(international|outside|other|rest of (the )?world|non-?u\.?s|global|abroad)\b", o)), None)
                if o:
                    return Answer(o, 0.9, "rule")
            if r_ is not None:
                return r_
        m_ = re.search(r"(?:do|are) you (?:currently )?(reside|residing|live|living|based|located|have a registered address) (?:with)?in (the )?([a-z ]{3,25}?)[?.*]", q)
        if m_:
            in_home = ME.home_rx().search(m_.group(3))
            return ans("Yes" if in_home else "No", 0.9)
        if options and re.search(r"(i am|i.m) (an? )?(current )?(employee|staff member) (at|of)", " ".join(options).lower()):
            o = next((o for o in options if re.search(r"(?i)\bnot\b", o)), None)
            if o:
                return Answer(o, 0.95, "rule")
        if re.search(r"business entity|sole (trader|proprietor)|registered (company|business)|(gmbh|ug|ltd) or freelancer|freelance(r)? (status|company)|"
                     r"(run|own|have) (a|your own) (business|company)|issue (vat )?invoices|self-employed|(działalność|dzialalnosc) gospodarcz|"
                     r"ich-ag|auto-?entrepreneur|\bzzp\b", q):
            return ans("No", 0.9)
        if re.match(r"i understand that", qs) and options and len(q) < 300:
            o = next((o for o in options if re.search(r"(?i)^(yes|i understand|i acknowledge|agree|understood)", o)), None)
            if o:
                return Answer(o, 0.9, "rule")
        if re.search(r"first name|given name|f[öo]rnamn|fornavn|etunimi|voornaam|vorname|pr[ée]nom|^\W*nombre\W*$|^\W*nome\W*$|imi[ęe]", q):
            return ans(p("first_name"))
        if re.search(r"last name|surname|family name|efternamn|etternavn|efternavn|sukunimi|achternaam|nachname|nom de famille|^\W*nom\W*$|apellidos?|cognome|nazwisko", q):
            return ans(p("last_name"))
        if re.search(r"full name|^name\b|your name", q):
            return ans(p("full_name"))
        if re.search(r"e-?mail|e-?post|s[äa]hk[öo]posti|correo|courriel", q):
            return ans(p("email"))
        if re.search(r"\bextension\b|\bext\.?$|durchwahl", q) and re.search(r"phone|ext|durchwahl", q):
            return Answer("", 0.0, "pending", True)
        if re.search(r"phone|mobile|t[ée]l[ée]phone|tel[ée]fono|telefon|m[óo]vil|celular|handy|portable|mobiel|puhelin|cellulare", q) and not re.search(r"code|indicatif|prefijo|vorwahl", q):
            return ans(p("phone"))
        if "linkedin" in q:
            return ans(p("linkedin"))
        if re.search(r"github", q):
            return ans(p("github"))
        if re.search(r"website|portfolio|personal site", q):
            return ans(p("portfolio_url") or p("website") or p("linkedin"))
        home = self.profile.get("home_country", "")
        domestic = bool(home) and self.job_country == home
        if re.search(r"sponsor", q) and not re.search(r"experience (with|in)|worked (with|on)|familiar", q):
            need = str(self.profile.get("needs_sponsorship", True)).lower() in ("true", "yes", "1") and not domestic
            return ans("Yes" if need else "No")
        if re.search(r"authori[sz]ed to work|legally (authori[sz]ed|allowed)|right to work|eligible to work|work permit", q):
            countries = {c.lower() for c in self.profile.get("authorized_countries", [])}
            hit = domestic or (any(c in q for c in countries) if countries else False)
            return ans("Yes" if hit else "No", 0.9)
        if re.search(r"relocat", q):
            willing = bool(self.profile.get("willing_to_relocate", True))
            if options and willing and not pick_option(options, "Yes"):


                o = next((o for o in options if re.match(r"(?i)\s*internationall?y?\b|\s*international\b", o)), None)
                if o:
                    return Answer(o, 0.9, "rule")
            if options and not pick_option(options, "Yes"):
                # sentence options ("I'm based abroad and willing to relocate to Germany"): the willing one, never "not planning"
                o = next((o for o in options if re.search(r"(?i)relocat|move to|willing", o) and
                          not re.search(r"(?i)\bnot\b|\bno\b|unwilling|don.t|do not|already (based|live|located)", o)), None) if willing else \
                    next((o for o in options if re.search(r"(?i)\bnot\b|unwilling|no plans", o)), None)
                if o:
                    return Answer(o, 0.9, "rule")
            return ans("Yes" if willing else "No")
        if re.search(r"notice period|how soon|earliest start|available to start|start date|when can you join|joining", q) \
                and not re.search(r"start date (month|year)|^\W*(employment )?start date\W*$", q):   # a job/degree date picker, not availability
            v = p("notice_period")
            if v and not options and re.match(r"(?i)immediate", v) and re.search(r"in (weeks|days|months)|number of (weeks|days)|how many (weeks|days)|\((weeks|days)\)", q):
                return ans("0", 0.9)                         # 'Notice period (in weeks)': immediately = 0
            if v and options and not pick_option(options, v) and re.match(r"(?i)immediate", v):
                for o in options:
                    if re.search(r"(?i)immediate|\b0\s*(days?)?\b|no notice|asap|now", o):
                        return Answer(o, 0.85, "rule")
            return ans(v, 0.85)
        q = re.sub(r"gehaltsvorstellung\w*|gehaltswunsch|gehalt|pr[ée]tentions? salariales?|salaire|r[ée]mun[ée]ration|salario|pretensi[oó]n salarial|"
                   r"retribuci[oó]n|stipendio|retribuzione|\bral\b|salariswens|salaris|\bloon(wens)?\b|l[öo]neanspr[åa]k|l[öo]nem[äa]ssig\w*|l[öo]nef[öo]rv[äa]ntning\w*|\bl[öo]n\b|l[øo]nforventning|palkkatoive|"
                   r"wynagrodzeni\w*|pensja|pr[ée]tentions?|expectativas? salariales?|\b(b2b|day|daily|hourly|contractor|freelance) rate|stawk\w*", "salary", q)                 # salary questions asked in German, French, Spanish, Italian, Dutch, Nordic, Polish


        # question asks for it, never for an expectation and never when it says not to disclose it
        if re.search(r"current|present|last drawn|existing|aktuell|actuel|actual", q) and re.search(r"salary|ctc|compensation|package|pay", q) \
                and not re.search(r"expect|desired|asking|do not (disclose|share|provide|include)|don.t (disclose|share|include)|not (to )?disclose", q):
            return ans(p("current_salary"), 0.9)
        if re.search(r"salary|compensation|\bcomp\b (expectation|range|requirement)|expected pay|pay expectation|ctc|package|remuneration", q):
            exp = p("salary_expectation")
            asked = next((c for c, pat in CCY_IN_TEXT.items() if re.search(pat, question, re.I)), "")
            cur = asked or COUNTRY_CCY.get(self.job_country or "", "")
            if not cur and re.search(r"(?i)\bemea\b|\beurope\b|\beu\b", (getattr(self, "job_location", "") or "") + " " + (getattr(self, "job_title", "") or "")):
                cur = "EUR"
            per = self.profile.get("salary_expectations") or {}
            if (self.job_country and self.job_country == self.profile.get("home_country") and not asked) or cur == "INR":
                lpa = int(self.profile.get("expected_ctc_india_lpa") or 0)
                exp = (f"{lpa} LPA" if lpa else "") or p("expected_ctc_india") or exp
                if lpa and options:
                    o = _range_pick(options, lpa) or _range_pick(options, lpa * 100000)
                    if o:
                        return Answer(o, 0.85, "rule")
            elif cur and per.get(cur):
                exp = str(per[cur])
            if exp and re.search(r"\bmonthly\b|per month|a month|/\s*month|\bpcm\b|mensuel|monatlich|mensual|mensile|maandelijks|miesięczn", q) and re.fullmatch(r"\d+", exp.strip()) \
                    and int(exp) > 12 * 1000 and cur != "INR":
                exp = str(int(round(int(exp) / 12, -2)))
            if exp and re.search(r"\bk\s?(€|eur|£|gbp|\$|usd)|\((k€|k\$|k£|keur|kusd)\)|in thousands|en milliers|in tausend", question, re.I) and re.fullmatch(r"\d+", exp.strip()) \
                    and int(exp) >= 1000:
                exp = str(int(round(int(exp) / 1000)))                    # 'Prétentions min (K€)': 65000 -> 65
            if exp and re.search(r"\b(b2b|day|daily|hourly|contractor|freelance) rate|stawk", question, re.I) and re.fullmatch(r"\d+", exp.strip()):
                exp = "Negotiable"
            if exp and options and re.sub(r"\D", "", exp):
                o = _range_pick(options, int(re.sub(r"\D", "", exp)))
                if o:
                    return Answer(o, 0.8, "rule")
            if not exp:
                exp = self._ad_salary_midpoint() or (self.profile.get("median_salary") or {}).get(self.job_country, "")
            if not exp and not options and cur and cur != "INR":
                exp = "Negotiable"
            return ans(exp, 0.7)
        if re.search(r"years of (relevant |professional )?experience|how many years|[åa]rs? (relevant )?(arbets)?erfar(ing|enhet)|jahre .{0,20}erfahrung|berufserfahrung|ann[ée]es d.exp[ée]rience|a[ñn]os de experiencia|jaar (werk)?ervaring", q) \
                and _generic_years_q(q):
            y = re.sub(r"\D", "", p("years_experience") or "")
            if options and y:
                o = _range_pick(options, int(y))
                if o:
                    return Answer(o, 0.85, "rule")
            return ans(p("years_experience"), 0.85)

        if re.search(r"^\W*(are you )?(still|currently) (a )?student\W*$|^\W*are you (currently )?(enrolled|studying)\b", q):
            return Answer(pick_option(options, "no") or "No", 0.9, "rule") if options else ans("No", 0.9)
        if re.search(r"current (company|employer)", q):
            return ans(p("current_company"))
        if re.search(r"current (job )?title|current position", q):
            return ans(p("current_title"))
        if re.search(r"(current )?(city|location|where are you (based|located)|current location)", q) and not re.search(r"relocat|willing to (move|relocate)|open to (moving|relocat)", q):
            loc = p("location")
            if not options and ME.city():
                return ans("|".join(ME.location_alternatives()))
            r_ = ans(loc) or (ans(p("country")) if options else None)
            if r_ is None and options:
                o = next((o for o in options if re.search(r"(?i)\b(international|outside|other|rest of (the )?world|non-?u\.?s|global|abroad)\b", o)), None)
                return Answer(o, 0.9, "rule") if o else None
            return r_
        if re.search(r"country of residence|which country|^\W*(country|pays|land|país|paese|country/region|country or region)\W*$", q):
            c = p("country")
            if not options and c and self.profile.get("country_aliases"):       # country lists in the site's language
                return ans("|".join([c] + [str(x) for x in self.profile.get("country_aliases")]))
            return ans(c)
        if re.search(r"how did you (hear|find|get to know|come across|learn (about|of))|source of application|where did you (hear|find|see)|how did you (first )?find out", q):
            return ans(p("heard_about") or "Company careers page", 0.8)
        if re.search(r"highest (level of )?(education|degree)|degree", q):
            return ans(p("highest_education"), 0.85)
        if re.search(r"agree|consent|acknowledge|privacy|terms", q) and re.search(r"privacy|data|terms|policy|process", q):
            return Answer("Yes", 0.8, "rule") if not options else (Answer(pick_option(options, "yes"), 0.8, "rule") if pick_option(options, "yes") else None)
        return None

    def _eeo(self, question: str, options: list[str]) -> Answer | None:
        ""
        e = self.profile.get("eeo") or {}
        q = question.lower()
        if len(q) > 220:
            return None        # a long policy STATEMENT (equal-opportunity notice) mentions age, sex, race...: it is not asking them

        def pick(*wants):
            if not options:      # a dropdown whose list wasn't readable: every acceptable wording, tried in turn
                alts = [w for w in dict.fromkeys(x.strip() for w0 in wants for x in str(w0).split("|")) if w]
                if alts and alts[0].lower() in ("yes", "no"):
                    return Answer(alts[0], 0.9, "bank")
                return Answer("|".join(alts), 0.9, "bank")
            for w in wants:
                o = pick_option(options, w)
                if o:
                    return Answer(o, 0.9, "bank")
                hit = [x for x in options if w.lower() in x.lower() and not re.search(rf"\b(not|non-?)\s*{re.escape(w.lower())}", x.lower())]
                if hit:
                    return Answer(hit[0], 0.9, "bank")
            return None
        if re.search(r"\bpronouns?\b", q) and e.get("pronouns"):
            return pick(e["pronouns"], e["pronouns"].replace("/", "/ "), "He")
        if re.search(r"(18|eighteen)\b.{0,25}(older|over|above)|over the age of 18|at least 18", q):
            return pick("Yes")
        if re.search(r"\bage\b|how old", q) and e.get("age"):
            if options:
                a = int(e["age"])
                for o in options:
                    if re.match(r"^\s*(\d)0\s*[’'`]?\s*s\b", o) and int(re.match(r"^\s*(\d)", o).group(1)) == a // 10:
                        return Answer(o, 0.9, "bank")          # '20's', '30's'
                    nums = [int(x) for x in re.findall(r"\d+", o)]
                    if len(nums) >= 2 and nums[0] <= a <= nums[1] or (len(nums) == 1 and re.search(r"\+|over|above", o) and a >= nums[0]):
                        return Answer(o, 0.9, "bank")
                return None
            return Answer(str(e["age"]), 0.9, "bank")
        if re.search(r"same gender .{0,40}(assigned|at birth|registered)|(sex|gender) (you were )?(assigned|registered) at birth|same as (the )?(biological )?sex", q) and e.get("transgender"):
            return pick("No" if e["transgender"].lower().startswith("y") else "Yes")       # 'Is it the same as at birth?' -> Yes
        if re.search(r"transgender|gender identity.{0,30}(same|different)", q) and e.get("transgender"):
            return pick(e["transgender"])
        if re.search(r"gender|\bsex\b", q) and e.get("gender"):
            return pick(e["gender"], "Man" if e["gender"].lower() == "male" else "Woman")
        if re.search(r"sexual orientation", q) and e.get("orientation"):
            return pick(*e["orientation"].split("|"))
        if re.search(r"hispanic|latin[oax]", q + " " + " ".join(options).lower()) and options and \
                not any(re.search(r"asian|white|black|african|indigenous|pacific", o, re.I) for o in options) and e.get("ethnicity"):
            o = next((o for o in options if re.search(r"^\s*(not|no\b|non)", o, re.I)), None)     # 'Not Hispanic or Latino'
            if o:
                return Answer(o, 0.95, "bank")
        if re.search(r"race|ethnic", q) and e.get("ethnicity"):
            if options:

                # adds another group ('Mixed: White & Asian', 'Asian - other') is not theirs unless they wrote that group too
                stated = [x.strip() for x in e["ethnicity"].split("|") if x.strip()]
                groups = re.compile(r"(?i)\b(east|south|southeast|south-east|west|central|other|mixed|white|black|hispanic|latin\w*|arab|"
                                    r"pacific|native|american|alaska\w*|two or more|multi\w*|caribbean|african|asian|european)\b")
                said = {g.lower() for x in stated for g in groups.findall(x)}
                for x in stated:
                    for o in options:
                        oc = re.sub(r"(?i)not hispanic or latino", "", o)
                        if re.search(r"(?i)(?<!\w)" + re.escape(x) + r"(?!\w)", oc) and \
                                not ({g.lower() for g in groups.findall(oc)} - said - {g.lower() for g in groups.findall(x)}):
                            return Answer(o, 0.9, "bank")
                o = next((o for o in options if re.search(r"(?i)prefer not|decline|don.t wish|do not wish", o)), None)
                return Answer(o, 0.9, "decline") if o else None
            return pick(*e["ethnicity"].split("|"))
        if "veteran" in q and e.get("veteran"):
            return pick(*e["veteran"].split("|"))
        if "disabilit" in q and e.get("disability"):
            return pick(*e["disability"].split("|"))
        if re.search(r"what is your (nationality|citizenship)|^\W*(\d+\.\s*)?(nationality|citizenship)\b|country of (citizenship|nationality)|country where you (hold|have) (your )?citizenship|citizenship ?/ ?permanent residen|citizen of|are you a .{0,20}citizen|citizenship status", q) \
                and not re.search(r"^(have you ever|i hereby|by |\W*\d+\.\s*\(optional\))|relinquish|consent|authori[sz]e", q) and ME.citizenship():
            if options and len(options) > 2:
                return pick(ME.citizenship(), ME.nationality(), "Other", "Non-")
            if re.search(r"^(are|do|is) you|citizen of|are you a", q):
                return pick("Yes" if ME.home_rx().search(q) else "No")
            return Answer(f"{ME.nationality()}|{ME.citizenship()}|Other", 0.9, "bank")
        if re.search(r"criminal|convict|felony|offen[cs]e", q) and self.profile.get("criminal_convictions"):
            return pick(str(self.profile["criminal_convictions"]), "No", "None")
        if re.search(r"religio|belief|neurodiver|socio-?economic|under-?represented|caste|marital", q) and self.profile.get("diversity_default"):
            dec = next((o for o in options if DECLINE_OPTIONS.search(o)), None)
            if dec:
                return Answer(dec, 0.9, "decline")
            return None if options else Answer(str(self.profile["diversity_default"]), 0.9, "bank")
        if "background check" in q and self.profile.get("consent_all"):
            return pick("Yes", "I agree", "I consent")
        return None

    def _stated_rules(self, q: str, options: list[str], company: str, job_title: str, ans) -> Answer | None:
        ""
        P = self.profile
        g = lambda k: str(P.get(k) or "").strip()  # noqa: E731
        program = bool(re.search(r"program|programme|project|delivery|tpm", job_title or "", re.I))
        fill = lambda t: t.replace("{company}", display_company(company, getattr(self, "_q_orig", ""), self.job_desc) or "your company").replace("{role}", job_title or "this")  # noqa: E731
        # consents (privacy, GDPR, AI policy, arbitration, background check, "I confirm the information is accurate")
        not_consent = re.search(r"non-?compete|non-?solicit|restrict|contractual|obligations?\b|impede|interfere|subject to (any|an?) |agreements? with (your|a|any)|any agreements?|reasonable adjust|"
                                r"pmp|certification|certified\b|if yes|relatives|related to|right to work|work status|eligib|authori[sz]ed to work|degree|years of|experience|"
                                r"\x00", q) or (len(q) < 80 and re.search(r"e-?mail|password|phone|mobile number|your name|address", q))
        if P.get("consent_all") and not not_consent and re.search(r"\bagree(?!ments?)|consent|acknowledg|confirm|i have read|read and understood|arbitrat|privacy|gdpr|rgpd|"
                                              r"ai policy|ai tools|terms|accurate|truthful|i certify|certify that|i hereby (authori[sz]e|consent|agree|declare)|release .{0,20}from liability", q):
            if options:
                ok = [o for o in options if CONSENT_OPT.search(o) and not re.search(r"\b(not|don.t|do not|disagree|decline)\b", o, re.I)]
                if ok:
                    return Answer(ok[0], 0.9, "rule")
            elif re.search(r"agree|consent|acknowledg|confirm|read|arbitrat|accept", q):
                return Answer("Yes", 0.85, "rule")

        if re.search(r"(final|onsite|on-site|in[- ]person|face[- ]to[- ]face) (interviews?|rounds?)|interviews? (in|at) (our|the) .{0,40}office|"
                     r"(join|visit|meet) us (in|at) (our|the) .{0,40}(office|hq|headquarters) for .{0,30}interview|travel .{0,40}(for|to) .{0,20}interview", q):
            pref = g("in_person_interviews") or "Yes"
            if options:
                o = next((o for o in options if re.search(r"(?i)video|virtual|remote|online", o) and re.search(r"(?i)prefer|if possible|or", o)), None) \
                    or next((o for o in options if re.search(r"(?i)^\s*yes\b", o)), None)
                return Answer(o, 0.85, "rule") if o else None
            return Answer(pref, 0.85, "rule")
        if re.search(r"interviewed (with|at|for) .{0,40}before|(previously|ever) interviewed|have you interviewed", q):
            return ans("No", 0.9)
        if re.search(r"relative|family member|related to (anyone|someone)|friends? or family", q):
            return ans("No", 0.9)
        if re.search(r"earliest.{0,40}(start|join|begin)|when (can|could|would) you (start|join)|date you can (join|start)|availability to start", q) and g("start_date"):
            v = ans(g("start_date"), 0.9)
            if v or not options:
                return v
        if re.search(r"deadline|timeline consideration|time(line)? constraint|competing offer|other (interviews|offers)", q) and g("timeline"):
            return ans(g("timeline"), 0.9)
        if re.search(r"caregiv|carer|childcare|eldercare", q) and g("caregiving"):
            return ans(g("caregiving"), 0.9)
        if re.search(r"reasonable adjust|adjustments? (to|for|during) (the )?(interview|recruitment|process)|accommodations? (during|for) (the )?(interview|recruitment|hiring)", q) and g("adjustments"):
            return ans(g("adjustments"), 0.9)
        if re.search(r"armed forces|military service|reservist", q):
            return ans("No", 0.9)
        if re.search(r"(most recent|current|present|latest) (employer|company)|where are you (currently )?(employed|working)", q):
            if re.search(r"title|role|position|designation", q) and g("current_title"):
                return ans(f"{g('current_company')}, {g('current_title')}")     # 'most recent employer/title?' asks for both
            return ans(g("current_company"))
        if re.search(r"(most recent|current|present|latest) (job )?(title|role|position)", q):
            return ans(g("current_title"))
        if re.search(r"full legal name|legal name", q):
            return ans(g("full_name"))
        if re.search(r"^\s*pr[ée]nom", q):
            return ans(g("first_name"))
        if re.search(r"^\s*nom\b|nom de famille", q) and not re.search(r"nom complet", q):
            return ans(g("last_name"))
        if re.search(r"contact (number|no)", q):
            return ans(g("phone"))
        if re.search(r"employment status", q):
            return ans("Employed full-time", 0.85) or ans("Employed", 0.85)
        if re.search(r"are you (currently )?(located|based|living|residing) in", q) and re.search(r"relocat", q):
            return ans("Yes", 0.9)                     # 'based in Munich, or willing to relocate?'
        if re.search(r"are you (currently )?(located|based|living|residing) in", q) and not re.search(r"^\W*(what|which|where)\b", q):
            return ans("Yes" if ME.home_rx().search(q) else "No", 0.9)
        if re.search(r"\bsql\b", q) and g("sql_level") and not re.search(r"how many years|years of|how long", q):
            return ans(g("sql_level"), 0.85) if options else ans(f"{g('sql_level')}: I use SQL regularly for product analytics.", 0.8)
        if re.search(r"technical fluency|how technical|technical (background|depth)|(read|write) code|coding (ability|experience)", q) and g("tech_fluency") and options:
            for w in ("production", "ship", "write", "build"):
                hit = [o for o in options if w in o.lower()]
                if hit:
                    return Answer(hit[-1], 0.8, "rule")
        if re.search(r"(ai|llm|genai|generative|machine learning|ml)\b.{0,30}(powered |enabled |based )?(product|feature)s?|building (ai|llm)", q) and re.search(r"experience|level|have you", q) and g("ai_product_level"):
            if options:
                for w in ("end to end", "end-to-end", "owned", "shipped", "launched", "production", "led"):
                    hit = [o for o in options if w in o.lower()]
                    if hit:
                        return Answer(hit[0], 0.8, "rule")
                return None
            return ans(g("ai_product_level") + ".", 0.8)
        if re.search(r"third[- ]party (api|integration)|apis? (or|and) integrations", q):
            return ans(g("third_party_apis") or "Yes", 0.85)
        if re.search(r"product types?|types? of products?|which (of these )?products", q) and P.get("product_types") and options:
            want = [w.lower() for w in P["product_types"]]
            hits = [o for o in options if any(w in o.lower() for w in want)]
            if hits:
                return Answer("||".join(hits), 0.8, "rule")
        if re.search(r"start-?up|built (a |any )?products? yourself|founded|founder", q) and g("startup"):
            return ans(g("startup"), 0.85)
        if options:
            return None
        if re.search(r"what are you looking for|looking for in (your|a) (next|new)|ideal (next )?role|career (goals?|aspirations)", q):
            return ans(fill(g("looking_for_program") if program else g("looking_for_pm")), 0.85)
        if re.search(r"why (are you )?(looking|leaving|moving|relocat)|why now|reason for (leaving|change|relocat|moving)", q):
            return ans(g("why_abroad"), 0.85)
        if re.search(r"most impressive|proudest|biggest (achievement|accomplishment)|greatest (achievement|accomplishment)|significant achievement", q):
            return ans(g("top_achievement"), 0.85)
        if re.search(r"how do you use ai|use (ai|llms?|generative ai)( tools)? in your|ai in your (day|daily|work)", q):
            return ans(g("ai_usage"), 0.85)
        if re.search(r"side project|personal project|project you.?ve built|built recently|vibe cod", q):
            return ans(g("side_project"), 0.85)
        if re.search(r"^\s*(lastly,?\s*)?why\b|why do you want|why are you interested|what (draws|attracts|excites|appeals|interests) you|motivation for applying|"
                     r"interest(ed)? in (this|the) (role|position|job|opportunity)|caught your attention|why (this|the) (role|position|company|team)|"
                     r"skills and interests fit|why you want to (become|be|join)|new colleague|"
                     r"varf[öo]r .{0,40}(vill|s[öo]ker)|hvorfor|waarom|warum (m[öo]chtest|willst|bewirbst)|pourquoi (vous|tu|souhait|voulez)|por qu[ée] (quieres|te interesa)|"
                     r"personligt brev|personal letter|lettre de motivation|anschreiben|motivatiebrief|carta de (motivaci[óo]n|presentaci[óo]n)|cover letter", q) \
                and not re.search(r"upload|attach|bifoga|ladda upp|file|datei|fichier", q):
            if re.search(r"personligt brev|personal letter|lettre de motivation|anschreiben|motivatiebrief|carta de|cover letter", q):
                try:
                    cl = self.cover_letter(company, job_title)      # a written-out letter box gets the full cover letter
                    if cl:
                        return ans(cl, 0.8)
                except Exception:  # noqa: BLE001
                    pass
            return ans(fill(g("why_program") if program else g("why_pm")), 0.8)
        if re.search(r"additional information|anything else|other information|note to (the )?hiring|is there anything", q):
            return ans(g("closing_note"), 0.85)
        return None

    def _more_rules(self, q: str, options: list[str], company: str, job_title: str, ans) -> Answer | None:
        ""
        P = self.profile
        g = lambda k: str(P.get(k) or "").strip()  # noqa: E731

        if re.search(r"^\W*(are you|do you) (currently )?(located|based|living|live|reside|residing)\b.{0,12}\b(within|in|near|close to|commut)", q) \
                and not ME.home_rx().search(q) and not re.search(r"relocat|willing|open to|plan to", q):
            if options:
                o = next((o for o in options if re.search(r"(?i)relocat", o) and not re.search(r"(?i)^\s*no\b|not (willing|open|able)", o)), None) or \
                    next((o for o in options if re.search(r"(?i)^\s*(no|none|neither|not)\b|none of (the|these)|i am not|outside|other", o)), None)
                return Answer(o, 0.95, "rule") if o else None
            return Answer("No", 0.95, "rule")
        home = str(P.get("home_country") or ME.cc())
        domestic = bool(home) and self.job_country == home
        need_visa = str(P.get("needs_sponsorship", True)).lower() in ("true", "yes", "1") and not domestic
        real = [o for o in options if o.strip() and not re.match(r"(?i)\s*(select|choose|please select|--)", o)]

        def first(*pats):                       # first option matching any pattern, in pattern order
            for pat in pats:
                for o in real:
                    if re.search(pat, o, re.I):
                        return Answer(o, 0.85, "rule")
            return None

        def yn(v: bool, conf: float = 0.9):
            return ans("Yes" if v else "No", conf)

        r_ = self._profile_rules(q, real, job_title, ans, first, yn, domestic)
        if r_ is not None:
            return r_


        if re.search(r"school (did you|you) attend|type of school|free school meals|parents?(/| or |’|'s?)? ?(guardians?)?.{0,30}(education|qualification|degree)|"
                     r"highest level .{0,40}(parents|guardians)|main (household )?earner|occupation of your (main )?(household|parent)|socio.?economic background|"
                     r"first (person|generation) in your family .{0,20}(university|college)", q):
            o = first(r"outside (the )?uk|abroad|overseas|not applicable|n/?a\b|did not attend school in the uk", r"prefer not|rather not|decline|don.t wish")
            if o:
                return o
            if not real:
                return ans("Prefer not to say", 0.8)

        if re.search(r"\bcommut(e|able|ing)\b", q) and not re.search(r"how long|how far|minutes|distance", q):
            o = first(r"^\s*yes\b")
            return o if real else ans("Yes", 0.85)
        if re.search(r"(hybrid|in.?office|on.?site|office (attendance|presence)|(\d|one|two|three|four|five) days? (a|per) week (in|at) (the|our) office|"
                     r"days? (in|at) (the|our) office)", q) and re.search(r"happy|comfortable|able|willing|okay|ok with|agree|accept|work for you|suit you|are you", q):
            o = first(r"^\s*yes\b", r"happy|comfortable|agree|accept|able|willing|works for me|i can|i will")
            return o if real else ans("Yes", 0.85)
        # --- option-shaped answers that don't depend on the label (forms with missing labels, e.g. 'question_69356381')
        if len(real) == 1 and re.search(r"^(yes|i agree|agree|i accept|accept|i acknowledge|i confirm|i consent|i have read|i understand)", real[0], re.I):
            return Answer(real[0], 0.85, "rule")
        never = [o for o in real if re.search(r"(never|not|n.t) (been )?(employed|worked|contracted)|no,? i have (never|not)", o, re.I)]
        if never:
            return Answer(never[0], 0.9, "rule")
        if real and P.get("consent_all") and re.search(r"legal agreements?|privacy|terms|policy|consent|acknowledg", q):
            ok = [o for o in real if re.search(r"i have read|i agree|i accept|i consent|i acknowledge|i understand", o, re.I) and not re.search(r"\b(not|don.t|do not|disagree)\b", o, re.I)]
            if ok:
                return Answer("||".join(ok) if len(ok) > 1 and re.search(r"all|each", q) else ok[0], 0.85, "rule")
        if re.search(r"(current|previous|most recent|last) or (current|previous|most recent|last) (employer|company)|who is your (current|previous)", q) and re.search(r"employer|company", q):
            return ans(g("current_company"), 0.9)
        if re.search(r"(current|previous|most recent|last) or (current|previous|most recent|last) (job )?(title|role|position)", q):
            return ans(g("current_title"), 0.9)
        if re.search(r"(where are you|current(ly)?) (currently )?(located|based)|^\W*location \(city\)|^\W*(current )?(city|location)\W*$|city of residence", q) and not re.search(r"\bcountry\b|relocat|open to (moving|relocat)|willing to (move|relocate)", q) and \
                (not real or not any(re.search(r"relocat|willing|remote|^(yes|no)\b", o, re.I) for o in real)):
            loc = g("location") or ME.location()
            if real:
                o = next((o for o in real if ME.city_rx().search(o)), None)
                if o:
                    return Answer(o, 0.9, "rule")
            return ans("|".join(ME.location_alternatives()) or loc, 0.9)
        if re.search(r"classified by the .{0,20}government as", q) and real:
            return first(r"no (singapore )?employment pass|requir\w* .{0,20}(pass|visa)|without .{0,20}pass", r"^other|none")
        if re.search(r"^\W*(full name|volledige naam|vollst[äa]ndiger name|nom complet|nombre completo|nome completo)\W*$", q):
            return ans(g("full_name") or f"{g('first_name')} {g('last_name')}", 0.95)
        if re.search(r"full (official|legal) name|official name", q):
            return ans(g("full_name"), 0.9)
        if re.search(r"field of study|area of study|major|discipline|specialization", q) and not real:
            return ans(g("field_of_study") or "Business Administration (MBA); B.E. Computer Science", 0.85)
        if re.search(r"relevant (experience|exp)\b|total (experience|exp)|years of exp", q) and not real and _generic_years_q(q):
            return ans(g("years_experience"), 0.85)
        if re.search(r"how (should|do you want|would you like) (we|us) (to )?(communicate|contact)|preferred (contact|communication) (method|channel)", q):
            return first(r"e-?mail") if real else ans("Email", 0.9)
        if re.search(r"^cover letter|^motivation letter|lettre de motivation|anschreiben", q) and not real:
            cl = self.cover_letter(company, job_title) if self.fb else None
            if cl:
                return Answer(cl, 0.8, "rule")
        if re.search(r"available to work (in|from|at) .{0,40}(\d|days|office|week)|able to (work|come) (in|into|from) .{0,30}office", q):
            return ans("Yes", 0.9)
        if real and re.search(r"countr(y|ies) .{0,40}(anticipate|expect|plan) (to )?work|which countr(y|ies) .{0,30}(work|role)", q) and self.job_country:
            name = COUNTRY_NAMES.get(self.job_country, "")
            o = first(rf"^{re.escape(name)}") if name else None
            if o:
                return o
        if real and re.search(r"residency status|residence status|resident status|immigration status", q):
            return first(r"require|need|foreign|non-?resident|other|none|neither|not a")
        if real and re.search(r"where are you (currently )?(based|located)|where do you live", q) and not domestic:
            o = first(r"willing to relocate|relocat")
            if o:
                return o


        if re.search(r"how did you (first )?(hear|learn|find|come across|discover|get to know|come to know)|how did you (know|get to know) about|where did you (first )?(hear|find|see|learn|come across)|"
                     r"source of (this )?(application|referral)|how were you (referred|introduced)|how .{0,20}find (out about )?(this|the|our) (role|job|position|opportunity)", q):
            src = (getattr(self, "job_source", "") or "").lower()

            # company-website choice): the truthful answer is where the agent found the posting. LinkedIn only when the posting came
            # from LinkedIn; a job board when it came from one; the company's own site otherwise.
            if real and src:
                board = {"linkedin_lead": (r"linked\s?in",), "adzuna": (r"adzuna", r"job (board|site|search)|job ?board|online job"),
                         "reed": (r"\breed\b", r"job (board|site)|job ?board"), "himalayas": (r"himalayas", r"job (board|site)|job ?board"),
                         "themuse": (r"the muse", r"job (board|site)|job ?board"), "arbeitnow": (r"arbeitnow", r"job (board|site)|job ?board"),
                         "bundesagentur": (r"arbeitsagentur|bundesagentur", r"job (board|site)|job ?board"),
                         "jobtech": (r"arbetsf[öo]rmedlingen|platsbanken", r"job (board|site)|job ?board"),
                         "eures": (r"\beures\b", r"job (board|site)|job ?board"), "google_jobs": (r"google", r"job (board|site|search)|internet|search engine"),
                         "workable_search": (r"workable", r"job (board|site)|job ?board"), "getro": (r"getro", r"job (board|site)|job ?board")}.get(src)
                if board:
                    o = first(*board, r"(?i)^\s*others?\b|\bothers?\b")
                    if o:
                        return o
            if real:
                real = [o for o in real if not re.search(r"(?i)college|university|campus|event|fair|referr|recruiter|linkedin|agency", o)] or real


                cw = re.escape((company or "").split()[0].lower()) if (company or "").strip() else "^$"
                o = first(r"career(s)? ?(page|site|website|portal)", r"company('?s)? (web ?site|careers?|page)", r"\b(our )?web ?site\b",
                          rf"(?i)^{cw}\w*\.(com|[a-z]{{2,3}})\b|^{cw}\w* (careers?|jobs|web ?site)", r"(?i)^\s*careers?\s*$|^\s*jobs? page\s*$")
                if o:
                    return o

                # the category that holds LinkedIn first: 'Social', 'Social Media', 'LinkedIn, Monster, Indeed or other Job Board')
                full = [x for x in options if x.strip()]
                if str(g("heard_about_fallback") or "").lower().startswith("linkedin"):
                    o = next((x for x in full if re.search(r"(?i)linked\s?in", x)), None) or \
                        next((x for x in full if re.search(r"(?i)^\W*social( media| networks?| networking)?\W*$", x)), None)
                    if o:
                        return Answer(o, 0.9, "user")
                return first(r"job (board|site|posting|search)|job ?board", r"internet|online|google|search engine|web search", r"^others?\b|\bothers?\b")
            return ans(g("heard_about") or "Company careers page", 0.85)

        m = re.search(r"^\W*employment (start|end) date (month|year)\W*$", q)
        if m:
            wh0 = (P.get("work_history") or [{}])[0]
            tm = re.match(r"(\d{4})-(\d{2})", str(wh0.get("start") or ""))
            if m.group(1) == "end" or not tm:
                return None                              # current role: no end date (the 'Current role' box is ticked)
            import calendar
            val = tm.group(1) if m.group(2) == "year" else calendar.month_name[int(tm.group(2))]
            return first(rf"^{val}", rf"^{val[:3]}") if real else ans(val, 0.9)
        # --- education section (Greenhouse 'Education': School / Degree / Discipline / Start-End month-year)
        ed = P.get("education") or {}
        if ed and not re.search(r"highest|level of education|gpa|grade|transcript|describe|tell us", q):
            if re.search(r"^\W*(school|university|college|institution)( name)?\W*$|name of (your )?(school|university|college)|if you do not see your school|school list", q):
                if real:
                    o = next((o for t in [ed.get("school", "")] + list(ed.get("school_search") or []) for o in real if t and t.lower() in o.lower()), None)
                    return Answer(o, 0.85, "rule") if o else first(r"^other\b", r"^\W*\d*\W*other\b")


                alts = [str(ed.get("school", ""))] + [str(x) for x in (ed.get("school_search") or [])] + ["0 - Other", "Other"]
                return Answer("|".join(a for a in alts if a), 0.9, "rule")
            if re.search(r"^\W*degree\W*$|degree (type|obtained|earned)|type of degree", q):
                if real:
                    o = first(r"m\.?\s?b\.?\s?a\b|business administration", r"master.?s|^master")
                    if o:
                        return o
                return Answer(str(ed.get("degree", "")), 0.9, "rule") if ed.get("degree") else None
            if re.search(r"^\W*(discipline|major|field of study|area of study)\W*$", q):
                # only a business option: a loose "management" match once picked "Human Resources Management" for an MBA
                if real:
                    o = first(r"business admin", r"^business\b")
                    if o:
                        return o
                return Answer(str(ed.get("discipline", "")), 0.9, "rule") if ed.get("discipline") else None   # typed into the search; else "Other"
            m = re.search(r"^\W*(start|end|graduation)( date)?\s*(month|year)\W*$", q)
            if m:
                when = str(ed.get("start" if m.group(1) == "start" else "end", ""))          # 'YYYY-MM'
                if re.fullmatch(r"\d{4}-\d{2}", when):
                    yy, mm = when.split("-")
                    import calendar
                    val = yy if m.group(3) == "year" else calendar.month_name[int(mm)]
                    return first(rf"^{val}", rf"^{val[:3]}") if real else ans(val, 0.9)

        adr = P.get("address") or {}

        qb = re.sub(r"[\s*:]+$", "", q.strip())
        if adr and not real and re.fullmatch(r"postnummer|postleitzahl|plz|code postal|c[óo]digo postal|cap|kod pocztowy|postinumero|postnr\.?|postal code", qb):
            return ans(str(adr.get("postal_code", "")), 0.9)
        if adr and not real and re.fullmatch(r"ort|stad|stadt|wohnort|ville|ciudad|citt[àa]|miasto|woonplaats|plaats|by|kaupunki|cidade|localit[àa]|localidad|city", qb):
            return ans(str(adr.get("city", "")), 0.9)
        if adr and real and len(q) <= 60 and re.search(r"^\W*(state|province|region|state ?/ ?province|county)\W*$", q) and adr.get("state"):
            return first(rf"^\s*{re.escape(str(adr['state']))}\b")
        if adr and not real and len(q) <= 80 and re.search(r"address|street|post(al)? ?code|zip|pin ?code|pincode|province|^\W*state\b|state ?/ ?province|\bcounty\b", q) and \
                not re.search(r"e-?mail|web|ip address|url|address (the|this|a|your) (problem|issue|challenge|gap|need)", q):
            if not self.field_required:
                return None
            if re.search(r"post(al)? ?code|zip|pin ?code|pincode", q):
                return ans(str(adr.get("postal_code", "")), 0.9)
            if re.search(r"province|^\W*state\b|\baddress state\b|state ?/ ?province|\bcounty\b", q):
                return ans(str(adr.get("state", "")), 0.9)
            if re.search(r"\b(city|town)\b", q):
                return ans(str(adr.get("city", "")), 0.9)
            if re.search(r"\baddress country\b|^\W*country\b", q):
                return ans(str(adr.get("country", "")), 0.9)
            if re.search(r"line ?2|apartment|suite|unit", q):
                return None
            if re.search(r"line ?1|street", q):
                return ans(str(adr.get("line1", "")), 0.9)
            return ans(f"{adr.get('city', '')}, {adr.get('state', '')} {adr.get('postal_code', '')}, {adr.get('country', '')}".strip(", "), 0.9)

        if re.search(r"country (of|where you) (current )?(reside|residence|live)|(which|what) country (do you|are you) (currently )?(reside|live|based|located)|"
                     r"countr(y|ies) of residence|place of residence|current country|where do you (currently )?(live|reside)|"
                     r"(country|city) .{0,20}currently (reside|live|based)|what is your current location|where are you (currently )?(based|located|living)\??$", q):
            if real:
                o = next((o for o in real if ME.home_rx().search(o)), None)
                if o:
                    return Answer(o, 0.9, "rule")
                return first(r"outside|other|rest of (the )?world")
            return ans(g("location") if re.search(r"city|location|where", q) else g("country"), 0.9)
        if re.search(r"do you (currently )?(live|reside) in (this|the) (location|area|city|country)|currently (live|based) in (this|the) location", q):
            return yn(domestic)
        if re.search(r"(will not|won.t|does not|doesn.t|cannot|can.t|unable to) (offer|provide) relocation", q):
            return ans("No", 0.85)                     # they said no relocation package: don't ask for one
        if not real and re.search(r"relocat", q) and not re.search(r"^(are|do|would|will|can|is|have)\b", q):
            return ans(f"Based in {g('location') or ME.location()}; open to relocating for this role.", 0.85)
        if re.search(r"(located|willing) (or willing )?to (re)?locate|willing to (move|relocate)|open to relocat|based in the jobs? location or willing|or (are you )?willing to relocate", q):
            return first(r"willing to relocate|i don.t live .{0,40}willing|relocat") if real and not pick_option(real, "yes") else ans("Yes", 0.9)
        # --- visas / right to work
        visa_opts = [o for o in real if re.search(r"visa|sponsor|work permit|right to work|work authori", o, re.I)]
        if len(visa_opts) >= 2 and not domestic:
            needs = [o for o in visa_opts if re.search(r"(will|would)? ?(need|require|requiring)", o, re.I) and not re.search(r"(do not|don.t|no|not|without) (need|require)|no visa", o, re.I)]
            if need_visa and needs:
                return Answer("||".join(needs) if re.search(r"all that apply|tick all|select all", q) else needs[0], 0.85, "rule")
        if re.search(r"\bsponsor|\bpetition\b|\bh-?1b\b|employment-based visa|visa status on your behalf", q) and not re.search(r"(customer|executive|business|project|program) sponsors?", q):
            if real and len(real) > 2:
                return first(r"(need|require|will need).{0,40}(sponsor|visa)", r"\bsponsor", r"^yes") if need_visa else first(r"^no\b|not require|without")
            return yn(need_visa)
        if re.search(r"take over (your|an) existing .{0,20}visa|transfer (your|an) existing (visa|permit)", q):
            return ans("No", 0.9)


        if re.search(r"visa (expiry|expiration|end|issue|valid)|(expiry|expiration|issue) date of (your |the )?(visa|permit)|(permit|brp) (expiry|expiration)", q) and not real:
            return ans("Not applicable - I do not hold a visa.", 0.85)
        if not real and re.search(r"right to work document|(document|documents|evidence) (you hold|of your right to work)|which document .{0,40}right to work", q):
            return ans(f"None. I am a {ME.nationality()} citizen based in {ME.city()} and will need visa sponsorship to work in this country." if need_visa
                       else f"I have the right to work in {ME.country()}.", 0.85)
        if re.search(r"if you (currently )?hold a visa|specify (the )?(visa )?type and expiry|current visa (type|status)", q):
            return ans("N/A", 0.85) if not real else first(r"none|not applicable|n/?a|no visa")
        if re.search(r"(eu|european|uk|us|swiss) (passport|citizen(ship)?)|eu work (permit|visa)|valid work permit|work (visa|permit) for|"
                     r"right to (stay|reside|live|work)|unrestricted right|without (a )?work permit|work authori[sz]ation status|right to work status|immigration status|us tax resident|tax resident", q):
            if re.search(r"tax resident", q):
                return ans("No", 0.9)
            if real and len(real) > 2:
                return first(r"(need|require|will need|requires).{0,40}(sponsor|visa|permit|support)", r"sponsor", r"other|none of the above|not (currently )?authori")
            if not real and re.search(r"status|describe|details|please (specify|provide|explain)", q):
                return ans(f"I am a {ME.nationality()} citizen based in {ME.city()} and will need visa sponsorship to work in this country." if need_visa
                           else f"I have the right to work in {ME.country()}.", 0.85)
            return yn(domestic)
        if re.search(r"(need|require|requires|requiring)s? .{0,50}(visa|work permit|work authori[sz]ation|immigration)|"
                     r"(support|help|assist)\w* (you )?(with|in|to obtain|obtaining) (a |the |your )?(visa|work (permit|authori[sz]ation)|immigration)|"
                     r"visa support|relocation (and|&) visa|require a visa|eligibility .{0,40}dependa?e?nt on a visa", q):
            if not real and re.search(r"details|explain|describe|provide", q):
                return ans("I will need visa sponsorship to work in this country." if need_visa else "N/A", 0.85)
            if real and len(real) > 2:
                return first(r"(need|require).{0,40}(sponsor|visa|support)", r"don.t have|do not have|not (yet )?have", r"\bsponsor") if need_visa else first(r"already have|no\b")
            return yn(need_visa)
        sentence_opts = bool(real) and not all(re.fullmatch(r"(?i)\s*(yes|no)\s*", o) for o in real)
        if real and (len(real) > 2 or sentence_opts) and re.search(r"authori[sz]ed to work|eligible to work|legally (allowed|permitted)|right to work", q):
            o = first(r"(need|require).{0,40}(sponsor|visa)", r"\bsponsor", r"not (currently )?authori") if need_visa else first(r"without sponsorship|^yes")
            if o:
                return o
        # --- security clearance / export control
        if re.search(r"security clearance|sc clearance|\bsc level|dv clearance|clearance level|national security|nato clearance|export control|u\.?s\.? person|itar", q):
            if not real and re.search(r"if yes|indicate|which|level|type", q):
                return ans("No", 0.9) if re.search(r"^do you|^are you", q) else ans("None", 0.9)
            return first(r"^no\b|none|i do not|i don.t|not applicable") if real and len(real) > 2 else ans("No", 0.9)
        # --- notice period / start
        if re.search(r"notice period (is )?(less|shorter|under|within)|less than \d+ days", q):
            return ans("Yes", 0.9)
        if re.search(r"currently serving (your |a )?notice", q):
            return ans("No", 0.9)
        if re.search(r"are you currently (working|employed)( full[- ]time)?\W*$", q):
            return ans("Yes", 0.9)
        if re.search(r"start date month|month (you )?(can|could) start", q) and real:
            import datetime as _dt
            return first(_dt.date.today().strftime("%B"), _dt.date.today().strftime("%b"))
        if re.search(r"notice period|how soon|when can you (start|join)|earliest (possible )?(availability|start)|available to (start|onboard|join)|date .{0,30}(available|onboard|join)|joining", q):
            if real:
                return first(r"immediate|asap|right away|no notice|^0\b|\b0 (days|weeks)", r"less than|under|within|<", r"1 week|one week|7 days|15 days|2 weeks|two weeks", r"1 month|one month|30 days|4 weeks")
            v_ = g("start_date") or g("notice_period")
            if re.match(r"(?i)immediate", v_ or "") and re.search(r"in (weeks|days|months)|number of (weeks|days)|how many (weeks|days)|\((weeks|days)\)", q):
                return ans("0", 0.9)                       # 'Notice period (in weeks)': immediately = 0
            return ans(v_, 0.9)
        # --- experience thresholds
        m = re.search(r"(minimum|at least|more than|over)?\s*(of )?(\d{1,2})\s*\+?\s*(or more |plus )?years?", q)
        if m and re.search(r"^(do|have|are) you|minimum|at least", q) and re.search(
                r"product management|program(me)? management|project management|technical program|tpm\b|professional (work|experience)|work experience|"
                r"experience in (product|program|project)|product manager|program(me)? manager|implementation|delivery", q) and \
                not re.search(r"people management|line[- ]manag|direct reports|managing (a )?team|engineering|machin|cnc|manufactur|mechanical|insurance|banking|derivativ|sales", q):
            yrs = int(re.sub(r"\D", "", g("years_experience")) or 0)
            if yrs:
                return yn(int(m.group(3)) <= yrs)
        if real and re.search(r"how many years|years of (relevant |professional |product |program )?experience|years (have you )?(worked|of experience)", q) \
                and _generic_years_q(q):
            yrs = int(re.sub(r"\D", "", g("years_experience")) or 0)
            o = _range_pick(real, yrs) if yrs else None
            if o:
                return Answer(o, 0.85, "rule")
        if re.search(r"people management|line[- ]manag|direct reports|managed (a )?team", q) and g("people_management"):
            if not real:
                return ans(g("people_management"), 0.85)
            if re.search(r"^(do|have) you", q) and not re.search(r"\d", q):
                return ans("Yes", 0.85)
        # --- languages
        qq = q
        for _src, _dst in ((r"deutsch|allemand|alem[aá]n|tedesco", "german"), (r"englisch|anglais|ingl[eé]s|inglese|engels", "english"),
                           (r"fran[cç]ais|franz[oö]sisch\w*|franc[eé]s|francese|frans", "french"), (r"n[eé]erlandais|nederlands|niederl[aä]ndisch\w*|holand[eé]s", "dutch"),
                           (r"espa[nñ]ol|spanisch\w*|espagnol|spagnolo", "spanish")):
            qq = re.sub(_src, _dst, qq)
        langs = {k.lower(): str(v).lower() for k, v in (P.get("languages") or {}).items()}
        if langs and not re.search(r"programming|query|coding|scripting|sql|python|claude code|employ|worked (for|at)|subsidiar|affiliat", qq) and re.search(r"english|french|german|dutch|spanish|italian|portuguese|polish|swedish|danish|norwegian|finnish|japanese|(spoken|foreign|human) languages?|languages? (you speak|do you speak|skills|proficiency|requirements?)|which languages|fluent in", qq):
            named = [l for l in ("english", "french", "german", "dutch", "spanish", "italian", "portuguese", "polish", "swedish", "danish", "norwegian", "finnish", "japanese") if l in qq]
            fluent = [l for l, v in langs.items() if re.search(r"proficient|fluent|native|c1|c2", v)]
            def level_opt(lv: str):
                if re.search(r"native|mother tongue", lv):
                    return first(r"native|mother tongue|bilingual", r"\bc2\b|proficien|full professional", r"fluent|\bc1\b|advanced")
                if re.search(r"proficient|fluent|c2|c1", lv):          # fluent, but not a native speaker: never pick 'native/bilingual'
                    NAT = re.compile(r"native|mother|bilingual|muttersprach|langue maternelle|lengua materna", re.I)
                    for pat in (r"fluent|\bc1\b|advanced|full professional|courant|verhandlungssicher|flie(ss|ß)end", r"proficien|\bc2\b",
                                r"professional working|business|upper.?intermediate|\bb2\b"):
                        o = next((o for o in real if re.search(pat, o, re.I) and not NAT.search(o)), None)
                        if o:
                            return Answer(o, 0.9, "rule")
                    return None
                return first(r"\ba1\b|beginner|basic|elementary|grundkenntnisse|d[ée]butant|principiante", r"\ba2\b",
                             r"\bbelow\b|or lower|less than|under b|not fluent|non-?fluent|no,? ", r"\bb1\b", r"limited")      # never C1/C2/native/fluent
            if real and re.search(r"level|proficien|how (well|good)|kenntnisse|niveau|nivel|livello|competenz", qq) and len(named) == 1:
                if named[0] not in langs:
                    return first(r"^\s*(none|no knowledge|not at all|no\b|i don.t speak|i do not speak)", r"\bnone\b|no proficiency|cannot") \
                        or level_opt("basic")           # no 'none' option: the lowest level offered, never more
                return level_opt(langs.get(named[0], "none")) or first(r"^none|no knowledge")
            if real and len(named) > 1 and re.search(r"\bboth\b", qq) and not all(l in fluent for l in named):
                o = first(r"only (in )?english|english only|just english")
                return o                              # never pick 'not comfortable in either' when English is true; else leave it
            if real and len(named) > 1 and re.search(r"fluent|speak", qq) and len(real) <= 6:
                hit = [o for o in real if o.lower() in fluent]
                if hit:
                    return Answer(hit[0], 0.85, "rule")
            if real and re.search(r"languages? (you speak|do you speak|spoken)|fluent in (any|which)|speak fluently", qq):
                hit = [o for o in real if any(l in o.lower() for l in fluent)]
                return Answer("||".join(hit), 0.85, "rule") if hit else None
            if named and re.search(r"^(are|do|can) you|comfortable|able to|fluent|proficien|working proficiency|speak", qq):
                if re.search(r"\bboth\b|\band\b", qq) and len(named) > 1:
                    return yn(all(l in fluent for l in named))
                return yn(all(l in fluent for l in named))
            if not real and named:
                return ans("; ".join(f"{l.title()}: {langs.get(l, 'none')}" for l in named), 0.85)
            if not real and re.search(r"languages?", qq):
                return ans(", ".join(f"{l.title()} ({v})" for l, v in langs.items()), 0.85)
        if re.search(r"\b(pmp|prince2|csm|psm|safe|cspo|pmi-acp|itil|aws certified|certification|certified|certificate)\b", q) and re.search(r"^(do|have|are) you|possess|hold", q):
            certs = " ".join(getattr(self.fb, "certs", []) or []).lower() if self.fb else str(P.get("certifications", "")).lower()
            named = re.findall(r"\b(pmp|prince2|csm|psm|safe|cspo|pmi-acp|itil|aws)\b", q)
            has = bool(named) and any(n in certs for n in named)
            if real and len(real) > 2:
                return first(r"^yes") if has else first(r"^no\b|^none|not currently")
            return yn(has)
        # --- referrals / connections / conflicts
        if re.search(r"\brefer(r(ed|al))?\b|connection (at|to|with)|know anyone|anyone (who works|working) (at|for)|friends? (at|who work)|current employee", q):
            if real:
                return first(r"^no\b|^none|don.t know|do not know|not referred|^n/?a")
            return ans("No" if re.search(r"^(do|did|were|are|have) you", q) else "N/A", 0.85)
        if re.search(r"relinquish|renounce|abandoned .{0,20}citizenship|lost (your )?citizenship", q):
            return ans("No", 0.9)
        if re.search(r"non-disclosure|confidentiality agreement", q) and re.search(r"agreement", q):
            return None                               # most employees have an NDA: not a rule's call
        if re.search(r"public official|politically exposed|government official", q):
            return ans("No", 0.9)
        if re.search(r"(currently )?(work|employed) (for|at|with|by) (a |an |one of )?.{0,30}(partner|reseller|customer|competitor|vendor|ecosystem|portfolio)|post-?employment restriction|"
                     r"non-?compete|restrictive covenant|subject to any (employment )?agreements|hiring restrictions", q):
            return ans("No", 0.9)
        if re.search(r"transitioning service member|skillbridge|military spouse", q):
            return ans("No", 0.9)

        if re.search(r"travel", q) and re.search(r"willing|able|comfortable|open|ok|okay|happy|confirm", q):
            return ans("Yes", 0.9)
        if re.search(r"night ?shift|(emea|us|uk|apac|european|american) (shift|hours|time ?zone)|shift (timings|hours)|hours of the position|work in shifts|rotational shift|ready for the night", q) and g("shifts_ok"):
            return ans(g("shifts_ok"), 0.9)
        if real and re.search(r"work(ing)? (arrangement|setup|set-up|model|style)|where .{0,20}(work|based)", q) and P.get("willing_to_relocate", True):
            o = first(r"relocat", r"^in \w+")
            if o:
                return o
        if re.search(r"hybrid|in[- ]office|on[- ]?site|onsite|days? (per|a) week|work(ing)? (arrangement|setup|set-up|model|style)|remote", q) and real and not pick_option(real, "yes"):
            if re.search(r"office|any|hybrid", g("work_mode"), re.I):
                opts = sorted(real, key=lambda o: -max([int(x) for x in re.findall(r"\d", o)] or [0]))
                pref = [o for o in real if re.search(r"on-?site|in (the )?office|office.{0,20}(full|5|every)", o, re.I) and not re.search(r"remote(ly)? (only|full)|fully remote", o, re.I)]
                return Answer((pref or opts)[0], 0.8, "rule")
        if re.search(r"b2b (contract|cooperation)|contractor basis|freelance basis|open to (a )?contract", q) and re.search(r"^(are|do|would|will|can|is)\b", q):
            return ans("Yes", 0.8)
        if re.search(r"contract type|type of contract|employment type", q) and real:
            return first(r"permanent|full[- ]time|\bcdi\b|unbefristet|indefinite")
        # --- confirmations and simple facts
        if re.search(r"have you (added|included) your (full )?(legal )?name", q):
            return ans("Yes", 0.9)
        if re.search(r"contingent (up)?on .{0,40}(background|drug|reference) (check|screen)", q):
            return first(r"^yes|understand|acknowledge|agree") if real else ans("Yes, I understand.", 0.85)
        if re.search(r"are you aware|do you understand|have you (added|reviewed|read)|please (review|confirm)|before submitting|i confirm|can you confirm", q) \
                and not re.search(r"degree|years|experience|certif|qualif|right to work|status|eligib|authori|licen[cs]e|clearance", q):
            return ans("Yes", 0.85)
        if re.search(r"preferred (first )?name|name you (go by|prefer)|pr[ée]nom (pr[ée]f[ée]r[ée]|d.usage)|chosen name|nickname", q):
            return ans(g("first_name"), 0.9)
        if re.search(r"reason for (job |the )?change|why (are you )?(changing|switching|leaving)", q):
            return ans(g("why_abroad"), 0.85)
        if re.search(r"holding (an? )?offers?|offer in hand|other offers?|competing offers?", q):
            return ans("None", 0.85) if not real else first(r"^no\b|^none")
        if re.search(r"highest (level of )?(education|degree|qualification)|education level|^degree\b|level of education|academic qualification", q):
            if real:
                return first(r"\bmba\b", r"master|post-?grad|\bmsc\b|\bma\b|graduate degree", r"bachelor")
            return ans(g("highest_education"), 0.85)
        if re.search(r"recording|note-?tak|notetaker|metaview|transcri|ai (interview )?assistant", q) and P.get("consent_all"):
            return first(r"^yes|consent|agree|accept|i understand|acknowledge") if real else ans("Yes", 0.85)
        if re.search(r"(lgbt|queer)", q) and str((P.get("eeo") or {}).get("orientation", "")).lower().startswith("hetero"):
            return first(r"^no\b") or ans("No", 0.85)
        if re.search(r"health condition|long[- ]term (health|condition)|impairment", q) and str((P.get("eeo") or {}).get("disability", "")).lower().startswith("no"):
            return first(r"^no\b|i do not|i don.t") or ans("No", 0.85)
        if re.search(r"neurodiver|under-?represented|socio-?economic|first generation|caring responsibilit", q) and real:
            return first(r"prefer not|decline|rather not|do not wish|don.t wish")

        if re.search(r"ctc|lpa|lakhs?|inr", q) and not re.search(r"current|present|last drawn", q) and (domestic or re.search(r"inr|lakh|lpa", q)):
            lpa = int(P.get("expected_ctc_india_lpa") or 0)
            if lpa:
                if real:
                    o = _range_pick(real, lpa)
                    if o:
                        return Answer(o, 0.85, "rule")
                if re.search(r"lakh|lpa", q):
                    return ans(str(lpa), 0.85)
                if re.search(r"\binr\b|rupee", q):
                    return ans(f"{lpa * 100000}", 0.85)
                return ans(f"{lpa} LPA", 0.85)
        # --- conditional follow-ups that only apply after a 'yes' we did not give
        if not real and re.search(r"^(if ['\"“‘]?(yes|so|other|applicable)['\"”’]?|if you (answered|selected|chose|have|do|were|are|have been) |please (specify|explain|state) if)", q):
            return ans("N/A", 0.8)
        return None

    # ---------------------------------------------------------------------------------------------- work authorisation
    _OTHER_PLACES = re.compile(r"\b(united states|u\.s\.a?|usa|america|united kingdom|\buk\b|britain|england|ireland|germany|netherlands|holland|"
                               r"sweden|denmark|norway|finland|switzerland|austria|belgium|luxembourg|france|spain|portugal|italy|poland|"
                               r"canada|australia|new zealand|singapore|japan|uae|united arab emirates|dubai|abu dhabi|eu|eea|european|"
                               r"schengen|cuba|iran|north korea|syria|russia|belarus|china|h-?1b|us employer|u\.s\. employer)\b", re.I)

    def _work_auth(self, q: str, options: list[str], yn_) -> "Answer | None":
        ""
        if not options and re.search(r"right to work document|(document|documents|evidence) (you hold|of your right to work)|which document .{0,40}right to work", q) \
                and (getattr(self, "job_country", "") or "").upper() != ME.cc() and not ME.home_rx().search(q) \
                and self.profile.get("needs_sponsorship", True):
            return Answer(f"None. I am a {ME.nationality()} citizen based in {ME.city()} and will need visa sponsorship to work in this country.", 0.9, "rule")
        if re.search(r"refus|denied|deport|overst|passport|third.country|sanction|export|deemed|itar|security clearance|clearance|"
                     r"relocat|willing|open to|interview|experience (with|in)|worked (with|on)|product|process|verification of|form i-?9", q):
            return None                                  # other rules (visa history, passport, relocation, export control...)
        if not options and re.search(r"(list|which|name).{0,30}(countries|country).{0,40}(citizen|national)", q) and not re.search(r"permanent resident", q):
            return Answer(ME.citizenship(), 0.95, "rule") if ME.citizenship() else None
        if not options and re.search(r"(list|any|additional|other).{0,40}(countr\w+).{0,40}permanent resident|permanent resident.{0,40}(any|other|additional) countr", q):
            return Answer("None", 0.95, "rule")

        if not options and re.search(r"visa (expiry|expiration|end|issue|valid)|(expiry|expiration|issue) date of (your |the )?(visa|permit)|(permit|brp) (expiry|expiration)", q):
            return Answer("Not applicable - I do not hold a visa.", 0.9, "rule")

        if not re.search(r"sponsor|visa|work permit|permit to work|residence permit|blue card|rights? to work|right to (stay|reside|live)|authori[sz]|eligib|legally|legal authority|"
                         r"citizen|permanent resident|green card|nationality|lawful|immigration status|work status", q):
            return None

        # visa sponsorship.' got Yes): the question is the part up to its question mark; a note after it is not part of what is asked
        head = q.split("?")[0]
        if "?" in q and re.search(r"sponsor|visa|permit|rights? to work|authori[sz]|eligib|legal|citizen", head):
            q = head
        mentions_india = bool(ME.home_rx().search(q))
        other = next((m_ for m_ in self._OTHER_PLACES.finditer(q) if not ME.home_rx().search(m_.group(0))), None)
        auth_cc = {k for k, v in COUNTRY_NAMES.items() if v.lower() in [str(a).lower() for a in (self.profile.get("authorized_countries") or [])]} | {ME.cc()}
        jc = (getattr(self, "job_country", "") or "").upper()
        # where is the question about? a named place wins; otherwise the job's country (unknown counts as abroad)
        domestic = mentions_india and not other if (mentions_india or other) else jc in auth_cc
        place = (other.group(0) if other else (ME.country() if mentions_india else COUNTRY_NAMES.get(jc, "this country")))
        place = {"us": "the US", "u.s.": "the US", "usa": "the US", "uk": "the UK", "eu": "the EU", "eea": "the EEA"}.get(place.lower(), place)
        negated = re.search(r"without\b.{0,40}?\b(sponsor\w*|a visa|visa|permit)|"
                            r"no (visa )?sponsorship (is )?(needed|required)|(do|does|will|would) not (\w+ ){0,6}?(need|require)|don.t (need|require)|"
                            r"not (need|requir)\w* .{0,40}(sponsor|visa|permit)|no (need|requirement) (for|of) .{0,30}(sponsor|visa|permit)", q)
        needs_q = re.search(r"sponsor|petition|h-?1b|(need|require|requiring)s? (a |an )?(\w+ ){0,3}?(visa|permit)\b|"
                            r"(need|require|requiring)s? .{0,30}(support|assistance|help) .{0,40}(work authori[sz]ation|visa|permit|immigration|right to work)|"
                            r"(need|require|requiring)s? .{0,20}(work |employment )?authori[sz]ation|(need|require)s? .{0,15}immigration", q) and not negated
        text_q = not options and re.search(r"describe|explain|what is your|what.s your|current (visa|immigration|work)|status|which|type of|details|"
                                           r"what (kind of |type of )?(sponsorship|visa|permit|support)", q)

        if not options and re.search(r"(in )?(what|which) countr(y|ies)", q) and re.search(r"right to work|authori[sz]|eligible|permitted", q):
            return Answer(", ".join(str(a) for a in (self.profile.get("authorized_countries") or [])) or ME.country(), 0.95, "rule")
        if not options and re.search(r"(which|what|identify|name|list|state).{0,40}country (of|for) (citizenship|nationality|residen)|"
                                     r"countr(y|ies) of (citizenship|permanent residen)", q):
            return Answer(f"{ME.citizenship()}|{ME.nationality()}|Other", 0.95, "rule")
        if not options and re.search(r"nationality|country of citizenship|citizenship\??\s*\*?$", q) and not re.search(r"\bare you\b|\bone of\b", q):
            return Answer(f"{ME.nationality()}|{ME.citizenship()}|Other", 0.95, "rule")
        # free text: one honest sentence
        if text_q:
            if domestic:
                return Answer(f"I am a {ME.nationality()} citizen with full right to work in {ME.country()}; no sponsorship needed.", 0.95, "rule")
            return Answer(f"I am a {ME.nationality()} citizen based in {ME.city()} and currently hold no visa for {place}; I would need employer visa "
                          f"sponsorship (a work permit) to work there.", 0.95, "rule")

        # nationality / citizenship picked from a list of countries or nationalities
        if options and re.search(r"nationality|citizenship|country of (citizenship|birth)|which countr", q) and not re.search(r"\b(are|is) (you|your)\b.{0,40}(one of|a citizen of)", q):
            o = next((o for o in options if ME.home_rx().search(o)), None)
            if o:
                return Answer(o, 0.95, "rule")
        # choice lists that describe a status ("I require visa sponsorship" / "I have the right to work")
        if options and not all(re.fullmatch(r"(?i)\s*(yes|no|y|n)\s*", o or "") for o in options):

            claims = re.compile(r"(?i)\b(u\.?s\.? citizen|us citizen|citizen of the|permanent resident|green card|\bead\b|any u\.?s\.? employer|"
                                r"eu citizen|uk citizen|british citizen|settled status|indefinite leave)")
            options = [o for o in options if not claims.search(o)] or options
            if not domestic and re.search(r"^\W*(are you|do you (currently |now )?(have|hold|possess)|have you got|is your|would you (have|be))\b.{0,60}(authori[sz]|eligible|right to work|permitted|legally|work permit|visa)", q) \
                    and not re.search(r"(require|need)s? .{0,40}(sponsor|visa|permit)", q.split(" or ")[0]):
                o = next((o for o in options if re.fullmatch(r"(?i)\s*no\.?\s*", o)), None) or \
                    next((o for o in options if re.match(r"(?i)\s*no\b", o) and not claims.search(o)), None)
                if o:
                    return Answer(o, 0.95, "rule")
            if domestic:
                o = next((o for o in options if re.search(r"(?i)(citizen|right to work|authori[sz]ed|no sponsorship|do not (need|require)|don.t (need|require)|not required)", o)
                          and not re.search(r"(?i)\b(require|need)s? (visa |a )?(sponsor|visa)", o)), None)
            elif needs_q:


                o = next((o for o in options if re.search(r"(?i)^\s*yes\b|(require|need|will need).{0,30}(sponsor|visa|permit)|sponsorship required", o)
                          and not re.search(r"(?i)\bwithout\b|^\s*no\b|(do|does) not (require|need)|don.t (require|need)", o)), None)
            else:


                holds_visa = re.compile(r"(?i)^\s*visa,? but\b|current visa|my (current )?visa|(hold|have) a (valid )?visa|visa (is )?tied|transfer required")
                o = next((o for o in options if re.search(r"(?i)\bnot (currently )?(authori[sz]ed|eligible|permitted|entitled)|(would|will) (require|need) a new visa|"
                                                          r"(do not|don.t) (currently )?(have|hold) (the |a )?(right|permit|visa|work authori)", o)
                          and not holds_visa.search(o)), None)
                if o is None:
                    o = next((o for o in options if re.search(r"(?i)(require|need|will need).{0,30}(sponsor|visa|permit)|sponsorship required|not (currently )?(authori[sz]ed|eligible)|"
                                                          r"no(,| -)? i (do not|don.t) have|i do not have (the |a )?(right|permit|visa)|^\s*none\b|^\s*no\b", o)
                              and not holds_visa.search(o)), None) or \
                        next((o for o in options if re.search(r"(?i)(require|need|will need).{0,30}(sponsor|visa|permit)|sponsorship (or \w+ )?required", o)), None)
                if o is None and re.search(r"citizen|nationality|permanent resident", q):
                    o = next((o for o in options if re.search(r"(?i)\b(no|none|other|non-|not a)\b", o)), None)
            return Answer(o, 0.95, "rule") if o else None

        # yes / no
        if needs_q:
            return yn_(not domestic)
        if negated:
            return yn_(domestic)
        if re.search(r"citizen|permanent resident|green card|nationality|lawful permanent", q):
            return yn_(domestic and mentions_india or (domestic and not other and jc == ME.cc()))
        # right to work / authorised / eligible / hold a visa or permit for the place
        return yn_(domestic)

    def _legal_facts(self, q: str, options: list[str]) -> Answer | None:
        ""
        auth = [c.lower() for c in (self.profile.get("authorized_countries") or [])]
        if not ME.country() or ME.country().lower() not in auth:
            return None


        if re.search(r"sponsor|visa|work permit", q) and re.search(r"(where|in which) you (currently )?(reside|live|are (currently )?based)|"
                                                                    r"currently (reside|live|based)|(remain|stay) in your current (location|country)|"
                                                                    r"your (current )?country of residence", q) \
                and not re.search(r"(where|in which) (the|this) (job|role|position)|country (where|in which) (the|this) (job|role|position)", q):
            if options:
                o = next((o for o in options if re.match(r"(?i)\s*(no|non|nein|nee|nej)\b", o)), None)
                return Answer(o, 0.95, "rule") if o else None
            return Answer("No", 0.95, "rule")
        P = self.profile
        g = lambda k: str(P.get(k) or "").strip()  # noqa: E731

        def yn_(val: bool):
            if options:
                o = next((o for o in options if re.match(r"(?i)\s*(yes|y)\b" if val else r"(?i)\s*(no|n)\b", o)), None)
                return Answer(o, 0.9, "rule") if o else None
            return Answer("Yes" if val else "No", 0.9, "rule")
        wa = self._work_auth(q, options, yn_)
        if wa is not None:
            return wa

        if g("passport") and re.search(r"(valid|current|hold an?|have an?) (\w+ )?passport|passport (holder|valid)", q) \
                and not re.search(r"(eu|european|uk|british|us|u\.s\.|american|swiss|canadian|australian) passport", q):
            return yn_(g("passport").lower().startswith("y"))
        if g("visa_refused") and re.search(r"(refused|denied|rejected|declined|cancell?ed) .{0,40}(visa|immigration|entry|permit)|visa (refusal|denial)|"
                                          r"deported|removed from (the|a|any) country|overst(ay|ayed) .{0,20}visa|overstayed|immigration (violation|offen[cs]e)", q):
            return yn_(g("visa_refused").lower().startswith("y"))
        if g("driving_licence") and re.search(r"driv(ing|er.?s) licen[cs]e|driver licen[cs]e|licen[cs]e to drive", q):
            has = g("driving_licence").lower().startswith("y")
            if re.search(r"\b(uk|british|eu|european|us|u\.s\.|american|australian|canadian|german|dutch|irish|swiss|danish|swedish|norwegian|"
                         r"finnish|french|spanish|italian|singapore|new zealand|full|clean|local|class [a-z])\b.{0,15}(driv|licen)", q):
                has = False
            return yn_(has) if options or re.search(r"^(do|have|are|can) ", q) else Answer(g("driving_licence"), 0.9, "rule")
        if g("date_of_birth") and re.search(r"date of birth|birth ?date|\bd\.?o\.?b\b|geburtsdatum|date de naissance|fecha de nacimiento|geboortedatum", q):
            return Answer(g("date_of_birth"), 0.95, "rule")              # ISO; the form filler writes it in the box's own format
        if re.search(r"verification of .{0,40}(identity|authori[sz]ation)|form i-?9|employment eligibility verification", q) and g("us_i9_verification") \
                and (re.search(r"united states|\bu\.?s\.?\b|\bi-?9\b|\busa\b", q) or getattr(self, "job_country", "") == "US"):
            return yn_(g("us_i9_verification").lower().startswith("y"))
        if g("work_from") and re.search(r"where (would|do) you (like|prefer|want|plan) to (work|be based)|preferred (work )?location|which office would you prefer|"
                                         r"^\W*(work )?location preference|^\W*(first |1st )?(office |work )?location (choice|preference)|"
                                         r"where would you be (working|based)|preferred (main |primary )?(work |office )?location", q):
            loc = (getattr(self, "job_location", "") or "").strip()
            if options:
                cities = [c.strip().lower() for c in re.split(r"[,;/|]", loc) if len(c.strip()) > 2]


                home = next((o for o in options if ME.home_rx().search(o)), None)
                if home:
                    return Answer(home, 0.9, "rule")
                for cname in PRIORITY_COUNTRY_NAMES:
                    o = next((o for o in options if re.search(r"(?i)\b" + cname + r"\b", o)), None)
                    if o:
                        return Answer(o, 0.85, "rule")
                o = next((o for o in options if any(c in o.lower() for c in cities)), None) or \
                    next((o for o in options if re.search(r"(?i)relocat|office|on-?site|hybrid", o) and not re.search(r"(?i)\bremote\b", o)), None)
                return Answer(o, 0.85, "rule") if o else None
            return Answer(f"In the {loc.split(';')[0].strip()} office (relocating from {ME.city()})" if loc and "remote" not in loc.lower()
                          else f"From your office, relocating from {ME.city()}", 0.85, "rule")
        if re.search(r"education (history|background|details)|list your (education|degrees)|academic (background|history|qualifications)", q) and not options:
            out = []
            for ed in (P.get("education") or {}, P.get("education_bachelor") or {}):
                if ed.get("school"):
                    yrs = "-".join(x[:4] for x in (str(ed.get("start", "")), str(ed.get("end", ""))) if x)
                    out.append(f"{ed.get('degree', '')}, {ed.get('discipline', '')} - {ed['school']}" + (f" ({yrs})" if yrs else ""))
            if out:
                return Answer("; ".join(out), 0.95, "rule")

        if re.search(r"(u\.?s\.?|united states|american|us) state|canadian province|state or (canadian )?province|province or territory|"
                     r"which state (do|are) you (live|reside|located)|state of residence", q) and not (ME.home_rx().search(q) and ME.cc() not in ("US", "CA")):
            if options:
                o = next((o for o in options if re.search(r"(?i)\b(other|outside|international|non-?u\.?s|not (in|applicable|located)|none|n/?a|"
                                                          r"rest of (the )?world|i (do not|don.t) (live|reside))\b", o)), None)
                return Answer(o, 0.9, "rule") if o else Answer("", 0.0, "pending", True)   # only states listed: no truthful choice
            # a text box gets the first wording; a dropdown whose list wasn't readable tries each in turn
            if ME.cc() in ("US", "CA") and ME.state():
                return Answer(ME.state(), 0.9, "rule")
            return Answer(f"Not applicable - I live in {ME.location()}|Other|Outside the US and Canada|Not applicable|N/A|None|International", 0.9, "rule")
        home = bool(self.job_country) and self.job_country == (self.profile.get("home_country") or ME.cc())
        yn = lambda v: Answer(pick_option(options, "Yes" if v else "No") or ("Yes" if v else "No"), 0.9, "rule") \
            if (not options or pick_option(options, "Yes" if v else "No")) else None  # noqa: E731
        if re.search(r"(cuba|iran|north korea|dprk|syria|belarus|burma|afghanistan).{0,200}(cuba|iran|north korea|syria|russia|belarus|venezuela|burma|myanmar)|"
                     r"(citizen|located|resid).{0,60}any of the following countries", q) or \
                (len(options) > 5 and any(re.fullmatch(r"\s*no\s*", o, re.I) for o in options) and any(re.search(r"iran|cuba|syria", o, re.I) for o in options)):
            no = next((o for o in options if re.match(r"\s*(no|none)\b", o, re.I)), None)
            if no or not options:
                return Answer(no or "No", 0.9, "rule")
        if not options or all(len(o) < 40 for o in options):
            if re.search(r"(cuba|iran|north korea|dprk|syria|crimea|russia|belarus|venezuela|sudan|burma|myanmar)", q):
                no = next((o for o in options if re.match(r"\s*(no|none)\b", o, re.I)), None)
                return Answer(no, 0.9, "rule") if no else (yn(False) if not options or len(options) <= 3 else None)
            if re.search(r"third[- ]country national", q):
                return yn(not home)
            if re.search(r"(u\.?s\.?|united states|uk|british|eu|european|canadian|australian|singapore|swiss) (citizen|national|lawful permanent|permanent resident|passport)|"
                         r"citizen(ship)? or (lawful )?permanent resident|green card|requires .{0,30}citizenship", q):
                return yn(False)
            if re.search(r"(in )?(what|which) countr(y|ies)", q) and re.search(r"right to work|authori[sz]|eligible to work|permitted to work", q):
                return Answer(ME.country(), 0.9, "rule") if not options and ME.country() else None
            if re.search(r"sponsor|\bvisa\b|petition", q):
                return None          # "...require sponsorship ... to maintain authorization to work in X": the sponsorship rule answers (Yes)
            if re.search(r"(unrestricted|legal|current(ly)?|valid) .{0,30}(work authori[sz]ation|right to work|authori[sz]ation to work)|"
                         r"(right|authori[sz]ed|authori[sz]ation|permitted|eligible) to work in|verification of .{0,40}authori[sz]ation to work", q):
                if ME.country_names() and re.search(r"(?i)\b(" + "|".join(re.escape(x) for x in ME.country_names()) + r")\b", q):
                    return yn(True)
                return yn(home)
        return None


    def _profile_rules(self, q, real, job_title, ans, first, yn, domestic):
        ""
        P = self.profile
        g = lambda k: str(P.get(k) or "").strip()  # noqa: E731
        types = [t.lower() for t in (P.get("product_types") or [])]
        closed_q = bool(re.match(r"\W*(\d+\.\s*)?(do|does|did|have|has|are|is|can|could|would|will)\b", q)) and len(q) <= 160 and \
            not re.search(r"\b(if (yes|so)|please (describe|explain|specify|provide|share|list)|in what (capacity|way)|which|how|what)\b", q)

        # questions and Yes/No lists in French, German, Dutch, Spanish, Italian and Swedish count too
        closed_q = closed_q or (bool(re.match(r"\W*(avez|êtes|etes|as|es|haben|hast|sind|bist|heb|hebt|ben|bent|tiene|tienes|has|hai|ha|har|är|er)[- ](vous|sie|du|je|u|usted|tu|lei|ni|du)\b", q))
                                and len(q) <= 160)
        yesno = (real and all(re.fullmatch(r"(?i)\s*(yes|no|oui|non|ja|nein|nee|s[ií]|nej|nei)\b.*", o) and len(o) < 40 for o in real)) or (not real and closed_q)

        def strongest(*must):
            ""
            pool = [o for o in real if not re.search(r"\b(none|no |never|not |don.t|prefer not|beginner|basic|limited|rarely|little)\b", " " + o.lower() + " ")]
            for pat in must:
                hit = [o for o in pool if re.search(pat, o, re.I)]
                if hit:
                    return Answer(hit[0], 0.85, "rule")
            return None


        if self.fb and yesno and closed_q and re.search(r"(experience|proficien\w*|familiar\w*|comfortable|skilled|worked) .{0,40}(with|in|using|on)\b|\bused\b|"
                                                       r"utilis[ée]|gebruikt|verwendet|genutzt|benutzt|usado|utilizzato|anv[äa]nt|erfahrung mit|ervaring met|exp[ée]rience (avec|sur)", q) and \
                not re.search(r"mainly|primarily|or (more|mostly)|focused on|as an? \w+", q):
            mine = {v.lower() for v in self.fb.skills.values()}
            vocab = mine | COMMON_TOOLS
            named = {t for t in vocab if len(t) > 2 and re.search(r"(?<![\w])" + re.escape(t) + r"(?![\w])", q)}
            have = {t for t in named if t in mine}
            if have and 2 * len(have) >= len(named):
                return yn(True)


        if real and len(real) >= 3 and re.search(r"experience|erfahrung|exp[ée]rience|ervaring", q) and _generic_years_q(q) \
                and all(re.search(r"\d", o) for o in real) and sum(bool(re.search(r"(?i)year|yr|jahr|ans?\b|år|jaar", o)) for o in real) >= len(real) - 1:
            try:
                yrs = float(re.sub(r"[^\d.]", "", str(P.get("years_experience") or "")) or "nan")
            except ValueError:
                yrs = float("nan")
            if yrs == yrs:
                for o in real:
                    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", o)]
                    ol = o.lower()
                    if re.search(r"less than|under|fewer than|<", ol) and len(nums) == 1:
                        lo, hi = 0.0, nums[0]
                    elif re.search(r"more than|over|above|\+|or more|>", ol) and len(nums) == 1:
                        lo, hi = nums[0] + (0 if re.search(r"\+|or more", ol) else 1e-9), 1e9
                    elif len(nums) >= 2:
                        lo, hi = nums[0], nums[1] + (0 if re.search(r"less than|to under|<", ol) else 1)
                    elif len(nums) == 1:
                        lo, hi = nums[0], nums[0] + 1
                    else:
                        continue
                    if lo <= yrs < hi:
                        return Answer(o, 0.9, "rule")


        m_fd = re.search(r"degree (?:or equivalent )?in (?:a |an )?([^?]{3,140})", q)
        if yesno and m_fd and re.search(r"bachelor|undergrad|degree", q) and not re.search(r"^(related|relevant|any|similar|equivalent)\b", m_fd.group(1).strip()):
            fld = m_fd.group(1)
            _b = P.get("education_bachelor") or {}
            _m = P.get("education") or {}
            terms = lambda ed: {w for w in re.findall(r"[a-z]+", f"{ed.get('degree', '')} {ed.get('discipline', '')}".lower()) if len(w) > 3} | (
                {"engineering", "technical", "technology", "software", "stem", "computing"} if re.search(r"engineer|computer", f"{ed.get('degree', '')} {ed.get('discipline', '')}", re.I) else set()) | (
                {"business", "management", "administration", "mba"} if re.search(r"business|management|mba", f"{ed.get('degree', '')} {ed.get('discipline', '')}", re.I) else set())
            mine_t = terms(_b) if re.search(r"bachelor|undergrad", q) else terms(_b) | terms(_m)
            mine_t -= {"bachelor", "master", "degree", "science", "engineering"} - ({"engineering"} if re.search(r"engineer", str(_b), re.I) else set())
            if mine_t & set(re.findall(r"[a-z]+", fld.lower())) or (re.search(r"\bit\b|information technology", fld) and "computer" in mine_t):
                return yn(True)
            if not re.search(r"\bor (equivalent|related|relevant) (experience|work)", q):
                return yn(False)
        _bach = self.profile.get("education_bachelor") or {}
        if yesno and re.search(r"engineer|computer|science|technolog|math|physics|statistic|\bb\.?\s?(e|tech|sc)\b", f"{_bach.get('degree', '')} {_bach.get('discipline', '')}", re.I) and re.search(r"(do|does) you (hold|have|possess) (a |an )?(stem|technical|engineering|computer science|cs|bachelor.?s|undergraduate|university)\b.{0,60}degree|"
                               r"(stem|technical|engineering|computer science) (degree|background)", q) \
                and not re.search(r"\b(phd|doctora|master.?s|msc|m\.s\.|mba)\b.{0,30}(computer|engineering|stem|technical)|(math|physics|statistics|economics) degree\b", q):
            return yn("Yes", 0.9)


        if self.fb and real and len(real) >= 2 and re.search(r"(which|what) .{0,80}(have you|do you|are you).{0,40}(worked|used|use|experience|familiar|proficient|knowledge)|"
                                                          r"select all that apply|all that apply|tick all", q):
            mine = {v.lower() for v in self.fb.skills.values()}
            picks = [o for o in real if o.strip().lower() in mine]
            if picks:
                return Answer("||".join(picks), 0.9, "rule")
        langs = {k.lower(): str(v).lower() for k, v in (P.get("languages") or {}).items()}
        lang_opts = [o for o in real if re.fullmatch(r"\s*(english|french|german|dutch|spanish|italian|portuguese|polish|swedish|danish|norwegian|finnish|japanese|arabic|mandarin|cantonese|hindi|russian|turkish|both|all of the above|bahasa indonesia|[a-z]+( \([a-z]+\))?)\s*", o.lower())]
        if langs and real and len(lang_opts) == len(real) and re.search(r"fluen|speak|language|lenguage|idioma|sprachen", q):
            fluent = [l for l, v in langs.items() if re.search(r"proficient|fluent|native|c1|c2", v)]
            hit = [o for o in real if o.strip().lower() in fluent]
            if hit:
                return Answer("||".join(hit) if re.search(r"all that apply|select all|languages", q) else hit[0], 0.9, "rule")
        yrs = int(re.sub(r"\D", "", g("years_experience")) or 0)

        m0 = re.search(r"(\d{1,2})\s*\+?\s*(or (more|greater)|plus)?\s*years?", q)
        if yrs and m0 and yesno and int(m0.group(1)) > yrs:
            return yn(False)

        m = re.search(r"(\d{1,2})\s*\+?\s*(or (more|greater)|plus)?\s*years?", q)
        if yrs and m and yesno and re.search(r"experience", q) and _generic_years_q(re.sub(r"\d{1,2}\s*\+?\s*(or (more|greater)|plus)?\s*years?( of)?", " ", q)) and not re.search(
                r"engineer|coding|software develop|mechanic|manufactur|insurance|clinical|legal|sales|line[- ]manag|people manag|direct reports|"
                r"consult|banking|derivativ|hardware|semiconductor|automotive|aerospace|defen[cs]e|healthcare|medical|pharma|telecom|gaming|game", q):
            return yn(int(m.group(1)) <= yrs)
        if yrs and not real and re.search(r"how (long|many years) have you (worked|been)|years of (relevant |professional |product |program )?experience do you have|total (years of )?experience", q) \
                and (_generic_years_q(q) or not re.search(r"experience", q) and not re.search(r"\b(with|using|in) ", q)):
            return ans(f"{yrs} years", 0.85)
        if yesno and len(q) <= 90 and re.search(r"experience (in|with|as) (a )?(product management|product manager|program(me)? management|technical program|product owner)|"
                               r"(product|program(me)?) management experience", q) and not re.search(r"\d|within|in close support|security|clinical|construction", q):
            return yn(True)
        if yesno and re.search(r"manag\w* (a |your )?(team|people)|people manag|line[- ]manag|direct reports|led a team", q) and g("people_management") and not re.search(r"\d", q):
            return yn(True)
        if yesno and re.search(r"based (out of|in)|live (in|near)|located in", q) and ME.home_rx().search(q):
            return yn(True)
        if not real and g("ai_usage") and re.search(r"(how|where) (are|do) you (currently )?(use|using) ai|use of ai|ai tools (do|in)|how .{0,20}ai .{0,20}(day|work|job)", q):
            return ans(g("ai_usage"), 0.85)
        # job requirements: we only apply where the AI fit check found a close match (>= 7) with no must-have gaps


        if re.search(r"(minimum|required|basic) (qualification|requirement)s? for (the )?(number of )?years|meet the (minimum )?(number of )?years of", q):
            import html as _html
            d = _html.unescape(self.job_desc or "")
            mq = re.search(r"(?is)(minimum|basic|required) (qualifications|requirements)(.*?)(preferred|nice to have|bonus|$)", d)
            nums = [int(x) for x in re.findall(r"(\d{1,2})\s*(?:\+|or more|plus)?\s*years", mq.group(3) if mq else d, re.I)]
            yrs = int(re.sub(r"\D", "", g("years_experience")) or 0)
            if nums and yrs:
                return yn(yrs >= nums[0])
            return None
        if re.search(r"(meet|satisfy|fulfil+)\w* (all )?(of )?(the )?(basic|minimum|required) qualifications?\b", q):
            return yn(True)
        if re.search(r"(meet|satisfy|fulfil+)\w* (all )?(of )?(the )?preferred qualifications", q):
            return yn(float(getattr(self, "job_fit", 0) or 0) >= 8)
        if re.search(r"(role|job|position) in a different (country|location)|different country (than|from) your current", q):
            return yn(not domestic)
        # working with engineering / cross-functional
        if len(q) <= 120 and re.search(r"(partner|work|collaborat)\w* (closely |directly )?(with|alongside) (software |data |technical )?(engineer|engineering|developers|dev teams|tech teams|data scien)|cross[- ]functional (team|collab|partner|stakeholder)", q):
            return yn(True) if yesno else None if not real else strongest(r"extensive|daily|closely|led|owned|always|frequent", r".")

        if g("ai_product_level") and re.search(r"\b(ai|llm|llms|gen ?ai|generative|machine learning|ml|agents?|agentic)\b", q) and len(q) <= 140 and \
                re.search(r"\b(products?|features?)\b", q) and not re.search(r"research|train(ed|ing) (models|llms)|phd|publication|architecture|infrastructure|platform engineering|developer experience", q):
            return yn(True) if yesno else None if not real else strongest(r"owned|end[- ]to[- ]end|launched|shipped|built", r"regular|managing|\bled\b", r"hands[- ]on|significant|extensive")

        if re.search(r"0[- ]?to[- ]?1|zero[- ]to[- ]one|from scratch|from the ground up|greenfield|new product (from|launch)|built .{0,20}new product", q) and \
                re.search(r"\bproducts?\b|features?|platforms?", q) and not re.search(r"security|compliance|audit|hardware|factory|sales", q):
            return yn(True) if yesno else None if not real else strongest(r"led|owned|launched|built .{0,30}(from scratch|0)", r"significant|extensive|multiple")

        if g("sql_level") and not real and re.search(r"query languages?|\bsql\b", q) and re.search(r"specify|which|if yes", q):
            return ans(f"Yes: SQL ({g('sql_level').lower()}).", 0.85)


        _named = set(re.findall(r"\b(vba|excel|pivot|vlookup|macros?|python|\br\b|sas|spss|power ?bi|looker|dax|scala|spark|java)\b", q))
        _his = (" ".join(str(x) for x in (P.get("analytics_tools") or [])) + " " + " ".join(str(x) for x in (P.get("stated_tools") or {})) + " " +
                " ".join(str(v) for v in ((getattr(self.fb, "skills", {}) or {}).values() if self.fb else []))).lower()
        _unstated = [t for t in _named if t.replace(" ", "") not in _his.replace(" ", "")]
        if g("sql_level") and not _unstated and re.search(r"\bsql\b|query (data|databases|languages?)|data and sql|querying", q) and not re.search(r"how many years|years of|how long", q):
            if yesno:
                return yn(True)
            lv = g("sql_level").lower()
            return strongest(rf"\b{lv}\b", r"write .{0,30}(own|complex)|independent|comfortable writing|advanced", r"proficient") or (None if real else ans(g("sql_level"), 0.9))


        # with a <company> employee?' -> No (profile employee_relationships)
        if g("employee_relationships") and re.search(r"(close|intimate|personal|family|romantic) (or \w+ )?(personal )?relationships?|shared financial interests?", q) \
                and re.search(r"employee|associate|work(s|ing)? (for|at)|staff|member of", q):
            return yn(not str(g("employee_relationships")).lower().startswith("no"))


        # {company: [industry words]}) answer 'experience in <domain>' lists and yes/no questions; a domain none of them is in stays No
        ind = {str(k): [str(x).lower() for x in (v or [])] for k, v in (self.profile.get("employer_industries") or {}).items()} if isinstance(self.profile.get("employer_industries"), dict) else {}
        if ind and re.search(r"(experience|worked|background) (in|with|within) (the )?.{0,60}(domain|industry|sector)|which (domain|industr|sector)", q):
            mine = sorted({w for v in ind.values() for w in v})
            if real and not yesno:
                hit = [o for o in real if any(re.search(r"(?i)\b" + re.escape(w), o) for w in mine)]
                if hit:
                    return Answer(hit[0], 0.85, "rule")
            elif yesno:
                asked = re.findall(r"\b(banking|bank|financial services|finance|fintech|capital markets?|payments?|e-?commerce|retail|media|"
                                   r"market research|advertising|insurance|healthcare|telecom\w*|automotive|gaming|logistics)\b", q)
                if asked:
                    return yn(any(any(a.rstrip("s") in w or w in a for w in mine) for a in asked))
        if g("tech_fluency") and re.search(r"technical (fluency|depth|background|skills?|acumen)|how technical|technical are you", q):
            return strongest(r"cod(e|ing)|engineer|ship|build|technical", r"comfortable") if real else ans(g("tech_fluency"), 0.85)
        if re.search(r"prototype|prototyping", q) and g("ai_usage") and "prototyp" in g("ai_usage").lower():
            return yn(True) if yesno else None if not real else strongest(r"regularly|often|frequently|weekly|most", r"sometimes|occasionally")

        if g("third_party_apis").lower().startswith("y") and re.search(r"third[- ]party (apis?|integrations?)|integrat\w* (with )?(external |third[- ]party )?apis?|api integrations?", q):
            return yn(True) if yesno else None if not real else strongest(r"integrat|built|owned|led", r".")

        if re.search(r"international|global|multi[- ]country|multiple (markets|countries|regions)", q) and re.search(r"launch|rollout|roll[- ]out", q) and yesno:
            return yn(True)

        if types and re.search(r"\b(b2b|b2c|saas|enterprise|consumer|platform|payments?|fintech|marketplace|internal tools?|data products?)\b", q):
            named = [t for t in re.findall(r"\b(b2b|b2c|saas|consumer|payments?|fintech|marketplace)\b", q)]
            if yesno and named and len(q) <= 120 and re.search(r"experience|worked on|built", q) and not re.search(
                    r"salesforce|imaging|banking|clearing|derivativ|card network|hardware|manufactur|industrial|energy|healthcare|insurance|crypto|blockchain|"
                    r"implementation|migration|architecture|infrastructure|subscription|monetiz|at scale", q):
                return yn(all(n.rstrip("s") in [t.rstrip("s") for t in types] for n in named))
            if real and re.search(r"user base|b2b or b2c|b2c or b2b|which .{0,30}(customers|users|audience)|focused on", q):
                both = [o for o in real if re.search(r"both|mix|combination|balanced", o, re.I)]
                if both and "b2b" in types and ("b2c" in types or "consumer" in types):
                    return Answer(both[0], 0.85, "rule")

        if not real and re.search(r"why .{0,40}(good fit|great fit|right fit|join|interested|apply|excited)|motivation|what (led|brings) you|tell us (a little )?(bit )?about (yourself|you)|"
                                  r"share more about your background", q):
            t = g("why_program") if re.search(r"program", job_title or "", re.I) else g("why_pm")
            if t:
                comp = display_company(getattr(self, "_company", ""), self._q_orig, self.job_desc) or "your company"
                return Answer(t.replace("{company}", comp).replace("{role}", job_title or "this role"), 0.8, "rule")
        if not real and g("top_achievement") and re.search(r"(tell us|describe|share|walk us through) .{0,40}(initiative|product|project|launch|program(me)?) .{0,20}(you|that you) (led|owned|launched|built|drove|delivered|managed)", q):
            return Answer(g("top_achievement"), 0.75, "rule")
        return None

    # ---------------------------------------------------------------- last resort: saved templates, never 'unanswered'
    def _template(self, question: str, field_type: str, options: list[str], company: str, job_title: str) -> Answer | None:
        ""
        F = {**DEFAULT_FALLBACK, **(self.profile.get("fallback") or {})}
        q = question.lower()
        fill = lambda t: t.replace("{company}", display_company(company, question, self.job_desc) or "your company").replace("{role}", job_title or "this role") \
            .replace("{top_achievement}", str(self.profile.get("top_achievement") or "")).strip()  # noqa: E731
        real = [o for o in options if o.strip() and not re.match(r"(?i)\s*(select|choose|please select|--|none selected)\b", o)
                and not re.search(r"\.\.\.\s*$|…\s*$", o) and not re.fullmatch(r"(?i)\s*(month|year|day|mm|yyyy|dd)\s*", o)]
        # a month / year picker (start or end date of a job or degree): which entry it belongs to can't be known here -> never guessed
        if real and re.search(r"date|month|year|from|to\b|start|end", q) and all(re.fullmatch(
                r"(?i)\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*|\s*(19|20)\d\d\s*|\s*\d{1,2}\s*", o) for o in real):
            return None

        if not real and re.search(r"introduce yourself|about yourself|(brief|short) (intro|summary|bio)|^\W*(summary|about( me)?|bio|profile summary|"
                                  r"professional summary|elevator pitch)\W*$", q):
            return Answer(self._intro(company, job_title), 0.6, "template")
        if not real and re.search(r"^\W*(headline|professional headline|title|current (job )?title)\W*$", q):
            return Answer(str(self.profile.get("current_title") or "Product Manager"), 0.6, "template")
        if not real and re.search(r"(wish|want|like) to add|add (something|anything)|anything (else )?(to add|you.d like)|feel free to add|"
                                  r"message to the hiring|note to the hiring|cover letter or anything", q):
            return Answer(str(self.profile.get("closing_note") or fill(F["long"])), 0.6, "template")
        willing = re.search(r"\b(willing|comfortable|able to|open to|happy to|ok with|okay with|fine with|available|agree|interested|prepared|ready)\b", q)
        langs = {k.lower(): str(v).lower() for k, v in (self.profile.get("languages") or {}).items()}
        lacking = [l for l in ("french", "german", "dutch", "spanish", "italian", "portuguese", "polish", "swedish", "danish", "norwegian", "finnish", "japanese", "arabic", "mandarin")
                   if l in q and not re.search(r"proficient|fluent|native|c1|c2", langs.get(l, ""))]
        if lacking:
            willing = None
        if real and re.search(r"race|ethnic|gender|sex\b|citizen|national|veteran|disab|classified|religio|orientation|pronoun|neurodiver|socio-?economic|under-?represented|(fluen\w*|speak|proficien\w*|level)\W.{0,30}(language|english|french|german|dutch|spanish|italian|portuguese|polish|swedish|danish|norwegian|finnish|japanese|arabic|mandarin|cantonese|hindi|russian|turkish)|(language|english|french|german|dutch|spanish|italian|portuguese|polish|swedish|danish|norwegian|finnish|japanese|arabic|mandarin|cantonese|hindi|russian|turkish).{0,30}(fluen|speak|proficien)|"
                              r"\bage\b|marital|criminal|visa|sponsorship|sponsor (you|your|employment)|authori[sz](ed|ation) to work|work authori[sz]|right to work|residen", q):
            dec = [o for o in real if DECLINE_OPTIONS.search(o) or re.search(r"^\s*(none of these apply|not applicable|n/?a)\b|not bilingual", o, re.I)]
            if dec:
                return Answer(dec[0], 0.5, "template")

            if re.search(r"neurodiver|socio-?economic|under-?represented|lgbt|queer|first[- ]generation|caring responsib|disab", q) and \
                    self.profile.get("diversity_yesno_default"):
                o = pick_option(real, str(self.profile["diversity_yesno_default"]))
                if o:
                    return Answer(o, 0.6, "template")

            if lacking:
                neg = [o for o in real if re.match(r"\s*(no|not|none|i (am|do) not|i'?m not|beginner|basic|a1|a2)\b", o, re.I)]
                if neg:
                    return Answer(neg[0], 0.5, "template")
            return None          # identity/legal facts: never guessed (the job is skipped instead)
        if real and re.search(r"prefer|preference|department|\bteam\b|office|location|cities|\bcity\b|industry|hub|site|where (would|do) you", q):
            words = set(re.findall(r"[a-z]{3,}", f"{job_title} {getattr(self, 'job_location', '')} {self.profile.get('location', '')}".lower())) - {"senior", "manager", "and", "the"}
            best = max(real, key=lambda o: len(words & set(re.findall(r"[a-z]{3,}", o.lower()))))
            if words & set(re.findall(r"[a-z]{3,}", best.lower())):
                return Answer(best, 0.5, "template")
            anyo = [o for o in real if re.search(r"no preference|any|flexible|open to (all|any)|all (locations|of the above)|either", o, re.I)]
            if anyo:
                return Answer(anyo[0], 0.5, "template")
        if real and re.search(r"how would you rate|proficiency|level of", q) and re.search(r"excel|sheets|spreadsheet|jira|confluence|powerpoint|slides|analytics|data analysis", q):
            mids = [o for o in real if re.search(r"intermediate|proficient|advanced", o, re.I)]
            if mids:
                return Answer(mids[0], 0.5, "template")
        if real:
            for pat in (DECLINE_OPTIONS.pattern, r"^\s*(none of the above|none|not applicable|n/?a)\b", r"^\s*other\b"):
                hit = [o for o in real if re.search(pat, o, re.I)]
                if hit:
                    return Answer(hit[0], 0.5, "template")
            negative = [o for o in real if re.match(r"(?i)\s*(no\b|not\b|never\b|none\b|i (do not|don.t|have not|haven.t|am not|cannot|can.t))", o)]
            positive = [o for o in real if re.match(r"(?i)\s*(yes\b|i (can|am|do|have|would)\b)", o)]
            if negative and positive and not all(len(o) < 40 for o in real):
                return Answer(positive[0] if willing else negative[0], 0.5, "template")    # sentence options: same honest default
            yes = pick_option(real, "yes") if all(len(o) < 40 for o in real) else None
            no = pick_option(real, "no") if all(len(o) < 40 for o in real) else None
            if yes and no:
                return Answer(yes if willing else no, 0.5, "template")
            levels = [o for o in real if re.search(r"\b(none|never|no experience|beginner|basic|limited|rarely|less than|under|0)\b", o, re.I)]
            if levels and re.search(r"experience|how (often|many|much)|level|familiar|proficien|years", q):
                return Answer(levels[0], 0.5, "template")
            if re.search(r"how (often|much|important)|rate|scale|agree", q) and len(real) > 2:
                return Answer(real[len(real) // 2], 0.4, "template")
            if self.use_llm and self.fb and os.getenv("JOBAGENT_AI_ANSWERS") != "0":
                best = self._llm(question, company, job_title, real, force=True)
                if best:
                    return Answer(best, 0.5, "llm-best-fit", needs_review=True)
            return Answer(real[0], 0.3, "guess", needs_review=True)
        if field_type == "checkbox":
            return Answer("Yes", 0.5, "template")
        if re.search(r"twitter|\bx\.com|dribbble|behance|artstation|stack ?exchange|stackoverflow|google scholar|instagram|facebook|tiktok|youtube|medium|naukri", q):
            return Answer("N/A", 0.5, "template")
        if re.search(r"\burl\b|link|website|portfolio|github|profile", q) and not re.search(r"exercise|assignment|case study|take[- ]home|task", q):
            return Answer(str(self.profile.get("github") if re.search(r"github|code|project", q) else self.profile.get("linkedin") or ""), 0.5, "template") \
                if (self.profile.get("linkedin") or self.profile.get("github")) else None
        if re.search(r"exercise|assignment|case study|take[- ]home", q):
            return Answer(fill(F["exercise"]), 0.4, "template")
        if (re.search(r"\bdate\b", q) or re.search(r"^\W*when\b.{0,60}(start|join|available|begin)|earliest", q)) and len(q) < 120 \
                and not re.search(r"describe|tell us|explain|how do you|balanc|decide|trade-?off", q):
            import datetime as _dt
            return Answer(_dt.date.today().strftime("%d/%m/%Y") if re.search(r"dd|date", q) else str(self.profile.get("start_date") or "Immediately"), 0.5, "template")
        if re.search(r"how many|number of|how much|percentage|%|rate\b", q) and field_type != "textarea":
            return Answer(fill(F["number"]), 0.4, "template")
        if re.search(r"^(are|do|did|have|has|is|can|could|would|will)\b", q.strip()) and \
                not re.search(r"introduce|describe|tell us|explain|share|walk us|talk about|elaborate|summari[sz]e|give (us )?an example", q):
            return Answer(("Yes" if willing else "No"), 0.5, "template")
        if field_type == "textarea" or len(question) > 90 or re.search(r"describe|tell us|explain|example|share|why|how (do|did|would)|what (is|was|are)", q):
            return Answer(fill(F["long"]), 0.4, "template")
        return Answer(fill(F["short"]), 0.4, "template")

    # ---------------------------------------------------------------- batched AI: one call per form
    def _ai_key(self, question: str, key: str, company: str, job_id: str = "") -> str:
        specific = bool(re.search(r"\bwhy\b|this (role|position|job|team)|interest(ed)? in|motivat|excite|cover letter|about us|our (company|mission|product)", question, re.I)) \
            or bool(company and company.split()[0].lower() in question.lower())
        return f"{key}@{job_id or self.job_id}" if specific else f"{key}@ai"     # generic questions: one AI answer reused on every form

    @staticmethod
    def _fit(text: str, options: list[str]) -> str | None:
        if not text or text == NO_ANSWER:
            return None
        if not options:
            return text
        parts = [p.strip() for p in text.split("||") if p.strip()]
        got = [pick_option(options, p) for p in parts]
        got = [o for o in got if o]
        return "||".join(dict.fromkeys(got)) if got else None

    def start_form(self) -> None:
        self.open_questions: dict[str, tuple] = {}

    def prefetch_ai(self, company: str, job_title: str, job_id: str = "", limit: int = 30) -> int:
        ""
        items = list(getattr(self, "open_questions", {}).values())
        if not (items and self.use_llm and self.fb) or os.getenv("JOBAGENT_AI_ANSWERS") == "0":
            return 0
        todo = []
        for q, ft, opts in items:
            key = question_key(q, company)
            if not key or SENSITIVE.search(q):
                continue
            ck = self._ai_key(q, key, company, job_id)
            if self.con.execute("SELECT 1 FROM answers WHERE key=?", (ck,)).fetchone():
                continue
            todo.append((q, ft, opts, ck))
        todo = todo[:limit]
        if not todo:
            return 0
        lines = []
        for i, (q, ft, opts, _) in enumerate(todo, 1):
            kind = ("multiple choice, pick ALL that are true, as a list" if re.search(r"all that apply|select all|tick all|(select|choose) (any|multiple)", q, re.I)
                    else "multiple choice, pick ONE") if opts else ("long answer, under 120 words" if ft == "textarea" else "short answer, under 25 words")
            lines.append(f"Q{i} [{kind}]: {q.strip()}" + (f"\n   OPTIONS: {json.dumps(opts[:60], ensure_ascii=False)}" if opts else ""))
        shown = display_company(company, self.job_desc) or company
        user = (f"You are filling a job application for {self.profile.get('full_name', 'the candidate')} applying for '{job_title}' at {shown or 'the company'}.\n"
                "RULES: answer ONLY from CANDIDATE FACTS (system). Name only tools/technologies that appear in SKILLS, EXPERIENCE or PROFILE; if asked about one "
                "that does not, say you have not used it directly and give the closest real experience (for multiple choice pick the honest option, e.g. 'No' or 'None'). "
                "Never invent employers, titles, numbers, tools, certifications, dates, salary, visa status or personal details. "
                "For yes/no screening questions about experience, answer Yes only when the facts clearly support it, otherwise No. "
                "Every question here is REQUIRED, so give an answer whenever you honestly can: when the facts don't show something, the honest answer is "
                "'No' / 'None' / the lowest level, or for free text 'I haven't done X directly; the closest is ...' with a real example. "
                "Never mention his current or past salary, pay, CTC or bonus in any answer (13 Dec 2026: a Swedish salary-expectation "
                "box got his current pay); for pay expectations say it is open to discussion. "
                "'Describe a time you did X' / 'your experience with X' questions (13 Dec 2026, his report: answers weren't relevant): answer about X itself. "
                "Use an example only if the facts show that very thing (e.g. pricing, inventory, APIs). If they don't, say so in the first sentence "
                "('I haven't owned pricing directly.') and then give the closest real example, saying how it relates; never present a different "
                "experience as if it were X, and never stretch a fact to fit. Keep it 3-5 sentences, specific, with the real numbers from the facts. "
                "Opinion, preference and motivation questions: give a short professional answer consistent with the facts. "
                "Use null ONLY for personal data that is not in CANDIDATE FACTS (pay, ID numbers, demographic details) or for links to work that does not exist. "
                "For multiple choice copy option text EXACTLY. Plain text, first person, no markdown. Do not claim knowledge about the company beyond the JOB DESCRIPTION.\n\n"
                'Reply with JSON only: {"Q1": <string | list of strings | null>, "Q2": ...}\n\n' + "\n".join(lines) +
                f"\n\nJOB DESCRIPTION:\n{(self.job_desc or '')[:2500]}")
        from . import llm
        try:
            txt = llm.call(user, purpose="answers_batch", system_cached="CANDIDATE FACTS:\n" + self._context(),
                           max_tokens=min(4000, 300 + 180 * len(todo)))
            m = re.search(r"\{.*\}", txt, re.S)
            got = json.loads(m.group(0)) if m else {}
        except Exception as e:  # noqa: BLE001
            if not AnswerBank._warned:
                AnswerBank._warned = True
                print(f"  [answers] AI drafting failed once ({type(e).__name__}: {str(e)[:220]})", flush=True)
            return 0
        n = 0
        for i, (q, ft, opts, ck) in enumerate(todo, 1):
            raw = got.get(f"Q{i}", got.get(str(i)))
            text = self._vet(raw, q, opts)
            self.con.execute("INSERT OR REPLACE INTO answers(key,question,answer,kind,origin,confidence,times_used,last_used) VALUES(?,?,?,?,?,?,0,?)",
                             (ck, q.strip(), text or NO_ANSWER, ft, "llm", 0.65, now()))
            n += bool(text)
        self.con.commit()
        return n

    def _vet(self, raw, question: str, options: list[str]) -> str | None:
        ""
        if raw is None:
            return None
        vals = raw if isinstance(raw, list) else [raw]

        vals = [str(v).strip() for v in vals if v is not None and str(v).strip() and str(v).strip().lower() not in ("null", "unknown")]
        if not vals:
            return None
        if options:
            ok = [pick_option(options, v) for v in vals if v in options or pick_option(options, v)]
            ok = [o for o in ok if o]
            return "||".join(dict.fromkeys(ok)) if ok else None
        ans = vals[0]
        allowed = self.fb.all_numbers | numbers_in(question) | numbers_in(self.job_desc or "") | numbers_in(json.dumps(self.profile))
        if numbers_in(ans) - allowed - {"0", "1", "2"}:
            return None
        return ans


    def _ad_salary_midpoint(self) -> str:
        """Midpoint of a salary range printed in the job ad itself (e.g. '£70,000 - £90,000'); '' if none."""
        m = re.search(r"([€£$¥]|\b(?:EUR|GBP|USD|AUD|SEK|DKK|JPY)\b)\s?(\d{2,3}(?:[,.]\d{3})+|\d{2,3}k)\s*(?:-|–|to)\s*(?:[€£$¥]|\b(?:EUR|GBP|USD|AUD|SEK|DKK|JPY)\b)?\s?(\d{2,3}(?:[,.]\d{3})+|\d{2,3}k)", self.job_desc or "", re.I)
        if not m:
            return ""
        num = lambda t: int(t[:-1]) * 1000 if t.lower().endswith("k") else int(re.sub(r"\D", "", t))
        lo, hi = num(m.group(2)), num(m.group(3))
        return f"{m.group(1)}{(lo + hi) // 2:,}" if hi >= lo else ""

    def cover_letter(self, company: str, job_title: str) -> str | None:
        """Cover letter: validated LLM draft (one corrective retry), else a facts-only template. Cached per job."""
        company = display_company(company, job_title, self.job_desc) or company
        cache = getattr(self, "_cl_cache", None)
        if cache is None:
            cache = self._cl_cache = {}
        k = (self.job_id, company, job_title)
        if k not in cache and os.getenv("JOBAGENT_AI_COVER_LETTER") == "0":
            from .coverletter import template_letter
            cache[k] = template_letter(self.fb, self.profile, company, job_title, self.job_desc or "") if self.fb else None
            self.cover_origin = "template"
        if k not in cache:
            from .coverletter import build
            txt, origin = build(self, company, job_title)
            cache[k] = txt
            self.cover_origin = origin
        return cache[k]

    def _context(self) -> str:
        fb = self.fb
        roles = []
        for k, bl in fb.role_bullets.items():
            m = fb.role_meta[k]
            seen, uniq = set(), []
            for b in bl:                                    # one wording per fact (same numbers) to keep the prompt short
                sig = frozenset(numbers_in(b)) or b[:30]
                if sig not in seen:
                    seen.add(sig); uniq.append(b)
            roles.append(f"{m.title} | {m.company} | {m.dates}\n" + "\n".join(f"- {b}" for b in uniq))


        prof = {k: v for k, v in self.profile.items() if v not in ("", None, [])
                and not re.search(r"(current|present|last).{0,12}(salary|ctc|pay|compensation|bonus)|^ctc|salary_current|current_ctc", k, re.I)}
        stated = []
        if str(prof.get("b2b_portal_roadmap", "")).lower().startswith("y"):
            stated.append("He has owned the roadmap of a B2B / SaaS product (portal, dashboard, web app).")
        if str(prof.get("hardware_software_programs", "")).lower().startswith("y"):
            stated.append("He has run programs spanning hardware and software.")
        return ("PROFILE: " + json.dumps(prof, ensure_ascii=False) + ("\nTHE APPLICANT HAS SAID: " + " ".join(stated) if stated else "") + "\nEDUCATION: " + "; ".join(fb.education[:2]) +
                "\nCERTIFICATIONS: " + "; ".join(fb.certs) + "\nSKILLS: " + ", ".join(sorted(fb.skills.values())) +
                "\n\nEXPERIENCE:\n" + "\n\n".join(roles) + "\n\nPROJECTS:\n" + "\n".join(f"- {p}" for p in fb.projects))

    def _intro(self, company: str, job_title: str) -> str:
        ""
        P = self.profile
        m = re.search(r"I'd bring ([^.]+)", str(P.get("why_pm") or ""))
        who = f"I'm a {P.get('current_title') or 'product manager'}" + (f" at {P.get('current_company')}" if P.get("current_company") and not m else "")
        body = f"{who}, bringing {m.group(1)}." if m else f"{who} with {P.get('years_experience') or 'several'}+ years in product management."
        top = str(P.get("top_achievement") or "").strip()
        if top and set(re.findall(r"\d+%?", top)) & set(re.findall(r"\d+%?", body)) - {"5"}:
            top = ""                                      # same achievement already in the first sentence
        return (body + (" " + top if top else "")).strip()

    def _llm(self, question: str, company: str, job_title: str, options: list[str] | None = None, force: bool = False) -> str | None:
        ""
        if not self.fb:
            return None
        opt_rule = (f"This is a multiple-choice question. Reply with EXACTLY one of these options, copied verbatim: {json.dumps(options)}. " +
                    ("A required question: pick the option CLOSEST to the facts (e.g. the industry or platform most of the experience is in). "
                     "Never pick an option that claims a qualification, language level, licence or status the facts don't show; if every option "
                     "would be untrue, reply null." if force else "If none is clearly true from the facts, reply null.") if options else
                    "Write a direct first-person answer in plain text (no markdown). Keep it under 120 words for long answers and under 20 words for short fields. "
                    "Lead with the most relevant fact for this job.")
        user = (f"You are filling a job application for {self.profile.get('full_name', 'the candidate')} applying for '{job_title}' at {company or 'the company'}.\n"
                "RULES: use ONLY facts in CANDIDATE FACTS (system). Name only tools/technologies that appear in SKILLS or EXPERIENCE; if asked about one that does not, say you have not used it directly and describe the closest real experience (or reply null for multiple choice). Never invent employers, titles, numbers, tools, certifications, dates, salary, notice period, "
                "visa status or personal details. If the question needs a fact that is not in CANDIDATE FACTS (pay, notice period, middle name, anything "
                "personal or demographic) reply null. Do not claim knowledge about the company beyond what the JOB DESCRIPTION says. "
                f"{opt_rule}\n\nReply with JSON only: {{\"answer\": <string or null>}}\n\n"
                f"QUESTION: {question}\n\nJOB DESCRIPTION:\n{(self.job_desc or '')[:2000]}")
        from . import llm
        try:
            txt = llm.call(user, purpose="answers", system_cached="CANDIDATE FACTS:\n" + self._context(), max_tokens=400)
            m = re.search(r"\{.*\}", txt, re.S)
            try:
                ans = json.loads(m.group(0)).get("answer") if m else None
            except ValueError:
                ans = None
            if ans is None and not m:                      # model replied in plain text instead of JSON: use the text itself
                ans = re.sub(r"^```\w*|```$", "", txt).strip().strip('"')
        except Exception as e:  # noqa: BLE001
            if not AnswerBank._warned:
                AnswerBank._warned = True
                print(f"  [answers] AI drafting failed once ({type(e).__name__}: {str(e)[:220]})", flush=True)
            return None
        if not ans or not str(ans).strip() or str(ans).strip().lower() in ("null", "none", "unknown", "n/a"):
            return None
        ans = str(ans).strip()
        if options:
            return pick_option(options, ans) if ans in options else None
        # anti-fabrication: any number in the draft must exist in the resume facts, the profile, or the question/job text itself
        allowed = self.fb.all_numbers | numbers_in(question) | numbers_in(self.job_desc or "") | numbers_in(json.dumps(self.profile))
        if numbers_in(ans) - allowed - {"0", "1", "2"}:
            return None
        return ans
