"""ATS-parseability rules, checked on the actual .docx that will be uploaded (parse it back like an ATS would).

errors  = things that make parsers drop or mangle content -> the runner falls back to a safer file
warnings = quality nudges, logged in the application notes
Rule set is our own, informed by the ATS lint ideas in the MIT-licensed career-ops project.
"""
from __future__ import annotations

import re
from pathlib import Path

STANDARD_HEADINGS = ["PROFESSIONAL SUMMARY", "SKILLS", "PROFESSIONAL EXPERIENCE", "EDUCATION"]
SAFE_FONTS = {"calibri", "arial", "times new roman", "cambria", "helvetica", "garamond", "georgia", "verdana", "tahoma", "liberation sans", None}
FIRST_PERSON = re.compile(r"\b(I|my|me|myself)\b")
FANCY = re.compile("[•●■❖→✓✔★☆ ​ ]")
DATE_PATTERNS = [re.compile(p) for p in (r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{4}\b", r"\b\d{1,2}/\d{4}\b", r"\b\d{4}-\d{2}\b")]


def check_docx(path: str | Path, jd_terms: set[str] | None = None, fb_terms: set[str] | None = None, name: str = "") -> dict:
    from docx import Document
    doc = Document(str(path))
    errors, warnings = [], []
    paras = [p for p in doc.paragraphs]
    text = "\n".join(p.text for p in paras)

    # structure a parser can't read
    if doc.tables:
        errors.append("contains a table (many parsers read tables out of order)")
    body = doc.element.body.xml
    if "<w:drawing" in body or "<w:pict" in body or "w:txbxContent" in body:
        errors.append("contains an image, shape or text box")
    for sec in doc.sections:
        if any(p.text.strip() for p in sec.header.paragraphs) or any(p.text.strip() for p in sec.footer.paragraphs):
            errors.append("content in header/footer (parsers often skip it)")
            break
    # contact info must be in the body and parseable
    top = "\n".join(p.text for p in paras[:5])
    if not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", top):
        errors.append("email not found near the top")
    if not re.search(r"\+?\d[\d\s()-]{7,}", top):
        errors.append("phone not found near the top")
    if name and name.split()[0].lower() not in (paras[0].text.lower() if paras else ""):
        errors.append("candidate name is not the first line")
    # headings
    upper = text.upper()
    for h in STANDARD_HEADINGS:
        if h not in upper:
            errors.append(f"missing standard section heading: {h.title()}")
    # content hygiene
    if FANCY.search(text):
        warnings.append("special bullet/space characters present")
    fonts = {(r.font.name or p.style.font.name or "").lower() or None for p in paras for r in p.runs}
    if any(f not in SAFE_FONTS for f in fonts):
        warnings.append(f"non-standard font(s): {sorted(f for f in fonts if f not in SAFE_FONTS)}")
    bullets = [p.text.strip() for p in paras if p.style.name.lower().startswith("list") and p.text.strip()]
    long_b = [b for b in bullets if len(b) > 260]
    if long_b:
        warnings.append(f"{len(long_b)} bullet(s) over ~2 lines")
    if len(set(bullets)) != len(bullets):
        errors.append("duplicate bullets")
    fp = [b for b in bullets if FIRST_PERSON.search(b)]
    if fp:
        warnings.append(f"{len(fp)} bullet(s) use first person")
    words = len(text.split())
    if words > 950:
        warnings.append(f"{words} words, likely over 2 pages")
    if words < 250:
        errors.append(f"only {words} words, content looks truncated")
    styles = {tuple(bool(re.search(p_, ln)) for p_ in DATE_PATTERNS) for ln in text.splitlines() if "|" in ln and re.search(r"\d{4}", ln)}
    if sum(1 for s in styles if any(s)) > 1:
        warnings.append("mixed date formats")
    empty_sections = [h for h in STANDARD_HEADINGS if re.search(rf"{h}\s*\n\s*(?:{'|'.join(STANDARD_HEADINGS)})", upper)]
    if empty_sections:
        errors.append(f"empty section: {empty_sections[0].title()}")
    # keyword coverage: JD terms the candidate genuinely has but the file omits
    cov = None
    if jd_terms:
        have = {t for t in jd_terms if re.search(rf"(?<![\w]){re.escape(t)}(?![\w])", text.lower())}
        cov = round(len(have) / len(jd_terms), 2)
        missed = sorted((jd_terms & (fb_terms or set())) - have)
        if missed:
            warnings.append(f"true JD keywords not in file: {', '.join(missed[:6])}")
    return {"errors": errors, "warnings": warnings, "keyword_coverage": cov, "words": words}
