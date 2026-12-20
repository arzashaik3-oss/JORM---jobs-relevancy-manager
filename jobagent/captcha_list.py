"""Jobs that stopped at a CAPTCHA / 'verify you are human' / bot-check page, listed in queue/captcha_jobs.xlsx with one
sheet per run (newest first). You solve the checks yourself (`python -m jobagent.cli finish` opens each job pre-filled);
the agent never solves them. Each run, and each `finish`, refreshes the Status column of every sheet from the database.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .scorecard import HUMAN_CHECK, load_attempts, last_run

PATH = "queue/captcha_jobs.xlsx"
COLS = ["#", "Company", "Role", "Country", "Site", "Apply link", "Check", "Form pre-filled", "Status", "Solved by you (Y/N)", "Your notes", "Job id"]
WIDTHS = [4, 26, 44, 8, 14, 60, 22, 14, 22, 18, 30, 18]


def _check_kind(detail: str) -> str:
    d = detail or ""
    if re.search(r"(?i)cloudflare|refused the (automated )?browser|not serving|blank page", d):
        return "site bot check"
    if re.search(r"(?i)verify you are human|human check|unusual activity|slide right", d):
        return "verify you are human"
    return "CAPTCHA"


def _status(state: str | None) -> str:
    return {"submitted": "submitted", "unconfirmed": "sent, not confirmed", "closed": "closed"}.get(state or "", "open: run `finish`")


def rows_for_run(rows: list[dict]) -> list[dict]:
    final: dict[str, dict] = {}
    for r in rows:
        final[r["job"]] = r
    out = []
    for r in final.values():
        if r["state"] == "submitted":
            continue
        if r["state"] == "blocked" or HUMAN_CHECK.search(r.get("detail") or ""):
            out.append(r)
    return out


def write(con=None, since: str | None = None, path: str = PATH) -> tuple[str, int]:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    rows = load_attempts()
    rows = [r for r in rows if r.get("t", "") >= since] if since else last_run(rows)
    if not rows:
        return path, 0
    jobs = rows_for_run(rows)
    states = {}
    if con is not None:
        try:
            states = dict(con.execute("SELECT job_id, state FROM applications").fetchall())
        except Exception:  # noqa: BLE001
            states = {}
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.load_workbook(p) if p.exists() else openpyxl.Workbook()
    if not p.exists() and wb.sheetnames == ["Sheet"]:
        wb.remove(wb["Sheet"])
    name = "Run " + rows[0]["t"][:16].replace(":", "-")
    if name in wb.sheetnames:
        wb.remove(wb[name])
    ws = wb.create_sheet(name, 0)
    head = Font(bold=True, color="FFFFFF")
    fill = PatternFill("solid", fgColor="1F3864")
    ws.append(COLS)
    for c in ws[1]:
        c.font, c.fill = head, fill
        c.alignment = Alignment(vertical="center")
    for i, r in enumerate(sorted(jobs, key=lambda x: (x.get("ats") or "", x.get("company") or "")), 1):
        prefilled = "yes" if (r.get("answers") or []) else "no"
        ws.append([i, r.get("company", ""), r.get("title", ""), r.get("country", ""), r.get("ats", ""), r.get("url", ""),
                   _check_kind(r.get("detail") or ""), prefilled, _status(states.get(r["job"], r["state"])), "", "", r["job"]])
        link = ws.cell(row=i + 1, column=6)
        if link.value:
            link.hyperlink, link.font = link.value, Font(color="0563C1", underline="single")
    for k, w in enumerate(WIDTHS, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(k)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    if states:
        for other in wb.worksheets[1:]:
            hdr = [c.value for c in other[1]]
            if "Status" not in hdr or "Job id" not in hdr:
                continue
            si, ji = hdr.index("Status") + 1, hdr.index("Job id") + 1
            for row in range(2, other.max_row + 1):
                jid = other.cell(row=row, column=ji).value
                if jid in states:
                    other.cell(row=row, column=si).value = _status(states[jid])
    wb.save(p)
    return str(p), len(jobs)


def refresh(con, path: str = PATH) -> int:
    """After `finish`: update the Status column of every sheet from the database. Returns how many rows changed."""
    p = Path(path)
    if not p.exists() or con is None:
        return 0
    import openpyxl
    states = dict(con.execute("SELECT job_id, state FROM applications").fetchall())
    wb = openpyxl.load_workbook(p)
    n = 0
    for ws in wb.worksheets:
        hdr = [c.value for c in ws[1]]
        if "Status" not in hdr or "Job id" not in hdr:
            continue
        si, ji = hdr.index("Status") + 1, hdr.index("Job id") + 1
        for row in range(2, ws.max_row + 1):
            jid = ws.cell(row=row, column=ji).value
            if jid in states and ws.cell(row=row, column=si).value != _status(states[jid]):
                ws.cell(row=row, column=si).value = _status(states[jid])
                n += 1
    wb.save(p)
    return n


def summary_line(path: str, n: int) -> str:
    return (f"CAPTCHA / human-check jobs this run: {n} -> {path} (new sheet). Run `python -m jobagent.cli finish` to open them pre-filled; "
            f"you solve the check, the agent fills the rest and learns your answers." if n else "No CAPTCHA / human-check jobs this run.")


if __name__ == "__main__":                                       # pragma: no cover
    print(json.dumps(write()))
