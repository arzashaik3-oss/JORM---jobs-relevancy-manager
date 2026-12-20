""
from __future__ import annotations

import html
import re
from pathlib import Path

NAVY = "#1F3A5F"

CSS = """
@page { size: A4; margin: 10mm 16mm 9mm 16mm; }
* { box-sizing: border-box; }
body { font-family: Arial, "Liberation Sans", Helvetica, sans-serif; font-size: __FS__pt; line-height: 1.22; color: #000; margin: 0; }
h1 { font-size: 15.5pt; color: __NAVY__; text-align: center; margin: 0 0 1pt 0; font-weight: bold; }
.headline { text-align: center; font-weight: bold; font-size: 8.6pt; margin: 0 0 1pt 0; }
.contact { text-align: center; font-size: 8.6pt; margin: 0 0 3pt 0; }
h2 { font-size: 9.6pt; color: __NAVY__; font-weight: bold; text-transform: uppercase; margin: 5pt 0 2.5pt 0; padding-bottom: 1.5pt;
     border-bottom: 0.9pt solid __NAVY__; letter-spacing: 0.1pt; }
p { margin: 0 0 1.5pt 0; }
.role { margin: 2.5pt 0 0.5pt 0; }
ul { margin: 0 0 1pt 0; padding-left: 11pt; }
li { margin: 0 0 1pt 0; padding-left: 1pt; }
li::marker { font-size: 7pt; }
b { font-weight: bold; }
"""


def _e(s: str) -> str:
    return html.escape(s or "", quote=False)


def resume_html(resume, font_pt: float = 9.3) -> str:
    out = [f"<h1>{_e(resume.name)}</h1>"]
    if resume.headline:
        out.append(f"<div class='headline'>{_e(resume.headline)}</div>")
    if resume.contact:
        out.append(f"<div class='contact'>{_e(resume.contact)}</div>")
    if resume.summary:
        out += ["<h2>Professional Summary</h2>", f"<p>{_e(resume.summary)}</p>"]
    if resume.skills:
        out.append("<h2>Skills</h2>")
        out += [f"<p><b>{_e(cat)}:</b> {_e(', '.join(items))}</p>" for cat, items in resume.skills.items() if items]
    if resume.roles:
        out.append("<h2>Professional Experience</h2>")
        for r in resume.roles:
            tail = " | ".join(x for x in (r.company, r.dates) if x)
            out.append(f"<div class='role'><b>{_e(r.title)}</b>{' | ' + _e(tail) if tail else ''}</div>")
            out.append("<ul>" + "".join(f"<li>{_e(b)}</li>" for b in r.bullets) + "</ul>")
    if resume.projects:
        out.append("<h2>Key Projects</h2><ul>")
        for p in resume.projects:
            m = re.match(r"^(.{3,140}?\)):\s*(.*)$", p) or re.match(r"^([^:]{3,120}):\s*(.*)$", p)
            out.append(f"<li><b>{_e(m.group(1))}:</b> {_e(m.group(2))}</li>" if m else f"<li>{_e(p)}</li>")
        out.append("</ul>")
    if resume.education:
        out.append("<h2>Education</h2>")
        for ed in resume.education:
            m = re.match(r"^([^,]+(?:\([^)]*\))?),\s*(.*)$", ed)
            out.append(f"<p><b>{_e(m.group(1))}</b>, {_e(m.group(2))}</p>" if m else f"<p>{_e(ed)}</p>")
    if resume.certs:
        out += ["<h2>Certifications</h2>", f"<p>{_e(' | '.join(resume.certs))}</p>"]
    css = CSS.replace("__FS__", f"{font_pt:.2f}").replace("__NAVY__", NAVY)
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{''.join(out)}</body></html>"


def write_pdf(resume, path: str | Path) -> Path:
    ""
    from playwright.sync_api import sync_playwright
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        br = p.chromium.launch()
        try:
            pg = br.new_page()
            fs = 9.3
            for _ in range(6):                         # shrink a little only if it would spill onto page 2
                pg.set_content(resume_html(resume, fs))
                pg.emulate_media(media="print")
                h = pg.evaluate("document.body.scrollHeight")
                if h <= 1060 or fs <= 8.6:             # ~A4 printable height in CSS px at these margins
                    break
                fs = round(fs - 0.15, 2)
            pg.pdf(path=str(path), format="A4", print_background=True, prefer_css_page_size=True)
        finally:
            br.close()
    return path
