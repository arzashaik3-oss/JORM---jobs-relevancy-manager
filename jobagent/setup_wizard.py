"""`python -m jobagent.cli setup`: asks the user for everything the agent needs and writes .env, profile_private.yaml,
the resume folder and the fact bank. Run it again any time to change an answer (Enter keeps the current value).

Nothing is sent anywhere: the answers stay in .env and profile_private.yaml, which git ignores.
"""
from __future__ import annotations

import getpass
import os
import re
import shutil
from pathlib import Path

import yaml

ENV = Path(".env")
ENV_EXAMPLE = Path(".env.example")
PRIV = Path("profile_private.yaml")
PRIV_EXAMPLE = Path("profile_private.example.yaml")
SECRET = re.compile(r"PASSWORD|KEY|SECRET|TOKEN", re.I)


def _ask(prompt: str, current: str = "", secret: bool = False) -> str:
    shown = ("(set, Enter keeps it)" if current and secret else (f"[{current}]" if current else ""))
    q = f"{prompt} {shown}: ".replace("  ", " ")
    try:
        v = getpass.getpass(q) if secret else input(q)
    except EOFError:
        v = ""
    v = v.strip()
    return v if v else current


def _yes(prompt: str, default: bool = True) -> bool:
    v = _ask(prompt + (" (Y/n)" if default else " (y/N)")).lower()
    return default if not v else v.startswith("y")


# ------------------------------------------------------------------------------------------------------------- .env
def _env_keys() -> list[tuple[str, str]]:
    """(key, help text) in the order of .env.example; the comment lines above a key are its help."""
    out, note = [], []
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("#"):
            t = s.lstrip("# ").strip()
            if t and not t.startswith("----") and "=" not in t:
                note.append(t)
            continue
        m = re.match(r"([A-Z_]+)=", s)
        if m:
            out.append((m.group(1), " ".join(note[-2:])))
        note = []
    return out


def _read_env() -> dict:
    d = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                d[k.strip()] = v.split(" #")[0].strip()
    return d


def setup_env() -> None:
    print("\n=== 1/4  API keys and the mailbox the agent uses (.env) ===")
    print("Press Enter to skip an optional value. Passwords and keys are typed hidden.\n")
    cur = _read_env()
    for key, help_ in _env_keys():
        optional = not key.startswith(("ANTHROPIC_API_KEY", "JOBAGENT_EMAIL", "JOBAGENT_IMAP_PASSWORD"))
        if help_:
            print(f"  {help_}")
        cur[key] = _ask(f"{key}{' (optional)' if optional else ''}", cur.get(key, ""), secret=bool(SECRET.search(key)))
    lines = [f"{k}={v}" for k, v in cur.items()]
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(ENV, 0o600)
    except OSError:
        pass
    print(f"  saved {ENV} (git ignores it)")


# ------------------------------------------------------------------------------------------------- profile questions
def _questions() -> list[tuple[str, str, object]]:
    """(dotted key, question, default) from profile_private.example.yaml: the comment after each key is its question."""
    out, stack = [], []
    for line in PRIV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^(\s*)([A-Za-z_]+):\s*(.*?)\s*(?:#\s*(.*))?$", line)
        if not m:
            continue
        indent, key, val, q = len(m.group(1)), m.group(2), m.group(3), m.group(4) or ""
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if val == "":                       # a section (address:, eeo:, education:...)
            stack.append((indent, key))
            continue
        path = ".".join([k for _, k in stack] + [key])
        try:
            default = yaml.safe_load(val)
        except yaml.YAMLError:
            default = val
        out.append((path, q or key.replace("_", " "), default))
    return out


def _get(d: dict, path: str):
    for k in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _set(d: dict, path: str, v) -> None:
    ks = path.split(".")
    for k in ks[:-1]:
        d = d.setdefault(k, {})
    d[ks[-1]] = v


def _fmt(v) -> str:
    if isinstance(v, (list, dict)):
        return yaml.safe_dump(v, default_flow_style=True).strip() if v else ""
    return "" if v is None else str(v)


def _parse(s: str, like):
    if isinstance(like, (list, dict)) or s.startswith(("[", "{")):
        try:
            v = yaml.safe_load(s)
            return v if isinstance(v, (list, dict)) else [x.strip() for x in s.split(",") if x.strip()]
        except yaml.YAMLError:
            return [x.strip() for x in s.split(",") if x.strip()]
    if isinstance(like, bool):
        return s.lower().startswith(("y", "t", "1"))
    return s


BASICS = [  # the facts in config.yaml `profile:` that every form needs; saved in profile_private.yaml (it overrides config.yaml)
    ("first_name", "First name"), ("middle_name", "Middle name (Enter if none)"), ("last_name", "Last name"),
    ("full_name", "Full legal name as forms should show it"), ("email", "Email employers should use"),
    ("phone", "Phone with country code, e.g. +44 7700 900123"), ("linkedin", "LinkedIn profile URL (Enter if none)"),
    ("location", "Where you live: City, Country"), ("country", "Home country name"), ("home_country", "Home country 2-letter code, e.g. PT"),
    ("nationality", "Nationality, e.g. Portuguese"), ("citizenship", "Country of citizenship"),
    ("timezone", "Time zone, e.g. WET (UTC+0)"), ("current_company", "Current employer (Enter if none)"),
    ("current_title", "Current job title"), ("years_experience", "Years of relevant experience, e.g. 5"),
    ("notice_period", "Notice period, e.g. Immediate / 1 month"), ("highest_education", "Highest degree, e.g. Master of Science (MSc)"),
]


def setup_profile() -> None:
    print("\n=== 2/4  About you (profile_private.yaml) ===")
    print("Only what you type here is ever put on a form. Enter skips a question (the agent then asks you when a form needs it).\n")
    data = yaml.safe_load(PRIV.read_text(encoding="utf-8")) if PRIV.exists() else {}
    data = data or {}
    for key, q in BASICS:
        data[key] = _ask(q, _fmt(data.get(key)))
    data["needs_sponsorship"] = _yes("Do you need visa sponsorship to work outside your home country?", bool(data.get("needs_sponsorship", True)))
    data["willing_to_relocate"] = _yes("Are you willing to relocate?", bool(data.get("willing_to_relocate", True)))
    auth = _ask("Countries where you ALREADY have the right to work (comma separated)", ", ".join(data.get("authorized_countries") or []))
    data["authorized_countries"] = [x.strip() for x in auth.split(",") if x.strip()]
    # work history
    if _yes("Enter / update your work history now?", not data.get("work_history")):
        hist = []
        print("  Newest first. Use the exact company names and titles on your resume. Empty company name = done.")
        while True:
            c = _ask("   company")
            if not c:
                break
            t = _ask("   title")
            s = _ask("   start (YYYY-MM)")
            e = _ask("   end (YYYY-MM, or 'present')", "present" if not hist else "")
            hist.append({"company": c, "title": t, "start": s, "end": e})
        if hist:
            data["work_history"] = hist
    if _yes("Go through the detailed questions (salary, education, diversity, short texts...)?", True):
        for path, q, default in _questions():
            cur = _get(data, path)
            label = path.replace("_", " ").replace(".", " > ")
            v = _ask(f"  {label}: {q}" if q != path.split(".")[-1].replace("_", " ") else f"  {label}",
                     _fmt(cur if cur not in (None, "") else default))
            _set(data, path, _parse(v, default) if v != "" else ("" if not isinstance(default, (list, dict, bool)) else default))
    PRIV.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"  saved {PRIV} (git ignores it)")


def setup_resumes() -> None:
    print("\n=== 3/4  Your resume(s) ===")
    print("The agent only uses facts from your resume PDFs (it rewords and reorders them, never invents).")
    print("You can give several variants (e.g. Product, Program, Technical); each becomes a starting point for tailoring.")
    Path("resumes").mkdir(exist_ok=True)
    src = _ask("Folder or PDF file with your resume(s) (Enter to keep what is in resumes/)")
    pdfs = []
    if src:
        p = Path(src).expanduser()
        pdfs = sorted(p.glob("*.pdf")) if p.is_dir() else [p]
        for f in pdfs:
            shutil.copy2(f, Path("resumes") / f.name)
    pdfs = sorted(Path("resumes").glob("*.pdf"))
    if not pdfs:
        print("  no PDFs yet: put your resume PDFs in the resumes folder and run `python -m jobagent.cli init resumes/*.pdf`")
        return
    from .factbank import FactBank
    fb = FactBank.from_pdfs(pdfs)
    Path("data").mkdir(exist_ok=True)
    fb.save("data/factbank.json")
    print(f"  fact bank built from {len(pdfs)} PDF(s): {len(fb.resumes)} variants, {len(fb.skills)} skills (data/factbank.json, git-ignored)")
    photo = _ask("Optional: path to a profile photo for forms that ask for one (Enter to skip)")
    if photo and Path(photo).expanduser().exists():
        shutil.copy2(Path(photo).expanduser(), Path("profile_photo" + Path(photo).suffix.lower()))


def check() -> None:
    print("\n=== 4/4  Check ===")
    from .cli import load_env
    load_env()
    missing = [k for k in ("ANTHROPIC_API_KEY", "JOBAGENT_EMAIL", "JOBAGENT_IMAP_PASSWORD") if not os.getenv(k)]
    if missing:
        print("  still missing in .env: " + ", ".join(missing))
    try:
        from .llm import preflight
        why = preflight() if os.getenv("ANTHROPIC_API_KEY") else "no ANTHROPIC_API_KEY in .env"
        print("  Anthropic API: " + ("OK" if not why else f"NOT working ({why})"))
    except Exception as e:  # noqa: BLE001
        print(f"  Anthropic API check skipped ({type(e).__name__})")
    print("\nDone. Next: review config.yaml (countries, search_queries, exclude_companies), then run\n"
          "   python -m jobagent.cli go            (fetch, apply, finish, report)\n")


def main() -> None:
    if not ENV_EXAMPLE.exists() or not PRIV_EXAMPLE.exists():
        raise SystemExit("run this from the repository folder (where .env.example and profile_private.example.yaml are)")
    print("Job agent setup. Your answers stay on this computer (.env, profile_private.yaml, resumes/, data/).")
    if Path(".git").exists():
        # .env and profile_private.yaml come blank with the repository: tell git to never pick up what you write in them
        import subprocess
        subprocess.run(["git", "update-index", "--skip-worktree", ".env", "profile_private.yaml"], capture_output=True)
    setup_env()
    setup_profile()
    setup_resumes()
    check()
