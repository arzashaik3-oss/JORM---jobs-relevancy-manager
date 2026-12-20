"""Parse the resume variants into a fact bank, and guard anything generated against it.

The fact bank is the only source of claims the agent may put in a resume or an answer.
Tailoring may reorder, select and choose between existing true wordings; it may not add facts.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

SECTION_NAMES = {
    "PROFESSIONAL SUMMARY": "summary",
    "SKILLS": "skills",
    "PROFESSIONAL EXPERIENCE": "experience",
    "WORK EXPERIENCE": "experience",
    "KEY PROJECTS": "projects",
    "PROJECTS": "projects",
    "EDUCATION": "education",
    "CERTIFICATIONS": "certs",
}
DATE_TAIL = re.compile(r"\|\s*((?:19|20)\d\d)\s*[–-]\s*((?:19|20)\d\d|Present)\s*$")
NUM = re.compile(r"\$?\d[\d,]*(?:\.\d+)?[%MKB+]*")


@dataclass
class Role:
    title: str
    company: str
    dates: str
    bullets: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.company.lower().split()[0]}|{self.dates.replace(' ', '')}"


@dataclass
class Resume:
    variant: str
    name: str = ""
    headline: str = ""
    contact: str = ""
    summary: str = ""
    skills: dict[str, list[str]] = field(default_factory=dict)
    roles: list[Role] = field(default_factory=list)
    projects: list[str] = field(default_factory=list)
    education: list[str] = field(default_factory=list)
    certs: list[str] = field(default_factory=list)

    def text(self) -> str:
        parts = [self.headline, self.summary]
        parts += [f"{k}: {', '.join(v)}" for k, v in self.skills.items()]
        for r in self.roles:
            parts += [r.title, r.company] + r.bullets
        parts += self.projects + self.education + self.certs
        return "\n".join(p for p in parts if p)


def pdf_text(path: str | Path) -> str:
    try:
        return subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True,
                              text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        import pdfplumber
        with pdfplumber.open(str(path)) as pdf:
            return "\n".join((p.extract_text() or "") for p in pdf.pages)


def parse_resume(text: str, variant: str = "") -> Resume:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    r = Resume(variant=variant)
    if not lines:
        return r
    r.name = lines[0]
    section, buf = "head", []
    head: list[str] = []
    cur_cat: str | None = None
    cur_bullet: list[str] | None = None
    cur_role: Role | None = None

    def flush_bullet():
        nonlocal cur_bullet
        if cur_bullet:
            joined = re.sub(r"\s+", " ", " ".join(cur_bullet)).strip()
            if section == "experience" and cur_role is not None:
                cur_role.bullets.append(joined)
            elif section == "projects":
                r.projects.append(joined)
            elif section == "education":
                r.education.append(joined)
        cur_bullet = None

    for ln in lines[1:]:
        up = ln.upper()
        if up in SECTION_NAMES:
            flush_bullet()
            section = SECTION_NAMES[up]
            cur_cat = None
            continue
        if section == "head":
            head.append(ln)
        elif section == "summary":
            buf.append(ln)
        elif section == "skills":
            m = re.match(r"^([A-Z][A-Za-z &/]+):\s*(.*)$", ln)
            if m:
                cur_cat = m.group(1).strip()
                r.skills[cur_cat] = [m.group(2)]
            elif cur_cat:
                r.skills[cur_cat].append(ln)
        elif section == "experience":
            if DATE_TAIL.search(ln) and not ln.startswith("•"):
                flush_bullet()
                parts = [p.strip() for p in ln.split("|")]
                dates = parts[-1]
                a, b = parts[0], parts[1] if len(parts) > 2 else ""
                company, title = (a, b) if len(a) < len(b) else (b, a)
                cur_role = Role(title=title, company=company, dates=dates)
                r.roles.append(cur_role)
            elif ln.startswith("•"):
                flush_bullet()
                cur_bullet = [ln.lstrip("• ").strip()]
            elif cur_bullet is not None:
                cur_bullet.append(ln)
        elif section == "projects" or section == "education":
            if ln.startswith("•"):
                flush_bullet()
                cur_bullet = [ln.lstrip("• ").strip()]
            elif cur_bullet is not None:
                cur_bullet.append(ln)
            elif section == "education":
                r.education.append(ln)
        elif section == "certs":
            r.certs += [c.strip() for c in ln.split("|") if c.strip()]
    flush_bullet()
    # head: optional headline line, then contact line
    for h in head:
        if "@" in h or "linkedin" in h.lower():
            r.contact = h
        elif not r.headline:
            r.headline = h
    r.summary = re.sub(r"\s+", " ", " ".join(buf)).strip()
    r.skills = {k: _split_skills(" ".join(v)) for k, v in r.skills.items()}
    r.education = [re.sub(r"\s+", " ", e) for e in r.education]
    return r


def _split_skills(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return [x for x in out if x]


def numbers_in(text: str) -> set[str]:
    return {m.group(0).rstrip(".,") for m in NUM.finditer(text)}


class FactBank:
    def __init__(self, resumes: list[Resume]):
        self.resumes = {r.variant: r for r in resumes}
        self.skills: dict[str, str] = {}          # lower -> canonical spelling
        self.role_numbers: dict[str, set[str]] = {}
        self.role_bullets: dict[str, list[str]] = {}
        self.role_meta: dict[str, Role] = {}
        self.projects: list[str] = []
        self.education: list[str] = []
        self.certs: list[str] = []
        self.summaries: dict[str, str] = {}
        self.headlines: dict[str, str] = {}
        self.name = resumes[0].name if resumes else ""
        self.contact = next((r.contact for r in resumes if r.contact), "")
        for r in resumes:
            self.summaries[r.variant] = r.summary
            if r.headline:
                self.headlines[r.variant] = r.headline
            for cat, items in r.skills.items():
                for s in items:
                    self.skills.setdefault(s.lower(), s)
            for role in r.roles:
                k = role.key
                self.role_meta.setdefault(k, Role(role.title, role.company, role.dates))
                bl = self.role_bullets.setdefault(k, [])
                nums = self.role_numbers.setdefault(k, set())
                for b in role.bullets:
                    if b not in bl:
                        bl.append(b)
                    nums |= numbers_in(b)
            for p in r.projects:
                if p not in self.projects:
                    self.projects.append(p)
            for e in r.education:
                if e not in self.education:
                    self.education.append(e)
            for c in r.certs:
                if c not in self.certs:
                    self.certs.append(c)
        self.all_numbers: set[str] = set().union(*self.role_numbers.values()) if self.role_numbers else set()
        for p in self.projects + list(self.summaries.values()):
            self.all_numbers |= numbers_in(p)

    # -- construction ---------------------------------------------------
    @classmethod
    def from_pdfs(cls, paths: list[str | Path]) -> "FactBank":
        resumes, seen = [], set()
        for p in paths:
            p = Path(p)
            r = parse_resume(pdf_text(p), variant=re.sub(r"^[A-Za-z]+_[A-Za-z]+_(?=[A-Za-z]+_\d)", "", p.stem))
            sig = (r.summary, tuple(tuple(x.bullets) for x in r.roles))
            if sig in seen:      # identical duplicate upload
                continue
            seen.add(sig)
            resumes.append(r)
        return cls(resumes)

    def save(self, path: str | Path) -> None:
        data = {"resumes": [r.__dict__ | {"roles": [x.__dict__ for x in r.roles]} for r in self.resumes.values()]}
        Path(path).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "FactBank":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        res = []
        for d in data["resumes"]:
            d = dict(d)
            d["roles"] = [Role(**x) for x in d["roles"]]
            res.append(Resume(**d))
        return cls(res)

    # -- guard ----------------------------------------------------------
    def validate(self, resume: Resume) -> list[str]:
        """Return a list of violations; empty means every claim traces back to the fact bank."""
        problems: list[str] = []
        for role in resume.roles:
            k = role.key
            if k not in self.role_meta:
                problems.append(f"unknown role: {role.title} | {role.company} | {role.dates}")
                continue
            known = self.role_bullets[k]
            allowed = self.role_numbers[k]
            for b in role.bullets:
                if b in known:
                    continue
                extra = numbers_in(b) - allowed
                if extra:
                    problems.append(f"bullet has numbers not in fact bank for {role.company}: {sorted(extra)}")
        known_skills = set(self.skills)
        for cat, items in resume.skills.items():
            for s in items:
                if s.lower() not in known_skills:
                    problems.append(f"skill not in fact bank: {s}")
        for c in resume.certs:
            if c not in self.certs:
                problems.append(f"certification not in fact bank: {c}")
        for e in resume.education:
            if e not in self.education:
                problems.append(f"education line not in fact bank: {e}")
        if resume.summary and numbers_in(resume.summary) - self.all_numbers:
            problems.append(f"summary has numbers not in fact bank: {sorted(numbers_in(resume.summary) - self.all_numbers)}")
        return problems

    def validate_text(self, text: str) -> list[str]:
        """For free-text answers/cover notes: every number must exist in the fact bank."""
        extra = numbers_in(text) - self.all_numbers
        return [f"number not in fact bank: {x}" for x in sorted(extra) if len(re.sub(r"\D", "", x)) > 0 and x not in {"1", "2", "0"}]
