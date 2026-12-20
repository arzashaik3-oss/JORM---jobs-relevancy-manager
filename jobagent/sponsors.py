"""Official sponsor registers and fuzzy company matching.

Covered registers (country -> source):
  GB  Home Office Register of Licensed Sponsors: workers (CSV)
  NL  IND public register of recognised sponsors (HTML list saved to disk)
  DK  SIRI Fast-Track certified companies (HTML list saved to disk)
  IE  DETE "Permits issued to companies" (XLSX; evidence of actual permits)
  CA  ESDC positive LMIA employers list (open.canada.ca, quarterly; last four quarters merged into ca.csv)
Germany, Sweden, Japan and Australia have no open employer register, so sponsorship there
is judged from the job ad text (see filter.py).
"""
from __future__ import annotations

import csv
import html as htmllib
import re
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from .models import norm_company

THRESHOLD = 0.90


class SponsorRegistry:
    def __init__(self):
        self.by_country: dict[str, dict[str, str]] = defaultdict(dict)   # cc -> normalized -> original
        self._index: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        self.meta: dict[str, dict[str, str]] = defaultdict(dict)         # cc -> source/description

    def add(self, country: str, names, source: str = ""):
        n = 0
        for name in names:
            norm = norm_company(name)
            if len(norm) < 2 or norm in self.by_country[country]:
                continue
            self.by_country[country][norm] = name.strip()
            for tok in set(norm.split()):
                if len(tok) >= 3:
                    self._index[country][tok].add(norm)
            n += 1
        if source:
            self.meta[country]["source"] = source
        return n

    def size(self, country: str | None = None) -> int:
        return len(self.by_country[country]) if country else sum(len(v) for v in self.by_country.values())

    def match(self, company: str, country: str = "") -> tuple[str, float, str] | None:
        """Best (registered_name, similarity, country) for a company, or None.

        Exact normalized match wins. Otherwise candidates come from a token index and are
        scored by sequence similarity plus token overlap; a single shared generic word is never enough.
        """
        norm = norm_company(company)
        if not norm:
            return None
        countries = [country] if country and country in self.by_country else list(self.by_country)
        best: tuple[str, float, str] | None = None
        toks = [t for t in set(norm.split()) if len(t) >= 3]
        for cc in countries:
            reg = self.by_country[cc]
            if norm in reg:
                return reg[norm], 1.0, cc
            cands: set[str] = set()
            for t in toks:
                cands |= self._index[cc].get(t, set())
            for c in cands:
                s = SequenceMatcher(None, norm, c).ratio()
                a, b = set(norm.split()), set(c.split())
                jacc = len(a & b) / len(a | b)

                prefix = c.startswith(norm + " ") or norm.startswith(c + " ")
                score = max(s, 0.92 if (prefix and len(norm.split()) >= 1 and len(norm) >= 4) else 0.0)
                score = min(score, 0.5 + jacc) if jacc < 0.34 and score < 0.97 else score
                if score >= THRESHOLD and (best is None or score > best[1]):
                    best = (reg[c], round(score, 3), cc)
        return best


# ---------------------------------------------------------------- loaders
def load_uk_csv(reg: SponsorRegistry, path: str | Path) -> int:
    """Home Office CSV columns: Organisation Name, Town/City, County, Type & Rating, Route."""
    names = set()
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            name = row.get("Organisation Name") or row.get("organisation_name") or ""
            route = (row.get("Route") or "")
            rating = (row.get("Type & Rating") or "")
            if not name:
                continue
            if route and "skilled worker" not in route.lower() and "global business" not in route.lower() \
                    and "senior or specialist" not in route.lower():
                continue
            if "a rating" not in rating.lower() and rating:      # skip B-rated (action plan)
                continue
            names.add(name)
    return reg.add("GB", names, "UK Home Office Register of Licensed Sponsors")


def _html_cells(html: str) -> list[list[str]]:
    rows = []
    for tr in re.findall(r"(?is)<tr.*?>(.*?)</tr>", html):
        cells = [htmllib.unescape(re.sub(r"<[^>]+>", " ", c)).strip()
                 for c in re.findall(r"(?is)<t[dh].*?>(.*?)</t[dh]>", tr)]
        if cells:
            rows.append([re.sub(r"\s+", " ", c) for c in cells])
    return rows


def load_dk_html(reg: SponsorRegistry, path: str | Path) -> int:
    """SIRI certified companies page saved as HTML (table of Name | CVR no.) or plain text 'Name | CVR'."""
    text = Path(path).read_text(encoding="utf-8", errors="ignore")
    names = [r[0] for r in _html_cells(text) if r and not r[0].lower().startswith("name of company")]
    if not names:
        for ln in text.splitlines():
            m = re.match(r"^\s*\|?\s*(.+?)\s*\|\s*\d{8}\s*\|?\s*$", ln)
            if m:
                names.append(m.group(1))
    return reg.add("DK", names, "SIRI Fast-Track certified companies")


def load_nl_html(reg: SponsorRegistry, path: str | Path) -> int:
    """IND public register (Regular labour and highly skilled migrants) saved as HTML or CSV/txt, one name per row."""
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="ignore")
    names = [r[0] for r in _html_cells(text) if r and r[0].lower() not in ("organisation", "name", "naam")]
    if not names:
        names = [ln.split(";")[0].split(",")[0].strip().strip('"') for ln in text.splitlines()[1:] if ln.strip()]
    return reg.add("NL", names, "IND public register of recognised sponsors")


def load_ie_xlsx(reg: SponsorRegistry, path: str | Path) -> int:
    """DETE 'Permits issued to companies' workbook: company name in the first text column."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    names = set()
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for cell in row[:3]:
                if isinstance(cell, str) and len(cell) > 2 and not re.fullmatch(r"[\d.,\s]+", cell):
                    names.add(cell)
                    break
    names = {n for n in names if n.lower() not in {"employer", "employer name", "company", "company name", "total"}}
    return reg.add("IE", names, "DETE employment permits issued to companies")


def load_us_csv(reg: SponsorRegistry, path: str | Path) -> int:
    """US employers with H-1B activity: DOL LCA disclosure CSV (EMPLOYER_NAME) or USCIS H-1B Employer Data Hub CSV."""
    import csv
    names: set[str] = set()
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        rd = csv.DictReader(f)
        col = next((c for c in (rd.fieldnames or []) if re.search(r"employer.*name|^employer$|petitioner", c, re.I)), None)
        if not col:
            return 0
        for row in rd:
            n = (row.get(col) or "").strip()
            if n:
                names.add(n)
    return reg.add("US", sorted(names), "H-1B filings")


def load_ca_csv(reg: SponsorRegistry, path: str | Path) -> int:
    """Canada: employers issued a positive LMIA (merged by download_ca into one 'Employer' column)."""
    names = []
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        for row in csv.reader(f):
            if row and row[0].strip() and row[0].strip().lower() != "employer":
                names.append(row[0].strip())
    return reg.add("CA", names, "ESDC positive LMIA employers")


CA_PACKAGE = "https://open.canada.ca/data/api/3/action/package_show?id=90fed587-1364-4f33-a9ee-208181dc0b97"


def _employer_rows(rows) -> list[str]:
    """Rows of a LMIA table: find the header row naming the Employer column, then read that column."""
    col, names = None, []
    for row in rows:
        cells = [str(c or "").strip() for c in row]
        if col is None:
            for i, c in enumerate(cells):
                if re.fullmatch(r"employer( name)?|employeur", c, re.I):
                    col = i; break
            continue
        if col < len(cells) and len(cells[col]) > 2 and not re.match(r"(total|note|source|\*)", cells[col], re.I):
            names.append(cells[col])
    return names


def download_ca(folder: str | Path = "data/sponsors", quarters: int = 4) -> str:
    """Latest positive-LMIA employer lists from the Canadian open-data portal (CKAN API), merged into ca.csv."""
    import io
    import requests
    from .http import get
    pkg = (get(CA_PACKAGE) or {}).get("result") or {}
    res = [r for r in pkg.get("resources", []) if re.search(r"\.(csv|xlsx)$", r.get("url", ""), re.I)
           and not re.search(r"_fr\.|_f\.|french|fran", (r.get("url", "") + r.get("name", "")), re.I)]
    res.sort(key=lambda r: r.get("created") or r.get("last_modified") or "", reverse=True)
    names: set[str] = set()
    used = 0
    for r in res:
        if used >= quarters:
            break
        try:
            blob = requests.get(r["url"], timeout=120).content
            if r["url"].lower().endswith(".xlsx"):
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
                got = [n for ws in wb.worksheets for n in _employer_rows(ws.iter_rows(values_only=True))]
            else:
                text = blob.decode("utf-8", errors="ignore") if blob[:3] == b"\xef\xbb\xbf" else blob.decode("latin-1", errors="ignore")
                got = _employer_rows(csv.reader(io.StringIO(text)))
        except Exception:  # noqa: BLE001
            continue
        if got:
            names.update(got); used += 1
    if not names:
        return "no LMIA employer file could be read"
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "ca.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["Employer"])
        for n in sorted(names):
            w.writerow([n])
    return f"downloaded {len(names)} employers from the last {used} quarterly lists"


def load_all(reg: SponsorRegistry, folder: str | Path = "data/sponsors") -> dict[str, int]:
    """Load whatever register files are present: uk.csv, nl.html, dk.html, ie.xlsx."""
    folder = Path(folder)
    loaded = {}
    for fname, fn, cc in [("uk.csv", load_uk_csv, "GB"), ("nl.html", load_nl_html, "NL"),
                          ("dk.html", load_dk_html, "DK"), ("ie.xlsx", load_ie_xlsx, "IE"), ("us.csv", load_us_csv, "US"),
                          ("ca.csv", load_ca_csv, "CA")]:
        p = folder / fname
        if p.exists():
            loaded[cc] = fn(reg, p)
    return loaded


GOV_UK_PAGE = "https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers"
SOURCES = {
    "GB": GOV_UK_PAGE,

    "NL": "https://ind.nl/en/public-register-recognised-sponsors/public-register-work",
    "DK": "https://www.nyidanmark.dk/en-GB/Words-and-concepts/SIRI/Certified-companies",
    "IE": "https://www.gov.ie/en/department-of-enterprise-tourism-and-employment/publications/employment-permit-statistics-2026",
}


import datetime as _dt
IE_PAGES = [f"https://enterprise.gov.ie/en/publications/employment-permit-statistics-{y}.html"
            for y in (_dt.date.today().year, _dt.date.today().year - 1)] + [SOURCES["IE"]]   # the year's page links the workbooks


def download_ie(folder: str | Path = "data/sponsors") -> str:
    ""
    from .http import get
    import requests
    for page_url in IE_PAGES:
        try:
            page = get(page_url, as_json=False) or ""
        except Exception:  # noqa: BLE001
            continue
        links = re.findall(r'href="([^"]+\.xlsx?)"[^>]*>([^<]{0,200})', page, re.I)
        good = [u for u, t in links if re.search(r"compan", u + " " + t, re.I)]
        if good:
            u = good[0] if good[0].startswith("http") else requests.compat.urljoin(page_url, good[0])
            Path(folder, "ie.xlsx").write_bytes(requests.get(u, timeout=120).content)
            return f"downloaded {u}"
    return "workbook link not found; download 'Permits issued to companies' to data/sponsors/ie.xlsx"


def ensure_fresh(folder: str | Path = "data/sponsors", max_age_days: int = 30) -> dict[str, str]:
    """Download the sponsor registers if they are missing or older than a month (UK, Netherlands, Denmark, Ireland)."""
    import time
    folder = Path(folder)
    mark = folder / ".ie_tried"
    if not (folder / "ie.xlsx").exists() and not (mark.exists() and time.time() - mark.stat().st_mtime < 7 * 86400):
        try:
            folder.mkdir(parents=True, exist_ok=True); mark.write_text(download_ie(folder))
        except Exception as e:  # noqa: BLE001
            mark.write_text(f"failed: {e}")
    have = [folder / f for f in ("uk.csv", "nl.html", "dk.html", "ca.csv")]
    nl = folder / "nl.html"
    nl_short = nl.exists() and nl.stat().st_size < 300_000          # the index page saved by mistake instead of the full register
    if not nl_short and all(p.exists() and time.time() - p.stat().st_mtime < max_age_days * 86400 for p in have):
        return {}
    return refresh_downloads(folder)


def refresh_downloads(folder: str | Path = "data/sponsors") -> dict[str, str]:
    ""
    from .http import get
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    status = {}
    try:
        page = get(GOV_UK_PAGE, as_json=False) or ""
        links = re.findall(r'href="(https://assets\.publishing\.service\.gov\.uk/[^"]+\.csv)"', page)
        if links:
            (folder / "uk.csv").write_bytes(__import__("requests").get(links[0], timeout=120).content)
            status["GB"] = f"downloaded {links[0]}"
        else:
            status["GB"] = "csv link not found on page; download manually to data/sponsors/uk.csv"
    except Exception as e:  # noqa: BLE001
        status["GB"] = f"failed: {e}"
    for cc, fname in (("NL", "nl.html"), ("DK", "dk.html")):
        try:
            txt = get(SOURCES[cc], as_json=False)
            if txt:
                (folder / fname).write_text(txt, encoding="utf-8")
                status[cc] = "downloaded (check it parsed: run `jobagent sponsors`)"
            else:
                status[cc] = "not found"
        except Exception as e:  # noqa: BLE001
            status[cc] = f"failed: {e}"
    try:
        status["CA"] = download_ca(folder)
    except Exception as e:  # noqa: BLE001
        status["CA"] = f"failed: {e}"
    try:
        status["IE"] = download_ie(folder)
    except Exception as e:  # noqa: BLE001
        status["IE"] = f"failed: {e}"
    return status
