"""Shared data model and small text utilities."""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field

_LEGAL_SUFFIXES = {
    "ltd", "limited", "plc", "llc", "inc", "incorporated", "corp", "corporation", "co",
    "company", "gmbh", "ag", "kg", "ug", "se", "bv", "b.v", "nv", "n.v", "as", "a/s",
    "aps", "ab", "oy", "oyj", "pty", "pte", "kk", "k.k", "sa", "sarl", "srl", "spa",
    "the", "group", "holdings", "holding", "uk", "europe", "international", "intl",
}

COUNTRY_HINTS = {
    "NL": ["netherlands", "nederland", "amsterdam", "rotterdam", "utrecht", "eindhoven", "the hague", "den haag", "delft"],
    "IE": ["ireland", "dublin", "cork", "galway", "limerick"],
    "SE": ["sweden", "sverige", "stockholm", "gothenburg", "göteborg", "malmö", "malmo", "uppsala"],
    "DE": ["germany", "deutschland", "berlin", "munich", "münchen", "hamburg", "frankfurt", "cologne", "köln", "stuttgart", "düsseldorf", "leipzig"],
    "DK": ["denmark", "danmark", "copenhagen", "københavn", "kobenhavn", "aarhus", "odense", "aalborg"],
    "GB": ["united kingdom", "uk", "england", "london", "manchester", "edinburgh", "scotland", "birmingham", "bristol", "leeds", "cambridge", "glasgow", "wales", "cardiff"],
    "AU": ["australia", "sydney", "melbourne", "brisbane", "perth", "adelaide", "canberra"],
    "US": ["united states", "usa", "u.s.", "new york", "san francisco", "seattle", "austin", "boston", "chicago", "los angeles", "san jose",
           "palo alto", "mountain view", "sunnyvale", "san diego", "denver", "atlanta", "washington, dc", "dallas", "houston", "miami",
           "california", "texas", "massachusetts", "new jersey", "virginia", "illinois", "colorado", "north carolina", "georgia, us"],
    "CH": ["switzerland", "schweiz", "suisse", "svizzera", "zurich", "zürich", "geneva", "genève", "geneve", "basel", "bern", "lausanne", "zug", "lugano", "winterthur"],
    "ES": ["spain", "españa", "madrid", "barcelona", "valencia", "malaga", "málaga", "seville", "sevilla", "bilbao"],
    "PT": ["portugal", "lisbon", "lisboa", "porto", "braga", "coimbra", "faro"],
    "PL": ["poland", "polska", "warsaw", "warszawa", "krakow", "kraków", "wroclaw", "wrocław", "gdansk", "gdańsk", "poznan", "poznań", "lodz", "łódź"],
    "FR": ["france", "paris", "lyon", "marseille", "toulouse", "nice", "nantes", "bordeaux", "lille", "sophia antipolis"],
    "AT": ["austria", "österreich", "osterreich", "vienna", "wien", "graz", "linz", "salzburg", "innsbruck"],
    "BE": ["belgium", "belgique", "belgië", "belgie", "brussels", "bruxelles", "antwerp", "antwerpen", "ghent", "gent", "leuven"],
    "LU": ["luxembourg", "luxembourg city"],
    "FI": ["finland", "suomi", "helsinki", "espoo", "tampere", "turku", "oulu", "vantaa"],
    "NO": ["norway", "norge", "oslo", "bergen", "trondheim", "stavanger"],
    "IT": ["italy", "italia", "milan", "milano", "rome", "roma", "turin", "torino", "bologna", "florence", "firenze"],
    "CA": ["canada", "toronto", "vancouver", "montreal", "montréal", "ottawa", "calgary", "edmonton", "waterloo", "ontario", "british columbia"],
    "NZ": ["new zealand", "auckland", "wellington", "christchurch", "hamilton, nz"],
    "SG": ["singapore"],
    "AE": ["united arab emirates", "uae", "dubai", "abu dhabi", "sharjah"],
    "IN": ["india", "mumbai", "delhi", "new delhi", "pune", "hyderabad", "chennai", "kolkata", "bangalore", "bengaluru", "gurgaon", "gurugram", "noida", "ahmedabad"],
    "JP": ["japan", "tokyo", "osaka", "yokohama", "kyoto", "fukuoka", "nagoya"],
}


def norm_text(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[^\w\s/&.-]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_company(name: str) -> str:
    """Lowercase, drop punctuation and legal-entity suffixes: 'Amazon Development Centre (Ireland) Ltd' -> 'amazon development centre ireland'."""
    s = (name or "").lower().replace("&", " and ")
    s = re.sub(r"[()\[\],.'\"’]", " ", s)
    toks = [t for t in re.split(r"[\s/-]+", s) if t]
    toks = [t for t in toks if t not in _LEGAL_SUFFIXES]
    return " ".join(toks)


def infer_country(location: str) -> str:
    loc = norm_text(location)
    if not loc:
        return ""
    for cc, words in COUNTRY_HINTS.items():
        for w in words:
            if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", loc):
                return cc
    return ""


@dataclass
class Job:
    source: str
    company: str
    title: str
    location: str = ""
    country: str = ""
    url: str = ""
    apply_url: str = ""
    description: str = ""
    posted: str = ""
    ats: str = ""
    ats_token: str = ""
    ext_id: str = ""
    visa_hint: bool | None = None
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.country:
            self.country = infer_country(self.location)
        if not self.apply_url:
            self.apply_url = self.url

    @property
    def id(self) -> str:
        key = f"{norm_company(self.company)}|{norm_text(self.title)}|{self.country}|{norm_text(self.location)}"
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["id"] = self.id
        return d


def strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html or "")
    html = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", html)
    html = re.sub(r"<[^>]+>", " ", html)
    html = (html.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
            .replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'"))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", html)).strip()


def llm_text(resp_json: dict) -> str:
    """Join all text blocks of an Anthropic Messages response (the first block can be a non-text block)."""
    return "".join(b.get("text", "") for b in (resp_json.get("content") or []) if isinstance(b, dict) and b.get("type", "text") == "text")
