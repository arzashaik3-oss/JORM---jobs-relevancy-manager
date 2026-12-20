""
from __future__ import annotations

import json
import random
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from .answers import AUTO_CONFIDENCE, AnswerBank
from .captcha import has_visible_captcha
from .sources.ats import detect_ats

CAPTCHA_SEL = "iframe[src*='recaptcha'], iframe[src*='hcaptcha'], .g-recaptcha, .h-captcha, [data-sitekey]"
FIELD_JS = """
() => {
  const out = [];
  // forms built from web components (SmartRecruiters) keep their inputs inside shadow roots: walk into them too
  const els = [];
  const WDH = [...document.querySelectorAll('h2, h3, h4, h5, [role=heading]')];
  const wdBlock = el => { let last = null;
    for (const h of WDH) { if (h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) last = h; else break; }
    const m = last && (last.innerText || '').trim().match(/^(work experience|experience|education)\\s+(\\d+)$/i);
    if (m) return (/^education/i.test(m[1]) ? 'Education' : 'Employment') + ' block ' + (+m[2] - 1) + ': ';

    // had no block and got no answer): the field's data-fkit-id ('education-33--firstYearAttended') names its block
    const fc = el.closest && el.closest('[data-fkit-id]'); const fk = fc && (fc.getAttribute('data-fkit-id') || '').match(/^(education|workExperience)-(\\d+)--/);
    if (!fk) return '';
    const ids = [...new Set([...document.querySelectorAll('[data-fkit-id^="' + fk[1] + '-"]')].map(e => ((e.getAttribute('data-fkit-id') || '').match(/^\\w+-\\d+/) || [''])[0]))];
    return (fk[1] === 'education' ? 'Education' : 'Employment') + ' block ' + Math.max(0, ids.indexOf(fk[1] + '-' + fk[2])) + ': '; };
  const walk = root => { root.querySelectorAll('input, textarea, select').forEach(e => els.push(e));
                         root.querySelectorAll('*').forEach(e => { if (e.shadowRoot) walk(e.shadowRoot); }); };
  walk(document);
  els.forEach((el, i) => {
    const RT = (el.getRootNode && el.getRootNode().getElementById) ? el.getRootNode() : document;
    const t = (el.type || el.tagName).toLowerCase();
    if (['hidden','submit','button','image','reset','password'].includes(t)) return;   // passwords: only the account step, from your vault
    if ((/myworkday(jobs|site)[.]com/.test(location.host) && el.getAttribute('data-automation-id') === 'searchBox')
        || el.closest('[data-automation-id=multiSelectContainer], [data-uxi-widget-type=multiselect]')) return;
    if (el.disabled && t !== 'file') return;

    // label, so it was reported as an unanswered required question 'CA_123' and failed ~30 applications. The combobox is the question.
    if (!['radio','checkbox','file'].includes(t) && el.getAttribute('role') !== 'combobox') {
      const r0 = el.getBoundingClientRect();
      if (el.getAttribute('aria-hidden') === 'true' || (r0.width <= 1 && r0.height <= 1)) return;
    }
    let r = el.getBoundingClientRect();
    if ((r.width === 0 || r.height === 0) && (el.getAttribute('role') === 'combobox' || /select__input/.test(el.className || ''))) {
      const c = el.closest('[class*=control], [class*=container]'); if (c) r = c.getBoundingClientRect();
    }
    if (t !== 'file' && (r.width === 0 || r.height === 0)) return;
    let label = '';
    // the question's own container (Ashby fieldEntry, Greenhouse/Lever field wrappers): its heading is the real label
    // the question's own heading: the NEAREST container holding exactly one question heading. A wider wrapper (Greenhouse
    // 'custom questions', Elastic, Apaleo) holds many, and its first one ('LinkedIn Profile') used to be taken for every dropdown.
    const HEADS = '.ashby-application-form-question-title, label[class*=question-title], .application-label, legend, label';
    let box = null, head = null;
    // a question's own container, where the form has one (Ashby field entry, Lever application-question, Greenhouse field)
    const own = el.closest('.ashby-application-form-field-entry, [class*=_fieldEntry], [class*=fieldEntry], .application-question, li.application-question');
    if (own) {
      const h = own.querySelector('.ashby-application-form-question-title, label[class*=question-title], .application-label, legend');
      if (h && !h.contains(el)) { box = own; head = h; }
    }
    for (let a = el.parentElement, k = 0; !head && a && k < 7; a = a.parentElement, k++) {
      const hs = [...a.querySelectorAll(HEADS)].filter(h => !h.contains(el) && !(h.querySelector && h.querySelector('input[type=checkbox], input[type=radio]')));
      if (hs.length === 1) { box = a; head = hs[0]; break; }
      if (hs.length > 1) break;
    }
    if (el.id) { const l = RT.querySelector('label[for="' + CSS.escape(el.id) + '"]') || document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) label = l.innerText; }
    if (!label && el.getAttribute('aria-labelledby')) label = el.getAttribute('aria-labelledby').split(/\\s+/).map(id => { const n = RT.getElementById(id) || document.getElementById(id); return n ? n.innerText : ''; }).join(' ');
    if (!label && head && t !== 'radio' && t !== 'checkbox') label = head.innerText;
    if (!label) { const l = el.closest('label'); if (l) label = l.innerText; }
    if (!label) label = el.getAttribute('aria-label') || '';
    if (!label) { const g = el.closest('.field, .application-question, .form-group, li, fieldset'); if (g) { const l = g.querySelector('label, legend, .application-label'); if (l) label = l.innerText; } }
    if (!label) label = el.placeholder || el.name || '';

    if (/^\\s*(start|end) date (month|year)/i.test(label) && el.closest('.employment-form, [class*=employment i], [class*=work-experience i], [id*=employment i]')) label = 'Employment ' + label;

    { const bm = (el.id || '').match(/-(\\d+)(?:_\\d+)?$/);
      if (bm && +bm[1] > 0 && el.closest('.employment-form, .employment--container')) label = 'Employment block ' + bm[1] + ': ' + label.replace(/^Employment /, '');
      else if (bm && +bm[1] > 0 && el.closest('.education--form, .education--container')) label = 'Education block ' + bm[1] + ': ' + label; }

    // blocks repeat the same labels; the heading above a field says which degree / job it belongs to
    if (/myworkday(jobs|site)[.]com/.test(location.host)) { const wb = wdBlock(el); if (wb) label = wb + label; }
    let gl = '';
    if (t === 'radio' || t === 'checkbox') {
      const g = el.closest('fieldset, [role=radiogroup], [role=group], .application-question, .field, .form-group, [class*=question i]');
      const gl_ids = g && g.getAttribute('aria-labelledby');
      if (gl_ids) gl = gl_ids.split(/\\s+/).map(id => { const n = document.getElementById(id); return n ? (n.innerText || n.textContent || '') : ''; }).join(' ').trim().replace(/\\s+/g, ' ');
      if (!gl && g && g.querySelectorAll('input[type=' + t + ']').length > (t === 'checkbox' ? 1 : 0)) {
        const own = new Set([...g.querySelectorAll('input[type=' + t + ']')].map(r => { const l = r.closest('label') || (r.id && document.querySelector('label[for="' + CSS.escape(r.id) + '"]')); return l ? (l.innerText || l.textContent || '').trim() : ''; }));
        for (const c of g.querySelectorAll('legend, .application-label, [class*=label], label, h3, h4, p, span')) {
          const tx = (c.innerText || c.textContent || '').trim().replace(/\\s+/g, ' ');
          if (tx && tx.length > 3 && !own.has((c.innerText || c.textContent || '').trim()) && !c.querySelector('input')) { gl = tx; break; }
        }
      }
    }
    const jid = el.getAttribute('data-ja') || String(window.__jaN = (window.__jaN || 0) + 1);
    el.setAttribute('data-ja', jid);
    const opts = el.tagName === 'SELECT' ? [...el.options].map(o => o.text.trim()).filter(Boolean) : [];
    out.push({idx: parseInt(jid, 10), type: t, tag: el.tagName.toLowerCase(), label: label.trim().replace(/\\s+/g, ' '), name: el.name || '', id: el.id || '',
              required: el.required || el.getAttribute('aria-required') === 'true' || /\\*|✱/.test(label)
                        || !!(head && (/required/i.test(head.className || '') || /[*✱]\\s*$/.test(head.innerText || ''))), options: opts,
              value: el.type === 'checkbox' || el.type === 'radio' ? '' : (el.value || ''), checked: !!el.checked,
              groupLabel: gl, placeholder: el.placeholder || '',
              ctx: t === 'file' ? ((box || (el.parentElement && el.parentElement.parentElement) || el).innerText || '').slice(0, 160) : '',
              combo: t !== 'tel' && !/phone|telefon|t[ée]l[ée]phone|mobile|handy/i.test((el.name || '') + ' ' + (el.id || '') + ' ' + (el.autocomplete || '')) &&
                     (el.getAttribute('role') === 'combobox' || !!el.getAttribute('aria-autocomplete') || /start typing|search for|type to search/i.test(el.placeholder || ''))
                     || /location-input|select__input/.test(el.className || '') || (el.name === 'location' && el.getAttribute('autocomplete') === 'off')});
  });
  return out;
}
"""


PHONE_LABEL = re.compile(r"phone|telefon|t[ée]l[ée]phone|mobile|handy|cell|m[óo]vil|celular|numéro de t|telefoonnummer|puhelin", re.I)
PHONE_CC_JS = r"""
(e) => {
  // the country-code picker that belongs to this phone box (react-phone-number-input, intl-tel-input, Recruitee/Teamtailor pickers)
  document.querySelectorAll('[data-ja-cc]').forEach(x => x.removeAttribute('data-ja-cc'));
  const box = e.closest('.PhoneInput, .iti, [class*=phone i], [class*=Phone]') || e.parentElement && e.parentElement.parentElement;
  if (!box) return {kind: ''};
  const sel = box.querySelector('select');
  if (sel) { sel.setAttribute('data-ja-cc', '1'); return {kind: 'select', cur: sel.value}; }
  const iti = box.querySelector('.iti__selected-flag, .iti__selected-country, .iti__flag-container button');
  if (iti) { iti.setAttribute('data-ja-cc', '1'); return {kind: 'iti', cur: (iti.getAttribute('title') || iti.innerText || '')}; }
  const b = [...box.querySelectorAll('button, [role=combobox]')].find(x => x !== e && /country|pays|land|indicatif|code|vorwahl|prefijo/i.test(
              (x.getAttribute('aria-label') || '') + ' ' + (x.id || '') + ' ' + (x.className || '')));
  if (b) { b.setAttribute('data-ja-cc', '1'); return {kind: 'button', cur: (b.getAttribute('aria-label') || b.innerText || '')}; }
  return {kind: ''};
}
"""


def _fill_phone(page, sel, txt: str) -> str:
    ""
    m = re.match(r"\s*\+?(\d{1,3})[\s-]*(.+)$", txt or "")
    cc, national = (m.group(1), re.sub(r"[^\d]", "", m.group(2))) if m and (txt or "").strip().startswith("+") else ("", re.sub(r"[^\d]", "", txt or ""))
    if "myworkdayjobs.com" in (page.url or "") or "myworkdaysite.com" in (page.url or ""):


        try:
            page.fill(sel, national or re.sub(r"[^\d]", "", txt or ""))
            return page.locator(sel).first.input_value()
        except Exception:  # noqa: BLE001
            pass
    info = {"kind": ""}
    try:
        info = page.locator(sel).first.evaluate(PHONE_CC_JS)
    except Exception:  # noqa: BLE001
        pass
    from . import me as ME
    home_words = ME.country_names()
    home_re = re.compile("|".join([re.escape(w) for w in home_words] + [re.escape("+" + cc) if cc else r"(?!x)x", "^" + re.escape(ME.cc().lower()) + "$" if ME.cc() else r"(?!x)x"]), re.I) \
        if home_words else re.compile(r"(?!x)x")
    try:
        if info.get("kind") and cc and cc == ME.phone_cc() and not home_re.search(info.get("cur") or ""):
            if info["kind"] == "select":
                opts = page.locator('[data-ja-cc="1"] option').all_inner_texts()
                vals = page.locator('[data-ja-cc="1"] option').evaluate_all("os => os.map(o => o.value)")
                i = next((k for k, (t, v) in enumerate(zip(opts, vals)) if home_re.search(t) or (ME.cc() and v.upper() == ME.cc())), None)
                if i is not None:
                    page.select_option('[data-ja-cc="1"]', value=vals[i])
            elif info["kind"] == "iti":
                page.click('[data-ja-cc="1"]'); page.wait_for_timeout(400)
                c2 = ME.cc().lower()
                li = page.query_selector(f'li[data-country-code="{c2}"], li[data-country-code="{c2.upper()}"], [id*="iti"][id$="-item-{c2}"]') if c2 else None
                if li:
                    li.click()
            else:


                loc = page.locator(sel).first
                loc.click(); page.keyboard.press("Control+a"); page.keyboard.press("Backspace")
                loc.press_sequentially(f"+{cc} {national}", delay=25); page.wait_for_timeout(300)
                now = page.locator('[data-ja-cc="1"]').first
                cur = (now.get_attribute("aria-label") or "") + " " + (now.inner_text() or "") if now.count() else ""
                if home_re.search(cur):
                    return loc.input_value()
                page.click('[data-ja-cc="1"]'); page.wait_for_timeout(400)
                for word in home_words[:3]:
                    try:
                        page.keyboard.type(word, delay=40); page.wait_for_timeout(700)
                    except Exception:  # noqa: BLE001
                        pass
                    hit = page.locator('[role=option]:visible').filter(has_text=re.compile(r"\b" + re.escape(word) + r"\b", re.I)).first
                    if hit.count():
                        hit.click(); break
                    for _ in range(len(word)):
                        page.keyboard.press("Backspace")
            page.wait_for_timeout(300)
            page.fill(sel, national)
        else:
            page.fill(sel, txt)
        v = page.locator(sel).first.input_value()
        if not re.sub(r"\D", "", v or ""):
            page.fill(sel, f"+{cc} {national}" if cc else national)       # the box refused that format: try the other one
            v = page.locator(sel).first.input_value()
        return v
    except Exception:  # noqa: BLE001
        page.fill(sel, txt)
        return txt


def _tick(page, sel) -> bool:
    ""
    loc = page.locator(sel).first
    for how in ("normal", "force", "js"):
        try:
            if how == "normal":
                loc.check(timeout=3000)
            elif how == "force":
                loc.check(timeout=3000, force=True)
            else:
                loc.evaluate("e => { if (!e.checked) e.click(); }")
            if loc.evaluate("e => e.checked"):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _check_radio(page, sel) -> None:
    """Tick a radio. Some forms (Workable) hide the real input behind a styled button: then click that button/label."""
    try:
        page.check(sel, timeout=4000)
    except Exception:  # noqa: BLE001
        pass
    if page.locator(sel).first.evaluate("e => e.checked"):
        return
    page.evaluate("() => document.querySelectorAll('[data-ja-rw]').forEach(x => x.removeAttribute('data-ja-rw'))")

    # inside a div[role=radio]; a click on that div does nothing, a click on the label (its text) ticks it. The label comes first.
    page.locator(sel).first.evaluate("""e => { const w = (e.id && document.querySelector('label[for="' + CSS.escape(e.id) + '"]')) || e.closest('label')
                                            || e.closest('[role=radio]') || (e.parentElement && e.parentElement.querySelector('[role=radio], button')) || e.parentElement;
                                            (w || e).setAttribute('data-ja-rw', '1'); (w || e).scrollIntoView({block: 'center'}); }""")
    try:
        page.locator('[data-ja-rw="1"]').first.click(timeout=4000)          # a real click: React ignores element.click() on some forms
    except Exception:  # noqa: BLE001
        page.locator('[data-ja-rw="1"]').first.evaluate("e => e.click()")
    page.wait_for_timeout(300)
    ok = "e => e.checked || (e.closest('[role=radio]') && e.closest('[role=radio]').getAttribute('aria-checked') === 'true')"
    if not page.locator(sel).first.evaluate(ok):
        page.locator(sel).first.evaluate("""e => { const l = e.closest('label'); const t = l && [...l.querySelectorAll('span, div')].find(x => (x.innerText || '').trim());
                                                (t || l || e).click(); }""")
        page.wait_for_timeout(300)
    if not page.locator(sel).first.evaluate(ok):
        raise RuntimeError("radio would not tick")


LABEL_JUNK = re.compile(r"SVGs? not supported by this browser\.?|Your browser does not support SVGs?\.?", re.I)


def _group_radios(fields):
    """Collapse radio inputs sharing a name into one question with options; same for checkbox lists under one question heading."""
    out, groups = [], {}
    for f in fields:
        for k in ("label", "groupLabel"):
            if f.get(k):
                f[k] = LABEL_JUNK.sub("", f[k]).strip()      # Workable's tooltip icon text is not part of the question
        if f["type"] == "radio" and f["name"]:
            g = groups.setdefault(("r", f["name"]), {**f, "options": [], "idxs": [], "type": "radio"})
            g["options"].append(f["label"])
            g["idxs"].append(f["idx"])
            continue
        if f["type"] == "checkbox" and f.get("groupLabel"):
            g = groups.setdefault(("c", f["groupLabel"]), {**f, "options": [], "idxs": [], "type": "checkgroup", "label": f["groupLabel"]})
            g["options"].append(f["label"])
            g["idxs"].append(f["idx"])
            g["required"] = g["required"] or f["required"]
            continue
        out.append(f)
    return out + list(groups.values())


JUNK_LABEL = re.compile(r"^\s*(search\b|start typing|ask .{0,30}copilot|get industry insights|select\.\.\.)", re.I)


def _photo_file() -> str | None:
    ""
    d = Path("resumes")
    for pat in ("profile_photo.jpg", "profile_photo.png", "photo*.jpg", "photo*.png", "*photo*.jp*g"):
        hit = sorted(d.glob(pat)) if d.exists() else []
        if hit:
            return str(hit[0])
    return None


def _write_cover_docx(text: str, path: Path, name: str = "") -> Path:
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Calibri", Pt(11)
    for para in text.split("\n\n"):
        doc.add_paragraph(para.strip())
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


def _write_cover_pdf(page, text: str, path: Path, name: str = "", contact: str = "") -> Path | None:
    ""
    import html as _h
    try:
        br = page.context.browser
        if br is None:
            return None
        hb = br.browser_type.launch(headless=True)
        try:
            pg = hb.new_page()
            paras = "".join(f"<p>{_h.escape(x.strip())}</p>" for x in text.split("\n\n") if x.strip())
            pg.set_content("<!doctype html><html><head><meta charset='utf-8'><style>@page{size:A4;margin:18mm 20mm}"
                           "body{font-family:Arial,'Liberation Sans',Helvetica,sans-serif;font-size:10.5pt;line-height:1.4}"
                           "h1{font-size:15pt;color:#1F3A5F;margin:0 0 2pt}.c{font-size:9pt;margin:0 0 14pt;border-bottom:0.9pt solid #1F3A5F;"
                           "padding-bottom:4pt}p{margin:0 0 9pt}</style></head><body>"
                           f"<h1>{_h.escape(name)}</h1><div class='c'>{_h.escape(contact)}</div>{paras}</body></html>")
            path.parent.mkdir(parents=True, exist_ok=True)
            pg.pdf(path=str(path), format="A4", print_background=True)
            return path
        finally:
            hb.close()
    except Exception:  # noqa: BLE001
        return None


ADD_BLOCK_JS = r"""(want) => {
  // want = {employment: n, education: n}: press 'Add another' once in each section that has fewer blocks than wanted
  let n = 0;
  for (const [kind, sel, idre] of [['employment', '.employment--container', /^company-name-\d+$/], ['education', '.education--container', /^school--?\d+$/]]) {
    const c = document.querySelector(sel);
    if (!c || !want[kind]) continue;
    const have = [...c.querySelectorAll('input')].filter(i => idre.test(i.id || '')).length;
    if (have >= want[kind]) continue;
    const b = [...c.querySelectorAll('button')].find(b => /add another/i.test(b.innerText || ''));
    if (b) { b.click(); n++; }
  }
  return n;
}"""


CURRENT_ROLE_JS = r"""() => {
  let n = 0;
  for (const cb of document.querySelectorAll('input[type=checkbox]')) {
    if (cb.checked) continue;
    const lab = (document.querySelector('label[for="' + CSS.escape(cb.id || 'x') + '"]') || cb.closest('label') || {}).innerText || '';
    if (!/^\s*(current (role|job|position|employer)|i (currently )?work here)\s*\*?\s*$/i.test(lab)) continue;
    if (!cb.closest('.employment-form, [class*=employment i], [class*=work-experience i]') && !/^current-role-\d/.test(cb.id || '')) continue;
    if (/-(\d+)(_\d+)?$/.test(cb.id || '') && !/-0(_\d+)?$/.test(cb.id)) continue;
    cb.click(); n++;
  }
  return n;
}"""


IS_FILLED_JS = r"""(idxs) => {

  const shown = e => {
    const lid = (e.getAttribute('aria-labelledby') || '').split(/\s+/)[0];
    const labTxt = lid && document.getElementById(lid) ? document.getElementById(lid).innerText.trim() : '';
    let n = e.parentElement;
    for (let k = 0; n && k < 5; k++, n = n.parentElement) {
      let v = (n.innerText || '').replace(/\s+/g, ' ').trim();
      if (labTxt) v = v.replace(labTxt.replace(/\s+/g, ' '), '').trim();
      v = v.replace(/^\*\s*/, '');
      if (/^(select|choose|please select|bitte|s[ée]lectionner|kies|seleccione)\b.{0,15}$/i.test(v)) return '';
      if (v) return v;
      if (n.querySelectorAll('[role=combobox], select, textarea, input:not([type=hidden])').length > 1) break;
    }
    return '';
  };
  for (const i of idxs) {
    const e = document.querySelector('[data-ja="' + i + '"]');
    if (!e) continue;
    const t = (e.type || '').toLowerCase();
    if (t === 'radio' || t === 'checkbox') { if (e.checked) return true; continue; }
    if (t === 'file') return false;
    const v = String(e.value || '').trim();
    if (v && !(t === 'tel' && /^\+?\d{0,4}$/.test(v))) return true;
    if (e.tagName === 'SELECT') continue;
    if (e.getAttribute('role') === 'combobox' && shown(e)) return true;
  }
  return false;
}"""


def fill_form(page, bank: AnswerBank, job, resume_path: str, cover: str | None = None, only_empty: bool = False) -> dict:
    """Fill what we can. Returns {'filled': [...], 'unanswered': [...], 'low_conf': [...], 'uploaded': bool}."""
    bank.job_country = getattr(job, "country", "") or ""
    bank.job_desc, bank.job_id = getattr(job, "description", "") or "", getattr(job, "id", "")
    bank.job_location, bank.job_title = getattr(job, "location", "") or "", getattr(job, "title", "") or ""
    bank.job_source = getattr(job, "source", "") or ""
    bank.job_fit = float(getattr(job, "score", 0) or 0)          # the AI fit score (>= 7 for every job we apply to)


    # work_history and one Education block per degree, before the form is read
    P0 = bank.profile or {}
    want = {"employment": len(P0.get("work_history") or []),
            "education": sum(1 for e in (P0.get("education"), P0.get("education_bachelor")) if e)}
    for _ in range(6):
        try:
            if not page.evaluate(ADD_BLOCK_JS, want):
                break
            page.wait_for_timeout(500)
        except Exception:  # noqa: BLE001
            break
    try:
        if page.evaluate(CURRENT_ROLE_JS):
            page.wait_for_timeout(400)
    except Exception:
        pass
    fields = _group_radios(page.evaluate(FIELD_JS))
    report = {"filled": [], "unanswered": [], "low_conf": [], "uploaded": False}
    # 'Autofill from resume' (Ashby, Lever, SmartRecruiters...): give it the tailored resume first and let the site fill what it

    auto = [f for f in fields if f["type"] == "file" and AUTOFILL_RE.search((f.get("ctx") or "") + " " + (f["label"] or ""))
            and not re.search(r"^\s*(resume|cv)\b", f["label"] or "", re.I)]


    autofilled = ".myworkdayjobs.com" in (page.url or "") or "workday" in (getattr(job, "ats", "") or "")
    if only_empty:
        auto = []
    if auto:
        try:
            page.set_input_files(f'[data-ja="{auto[0]["idx"]}"]', str(resume_path))
            for _ in range(20):                         # parsing takes a few seconds; stop once the name/email boxes fill
                page.wait_for_timeout(750)
                if page.evaluate("() => [...document.querySelectorAll('input[type=email], input[name*=name i], input[id*=name i]')].some(e => e.value)"):
                    break
            page.wait_for_timeout(1500)
            autofilled = True
            report["filled"].append({"q": "Autofill from resume", "a": Path(resume_path).name, "origin": "autofill"})
            fields = _group_radios(page.evaluate(FIELD_JS))
        except Exception:  # noqa: BLE001
            pass
    fields = [f for f in fields if not (f["type"] == "file" and AUTOFILL_RE.search((f.get("ctx") or "") + " " + (f["label"] or ""))
                                        and not re.search(r"^\s*(resume|cv)\b", f["label"] or "", re.I))]
    # Greenhouse labels both file boxes 'Attach': the surrounding text ('Resume/CV', 'Cover Letter') tells them apart
    fields.sort(key=lambda f: 0 if f["type"] == "file" and re.search(r"resume|\bcv\b|curriculum", (f["label"] or "") + " " + (f.get("name") or "") + " " + (f.get("id") or "") + " " + (f.get("ctx") or "")[:40], re.I)
                and not re.search(r"cover", (f["label"] or "") + " " + (f.get("name") or "") + " " + (f.get("id") or ""), re.I) else 1)
    fields = [f for f in fields if not re.search(r"security code|code de s[ée]curit[ée]|sicherheitscode|verification code|c[óo]digo de seguridad", f.get("label") or "", re.I)]

    def _rescan():
        fs = _group_radios(page.evaluate(FIELD_JS))
        fs = [f for f in fs if not (f["type"] == "file" and AUTOFILL_RE.search((f.get("ctx") or "") + " " + (f["label"] or "")))]
        return [f for f in fs if not re.search(r"security code|code de s[ée]curit[ée]|sicherheitscode|verification code|c[óo]digo de seguridad", f.get("label") or "", re.I)]

    def _all_fields():
        """Questions that only appear after an earlier answer (Affirm 'previously employed', Apaleo 'relocation plans')
        are picked up by scanning the form again after each pass."""
        seen, cur, quiet = set(), fields, 0
        for rnd in range(8):
            new = [f for f in cur if f["idx"] not in seen]
            if not new:
                quiet += 1
                if quiet >= 2:                       # two quiet rescans in a row: the form is complete
                    return
            else:
                quiet = 0
            for f in new:
                seen.add(f["idx"]); seen.update(f.get("idxs") or [])
                yield f
            page.wait_for_timeout(700 if quiet == 0 else 1800)   # forms re-render after the resume upload (Workable parses it)
            try:
                cur = _rescan()
            except Exception:  # noqa: BLE001
                return

    ko_seen = [0]
    for f in _all_fields():
        label = (f.get("groupLabel") if f["type"] in ("radio", "checkgroup") and f.get("groupLabel") else f["label"]) or f["name"]
        sel = f'[data-ja="{f["idx"]}"]'
        if report["filled"] and f["type"] not in ("radio", "checkgroup", "checkbox") and ko_seen[0] < 3:


            ko_seen[0] += 1
            if _knockout_lock(page) or _knockout_text(page):
                report["knockout"] = _knockout_lock(page) or _knockout_text(page)
                return report
        if only_empty and f["type"] != "file":

            # still empty; what the first pass filled is left as it is instead of being typed and picked again
            try:
                if page.evaluate(IS_FILLED_JS, f.get("idxs") or [f["idx"]]):
                    continue
            except Exception:  # noqa: BLE001
                pass
        bank.field_required = bool(f["required"])         # optional fields never trigger an AI call
        if re.search(r"for robots only|do not (enter|fill)|if you.?re (a )?human|leave (this )?(field )?(blank|empty)|honeypot", label or "", re.I):
            continue                                   # a bot trap: a person never fills it
        if JUNK_LABEL.search(label or "") and not f["required"]:
            continue                      # page chrome (search boxes, copilot widgets), not application questions
        if JUNK_LABEL.search(label or "") and f.get("name"):
            label = f["name"]             # required field whose only label is its placeholder: use the field name instead
        try:
            if f["type"] == "file":
                if re.search(r"photo|picture|headshot|avatar|portrait|\bimage\b|foto|\bbild\b", label + " " + (f.get("name") or ""), re.I):
                    photo = _photo_file()
                    if photo:
                        _upload(page, sel, photo)
                        report["filled"].append({"q": label, "a": Path(photo).name, "origin": "photo"})
                    elif f["required"]:
                        report["unanswered"].append(label)
                    continue

                # same text around them; only the input's id ('resume' / 'cover_letter') tells them apart
                if (re.search(r"cover", label + " " + (f.get("name") or "") + " " + (f.get("id") or "") + " " + (f.get("ctx") or "")[:40], re.I) and
                        not re.search(r"resume|\bcv\b", (f.get("ctx") or "")[:25], re.I) and not re.fullmatch(r"(?i)resume|cv", f.get("id") or "")) \
                        or re.search(r"(?i)cover", f.get("id") or ""):
                    if not cover:
                        txt = bank.cover_letter(job.company, job.title)
                        if txt:
                            P = bank.profile
                            contact = " | ".join(x for x in (P.get("location"), P.get("phone"), P.get("email"),
                                                             (P.get("linkedin") or "").replace("https://www.", "")) if x)
                            cover = _write_cover_pdf(page, txt, Path(resume_path).parent / "cover_letter.pdf",
                                                     P.get("full_name") or "", contact) \
                                or _write_cover_docx(txt, Path(resume_path).parent / "cover_letter.docx", P.get("full_name", ""))
                    if cover:
                        _upload(page, sel, str(cover))
                        report["filled"].append({"q": label, "a": Path(str(cover)).name, "origin": "llm"})
                    elif f["required"]:
                        report["unanswered"].append(label)
                    continue
                if not report["uploaded"] or re.search(r"resume|\bcv\b|curriculum|lebenslauf", (f.get("ctx") or "") + " " + label, re.I):
                    _upload(page, sel, resume_path)      # SmartRecruiters: the 'Easy apply' box AND the resume field both get it
                    report["uploaded"] = True
                    report["filled"].append({"q": label or "resume", "a": Path(resume_path).name, "origin": "resume"})
                continue
            if f["type"] == "checkgroup":
                a = bank.answer(label, "radio", f["options"], job.company, job.title, job.id)
                if a.origin == "pending" or not a.text:
                    if f["required"]:
                        report["unanswered"].append(label)
                    continue
                wants = [w.strip().lower() for w in a.text.split("||") if w.strip()]
                picks = [o for o in f["options"] if o.strip().lower() in wants] or \
                        [o for o in f["options"] if any(w in o.lower() for w in wants)]
                if not picks:
                    if f["required"]:
                        report["unanswered"].append(label)
                    continue
                for pk in (picks if "||" in a.text else picks[:1]):
                    _tick(page, f'[data-ja="{f["idxs"][f["options"].index(pk)]}"]')
                report["filled"].append({"q": label, "a": " | ".join(picks if "||" in a.text else picks[:1]), "origin": a.origin})
                continue
            if f["type"] == "checkbox":
                cm = re.fullmatch(r"\s*(?:employment block (\d+):\s*)?(current (role|job|position|employer)|i (currently )?work here)\s*\*?\s*", label or "", re.I)
                if cm:


                    if not f["checked"] and (cm.group(1) in (None, "0")):
                        _tick(page, sel)
                        report["filled"].append({"q": label, "a": "checked", "origin": "rule"})
                    continue
                lab_ = (label or "") + " " + (f.get("groupLabel") or "")
                if not f["checked"] and ACK_BOX.search(lab_) and not MARKETING_BOX.search(lab_) and not CLAIM_BOX.search(lab_):


                    if _tick(page, sel):
                        report["filled"].append({"q": label, "a": "checked", "origin": "rule (acknowledgement)"})
                    elif f["required"]:
                        report["unanswered"].append(label)
                    continue
                if not f["required"] and not f["checked"] and CONSENT_BOX.search(label or "") and not MARKETING_BOX.search(label or ""):
                    a = bank.answer(label, "checkbox", [], job.company, job.title, job.id)
                    if a.origin != "pending" and a.text.lower().startswith("y"):
                        _tick(page, sel)
                        report["filled"].append({"q": label, "a": "checked", "origin": a.origin})
                    continue
                if f["required"] and not f["checked"]:
                    a = bank.answer(label, "checkbox", [], job.company, job.title, job.id)
                    if a.origin != "pending" and a.text.lower().startswith("y"):
                        _tick(page, sel)
                        report["filled"].append({"q": label, "a": "checked", "origin": a.origin})
                    else:
                        report["unanswered"].append(label)
                continue
            if f["value"] and (f["type"] == "tel" or PHONE_LABEL.search(label or "")) and re.fullmatch(r"\s*\+?\d{0,4}\s*", f["value"] or ""):
                f["value"] = ""
            if f["value"] and f["type"] not in ("radio",):
                if autofilled and f["tag"] != "select" and not f.get("combo") and f["type"] not in ("file",):
                    a = bank.answer(label, "textarea" if f["type"] == "textarea" else "text", [], job.company, job.title, job.id)
                    if a.origin in ("rule", "bank") and a.confidence >= 0.85 and a.text:
                        want = a.text.split("|")[0] if len(a.text) < 200 else a.text
                        is_phone = f["type"] == "tel" or bool(PHONE_LABEL.search(label or ""))
                        wd = bool(re.search(r"myworkday(jobs|site)\.com", page.url or ""))
                        same = ((re.sub(r"\D", "", f["value"] or "") == re.sub(r"\D", "", want)[-10:] if wd
                                 else re.sub(r"\D", "", f["value"] or "").endswith(re.sub(r"\D", "", want)[-10:]))  # read): Workday's autofill
                                if is_phone
                                else (f["value"] or "").strip().lower() in [x.strip().lower() for x in a.text.split("|")])
                        if same:
                            continue
                        if is_phone:


                            # national-number rule. Phone boxes always go through _fill_phone now.
                            got = _fill_phone(page, sel, want)
                        else:
                            page.fill(sel, want)
                            got = want
                        report["filled"].append({"q": label, "a": (got or want)[:120], "origin": a.origin + " (corrected autofill)", "conf": a.confidence})
                continue            # prefilled by the page
            if f.get("combo") and (f["type"] == "tel" or PHONE_LABEL.search(label or "")) and not re.search(r"country|code|pays|land", label or "", re.I):
                f["combo"] = False             # 'Telefon*' typed into a phone box, never read as a list
            if f.get("combo") and not f["options"]:
                f["options"] = _combo_options(page, sel, label)
            ftype = {"textarea": "textarea", "select-one": "select", "radio": "radio"}.get(f["type"], "text")
            if f.get("combo") and f["options"]:
                ftype = "select"
            a = bank.answer(label, ftype, f["options"], job.company, job.title, job.id)
            if a.text and ftype == "select" and re.match(r"\s*(https?://|www\.|\S+@\S+\.\w+)", a.text) and \
                    not re.search(r"linkedin|url|link|website|portfolio|github|e-?mail|profile", label, re.I):
                a = type(a)("", 0.0, "pending", True)          # a URL in a dropdown means the label was misread: don't type it
            if a.origin == "pending" or not a.text:
                if f["required"]:
                    report["unanswered"].append(label)
                continue
            if f["type"] == "radio":
                i = f["options"].index(a.text) if a.text in f["options"] else _best_option(f["options"], *[x for x in a.text.split("|") if x.strip()])
                if i is None:                               # never tick the first option by default
                    if f["required"]:
                        report["unanswered"].append(f"{label} (no matching option for '{a.text[:40]}')")
                    continue
                _check_radio(page, f'[data-ja="{f["idxs"][i]}"]')
            elif f["tag"] == "select":
                if a.text in f["options"]:
                    page.select_option(sel, label=a.text)
                else:
                    i = _best_option(f["options"], *[x for x in a.text.split("|") if x.strip()])
                    if i is None:
                        if f["required"]:
                            report["unanswered"].append(f"{label} (no matching option for '{a.text[:40]}')")
                        continue
                    page.select_option(sel, label=f["options"][i])
            elif f.get("combo"):
                ok = _fill_combo(page, sel, a.text)
                if not ok and f["required"] and (re.fullmatch(r"(?i)\s*yes\s*", a.text or "") or
                                                 re.search(r"acknowledg|declaration|consent|gdpr|privacy|agree|confirm|terms|policy|notice|arbitration|"
                                                           r"personal (data|information)|processing|\bread\b|document", label, re.I)):

                    # list is read again now that it is open, and 'I will read the arbitration agreement below.' counts as agreeing
                    opts_ = _combo_options(page, sel, label) or f.get("options") or []
                    neg = re.compile(r"\b(not|don.t|do not|disagree|decline|refuse|withdraw)\b|^\s*no\b", re.I)
                    good = [o for o in opts_ if re.search(r"^\s*(yes|i (agree|acknowledge|accept|confirm|consent|have read|understand|declare|will read|am aware))|"
                                                          r"\b(agree\w*|acknowledged?|accept\w*|confirm\w*|consent\w*|understood|read|aware)\b", o, re.I)
                            and not neg.search(o)]
                    pos_ = [o for o in opts_ if not neg.search(o)]
                    if not good and len(pos_) == 1 and len(opts_) <= 3:
                        good = pos_                     # a consent dropdown whose only non-negative choice is the agreeing one
                    ok = _fill_combo(page, sel, good[0]) if good else _fill_combo(
                        page, sel, "I agree|I acknowledge|I accept|I confirm|I have read|Agree|Acknowledge|Accept|Confirm|Understood")
                if not ok and getattr(bank, "final_pass", False) and f["options"]:
                    t = bank._template(label, "select", f["options"], job.company, job.title)
                    if t and t.text and t.text != a.text:
                        ok = _fill_combo(page, sel, t.text)
                        a = t
                if not ok:
                    if f["required"]:
                        report["unanswered"].append(f"{label} (no matching option for '{a.text[:40]}')")
                    continue
            else:
                txt = a.text
                if "|" in (txt or "") and f["type"] not in ("textarea",) and len(txt) < 200:
                    txt = txt.split("|")[0].strip()       # alternatives are for dropdowns; a text box gets the first
                if f["type"] == "number" and not re.search(r"\d", txt or "") and re.search(r"salary|compensation|pay|ctc|gehalt|salaire", label, re.I):
                    r_ = bank._rule(label, [], job.company, job.title)
                    if r_ and re.search(r"\d", r_.text or ""):
                        txt = r_.text
                    else:
                        raise RuntimeError("no figure for a numbers-only salary box")
                if f["type"] == "number" and re.search(r"\d\s*(k|lpa|lakh)\b", txt or "", re.I):
                    n = float(re.search(r"\d+(\.\d+)?", txt).group(0))   # '75k' -> 75000, '30 LPA' -> 3000000
                    txt = str(int(n * (100000 if re.search(r"lpa|lakh", txt, re.I) else 1000)))
                if f["type"] == "number" and not re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", txt or ""):
                    m = re.search(r"\d[\d,]*(\.\d+)?", txt or "")
                    txt = m.group(0).replace(",", "") if m else (str(bank.profile.get("years_experience") or "0") if re.search(r"year", label, re.I) else "0")
                iso = re.fullmatch(r"\s*(\d{4})-(\d{2})-(\d{2})\s*", txt or "")
                if iso and f["type"] != "date":
                    ph = (f.get("placeholder") or "").lower()
                    y, m_, d_ = iso.groups()
                    txt = f"{m_}/{d_}/{y}" if re.search(r"mm\s*[/.-]\s*dd", ph) else (f"{y}-{m_}-{d_}" if "yyyy-mm" in ph else f"{d_}/{m_}/{y}")
                if _is_date_field(f, label) and not re.search(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", txt or ""):
                    txt = _fill_date(page, sel, f, txt)
                elif (f["type"] == "tel" or PHONE_LABEL.search(label or "")) and re.fullmatch(r"[\s+()\d-]{7,}", txt or ""):
                    txt = _fill_phone(page, sel, txt) or txt
                else:
                    page.fill(sel, txt)
                    if _calendar_open(page):            # a date picker opened on a plain-looking box: it wants a date
                        txt = _fill_date(page, sel, f, txt)
                if not txt:
                    if f["required"]:
                        report["unanswered"].append(f"{label} (date picker would not take the date)")
                    continue
            report["filled"].append({"q": label, "a": (txt if f["type"] not in ("radio",) and f["tag"] != "select" and not f.get("combo") else a.text)[:2000],
                                     "origin": a.origin, "conf": a.confidence})
            if f["required"] and (a.confidence < AUTO_CONFIDENCE or a.needs_review):
                report["low_conf"].append(label)
        except Exception as e:  # noqa: BLE001
            if f["required"]:
                report["unanswered"].append(f"{label} ({type(e).__name__})")
    _fill_button_groups(page, bank, job, report)
    _ensure_resume(page, resume_path, report)
    done = {re.sub(r"\W+", " ", str(x["q"])).strip().lower() for x in report["filled"]}
    report["unanswered"] = [u for u in report["unanswered"]
                            if re.sub(r"\W+", " ", re.sub(r"\s*\((no matching option|[A-Z]?\w*Error)[^)]*\)\s*$", "", u)).strip().lower() not in done]
    if any(re.match(r"(?i)\s*(employment )?end date (month|year)", u) for u in report["unanswered"]):

        # Greenhouse disables both End date boxes. They had been listed as unanswered before the box was ticked.
        try:
            page.evaluate(CURRENT_ROLE_JS); page.wait_for_timeout(300)


            off = page.evaluate("""() => [...document.querySelectorAll('[id^="end-date-month-0"], [id^="end-date-year-0"]')].every(e => e.disabled)
                                         || [...document.querySelectorAll('input[type=checkbox][id^="current-role-0"]')].some(c => c.checked)""")
        except Exception:  # noqa: BLE001
            off = False
        if off:
            report["unanswered"] = [u for u in report["unanswered"] if not re.match(r"(?i)\s*(employment )?end date (month|year)", u)]
    try:
        _hidden_widgets(page, bank, job, report)
    except Exception:  # noqa: BLE001
        pass
    return report


HIDDEN_WIDGETS_JS = r"""
() => {
  const out = [];
  const lab = el => { const l = el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); return l ? l.innerText.replace(/\s+/g, ' ').trim() : ''; };
  document.querySelectorAll('input[type=range]').forEach((r, i) => {
    const q = r.closest('.question, fieldset, [class*=question]');
    r.setAttribute('data-ja-rng', String(i));
    out.push({kind: 'range', i, label: (lab(r) || (q && (q.querySelector('label, legend') || {}).innerText) || '').replace(/\*|Required|Requis|Obligatoire|Verplicht|Pflichtfeld/g, '').trim(),
              min: +r.min || 0, max: +r.max || 100, value: r.value,
              required: r.required || (q && q.getAttribute('data-question-mandatory') === 'true'), touched: r.getAttribute('data-ja-set') === '1'});
  });
  document.querySelectorAll('.question[data-question-multiple-choice="true"], fieldset').forEach((q, i) => {
    const cbs = [...q.querySelectorAll('input[type=checkbox]')].filter(c => /choices/.test(c.name || '') || c.getBoundingClientRect().width === 0);
    if (cbs.length < 2 || cbs.some(c => c.checked)) return;
    q.setAttribute('data-ja-mc', String(i));
    out.push({kind: 'multi', i, label: ((q.querySelector('legend, label') || {}).innerText || '').replace(/\*|Required|Requis|Obligatoire|Verplicht|Pflichtfeld/g, '').trim(),
              options: cbs.map(c => lab(c) || (c.closest('label') || {}).innerText || c.value || ''),
              required: q.getAttribute('data-question-mandatory') === 'true'});
  });
  return out;
}
"""


def _hidden_widgets(page, bank, job, report) -> None:
    ""
    for w in page.evaluate(HIDDEN_WIDGETS_JS):
        label = w["label"]
        if not label:
            continue
        if w["kind"] == "range":
            if w.get("touched"):
                continue
            a = bank.answer(label, "text", [], job.company, job.title, job.id)
            n = None
            lang = re.search(r"anglais|english|englisch|engels|ingl[ée]s|inglese|engelska|engelsk|angielski", label, re.I)
            if lang:
                lv = str((bank.profile.get("languages") or {}).get("English", "") or a.text).lower()
                frac = 1.0 if re.search(r"native|c2", lv) else 0.8 if re.search(r"proficient|fluent|c1|advanced", lv) else 0.4 if re.search(r"basic|a1|a2|b1", lv) else None
                n = round(w["min"] + frac * (w["max"] - w["min"])) if frac is not None else None
            elif a.origin != "pending" and a.text:
                m = re.search(r"\d+(\.\d+)?", a.text)
                n = float(m.group(0)) if m else (0 if re.match(r"(?i)\s*(no|none|0|never|n/a)\b", a.text) else None)
            if n is None:
                if w["required"]:
                    report["unanswered"].append(label)
                continue
            n = max(w["min"], min(w["max"], n))
            page.evaluate("""([i, v]) => { const r = document.querySelector('[data-ja-rng="' + i + '"]');
                const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(r, String(v));
                r.setAttribute('data-ja-set', '1');
                r.dispatchEvent(new Event('input', {bubbles: true})); r.dispatchEvent(new Event('change', {bubbles: true})); }""", [w["i"], int(n) if n == int(n) else n])
            report["filled"].append({"q": label, "a": str(int(n) if n == int(n) else n), "origin": a.origin + " (slider)"})
        else:
            opts = [o.strip() for o in w["options"]]
            a = bank.answer(label, "radio", opts, job.company, job.title, job.id)
            wants = [x.strip().lower() for x in (a.text or "").split("||") if x.strip()] if a.origin != "pending" else []
            picks = [k for k, o in enumerate(opts) if o.lower() in wants]
            if not picks:
                if w["required"]:
                    report["unanswered"].append(label)
                continue
            page.evaluate("""([i, ks]) => { const q = document.querySelector('[data-ja-mc="' + i + '"]');
                const cbs = [...q.querySelectorAll('input[type=checkbox]')].filter(c => /choices/.test(c.name || '') || c.getBoundingClientRect().width === 0);
                ks.forEach(k => { const c = cbs[k]; if (c && !c.checked) { c.checked = true; c.dispatchEvent(new Event('input', {bubbles: true}));
                                                                         c.dispatchEvent(new Event('change', {bubbles: true})); } }); }""", [w["i"], picks])
            report["filled"].append({"q": label, "a": " | ".join(opts[k] for k in picks), "origin": a.origin})


BUTTON_GROUPS_JS = r"""
() => {
  // Yes/No style questions rendered as buttons (Ashby and others): a container with a label and 2-6 short buttons
  const out = [];
  const seen = new Set();
  document.querySelectorAll('button').forEach(b => {
    const t = (b.innerText || '').trim();
    if (!/^(yes|no)$/i.test(t)) return;
    const g = b.parentElement;
    if (!g || seen.has(g)) return;
    const btns = [...g.querySelectorAll('button')].filter(x => (x.innerText || '').trim().length && (x.innerText || '').trim().length < 40);
    if (btns.length < 2 || btns.length > 6) return;
    let host = g, label = '';
    for (let k = 0; k < 4 && host && !label; k++) {
      const l = host.querySelector('label, legend, [class*=label i], [class*=title i]');
      if (l && !l.querySelector('button')) label = (l.innerText || l.textContent || '').trim();
      host = host.parentElement;
    }
    if (!label) return;
    seen.add(g);
    const gid = 'jabg' + out.length;
    btns.forEach((x, i) => x.setAttribute('data-jabg', gid + '-' + i));
    const chosen = btns.some(x => x.getAttribute('aria-pressed') === 'true' || /selected|active/i.test(x.className || ''));
    out.push({gid, label: label.replace(/\s+/g, ' '), options: btns.map(x => (x.innerText || x.textContent || '').trim()), chosen,
              required: /\*/.test(label) || !!(host && host.querySelector('[aria-required=true], [class*=required i]'))});
  });
  return out;
}
"""


AUTOFILL_RE = re.compile(r"autofill|auto-fill|auto fill|parse your|import from|upload (your )?(resume|cv) to (auto|pre)?fill|prefill|pre-fill", re.I)
CONSENT_BOX = re.compile(r"privacy|personal (data|information)|data (protection|processing)|gdpr|rgpd|dsgvo|consent|i (agree|acknowledge|confirm|accept)|"
                         r"terms (and|&) conditions|retain my (data|application|details)|future (opportunities|roles|vacancies)|talent (pool|community)", re.I)
ACK_BOX = re.compile(r"acknowledg|i (have )?(read|reviewed)|i understand|i am aware|i state that|aware of and accept|i (hereby )?(agree|accept|consent|confirm|certify|declare|attest|authori[sz]e)|"
                     r"declaration|consent|privacy|terms|policy|gdpr|rgpd|dsgvo|personal (data|information)|data (protection|processing)|"
                     r"accurate|true(,)? (and|&) (complete|correct|accurate)|agreement|disclaimer|notice|retain my|talent (pool|community)|"
                     r"ich (stimme|habe|bestätige|willige)|j.accepte|j.ai lu|acepto|he le[íi]do|ik ga akkoord|accetto|jag (godkänner|har läst)", re.I)

CLAIM_BOX = re.compile(r"right to (work|live|stay)|authori[sz]ed to work|eligible to work|work permit|visa|sponsor|citizen|resid|located in|live in|"
                       r"based in|permanent|green card|over (the age of )?\d\d|security clearance|not (a|an) (employee|robot)|robot|captcha|human", re.I)
MARKETING_BOX = re.compile(r"newsletter|marketing|promotional|sms|text message|whatsapp|follow us|subscribe|product updates|events? (news|updates)", re.I)


def _is_date_field(f, label) -> bool:
    return f["type"] == "date" or bool(re.search(r"\b(dd|mm)\s*[/.-]\s*(mm|dd)\s*[/.-]\s*yy|yyyy-mm-dd|pick a date|select (a )?date", f.get("placeholder") or "", re.I)) \
        or (bool(re.search(r"\bdate\b", label or "", re.I)) and bool(re.search(r"date|mm|dd|yy", (f.get("placeholder") or "") + " " + (f.get("name") or ""), re.I)))


def _calendar_open(page) -> bool:
    try:
        return bool(page.evaluate("""() => [...document.querySelectorAll('[role=dialog], [role=grid], [class*=calendar i], [class*=datepicker i], [class*=DayPicker], [class*=day-picker i]')]
            .some(e => { const r = e.getBoundingClientRect(); return r.width > 120 && r.height > 120 &&
                /(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\\s+20\\d\\d/i.test(e.innerText || ''); })"""))
    except Exception:  # noqa: BLE001
        return False


def _fill_date(page, sel, f, said: str) -> str:
    ""
    import datetime as _dt
    d = _dt.date.today()
    given = None
    for fmt, pat in (("%Y-%m-%d", r"\d{4}-\d{2}-\d{2}"), ("%d/%m/%Y", r"\d{2}/\d{2}/\d{4}"), ("%m/%d/%Y", r"\d{2}/\d{2}/\d{4}"),
                     ("%d.%m.%Y", r"\d{2}\.\d{2}\.\d{4}")):
        mm = re.search(pat, said or "")
        if mm:
            try:
                given = _dt.datetime.strptime(mm.group(0), fmt).date(); break
            except ValueError:
                continue
    m = None if given else re.search(r"(\d+)\s*(day|week|month)", said or "", re.I)        # "30 days", "2 months" notice
    if given:
        d = given
    elif m:
        n = int(m.group(1)); unit = m.group(2).lower()
        d += _dt.timedelta(days=n * (1 if unit == "day" else 7 if unit == "week" else 30))
    elif not re.search(r"(?i)immediate|asap|as soon as|right away|\bnow\b|today|sofort|imm[ée]diat|inmediat|direct", said or ""):

        # today; any other answer is not a date, and no date is made up for it
        try:
            page.fill(sel, "")
        except Exception:  # noqa: BLE001
            pass
        return ""
    ph = (f.get("placeholder") or "").lower()
    if f["type"] == "date":
        fmts = ["%Y-%m-%d"]
    elif re.search(r"dd\s*[/.-]\s*mm", ph):
        fmts = ["%d/%m/%Y"]
    elif re.search(r"mm\s*[/.-]\s*dd", ph):
        fmts = ["%m/%d/%Y"]
    else:
        fmts = ["%m/%d/%Y", "%Y-%m-%d", "%d/%m/%Y"]
    for fmt in fmts:
        txt = d.strftime(fmt)
        try:
            page.fill(sel, "")
            page.fill(sel, txt) if f["type"] == "date" else page.locator(sel).first.press_sequentially(txt, delay=40)
            page.wait_for_timeout(300)                # never Enter: inside a form it can submit the application
            page.keyboard.press("Escape")
            page.locator(sel).first.evaluate("e => e.blur()")
            val = page.locator(sel).first.input_value()
            if re.search(r"\d", val or ""):
                return val
        except Exception:  # noqa: BLE001
            continue
    if given and abs((given - _dt.date.today()).days) > 45:
        try:
            page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass
        return ""
    try:                                            # last resort: click the day in the open calendar
        page.locator(sel).first.click()
        page.wait_for_timeout(400)
        page.evaluate("""(day) => { const c = [...document.querySelectorAll('[role=gridcell], [role=dialog] button, [class*=calendar i] button, [class*=calendar i] td, [class*=day i]')]
            .filter(e => (e.innerText || '').trim() === String(day) && !e.getAttribute('aria-disabled') && !/disabled|outside/i.test(e.className || ''));
            if (c.length) c[0].click(); }""", d.day)
        page.wait_for_timeout(300)
        page.keyboard.press("Escape")
        return page.locator(sel).first.input_value() or d.isoformat()
    except Exception:  # noqa: BLE001
        return d.isoformat()


def _fill_button_groups(page, bank, job, report) -> None:
    try:
        groups = page.evaluate(BUTTON_GROUPS_JS)
    except Exception:  # noqa: BLE001
        return
    for g in groups:
        if g["chosen"]:
            continue
        bank.field_required = bool(g["required"])
        a = bank.answer(g["label"], "radio", g["options"], job.company, job.title, job.id)
        if a.origin == "pending" or a.text not in g["options"]:
            if g["required"]:
                report["unanswered"].append(g["label"])
            continue
        try:
            page.click(f'[data-jabg="{g["gid"]}-{g["options"].index(a.text)}"]')
            report["filled"].append({"q": g["label"], "a": a.text, "origin": a.origin})
        except Exception:  # noqa: BLE001
            if g["required"]:
                report["unanswered"].append(g["label"])


OPTS_JS = """
(el) => {

  // (pages keep hidden lists around, e.g. the phone-number country picker, which must never be read as answers)
  const vis = o => { const r = o.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  document.querySelectorAll('[data-ja-opt]').forEach(o => o.removeAttribute('data-ja-opt'));
  let opts = [];
  const id = el.getAttribute('aria-controls') || el.getAttribute('aria-owns');
  const scope = id ? document.getElementById(id) : null;
  if (scope) opts = [...scope.querySelectorAll('[role=option]')];
  if (scope && !opts.length) opts = [...scope.querySelectorAll('li, [class*=option]')];
  const SEL = '[role=option], [role=listbox] li, .select__option, [id*=-option-], .dropdown-location, .dropdown-results > div';
  if (!opts.length) {               // no listbox id: the nearest visible list around this field, before anything page-wide
    let near = el.parentElement;
    for (let k = 0; k < 2 && near && !opts.length; k++, near = near.parentElement)
      opts = [...near.querySelectorAll(SEL)].filter(vis);
  }
  const BOX = '[class*=fieldEntry], .field, .field-wrapper, .application-question, .form-group';
  const mine = el.closest(BOX);
  if (!opts.length) opts = [...document.querySelectorAll(SEL)].filter(o => { const b = o.closest(BOX); return !b || !mine || b === mine; });
  opts = opts.filter(vis).filter(o => !o.closest('.iti__country-list, [class*=country-list], [id*=country-listbox]') || el.closest('.iti, .phone-input'));
  opts.forEach((o, i) => o.setAttribute('data-ja-opt', String(i)));
  return opts.map(o => (o.innerText || '').trim().replace(/\\s+/g, ' '));
}
"""
NO_OPTS = re.compile(r"^(no (options|results|matches)|loading|searching|type to search|start typing)", re.I)
FREE_SEARCH = re.compile(r"location|city|town|address|where (are you|do you) (based|live|located)|school|university|college|institution|employer|company name", re.I)


def _read_opts(page, sel) -> list[str]:
    try:
        return [t for t in page.locator(sel).first.evaluate(OPTS_JS) if t]
    except Exception:  # noqa: BLE001
        return []


def _settled_opts(page, sel, tries: int = 14) -> list[str]:
    """Read the dropdown until its list stops changing (search results arrive asynchronously; never act on a stale list)."""
    last, same = None, 0
    for _ in range(tries):
        page.wait_for_timeout(450)
        cur = _read_opts(page, sel)
        if cur and not NO_OPTS.search(cur[0]):
            same = same + 1 if cur == last else 0
            if same >= 1:
                return cur
        last = cur
    return [t for t in (last or []) if not NO_OPTS.search(t)]


def _combo_options(page, sel, label: str = "") -> list[str]:
    """Choices of a react-select / Ashby type-ahead dropdown. Lists that only appear while typing are probed with a few letters,
    except free-search fields (Location, School...) whose 'options' are search results, not choices."""
    try:
        box = page.locator(sel)
        box.click()
        page.wait_for_timeout(600)
        texts = [t for t in _read_opts(page, sel) if not NO_OPTS.search(t)]
        if not texts and not FREE_SEARCH.search(label or ""):
            seen: list[str] = []
            for probe in ("a", "e", "o", "i", "u", "n"):
                box.fill("")
                box.press_sequentially(probe, delay=40)
                for t in _settled_opts(page, sel, tries=4):
                    if t not in seen and not NO_OPTS.search(t):
                        seen.append(t)
            box.fill("")
            texts = seen
        box.press("Escape")

        return texts if 0 < len(texts) <= 80 and (len(texts) > 1 or not FREE_SEARCH.search(label or "")) else []
    except Exception:  # noqa: BLE001
        return []


def _shot(page, path, **_ignored) -> None:
    ""
    try:
        page.screenshot(path=str(path), timeout=8000, animations="disabled", caret="initial")
    except Exception:  # noqa: BLE001
        pass


FORM_READY = "input[type=file], form input[type=email], #application-form, [class*=application-form], form[action*=apply]"


def canonical_url(job) -> list[str]:
    """Greenhouse postings often point at the company's marketing page (no form, or blocked); the board itself always has the form."""
    url = job.apply_url or job.url
    urls = [url]
    if getattr(job, "ats", "") == "recruitee" or re.search(r"recruitee\.com/o/|/o/[^/]+/?$", url or ""):
        m = re.match(r"(https?://[^?#]+/o/[^/?#]+)", url or "")
        if m and not url.rstrip("/").endswith("/c/new"):
            urls.insert(0, m.group(1) + "/c/new")          # Recruitee: the application form itself (its own 'Send' button)
    if getattr(job, "ats", "") == "teamtailor" or re.search(r"teamtailor\.com/jobs/\d+", url or ""):
        m = re.match(r"(https?://[^?#]+/jobs/\d+[^/?#]*)", url or "")
        if m and "/applications/new" not in url:
            urls.insert(0, m.group(1) + "/applications/new")   # Teamtailor: the application form itself
    m = re.match(r"(https?://[\w.-]+\.jobs\.personio\.(?:de|com)/job/\d+)", url or "")
    if m and "/apply" not in url:
        urls.insert(0, m.group(1) + "/apply")
    if getattr(job, "ats", "") == "greenhouse" and getattr(job, "ats_token", ""):
        m = re.search(r"gh_jid=(\d+)", url or "") or re.search(r"/jobs/(\d+)", url or "")
        gid = (m.group(1) if m else "") or str(getattr(job, "ext_id", "") or "")
        if gid:
            # Greenhouse's own form only: the company's careers page adds redirects, cookie walls and no-upload pages
            return [f"https://job-boards.greenhouse.io/{job.ats_token}/jobs/{gid}",
                    f"https://boards.greenhouse.io/embed/job_app?for={job.ats_token}&token={gid}"]
    return urls


THIRD_PARTY_BOARDS = ("linkedin.", "indeed.", "glassdoor.", "naukri.", "foundit.", "monsterindia", "monster.", "shine.com", "timesjobs.",
                      "iimjobs.", "hirist.", "instahyre.", "cutshort.", "getgreatcareers.", "jooble.", "careerjet.", "talent.com",
                      "ziprecruiter.", "simplyhired.", "totaljobs.", "cv-library.", "jobsite.co.uk", "reed.co.uk", "seek.", "stepstone.",
                      "xing.com", "welcometothejungle.", "jobrapido.", "adzuna.", "neuvoo.", "jora.", "whatjobs.", "jobted.", "jobleads.",
                      "dice.com", "builtin.com", "wellfound.com", "otta.com", "hired.com", "workinstartups.", "apna.co", "workindia.")


def _third_party(host: str) -> bool:
    """host belongs to one of THIRD_PARTY_BOARDS ('linkedin.' = any linkedin.<tld>; 'talent.com' = that site, not 'hightalent.com')."""
    h = "." + (host or "").lower().split(":")[0]
    for b in THIRD_PARTY_BOARDS:
        if b.endswith("."):
            if ("." + b) in h + ".":
                return True
        elif h.endswith("." + b):
            return True
    return False


def _follow_apply(page, hops: int = 3):
    """Click the listing's Apply link and follow it: a new tab replaces the page; a same-tab navigation is waited for."""
    from urllib.parse import urlparse as _u
    for _ in range(hops):
        if page.query_selector("input[type=file]") or detect_ats(page.url):
            return page
        clicked = [False]
        try:
            with page.context.expect_page(timeout=8000) as pi:
                clicked[0] = click_visible_apply(page)
            newp = pi.value
            try:
                newp.wait_for_load_state("domcontentloaded", timeout=45000)
            except Exception:  # noqa: BLE001
                pass
            page = newp
        except Exception:  # noqa: BLE001
            if not clicked[0]:
                break
            try:
                page.wait_for_load_state("domcontentloaded", timeout=30000)
            except Exception:  # noqa: BLE001
                pass
        page.wait_for_timeout(2000)
        _dismiss_cookies(page)
        if _third_party(_u(page.url).netloc):
            return page
    return page


def click_visible_apply(page) -> bool:
    """Click the first VISIBLE Apply control (pages often hold hidden mobile/duplicate ones that make a plain click time out)."""
    # whole-label matches only: 'Not interested', 'Apply filters', 'Søgning' or 'Haetaan' are never clicked
    apply_re = re.compile(r"^[\s➜→»>›\-–]*(apply|apply now|apply here|apply online|apply (for|to) (this |the )?(job|position|role|vacancy|opening|offer)( now)?|"
                          r"apply with (your )?(cv|resume)|easy apply|quick apply|start (your )?application|apply to [\w .&-]{2,40}|"
                          r"i.?m interested|i am interested|bewerben|jetzt bewerben|online bewerben|hier bewerben|(auf )?diese stelle bewerben|"
                          r"f[üu]r diese stelle bewerben|zur bewerbung|postuler|postuler maintenant|"
                          r"solliciteer|solliciteer nu|solliciteren|nu solliciteren|direct solliciteren|postularme|post[uú]late|aplicar|candidatar|candidatar-me|candidatati|"
                          r"candidati|aplikuj|ansök|ansök nu|søg|søg nu|søk|søk nå|hae|hae nyt|sök jobbet)\s*[»>→›!]*\s*$", re.I)
    loose = page.locator("a, button, [role=button]").filter(has_text=re.compile(r"\bapply\b", re.I)).filter(
        has_not_text=re.compile(r"filter|applied|applying|not |sort|search|how to apply|apply later|terms apply|linkedin", re.I))
    sels = [page.locator("a, button, [role=button], input[type=submit]").filter(has_text=apply_re), loose]
    for loc in sels:
        for i in range(min(loc.count(), 12)):
            el = loc.nth(i)
            try:
                if el.is_visible():
                    el.click(timeout=5000)
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


def apply_job(job, resume_path: str, bank: AnswerBank, cfg: dict, mode: str = "dry-run",
              outdir: str = "queue", headless: bool = True, handoff: bool = False) -> dict:
    """Open the application page, fill, then submit or package. Returns {'state', 'detail', 'package'}."""
    from playwright.sync_api import sync_playwright
    pkg = Path(outdir) / job.id
    try:
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "trace.txt").write_text("", encoding="utf-8")
        _TRACE_PKG[0] = pkg
    except Exception:  # noqa: BLE001
        pass
    _trace(f"start {job.company} - {job.title}")
    pkg.mkdir(parents=True, exist_ok=True)
    url = job.apply_url or job.url
    full = cfg.get("autonomy", "full") == "full"
    auto_ok = full or job.ats in set(cfg.get("auto_submit_ats", ["greenhouse", "lever"]))
    result = {"state": "queued", "detail": "", "package": str(pkg)}
    with sync_playwright() as pw:
        bcfg = cfg.get("browser") or {}
        headless = bcfg.get("headless", headless) if not handoff else False
        browser = None
        win = ["--start-maximized"] if handoff else None
        for kw in ({"headless": headless, "channel": bcfg.get("channel", "chrome"), "args": win}, {"headless": headless, "args": win}, {"headless": True}):
            try:
                browser = pw.chromium.launch(**{k: v for k, v in kw.items() if v is not None})
                break
            except Exception:  # noqa: BLE001
                continue
        if browser is None:
            raise RuntimeError("could not start a browser (run: python -m playwright install chromium)")


        # (and a fresh emailed code) for every job; data/sessions/ is git-ignored like the vault
        sess = _session_file(url)
        ctx_kw = {"storage_state": str(sess)} if sess.exists() else {}
        ctx = browser.new_context(no_viewport=True, **ctx_kw) if handoff else browser.new_context(viewport={"width": 1280, "height": 1800}, **ctx_kw)
        page = ctx.new_page()
        _cookie_watch(page)
        try:
            ctx.on("page", _cookie_watch)                     # pages the Apply button opens
        except Exception:  # noqa: BLE001
            pass
        page._ja_company = job.company
        try:
            last = None
            cands = canonical_url(job)
            for cand in cands:                       # board form first, original link as fallback
                try:
                    try:
                        _trace(f"opening {cand[:120]}")
                        page.goto(cand, wait_until="domcontentloaded", timeout=60000)
                    except Exception as e:  # noqa: BLE001
                        if "interrupted by another navigation" not in str(e):   # the site redirected to its form: fine
                            raise
                        page.wait_for_load_state("domcontentloaded", timeout=60000)
                    try:
                        page.wait_for_selector(FORM_READY, state="attached", timeout=20000)   # JS forms (Ashby, Greenhouse) render late
                    except Exception:  # noqa: BLE001
                        pass
                    page.wait_for_timeout(1200)
                    _dismiss_cookies(page)
                    if page.query_selector("input[type=file]") or cand == cands[-1]:
                        url = cand
                        break
                except Exception as e:  # noqa: BLE001
                    last = e
                    if cand == cands[-1]:
                        raise
            else:
                raise last or RuntimeError("could not open the application page")
            # a listing found on a job site: click its Apply link and follow it (new tab or same tab) to the employer's form
            if getattr(job, "ats", "") == "follow" or (job.extra or {}).get("follow"):
                page = _follow_apply(page)
                page._ja_company = job.company
                url = page.url
                host = urlparse(page.url).netloc.lower()
                if _third_party(host) and not page.query_selector("input[type=file]"):
                    result.update(state="needs_resolve", detail=f"the ad only leads to {host}, a job site that needs its own account: not applied")
                    return result
                det = detect_ats(page.url)
                if det:
                    job.ats, job.ats_token = det
                elif not page.query_selector("input[type=file]") and not click_visible_apply(page):
                    result.update(state="needs_resolve", detail=f"followed the ad to {host} but found no application form")
                    _shot(page, str(pkg / "page.png"))
                    return result
            if ".myworkdayjobs.com" in (page.url or "") or (job.ats or "") == "workday":
                return _apply_workday(page, bank, job, resume_path, pkg, mode, auto_ok, full, handoff, result)
            # open the form if the posting page only shows an Apply button
            if not page.query_selector("input[type=file]"):
                if click_visible_apply(page):
                    try:
                        page.wait_for_selector("input[type=file]", state="attached", timeout=15000)
                    except Exception:  # noqa: BLE001
                        page.wait_for_timeout(1500)
            body0 = page.inner_text("body")[:4000].lower()

            # hidden iframe, also in a normal browser): a page with no text and no visible field is the site not serving us,
            # never 'no resume upload field' (which used up the job's tries)
            try:
                vis_fields = page.evaluate("""() => [...document.querySelectorAll('input:not([type=hidden]), textarea, select, button')]
                                              .filter(e => { const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2; }).length""")
            except Exception:  # noqa: BLE001
                vis_fields = 1
            if len(body0.strip()) < 20 and (not page.query_selector("input, textarea, select, iframe") or not vis_fields):

                result.update(state="error", detail="blank page: the site refused the automated browser (tried again later)")
                return result
            j0, j1 = re.search(r"/jobs/(\d{5,})", url or ""), re.search(r"/jobs/(\d{5,})", page.url or "")
            if j0 and j1 and j0.group(1) != j1.group(1) and "teamtailor" in (url + page.url):

                result.update(state="closed", detail=f"posting closed (the site redirected to a different job, {j1.group(1)})")
                return result
            if page.url.rstrip("/") != url.rstrip("/") and not page.query_selector("form") and re.search(r"404|not found", body0[:300]):
                result.update(state="closed", detail="posting gone (404/redirect)")
                return result
            if re.search(r"no longer (available|accepting|active|open)|position (has been |was )?(filled|closed)|job (is )?(closed|expired)|this job has expired|(ad|advert|vacancy|listing) has expired|can.t find that page|cannot find (that|this) page|page (was )?not found|job not found|posting (is )?no longer|we couldn.t find (that|this) (job|page)|"
                         r"not available anymore|is not available any ?more|isn.t available any ?more|no longer exists|this job is closed|page you are looking for (doesn.t|does not) exist|"
                   r"job you.re looking for is not available|"
                         r"nicht mehr (verf[üu]gbar|aktiv)|bereits besetzt|n.est plus (disponible|active)|plus d.actualit|inte l[äa]ngre (aktiv|tillg[äa]nglig)|niet meer (beschikbaar|actief)|ya no est[áa] (disponible|activa)", body0):
                result.update(state="closed", detail="posting closed")
                return result
            if re.search(r"already applied|you have applied|application (was )?already", body0):
                result.update(state="submitted", detail="site says already applied")
                return result
            if has_visible_captcha(page):
                result.update(detail="CAPTCHA present: left for you")
                _shot(page, str(pkg / "page.png"))
                return result


            needs_login = ((re.search(r"sign in|log in|create (an )?account|register|enter your password", page.inner_text("body")[:1500], re.I)
                            or ATOZ_LOGIN_RE.search(page.url or "") or page.query_selector("input[type=password]:visible"))
                           and not page.query_selector("input[type=file]"))
            if needs_login:
                from .auth import Mailbox, Vault, ensure_logged_in, site_key
                _trace("waiting for this site's sign-in turn")
                with _code_lock("signin_" + site_key(page.url)):     # one sign-in per site at a time: emailed codes never get mixed up
                    if sess.exists():                                  # another window may have just signed in: use that session
                        try:
                            page.context.add_cookies(json.loads(sess.read_text()).get("cookies", []))
                            page.goto(url, wait_until="domcontentloaded", timeout=60000); page.wait_for_timeout(2500)
                        except Exception:  # noqa: BLE001
                            pass
                    still_login = ((re.search(r"sign in|log in|create (an )?account|register|enter your password", page.inner_text("body")[:1500], re.I)
                                    or ATOZ_LOGIN_RE.search(page.url or "") or page.query_selector("input[type=password]:visible"))
                                   and not page.query_selector("input[type=file]"))
                    ok, why = (True, "session reused") if not still_login else \
                        ensure_logged_in(page, url, Vault(), Mailbox(), has_visible_captcha, shots=pkg)
                    if ok:
                        try:
                            sess.parent.mkdir(parents=True, exist_ok=True)
                            page.context.storage_state(path=str(sess))
                        except Exception:  # noqa: BLE001
                            pass
                if not ok:
                    result.update(state="blocked" if "CAPTCHA" in why else "queued", detail=f"account step: {why}")
                    _shot(page, str(pkg / "page.png"))
                    return result
            if "atoz.amazon.work" in (page.url or "") and "/apply" in (page.url or ""):
                return _apply_atoz(page, bank, job, resume_path, pkg, mode, auto_ok, full, handoff, result)
            # pass 1+2 without AI: saved answers and rules only. AI is used only if that leaves a few gaps (not on forms that
            # would stay stuck anyway, e.g. 11 clearance questions), which is where most of the API spend used to go.
            bank.ai_allowed = False
            bank.start_form()
            bank.batch_only = True
            _trace(f"filling the form at {page.url[:120]}")
            t_fill = time.time()
            rep = fill_form(page, bank, job, resume_path)
            _trace(f"form filled ({int(time.time() - t_fill)} s, {len(rep['unanswered'])} open)")

            # over a long form ran past the window's 15-minute limit. Extra passes stop once 8 minutes have gone into filling.
            budget_ok = lambda: time.time() - t_fill < 480  # noqa: E731
            page.wait_for_timeout(1500)
            ko = rep.get("knockout") or _knockout_lock(page) or _knockout_text(page)
            if ko:


                result.update(state="skipped", detail=f"screened out by the site's qualifying question ('{ko[:90]}'): your truthful answer rules this job out")
                _shot(page, str(pkg / "filled.png"))
                return result
            rep = _second_pass(page, bank, job, resume_path, rep)       # conditional questions that appeared after the first answers
            _trace(f"second pass done ({len(rep['unanswered'])} open)")
            bank.ai_allowed = True
            from .llm import enabled as _ai_on
            if rep["unanswered"] and budget_ok() and _ai_on("answers_batch"):

                max_ai = int(os.getenv("JOBAGENT_AI_MAX_QUESTIONS", "30") or 30)
                got = bank.prefetch_ai(job.company, job.title, job.id, limit=max_ai)
                rep = _second_pass(page, bank, job, resume_path, rep, force=True)
                if got:
                    rep.setdefault("ai_answered", got)
                if rep["unanswered"]:                     # questions revealed by the AI's answers (e.g. 'If yes, which?')
                    if bank.prefetch_ai(job.company, job.title, job.id, limit=10):
                        rep = _second_pass(page, bank, job, resume_path, rep, force=True)
                _trace(f"AI passes done ({len(rep['unanswered'])} open)")
            if rep["unanswered"] and budget_ok():

                bank.final_pass = True
                rep = _second_pass(page, bank, job, resume_path, rep, force=True)
                bank.final_pass = False
                tpl = [f["q"] for f in rep["filled"] if f.get("origin") == "template"]
                if tpl:
                    rep["template_answers"] = tpl
            needs_work = [q for q in [f["q"] for f in rep["filled"]] + rep["unanswered"]
                          if re.search(r"exercise submission|take[- ]home|case study (submission|link|url)|assignment (link|url|submission)", q, re.I)]
            if needs_work:
                result.update(state="skipped", detail=f"needs a take-home exercise before applying ('{needs_work[0][:60]}'): skipped")
                return result
            if rep["unanswered"] and not handoff:

                # leaving it half-filled as 'unanswered'. Fields that merely failed to fill stay queued for `finish`.
                open_q = [str(v[0]).strip().lower()[:60] for v in getattr(bank, "open_questions", {}).values()]
                truth = [u for u in rep["unanswered"] if any(o and (o in u.lower() or u.lower()[:60] in o) for o in open_q)
                         or re.search(r"(u\.?s\.?|united states) state|canadian province|state (of|you) resid|state or (canadian )?province|"
                                      r"within \d+ miles|which (us |u\.s\. )?state", u, re.I)]
                if truth and len(truth) == len(rep["unanswered"]):
                    for k in list(getattr(bank, "open_questions", {})):
                        bank.con.execute("DELETE FROM pending_questions WHERE key=?", (k,))
                    bank.con.commit()
                    result.update(state="skipped", detail=f"no truthful answer for: '{truth[0][:80]}'" + (f" (+{len(truth) - 1} more)" if len(truth) > 1 else "") + ": skipped")
                    return result
            _shot(page, str(pkg / "filled.png"), full_page=True)
            (pkg / "answers.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
            (pkg / "link.txt").write_text(url + "\n", encoding="utf-8")
            sheet = [f"{job.company} - {job.title}", url, f"Resume to upload: {Path(resume_path).resolve()}", ""]
            sheet += [f"Q: {f['q']}\nA: {f['a']}\n" for f in rep["filled"]]
            (pkg / "answers.txt").write_text("\n".join(sheet), encoding="utf-8")
            if handoff:


                try:
                    from .guard import problems as _untrue0
                    ready = (not rep["unanswered"] and rep.get("uploaded") and not has_visible_captcha(page)
                             and not _required_empty(page)
                             and not _untrue0(rep["filled"], getattr(bank, "job_country", "") or job.country or ""))
                    btn0 = _find_submit(page) if ready else None
                    if btn0:
                        print("  everything is answered: submitting it myself", flush=True)
                        with _code_lock("greenhouse" if (job.ats or "") == "greenhouse" or "greenhouse" in (url or "") else ""):
                            page.wait_for_timeout(random.randint(2500, 5000))
                            _click_submit(page, btn0)
                            state0, detail0 = _after_submit(page, btn0, pkg)
                        if state0 == "submitted":
                            _shot(page, str(pkg / "after_submit.png"))
                            result.update(state="submitted", detail="finish: " + detail0)
                            return result
                        rep["unanswered"] = rep["unanswered"] or [f"the site did not accept Submit ({detail0[:80]})"]
                except Exception:  # noqa: BLE001
                    pass
                return _handoff(page, pkg, rep, result, bank, job)
            if not rep["unanswered"]:
                empty = _required_empty(page)
                if empty:                                   # the page says a required question is still blank: one more pass
                    bank.final_pass = True
                    rep = _second_pass(page, bank, job, resume_path, rep, force=True)
                    bank.final_pass = False
                    empty = _required_empty(page)
                    rep["unanswered"] += [f"{e} (still blank on the page)" for e in empty if e not in rep["unanswered"]]
            if has_visible_captcha(page) and not handoff:
                _shot(page, str(pkg / "filled.png"), full_page=True)
                result.update(state="blocked", detail="form filled; the site shows a 'verify you are human' check (Cloudflare/reCAPTCHA): "
                                                      "tick it and press Submit with `python -m jobagent.cli finish`")
                return result
            from .guard import problems as _untrue
            untrue = _untrue(rep["filled"], getattr(bank, "job_country", "") or job.country or "")
            if untrue:                                  # last check before Submit: never send an untrue work-permit / location answer
                rep["untrue"] = untrue
                (pkg / "answers.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
                result.update(state="queued", detail="NOT submitted: an answer would be untrue: " + " | ".join(untrue[:3]))
                return result
            safe = (auto_ok and mode == "live" and rep["uploaded"] and not rep["unanswered"]
                    and (full or not rep["low_conf"]))
            if safe:
                btn = _find_submit(page)
                if btn is None:
                    result.update(detail="form filled but no visible Submit button found: finish it with `python -m jobagent.cli finish`")
                    _shot(page, str(pkg / "after_submit.png"))
                    return result
                if btn:
                    _trace("waiting for the one-emailed-code-at-a-time turn, then submitting")
                    with _code_lock("greenhouse" if (job.ats or "") == "greenhouse" or "greenhouse" in (url or "") else ""):   # one emailed code at a time
                        page.wait_for_timeout(random.randint(2500, 5000))       # normal human-scale pause before sending
                        _click_submit(page, btn)
                        state, detail = _after_submit(page, btn, pkg)
                        if state == "queued" and detail.startswith("submit rejected"):
                            # one repair round: re-upload the resume if the site lost it, answer whatever it flagged, submit again
                            if re.search(r"resume|cv|file|attach", detail, re.I):
                                _upload(page, page.query_selector("input[type=file]") and "input[type=file] >> nth=0", _fallback_pdf(resume_path, cfg))
                            bank.final_pass = True
                            rep = _second_pass(page, bank, job, resume_path, rep, force=True)
                            bank.final_pass = False
                            untrue = _untrue(rep["filled"], getattr(bank, "job_country", "") or job.country or "")
                            if untrue:
                                state, detail = "queued", "NOT submitted after repair: an answer would be untrue: " + " | ".join(untrue[:3])
                            elif not rep["unanswered"]:
                                b2 = _find_submit(page)
                                if b2:
                                    page.wait_for_timeout(2000)
                                    _click_submit(page, b2)
                                    state, detail = _after_submit(page, b2, pkg)
                                    detail = "after one repair: " + detail
                        result.update(state=state, detail=detail)
                        _shot(page, str(pkg / "after_submit.png"))
                        return result
            why = []
            if not auto_ok: why.append(f"ATS '{job.ats or 'unknown'}' not in auto-submit list")
            if mode != "live": why.append("dry-run mode")
            if rep["unanswered"]: why.append(f"{len(rep['unanswered'])} required questions unanswered")
            if rep["low_conf"] and not full: why.append(f"{len(rep['low_conf'])} low-confidence answers")
            if not rep["uploaded"]:
                try:
                    if re.search(r"job you.re looking for is not available|no longer (available|accepting applications)|this job (is )?(closed|expired)",
                                 page.inner_text("body")[:4000], re.I):
                        result.update(state="closed", detail="posting closed (the apply page says the job is not available)")
                        return result
                except Exception:  # noqa: BLE001
                    pass
                try:
                    (pkg / "form.html").write_text(page.content()[:3_000_000], encoding="utf-8")
                except Exception:  # noqa: BLE001
                    pass
                why.append("no resume upload field found")
            result.update(detail="; ".join(why) or "not submitted")
            return result
        except Exception as e:  # noqa: BLE001
            result.update(state="error", detail=f"{type(e).__name__}: {e}")
            return result
        finally:
            browser.close()


CONFIRM_RE = re.compile(r"thank you for (applying|your (application|interest))|thanks for applying|application (has been |was )?(successfully )?(submitted|received|sent)|"
                        r"we.ve received your application|we have received your application|successfully (applied|submitted)|your application is (in|complete)|"
                        r"application complete|we.ll be in touch|will review your application|\bsuccess\W+thank you\b|candidature (a bien|envoy)|bewerbung (ist )?(eingegangen|erfolgreich)|"
                        r"thanks for (your )?appl|we.ve got your application|application (is )?on its way|your application was sent|"
                        r"merci (pour|de) votre candidature|danke f(ü|ue)r (deine|ihre) bewerbung|bedankt voor (je|uw) sollicitatie|tack f(ö|o)r din ans(ö|o)kan|"
                        r"gracias por (tu|su) (candidatura|solicitud)|obrigad[oa] pela (sua )?candidatura|grazie per (la tua|la sua) candidatura|"
                        r"tak for din ans(ø|o)gning|takk for (din )?s(ø|o)knad|dzi(ę|e)kujemy za (aplikacj|zgłoszeni)", re.I)


def _page_errors(page) -> list[str]:
    try:
        return page.evaluate("""() => {
            const out = [];
            document.querySelectorAll('[aria-invalid="true"], .error, .field-error, [role="alert"], [class*="error" i]').forEach(e => {

              // that is itself an error marker counts
              if (!e.matches('[aria-invalid="true"], .error, .field-error, [role="alert"]')
                  && ![...e.classList].some(c => /error/i.test(c) && !c.includes('[') && !c.includes(':'))) return;
              const r = e.getBoundingClientRect(); if (r.width === 0 && r.height === 0) return;
              const t = (e.innerText || e.getAttribute('aria-label') || e.name || '').trim().slice(0, 90);
              if (t) out.push(t);
            });
            return [...new Set(out)].slice(0, 5);
        }""")
    except Exception:  # noqa: BLE001
        return []


from contextlib import contextmanager


KNOCKOUT_TEXT = re.compile(r"you (have|need) to meet these requirements to (be able to )?apply|this role is not a match|"
                          r"je moet aan deze (eisen|vereisten) voldoen|du m[åa]ste uppfylla (dessa|f[öo]ljande) krav|"
                          r"sie m[üu]ssen diese anforderungen erf[üu]llen|vous devez remplir ces conditions|"

                          r"(tienes|debes|necesitas) (que )?cumplir (con )?(estos|estas) (requisitos|condiciones)|"
                          r"vous devez (r[ée]pondre|satisfaire) [àa] ces (crit[èe]res|exigences)|devi soddisfare questi requisiti|"
                          r"precisa (de )?cumprir (estes|esses) requisitos|musisz spe[łl]nia[ćc] te wymagania|du m[åa] oppfylle disse kravene|"
                          r"du skal opfylde disse krav|sinun t[äa]ytyy t[äa]ytt[äa][äa] n[äa]m[äa] vaatimukset", re.I)


def _knockout_text(page) -> str:
    try:
        m = KNOCKOUT_TEXT.search(page.inner_text("body")[:20000])
        return m.group(0) if m else ""
    except Exception:  # noqa: BLE001
        return ""


def _knockout_lock(page) -> str:
    """Teamtailor 'qualifying questions': while an answer rules the candidate out, the rest of the form stays locked
    (pointer-events-none / cursor-not-allowed). Returns the qualifying question's text when the form is locked, else ''."""
    try:
        return page.evaluate("""() => {
          const f = document.querySelector('form#job-application-form, form[action*="applications"]');
          if (!f) return '';
          const locked = f.querySelector('.pointer-events-none input[type=email], .pointer-events-none input[name*="email"], .cursor-not-allowed input[type=email]');
          if (!locked) return '';
          const q = f.querySelector('[class*=qualyfing], [class*=qualifying]');
          if (!q) return '';
          const answered = [...q.querySelectorAll('input[type=radio]')].some(r => r.checked);
          return answered ? (q.innerText || '').split('\n').find(t => t.trim().endsWith('?') || t.trim().endsWith('?*')) || q.innerText.slice(0, 90) : '';
        }""") or ""
    except Exception:  # noqa: BLE001
        return ""


def _session_file(url: str) -> Path:
    from .auth import site_key
    return Path("data/sessions") / (re.sub(r"[^a-z0-9.]+", "_", site_key(url or "x").lower()) + ".json")


@contextmanager
def _code_lock(company: str, wait: int = 600):
    """Greenhouse emails a security code per application. With several windows applying to the same company at once, the
    codes got mixed up ('too many attempts with an incorrect security code'), so one application per company submits at a time."""
    import os
    import time as _t
    if not company:
        yield
        return
    d = Path("data/locks"); d.mkdir(parents=True, exist_ok=True)
    p = d / ("code_" + re.sub(r"[^a-z0-9]+", "_", company.lower())[:40] + ".lock")
    fd, t0 = None, _t.time()
    while _t.time() - t0 < wait:
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            break
        except FileExistsError:
            try:
                if _t.time() - p.stat().st_mtime > 600:
                    p.unlink()                      # left behind by a crashed window
            except OSError:
                pass
            _t.sleep(3)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
            try:
                p.unlink()
            except OSError:
                pass


REQUIRED_EMPTY_JS = r"""
() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 3 && r.height > 3; };   // not the 1px inputs behind custom dropdowns
  const txt = id => (id || '').split(/\s+/).map(i => { const n = document.getElementById(i); return n ? n.innerText : ''; }).join(' ').trim();
  const rt = e => (e.getRootNode && e.getRootNode().querySelector) ? e.getRootNode() : document;
  const lab = e => (txt(e.getAttribute('aria-labelledby')) || (e.id && (rt(e).querySelector('label[for="' + CSS.escape(e.id) + '"]') || document.querySelector('label[for="' + CSS.escape(e.id) + '"]')) || {}).innerText
                    || (e.closest('label') || {}).innerText || e.getAttribute('aria-label') || e.name || '').replace(/\s+/g, ' ').trim().slice(0, 90);
  const out = [];
  const all = [];
  const walk = root => { root.querySelectorAll('input, textarea, select').forEach(x => all.push(x));
                         root.querySelectorAll('*').forEach(x => { if (x.shadowRoot) walk(x.shadowRoot); }); };
  walk(document);
  for (const e of all) {
    const t = (e.type || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'checkbox', 'radio', 'file', 'password'].includes(t) || e.disabled || !vis(e)) continue;
    if (e.getAttribute('role') === 'combobox') continue;
    const req = e.required || e.getAttribute('aria-required') === 'true';
    if (req && !String(e.value || '').trim()) out.push(lab(e));
  }
  const names = new Set();
  for (const e of document.querySelectorAll('input[type=radio][required], input[type=radio][aria-required=true]')) names.add(e.name);
  for (const n of names) {
    const rs = [...document.querySelectorAll('input[type=radio]')].filter(r => r.name === n);
    if (!rs.some(r => r.checked)) { const g = rs[0].closest('fieldset, [role=radiogroup]'); out.push(g ? (txt(g.getAttribute('aria-labelledby')) || lab(rs[0])) : lab(rs[0])); }
  }
  for (const g of document.querySelectorAll('[role=radiogroup]')) {
    const opts = [...g.querySelectorAll('[role=radio]')];
    if (opts.length && opts.some(o => o.getAttribute('aria-required') === 'true') && !opts.some(o => o.getAttribute('aria-checked') === 'true')) {
      const l = txt(g.getAttribute('aria-labelledby')); if (l && !out.includes(l)) out.push(l);
    }
  }
  // custom dropdowns (role=combobox) whose question is marked required (a '*' or a 'required' marker in its label)
  const shown = e => {        // what a custom dropdown shows as chosen (react-select keeps it beside the input, a few levels up)
    const lid = (e.getAttribute('aria-labelledby') || '').split(/\s+/)[0];
    const labTxt = lid && document.getElementById(lid) ? document.getElementById(lid).innerText.trim() : '';
    let n = e.parentElement;
    for (let k = 0; n && k < 5; k++, n = n.parentElement) {
      let v = (n.innerText || '').replace(/\s+/g, ' ').trim();
      if (labTxt) v = v.replace(labTxt.replace(/\s+/g, ' '), '').trim();
      v = v.replace(/^\*\s*/, '');
      if (/^(select|choose|please select|bitte|s[ée]lectionner|kies|seleccione)\b.{0,15}$/i.test(v)) return '';
      if (v) return v;
      if (n.querySelectorAll('[role=combobox], select, textarea, input:not([type=hidden])').length > 1) break;   // reached the next field
    }
    return '';
  };
  for (const e of document.querySelectorAll('[role=combobox]')) {
    if (!vis(e) || String(e.value || '').trim() || shown(e)) continue;
    const req = e.required || e.getAttribute('aria-required') === 'true';
    const id = e.getAttribute('aria-labelledby'); const l = id && document.getElementById(id.split(/\s+/)[0]);
    const box = l && (l.closest('[class*=label]') || l.parentElement);
    if (req || (l && box && (/\*/.test(box.innerText) || box.querySelector('[class*=required i]')))) out.push(txt(id) || lab(e));
  }
  return [...new Set(out.filter(Boolean))];
}
"""


def _required_empty(page) -> list[str]:
    """Required questions the page itself still shows as blank (text boxes, radio groups, custom dropdowns)."""
    try:
        out = page.evaluate(REQUIRED_EMPTY_JS)
        if any(re.match(r"(?i)\s*end date (month|year)", x or "") for x in out) and page.evaluate(
                """() => [...document.querySelectorAll('input[type=checkbox][id^="current-role-0"]')].some(c => c.checked)"""):
            out = [x for x in out if not re.match(r"(?i)\s*end date (month|year)", x or "")]
        return out
    except Exception:  # noqa: BLE001
        return []


def _security_code_inputs(page):
    return page.query_selector_all("input[id^='security-input'], input[name*='security' i], input[aria-label*='security code' i], "
                                   "input[aria-label*='code de s' i], input[aria-label*='sicherheitscode' i], input[aria-label*='verification code' i]")


def _fill_security_code(page, code: str) -> bool:
    boxes = _security_code_inputs(page)
    if not boxes:
        return False
    if len(boxes) == 1:
        boxes[0].fill(code)
    else:
        for ch, box in zip(code, boxes):
            box.fill(ch)
    return True


def _after_submit(page, btn, pkg) -> tuple[str, str]:
    """Wait for a real confirmation. Handles Greenhouse's emailed security code, CAPTCHA, and reports on-page validation errors."""
    import time
    from datetime import datetime, timezone
    from .auth import Mailbox
    since = datetime.now(timezone.utc)
    code_tried = False
    code_used = False
    deadline = time.time() + 45
    while time.time() < deadline:
        page.wait_for_timeout(1500)
        if has_visible_captcha(page) and not (_security_code_inputs(page) and not code_tried):
            _shot(page, str(pkg / "captcha_on_submit.png"))
            return "queued", "CAPTCHA appeared on submit: finish it yourself (screenshot saved)"
        try:
            body = page.inner_text("body")
        except Exception:  # noqa: BLE001
            body = ""
        if CONFIRM_RE.search(body) or re.search(r"confirm|thank|success|submitted", page.url, re.I):
            return "submitted", "submitted; confirmation text found" + ("; emailed security code read from Gmail and entered" if code_used else "")
        if SPAM_RE.search(body):
            _shot(page, str(pkg / "after_submit.png"))
            return "blocked", "site's anti-bot check rejected the automated submit: finish it with `python -m jobagent.cli finish`"
        if _security_code_inputs(page) and not code_tried:
            code_tried = True
            mb = Mailbox()
            company = getattr(page, "_ja_company", "")
            hit = mb.wait_for(since, sender_hint="greenhouse", timeout=180, prefer=company) if mb.configured else None
            if hit and hit.get("code") and _fill_security_code(page, hit["code"]):
                code_used = True
                again = _find_submit(page)
                if again:
                    _click_submit(page, again)
                    deadline = max(deadline, time.time() + 20)
                    continue
            return "queued", "site asked for an emailed security code and it could not be read: check your inbox and finish it yourself"
    errs = _page_errors(page)
    if errs:
        joined = " | ".join(errs)
        try:
            around = page.inner_text("body")[:4000]
        except Exception:  # noqa: BLE001
            around = ""
        if re.search(r"already applied|applied to another role in the past|already submitted an application|duplicate application|"
                     r"reached your application limit|application limit|thank you for your continued interest|maximum number of applications|"
                     r"only allow a maximum of \d+ applications?|maximum of \d+ applications?|"
                     r"exceeds the number of applications|limit candidates to one application|one application every|"
                     r"won.t be able to accept your application again|applied (to|for) this position (within|in) the past", joined + " " + around, re.I):
            return "skipped", "company limit: you applied to this company recently (their rule); try again later"
        return "queued", "submit rejected, form errors: " + joined
    try:
        gone = not btn.is_visible()
    except Exception:  # noqa: BLE001
        gone = True                                     # the button was removed from the page: the form was replaced
    try:
        form_left = page.locator("input[type=file], textarea, input[type=email]").count()
    except Exception:  # noqa: BLE001
        form_left = 1
    if gone and not form_left:
        _shot(page, str(pkg / "after_submit.png"))
        return "submitted", "submitted; the form was replaced and no errors were shown (no explicit confirmation text)"
    try:
        stuck = re.search(r"submitting|sending|processing|wird gesendet|envoi", btn.inner_text() or "", re.I)
    except Exception:  # noqa: BLE001
        stuck = None
    if stuck or has_visible_captcha(page):
        _shot(page, str(pkg / "after_submit.png"))
        return "blocked", "not sent: the submission is held by a 'verify you are human' check: finish it with `python -m jobagent.cli finish`"
    empty = _required_empty(page)
    if empty:
        return "queued", "not sent: required questions still blank on the page: " + " | ".join(empty[:5])
    return "queued", "clicked submit but no confirmation seen: verify manually"


SPAM_RE = re.compile(r"flagged as (possible )?spam|suspicious (activity|submission)|unusual traffic|automated (submission|requests)|verify (that )?you are (a )?human", re.I)


def _upload(page, sel, path) -> bool:
    """Attach a file and wait until the page shows it (some ATSs upload in the background before the form is valid)."""
    if not sel or not path:
        return False
    name = Path(str(path)).name

    # each file, and every pass over the form uploaded again. A file the page already shows is never uploaded a second time.
    done = getattr(page, "_ja_uploaded", None)
    if done is None:
        done = set()
        try:
            page._ja_uploaded = done
        except Exception:  # noqa: BLE001
            pass
    try:
        shown = name.split(".")[0][:20].lower() in page.inner_text("body").lower()
    except Exception:  # noqa: BLE001
        shown = False
    if name in done and shown:
        return True
    try:
        page.set_input_files(sel, str(path))
    except Exception:  # noqa: BLE001
        return False
    done.add(name)
    for _ in range(12):
        page.wait_for_timeout(500)
        try:
            if name.split(".")[0][:20].lower() in page.inner_text("body").lower():
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


RESUME_EMPTY_JS = r"""() => [...document.querySelectorAll('input[type=file]')].filter(i => {
  const box = i.closest('[class*=field i], fieldset, [class*=upload i], [class*=question i]') || i.parentElement;
  const t = ((i.name || '') + ' ' + (i.id || '') + ' ' + (i.getAttribute('aria-label') || '') + ' ' + (box ? box.innerText : '')).slice(0, 300);
  return /resume|\bcv\b|curriculum|lebenslauf|\bcv\.|candidate\.cv/i.test(t) && !/cover|motivation|anschreiben|photo|picture/i.test(t)
         && !(i.files && i.files.length) && !/\.(pdf|docx?)\b/i.test(box ? box.innerText : '');
}).map(i => { const n = String(window.__jaN = (window.__jaN || 0) + 1); i.setAttribute('data-ja-cv', n); return n; })"""


def _ensure_resume(page, resume_path, report) -> None:
    ""
    if not resume_path:
        return
    stem = Path(str(resume_path)).stem[:24].lower()
    try:
        if stem and stem in (page.evaluate("() => document.body.innerText") or "").lower():
            return                                          # the page lists the uploaded resume: nothing to do
        empty = page.evaluate(RESUME_EMPTY_JS)
    except Exception:  # noqa: BLE001
        return
    for n in empty[:1]:
        try:
            page.set_input_files(f'[data-ja-cv="{n}"]', str(resume_path))
            page.wait_for_timeout(2500)
            report["uploaded"] = True
            report["filled"].append({"q": "Resume (put in again: the box was empty)", "a": Path(str(resume_path)).name, "origin": "resume"})
        except Exception:  # noqa: BLE001
            pass


def _fallback_pdf(resume_path, cfg) -> str:
    """Original PDF resume to use when a site rejects the tailored .docx."""
    d = Path(cfg.get("resumes_dir", "resumes"))
    pdfs = sorted(d.glob("*.pdf")) if d.exists() else []
    return str(pdfs[0]) if pdfs else str(resume_path)


def _clean_opt(t: str) -> str:
    ""
    t = re.sub(r"\s*\(?\+\d{1,4}\)?\s*$", "", t or "")
    return re.sub(r"\s+", " ", re.sub(r"[^\w&'’+/ -]", " ", t)).strip().lower()


YES_LIKE = re.compile(r"^(yes|i agree|agree|i accept|accept|i acknowledge|acknowledged?|i consent|consent|i have (read|reviewed|double.?checked)|i confirm|confirm(ed)?|"
                      r"i understand|understood|i certify|certified|ok(ay)?|ja|oui|sí|si|sim|tak)\b", re.I)
NO_LIKE = re.compile(r"^(no\b|not\b|none\b|i do not|i don.t|i have not|i haven.t|i am not|never)", re.I)


def _best_option(texts: list[str], *wants: str) -> int | None:
    ""
    cl = [_clean_opt(t) for t in texts]
    ws = [w for w in dict.fromkeys(_clean_opt(w) for w in wants if w) if w]
    ws += [ALIASES[w] for w in ws if w in ALIASES]
    for w in ws:
        for i, t in enumerate(cl):
            if t == w:
                return i
    for w in ws:
        for i, t in enumerate(cl):
            if t.startswith(w + " ") or t.startswith(w + ",") or t.startswith(w + " -") or t.startswith(w + "("):
                return i
    for w in ws:
        if len(w) < 3:
            continue
        rx = re.compile(r"(?<![\w])" + re.escape(w) + r"(?![\w])")
        hits = [i for i, t in enumerate(cl) if rx.search(t)]
        if hits:
            return min(hits, key=lambda i: len(cl[i]))
    w0 = ws[0] if ws else ""
    if w0 in ("yes", "y") or YES_LIKE.match(w0):
        hits = [i for i, t in enumerate(texts) if YES_LIKE.match(t.strip())]
        if hits:
            return hits[0]
    if w0 in ("no", "n") or NO_LIKE.match(w0):
        hits = [i for i, t in enumerate(texts) if NO_LIKE.match(t.strip())]
        if hits:
            return hits[0]
    return None


def sel_label(page, sel) -> str:
    try:
        return page.locator(sel).first.evaluate("e => { const id = e.getAttribute('aria-labelledby'); const n = id && document.getElementById(id.split(' ')[0]);"
                                                " const l = n || (e.id && document.querySelector('label[for=\"' + CSS.escape(e.id) + '\"]'));"
                                                " return (l && l.innerText) || e.getAttribute('aria-label') || e.placeholder || ''; }")
    except Exception:  # noqa: BLE001
        return ""


def FREE_SEARCH_OK(label: str) -> bool:  # noqa: N802
    return bool(FREE_SEARCH.search(label or "")) or not label


SCHOOL_TRIES = {}   # filled from profile at runtime: answer -> shorter search terms

ALIASES = {"bombay": "mumbai", "gurgaon": "gurugram"}


def _combo_alternatives(text: str) -> list[str]:
    ""
    from . import me as ME
    t = (text or "").strip()
    if t and ME.city_rx().search(t):
        return ME.location_alternatives()
    if t and t.lower() in [x.lower() for x in ME.country_names()]:
        return ME.country_names()
    return []


def _clear_combo(page, box) -> None:
    try:
        box.press("Escape")
        box.fill("")
        if box.input_value():
            box.press("Control+A"); box.press("Backspace")
        box.evaluate("e => e.blur()")
    except Exception:  # noqa: BLE001
        pass


def _pick_from_full_list(page, sel, wants: list[str]) -> bool:
    """Open the dropdown without typing, read its whole list and click the best match for any of the wanted wordings."""
    try:
        box = page.locator(sel)
        box.click(); box.fill("")
        page.wait_for_timeout(400)
        texts = _settled_opts(page, sel, tries=6)
        if not texts or len(texts) > 120:
            _clear_combo(page, box)
            return False
        for w in wants:
            i = _best_option(texts, w)
            if i is not None:
                page.locator(f'[data-ja-opt="{i}"]').first.click()
                page.wait_for_timeout(300)
                try:
                    box.evaluate("e => e.blur()")
                except Exception:  # noqa: BLE001
                    pass
                return True
        _clear_combo(page, box)
    except Exception:  # noqa: BLE001
        pass
    return False


def _fill_combo(page, sel, text, _alts: bool = True) -> bool:
    ""
    if "|" in (text or "") and "||" not in text:

        # best match among ALL the wordings; only then type each wording in turn
        alts = [a.strip() for a in text.split("|") if a.strip()]
        if _pick_from_full_list(page, sel, alts):
            return True
        return any(_fill_combo(page, sel, alt) for alt in alts)
    if _alts and _combo_alternatives(text):
        return any(_fill_combo(page, sel, t, _alts=False) for t in [text] + [a for a in _combo_alternatives(text) if a.lower() != text.lower()])
    try:
        box = page.locator(sel)
        first = re.split(r"[,(]", text)[0].strip()
        attempts = [text if len(text) <= 40 else first, first]
        lab = sel_label(page, sel)
        if re.search(r"school|university|college|institut", lab, re.I):
            attempts += SCHOOL_TRIES.get(text, []) + [re.sub(r"\s*\(.*?\)", "", text).strip(), text.split()[-1]]
        if first.lower() in ALIASES:
            attempts.append(ALIASES[first.lower()].title())
        for q in dict.fromkeys(a for a in attempts if a):
            box.click()
            box.fill("")
            try:
                if box.input_value():
                    box.press("Control+A"); box.press("Backspace")
            except Exception:  # noqa: BLE001
                pass
            box.press_sequentially(q, delay=50)
            texts = _settled_opts(page, sel)
            if not texts:
                continue
            pick = _best_option(texts, text, q, first)
            if pick is None and len(texts) <= 8 and not re.fullmatch(r"(?i)\s*(yes|no)\s*", text) and FREE_SEARCH_OK(sel_label(page, sel)):
                pick = 0                  # free search (city/school) returned a short list for exactly what we typed: take the top hit
            if pick is None:
                continue
            page.locator(f'[data-ja-opt="{pick}"]').first.click()
            page.wait_for_timeout(300)
            try:
                box.evaluate("e => e.blur()")
            except Exception:  # noqa: BLE001
                pass
            return True
        # typing found nothing (Addepar's privacy notice offers 'I acknowledge', not 'Yes'): open the full list and pick from it
        try:
            box.click(); box.fill("")
            page.wait_for_timeout(300)
            texts = _settled_opts(page, sel, tries=8)
            pick = _best_option(texts, text, first) if texts else None
            if pick is not None:
                page.locator(f'[data-ja-opt="{pick}"]').first.click()
                page.wait_for_timeout(300)
                box.evaluate("e => e.blur()")
                return True
        except Exception:  # noqa: BLE001
            pass
        if re.search(r"school|university|college|institut|degree|discipline|field of study|major", lab, re.I):
            for q in ("Other", "Others"):
                box.click(); box.fill(""); box.press_sequentially(q, delay=50)
                texts = _settled_opts(page, sel, tries=6)
                i = next((k for k, t in enumerate(texts) if _clean_opt(t) in ("other", "others", "other school", "school not listed")), None)
                if i is not None:
                    page.locator(f'[data-ja-opt="{i}"]').first.click()
                    page.wait_for_timeout(300)
                    return True
        # no option matched: never press Enter (it would select whatever is highlighted, i.e. a guess). Leave the box clean so the
        # next wording, or the next pass, starts from an empty field.
        _clear_combo(page, box)
        try:
            shown = box.evaluate("e => (e.closest('[class*=select__control], [class*=container]') || e.parentElement).innerText")
        except Exception:  # noqa: BLE001
            shown = ""
        return bool(first) and bool(re.search(rf"(^|\W){re.escape(first.lower())}(\W|$)", (shown or "").lower()))
    except Exception:  # noqa: BLE001
        return False


MISSING_JS = """
() => {
  const out = [];
  document.querySelectorAll('input, textarea, select').forEach(el => {
    const t = (el.type || el.tagName).toLowerCase();
    if (['hidden','submit','button','image','reset','file','checkbox','password'].includes(t)) return;
    if (el.getAttribute('aria-hidden') === 'true' || el.tabIndex === -1) return;   // react-select's hidden 'requiredInput' helper
    if (el.closest('.iti__dropdown-content, .iti__country-list')) return;
    const r = el.getBoundingClientRect(); if (r.width === 0 || r.height === 0) return;
    const box0 = el.closest('[class*=fieldEntry], .field, .application-question, .form-group');
    const head = box0 ? box0.querySelector('.ashby-application-form-question-title, legend, label') : null;
    const req = el.required || el.getAttribute('aria-required') === 'true' || !!(head && /required/i.test(head.className || ''));
    if (!req) return;
    if (t === 'radio') { if (!document.querySelector('input[type=radio][name="' + CSS.escape(el.name) + '"]:checked')) out.push(el.name); return; }
    if (!(el.value || '').trim()) {
      if (el.getAttribute('role') === 'combobox' || /select__input/.test(el.className || '')) {
        const box = el.closest('[class*=select__control]') || el.closest('[class*=select-shell], [class*=-container]:not([class*=input-container])');
        if (box && box.querySelector('[class*=single-value], [class*=multi-value], [class*=has-value]')) return;
        if (el.closest('[class*=has-value]')) return;
      }
      let lb = '';
      if (el.getAttribute('aria-labelledby')) lb = el.getAttribute('aria-labelledby').split(/\\s+/).map(id => { const n = document.getElementById(id); return n ? n.innerText : ''; }).join(' ').trim();
      if (!lb && el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) lb = (l.innerText || l.textContent || '').trim(); }
      if (!lb && head && !head.contains(el)) lb = (head.innerText || '').trim();
      out.push(lb || el.getAttribute('aria-label') || el.name || el.placeholder || el.id || t);
    }
  });
  return [...new Set(out)];
}
"""


def _second_pass(page, bank, job, resume_path, rep, force: bool = False) -> dict:
    """Fill fields that appeared or stayed empty after the first pass; recompute what is truly unanswered."""
    try:
        missing = page.evaluate(MISSING_JS)
    except Exception:  # noqa: BLE001
        missing = []
    if not missing and not rep["unanswered"] and not force:
        return rep
    rep2 = fill_form(page, bank, job, resume_path, only_empty=True)
    done = {f["q"] for f in rep["filled"]}
    rep["filled"] += [f for f in rep2["filled"] if f["q"] not in done and f.get("origin") != "resume"]
    try:
        still = page.evaluate(MISSING_JS)
    except Exception:  # noqa: BLE001
        still = []
    for lab in list(still):
        if _fill_by_label(page, bank, job, lab, rep):
            still.remove(lab)
    rep["unanswered"] = _drop_current_end(page, sorted(set(u for u in rep2["unanswered"] if u not in {f["q"] for f in rep["filled"]}) | set(still)))
    rep["low_conf"] = sorted(set(rep["low_conf"]) | set(rep2["low_conf"]))
    return rep


def _drop_current_end(page, labels: list) -> list:
    ""
    if not any(re.match(r"(?i)\s*(employment )?end date (month|year)", u or "") for u in labels):
        return labels
    try:
        page.evaluate(CURRENT_ROLE_JS)
        on = page.evaluate("""() => [...document.querySelectorAll('input[type=checkbox][id^="current-role-0"]')].some(c => c.checked)
                                    || [...document.querySelectorAll('[id^="end-date-month-0"], [id^="end-date-year-0"]')].every(e => e.disabled)""")
    except Exception:  # noqa: BLE001
        on = False
    return [u for u in labels if not re.match(r"(?i)\s*(employment )?end date (month|year)", u or "")] if on else labels


HANDOFF_SNAP_JS = r"""() => {
  // what the form says now: question -> answer, for text boxes, dropdowns and ticked radio/checkbox choices
  const out = {};
  const lab = el => {
    const id = el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
    let t = (id && id.innerText) || (el.closest('label') && el.closest('label').innerText) || el.getAttribute('aria-label') || '';
    if (!t) { const f = el.closest('fieldset, [role=group], [role=radiogroup], .field, .application-question, [class*=question]');
              const l = f && f.querySelector('legend, label, [class*=label], [class*=question]'); t = (l && l.innerText) || ''; }
    return t.replace(/\s+/g, ' ').trim().slice(0, 300);
  };
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const t = (el.type || '').toLowerCase();
    if (['hidden','password','file','submit','button','search'].includes(t) || el.disabled) continue;
    if (t === 'radio' || t === 'checkbox') {
      if (!el.checked) continue;
      const f = el.closest('fieldset, [role=radiogroup], [role=group], .field, .application-question, [class*=question]');
      const q = ((f && f.querySelector('legend, [class*=label], [class*=question]')) || {}).innerText || '';
      const a = lab(el);
      if (q && a && q.trim() !== a.trim()) out[q.replace(/\s+/g, ' ').trim().slice(0, 300)] = a;
      continue;
    }
    let v = el.tagName === 'SELECT' ? ((el.selectedOptions[0] || {}).text || '') : (el.value || '');
    if (!v && el.getAttribute('role') === 'combobox') {
      const box = el.closest('[class*=container], [class*=control]');
      const sv = box && box.querySelector('[class*=single-value], [class*=singleValue]');
      v = (sv && sv.innerText) || '';
    }
    const q = lab(el);
    if (q && v && v.trim()) out[q] = v.trim().slice(0, 2000);
  }
  return out;
}"""


def _learn_from_you(bank, job, before: dict, after: dict) -> list[str]:
    ""
    if not bank or not after:
        return []
    from .answers import question_key
    from .db import now as _now
    skip = re.compile(r"captcha|robot|human|password|security code|verification code|one[- ]time|\botp\b|\bcode\b|e-?mail|phone|telefon|first name|last name|full name|address|resume|cv\b|cover letter|"
                      r"linkedin|signature|sign here|today.s date|^\W*date\W*$", re.I)
    saved = []
    for q, a in after.items():
        comp = (getattr(job, "company", "") or "").strip().lower()
        if before.get(q) == a or skip.search(q) or not a or len(q) < 6 or len(a) > 300 or (comp and comp in a.lower()):
            continue            # long or company-specific text ('Why Joko?') would read wrongly at another company
        k = question_key(q, getattr(job, "company", ""))
        if not k:
            continue
        try:
            bank.con.execute("INSERT OR REPLACE INTO answers(key,question,answer,kind,origin,confidence,times_used,last_used) VALUES(?,?,?,?,?,?,0,?)",
                             (k, q.strip(), a, "text", "user", 0.95, _now()))
            saved.append(q)
        except Exception:  # noqa: BLE001
            continue
    try:
        bank.con.commit()
    except Exception:  # noqa: BLE001
        pass
    return saved


def _handoff(page, pkg, rep, result, bank=None, job=None) -> dict:
    ""
    import time
    left = ", ".join(rep["unanswered"][:5]) or "nothing"
    try:
        before = page.evaluate(HANDOFF_SNAP_JS) or {}
    except Exception:  # noqa: BLE001
        before = {}
    last = dict(before)
    try:
        page.bring_to_front()
        _accept_banner(page)
        b = _find_submit(page)
        if b:
            b.scroll_into_view_if_needed(timeout=3000)       # the Submit button (and any CAPTCHA next to it) in view
    except Exception:  # noqa: BLE001
        pass
    print(f"  >> browser window ready. Still needed from you: {left}. Review, then press Submit in the window (waiting up to 10 min)...", flush=True)
    deadline = time.time() + 600
    ticks = 0
    code_tried = False
    while time.time() < deadline:
        try:
            if not code_tried and _security_code_inputs(page):


                code_tried = True
                try:
                    from datetime import datetime, timedelta, timezone
                    from .auth import Mailbox
                    mb = Mailbox()
                    if mb.configured:
                        print("  reading the emailed security code from Gmail...", flush=True)
                        hit = mb.wait_for(datetime.now(timezone.utc) - timedelta(minutes=2), sender_hint="greenhouse", timeout=180,
                                          prefer=getattr(page, "_ja_company", ""))
                        if hit and hit.get("code") and _fill_security_code(page, hit["code"]):
                            again = _find_submit(page)
                            if again:
                                _click_submit(page, again)
                            print("  security code entered", flush=True)
                except Exception:  # noqa: BLE001
                    pass
            if ticks % 5 == 0:
                _accept_banner(page)
            ticks += 1
            page.wait_for_timeout(2000)
            if CONFIRM_RE.search(page.inner_text("body")) or re.search(r"confirm|thank|success|submitted", page.url, re.I):
                _shot(page, str(pkg / "after_submit.png"))
                learned = _learn_from_you(bank, job, before, last)
                result.update(state="submitted", detail="submitted by you in the handoff window; confirmation seen"
                              + (f"; learned {len(learned)} of your answers" if learned else ""))
                if learned:
                    print(f"  learned your answers for: {'; '.join(x[:60] for x in learned[:5])}", flush=True)
                return result
            try:
                snap = page.evaluate(HANDOFF_SNAP_JS) or {}
                if snap:
                    last = snap
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            result.update(state="queued", detail="handoff window closed before a confirmation was seen")
            return result
    result.update(state="queued", detail="handoff timed out (10 min) without a confirmation")
    return result


# without an accept button
COOKIE_BUTTONS = ['[data-action*="cookies--alert#acceptAll"]', "#onetrust-accept-btn-handler", "button:has-text('Accept all cookies')", "button:has-text('Accept All Cookies')",
                  "button:has-text('Accept all')", "button:has-text('Accept All')", "button:has-text('Allow all cookies')",
                  "button:has-text('Allow all')", "button:has-text('Accept cookies')", "button:has-text('Accept & continue')",
                  "button:has-text('Tout accepter')", "button:has-text('Accepter les cookies')", "button:has-text('Alle akzeptieren')",
                  "button:has-text('Alle Cookies akzeptieren')", "button:has-text('Aceptar todo')", "button:has-text('Aceptar todas')",
                  "button:has-text('Aceptar cookies')", "button:has-text('Accepteer alle')", "button:has-text('Alle cookies accepteren')",
                  "button:has-text('Godkänn alla')", "button:has-text('Acceptera alla')", "button:has-text('Accetta tutti')",
                  "button:has-text('Aceitar todos')", "button:has-text('Akceptuj wszystkie')", "button:has-text('I agree')",
                  "button:has-text('Agree and close')", "button:text-is('I Accept')", "button:text-is('I ACCEPT')", "button:text-is('I accept')",
                  "a[role=button]:text-is('I Accept')",
                  # fallback: banners that only offer declining
                  "#onetrust-reject-all-handler", "button:has-text('Reject all')", "button:has-text('Only necessary')",
                  "button:has-text('Necessary only')", "button:has-text('Decline')"]


def _dismiss_cookies(page) -> None:
    ""
    for _ in range(3):
        clicked = False
        for sel in COOKIE_BUTTONS:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    page.wait_for_timeout(500)
                    clicked = True
                    break
            except Exception:  # noqa: BLE001
                continue

        if not clicked:
            try:
                clicked = bool(page.evaluate(COOKIE_ANY_JS))
                if clicked:
                    page.wait_for_timeout(500)
            except Exception:  # noqa: BLE001
                pass
        if not clicked:
            return


COOKIE_WATCH = ('[data-action*="cookies--alert#acceptAll"], #onetrust-accept-btn-handler, '
                "button:has-text('Accept all cookies'), button:has-text('Accept All Cookies'), button:has-text('Allow all cookies'), "
                "button:text-is('I Accept'), button:text-is('I ACCEPT')")


def _accept_banner(page) -> None:
    ""
    for _ in range(3):
        try:
            loc = page.locator(COOKIE_WATCH).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=3000)
                page.wait_for_timeout(500)
                continue
            if not page.evaluate(COOKIE_ANY_JS):
                return
            page.wait_for_timeout(500)
        except Exception:  # noqa: BLE001
            return


def _cookie_watch(page) -> None:
    ""
    try:
        page.add_locator_handler(page.locator(COOKIE_WATCH).first, lambda _l: _dismiss_cookies(page), no_wait_after=True)
    except Exception:  # noqa: BLE001
        pass


COOKIE_ANY_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const boxes = [...document.querySelectorAll('dialog[open], [role=dialog], [aria-modal=true], [id*=cookie i], [class*=cookie i], [id*=consent i], [class*=consent i]')]
    .filter(b => vis(b) && /cookie|consent|privacy/i.test(b.innerText || ''));
  const ok = /^(i accept|i agree|accept|acceptera|akzeptieren|alle akzeptieren|accepter|tout accepter|aceptar|accetta|aceitar|akceptuj|godk[äa]nn|till[åa]t|allow|agree|accepteer|ok)\b|accept all|alle (cookies )?akzeptieren|acceptera alla|godk[äa]nn alla|tout accepter|aceptar todo|accetta tutti|aceitar todos|akceptuj wszystkie|accepteer alle|allow all/i;
  for (const b of boxes)
    for (const btn of b.querySelectorAll('button, a[role=button], [role=button]'))
      if (vis(btn) && ok.test((btn.innerText || '').trim())) { btn.click(); return true; }
  return false;
}"""


SUBMIT_SELECTORS = ["[data-qa=btn-submit]", "button:has-text('Submit application')", "button:has-text('Submit Application')",
                    "button:has-text('Send application')", "button[type=submit]:has-text('Submit')", "button:has-text('Submit')",
                    "button[type=submit]:text-is('Send')", "button:text-is('Send')", "button:text-is('Apply now')",
                    "button[type=submit]", "input[type=submit]", "button:has-text('Apply now')", "button:has-text('Apply')"]


NOT_SUBMIT = re.compile(r"write it here|instead|upload|attach|add (another|more)|remove|cancel|back|search|sign in|log in|with (indeed|linkedin|google)|^(netherlands|[a-z]{2})$|share", re.I)


def _find_submit(page):
    """First VISIBLE submit control (forms often hold hidden duplicates or unrelated search buttons)."""
    for sel in SUBMIT_SELECTORS:
        loc = page.locator(sel)
        try:
            for i in range(min(loc.count(), 6)):
                el = loc.nth(i)
                if el.is_visible() and not NOT_SUBMIT.search((el.inner_text() or el.get_attribute("value") or "").strip()):
                    return el
        except Exception:  # noqa: BLE001
            continue
    return None


_TRACE_PKG = [None]


def _trace(msg: str) -> None:
    ""
    p = _TRACE_PKG[0]
    if p is None:
        return
    try:
        import time as _t
        with open(Path(p) / "trace.txt", "a", encoding="utf-8") as fh:
            fh.write(f"{_t.strftime('%H:%M:%S')} {msg}\n")
    except Exception:  # noqa: BLE001
        pass


def _click_submit(page, btn) -> None:
    _dismiss_cookies(page)
    try:
        btn.scroll_into_view_if_needed(timeout=3000)
        btn.click(timeout=8000)
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        btn.click(timeout=4000, force=True)
        return
    except Exception:  # noqa: BLE001
        pass
    page.evaluate("() => { const f = document.querySelector('form'); if (f) (f.requestSubmit ? f.requestSubmit() : f.submit()); }")


def _fill_by_label(page, bank, job, label: str, rep: dict) -> bool:
    """Last resort for a required field the scan missed: find it by its visible label and fill it (type-ahead aware)."""
    try:
        page.evaluate("() => document.querySelectorAll('[data-ja-lbl]').forEach(e => e.removeAttribute('data-ja-lbl'))")   # never reuse a stale mark
        clean = re.sub(r"[*✱]\s*$", "", label).strip()
        loc = page.get_by_label(clean, exact=False).first
        if not loc.count() or not loc.is_visible():
            # label not linked to its input (Ashby system fields): find the heading by text, then the input in its container
            found = page.evaluate("""(txt) => {
              document.querySelectorAll('[data-ja-lbl2]').forEach(e => e.removeAttribute('data-ja-lbl2'));
              const want = txt.toLowerCase().slice(0, 60);
              for (const h of document.querySelectorAll('label, legend, .ashby-application-form-question-title, [class*=label]')) {
                if (!(h.innerText || '').toLowerCase().includes(want)) continue;
                const box = h.closest('[class*=fieldEntry], .field, .application-question, .form-group, fieldset') || h.parentElement;
                const inp = box && box.querySelector('input:not([type=hidden]):not([type=file]):not([type=checkbox]):not([type=radio]), textarea, select');
                if (inp) { inp.setAttribute('data-ja-lbl2', '1'); return true; }
              }
              return false;
            }""", clean)
            if not found:
                return False
            loc = page.locator("[data-ja-lbl2='1']").first
        bank.field_required = True
        role = (loc.get_attribute("role") or "") + " " + (loc.get_attribute("class") or "") + " " + (loc.get_attribute("aria-autocomplete") or "") + " " + (loc.get_attribute("placeholder") or "")
        loc.evaluate("e => e.setAttribute('data-ja-lbl', '1')")
        sel = "[data-ja-lbl='1']"
        combo = bool(re.search(r"combobox|select__input|list|start typing", role, re.I))
        tag = loc.evaluate("e => e.tagName.toLowerCase()")
        opts = loc.evaluate("e => [...e.options].map(o => o.text.trim()).filter(Boolean)") if tag == "select" else (_combo_options(page, sel, clean) if combo else [])
        a = bank.answer(clean, "select" if opts else "text", opts, job.company, job.title, job.id)
        bad_link = (combo or tag == "select") and re.match(r"\s*(https?://|www\.)", a.text or "") and \
            not re.search(r"linkedin|url|link|website|portfolio|github|profile", clean, re.I)
        if a.origin == "pending" or not a.text or bad_link:
            loc.evaluate("e => e.removeAttribute('data-ja-lbl')")
            return False
        if tag == "select":
            ok = bool(loc.select_option(label=a.text))
        else:
            ok = _fill_combo(page, sel, a.text) if combo else (loc.fill(a.text) or True)
        loc.evaluate("e => e.removeAttribute('data-ja-lbl')")
        if ok:
            rep["filled"].append({"q": clean, "a": a.text[:120], "origin": a.origin, "conf": a.confidence})
        return bool(ok)
    except Exception:  # noqa: BLE001
        return False


# Workday applications are a multi-step wizard (My Information, My Experience, Application Questions, Voluntary Disclosures,
# Review). Text boxes, radios, checkboxes and the resume upload are standard inputs (fill_form handles them); dropdowns are

WD_FIELDS_JS = r"""
() => {
  const out = [];
  const WDH = [...document.querySelectorAll('h2, h3, h4, h5, [role=heading]')];
  const wdBlock = el => { let last = null;
    for (const h of WDH) { if (h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) last = h; else break; }
    const m = last && (last.innerText || '').trim().match(/^(work experience|experience|education)\s+(\d+)$/i);
    if (m) return (/^education/i.test(m[1]) ? 'Education' : 'Employment') + ' block ' + (+m[2] - 1) + ': ';

    // had no block and got no answer): the field's data-fkit-id ('education-33--firstYearAttended') names its block
    const fc = el.closest && el.closest('[data-fkit-id]'); const fk = fc && (fc.getAttribute('data-fkit-id') || '').match(/^(education|workExperience)-(\d+)--/);
    if (!fk) return '';
    const ids = [...new Set([...document.querySelectorAll('[data-fkit-id^="' + fk[1] + '-"]')].map(e => ((e.getAttribute('data-fkit-id') || '').match(/^\w+-\d+/) || [''])[0]))];
    return (fk[1] === 'education' ? 'Education' : 'Employment') + ' block ' + Math.max(0, ids.indexOf(fk[1] + '-' + fk[2])) + ': '; };
  document.querySelectorAll('[data-automation-id^="formField-"]').forEach((c, i) => {
    const r = c.getBoundingClientRect(); if (r.width === 0 || r.height === 0) return;
    const l = c.querySelector('label, legend');
    const label = wdBlock(c) + (l ? (l.innerText || '').replace(/\*/g, '').replace(/\s+/g, ' ').trim() : '');
    const required = !!(l && l.querySelector('abbr')) || /\*/.test(l ? l.innerText : '') || !!c.querySelector('[aria-required=true]');

    // so the form reader never saw them ('From*' / 'To*' of each job stayed empty). Typing into the focused month box fills both.
    const dw = c.querySelector('[data-automation-id=dateInputWrapper]');
    if (dw) {
      const mi = dw.querySelector('input[data-automation-id=dateSectionMonth-input]');
      const yi = dw.querySelector('input[data-automation-id=dateSectionYear-input]');

      const di = dw.querySelector('input[data-automation-id=dateSectionDay-input]');
      const secs = [...dw.querySelectorAll('input[data-automation-id^=dateSection]')];
      const first = secs[0] || mi || yi;
      if (first) {
        first.setAttribute('data-jawd', 't' + i);
        out.push({kind: 'date', sel: '[data-jawd="t' + i + '"]', label, required,
                  empty: !(yi && (yi.value || '').trim()) || !!(mi && !(mi.value || '').trim()) || !!(di && !(di.value || '').trim()),
                  month: !!mi, day: !!di,
                  order: secs.map(e => ((e.getAttribute('data-automation-id') || '').match(/dateSection(\w+?)-input/) || [])[1] || ''),
                  value: secs.map(e => e.value || '').join('/')});
      }
      return;
    }
    const btn = c.querySelector('button[aria-haspopup=listbox]');
    if (btn) {
      const v = (btn.innerText || '').trim();
      btn.setAttribute('data-jawd', 'd' + i);
      out.push({kind: 'dropdown', sel: '[data-jawd="d' + i + '"]', label, required, empty: !v || /^select one$/i.test(v), value: v});
      return;
    }
    const ms = c.querySelector('[data-automation-id=multiSelectContainer] input, [data-uxi-widget-type=multiselect] input, '
                               + '[data-automation-id*=multiselect i] input, input[data-automation-id=searchBox], [data-uxi-widget-type*=selectinput i] input, '
                               + '[data-automation-id*=promptInput i] input');
    if (ms) {

      // 'selectedItemList' container matched '*=selectedItem', so the prompt counted as answered. Only items with text count.
      const items = [...c.querySelectorAll('[data-automation-id=selectedItem], [data-automation-id*=selectedItem i], [data-automation-id=promptSelectionLabel]')]
                       .filter(x => !/selectedItemList/i.test(x.getAttribute('data-automation-id') || '') && (x.innerText || '').trim());
      const chosen = items.length;
      ms.setAttribute('data-jawd', 'p' + i);
      out.push({kind: 'prompt', sel: '[data-jawd="p' + i + '"]', label, required, empty: chosen === 0, value: chosen ? (items[0].innerText || '').trim() : undefined});
    }
  });
  return out;
}
"""
WD_OPTS_JS = r"""
(kind) => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const sel = kind === 'prompt' ? '[data-automation-id=promptOption]' : '[role=option]';
  document.querySelectorAll('[data-ja-wdopt]').forEach(o => o.removeAttribute('data-ja-wdopt'));
  let opts = [...document.querySelectorAll(sel)].filter(vis).filter(o => !o.closest('[data-automation-id=selectedItemList]'));
  if (kind !== 'prompt')            // a dropdown's own list, never a search prompt's items that may still be on screen
    opts = opts.filter(o => !o.querySelector('[data-automation-id=promptOption]') && o.getAttribute('data-automation-id') !== 'menuItem'
                            && !o.closest('[data-automation-id=multiSelectContainer]'));
  opts.forEach((o, i) => o.setAttribute('data-ja-wdopt', String(i)));
  return opts.map(o => (o.innerText || '').trim().replace(/\s+/g, ' '));
}
"""


def _wd_choose(page, kind: str, label: str, bank, job, required: bool, sel: str = "") -> str | None:
    """Pick the answer from an open Workday list (dropdown or prompt, with one level of sub-menus)."""
    for _depth in range(3):
        page.wait_for_timeout(700)
        NOI = re.compile(r"(?i)^\s*(no items|no results|no matches|loading)\W*$")
        opts = [o for o in page.evaluate(WD_OPTS_JS, kind) if o and not NOI.match(o)]
        if not opts:
            page.wait_for_timeout(1500)
            opts = [o for o in page.evaluate(WD_OPTS_JS, kind) if o and not NOI.match(o)]

        # that never reaches 'Business Administration' without searching; school / field lists are always searched
        if kind == "prompt" and sel and _depth == 0 and (not opts or re.search(r"school|universit|college|institut|field of study|major|discipline|skills", label, re.I)):


            alts = [x.strip() for x in (bank.answer(label, "text", [], job.company, job.title, job.id).text or "").split("|") if x.strip()]
            for term in alts[:5] + ["Other"]:
                try:
                    page.fill(sel, ""); page.type(sel, term[:40], delay=20); page.keyboard.press("Enter")
                    page.wait_for_timeout(1800)


                    picked = page.evaluate("""(s) => { const e = document.querySelector(s); const c = e && e.closest('[data-automation-id^=formField-]');
                        return c ? [...c.querySelectorAll('[data-automation-id=selectedItem]')].map(x => (x.innerText || '').trim()).filter(Boolean) : []; }""", sel)
                    if picked and FIELD_OF_STUDY.search(label) and term != "Other" and not _wd_field_ok(picked[0], alts):
                        _trace(f"workday search list '{label}': typed {term!r}, the site chose {picked[0]!r}: not his field, removed")
                        _wd_clear_pills(page, sel)
                        picked = []
                        continue
                    if picked:
                        _trace(f"workday search list '{label}': typed {term!r}, the site chose {picked[0]!r}")
                        return picked[0]
                    opts = [o for o in page.evaluate(WD_OPTS_JS, kind) if o and not NOI.match(o)]
                except Exception:  # noqa: BLE001
                    opts = []
                if not opts:
                    continue
                i = _best_option(opts, term) if term != "Other" else next((k for k, o in enumerate(opts) if re.match(r"(?i)\W*other\b", o)), None)
                if i is not None and term != "Other" and FIELD_OF_STUDY.search(label) and not _wd_field_ok(opts[i], alts):
                    i = next((k for k, o in enumerate(opts) if _wd_field_ok(o, alts)), None)
                    if i is None:
                        _trace(f"workday search list '{label}': typed {term!r}, none of {opts[:6]} is his field")
                        continue
                if i is None and term == "Other" and FIELD_OF_STUDY.search(label) and not required:
                    break                                     # an optional field of study: left empty rather than 'Other'
                if i is not None:
                    page.locator(f'[data-ja-wdopt="{i}"]').first.click()
                    page.wait_for_timeout(900)
                    _trace(f"workday search list '{label}': typed {term!r}, chose {opts[i]!r}")
                    return opts[i]
            _trace(f"workday list '{label}' ({kind}): no options shown, also after typing {alts[:3] + ['Other']}")
            return None
        if not opts:
            _trace(f"workday list '{label}' ({kind}): no options shown")
            return None
        bank.field_required = required
        a = bank.answer(label, "select", opts, job.company, job.title, job.id)
        i = None
        if a.origin != "pending" and a.text:
            i = opts.index(a.text) if a.text in opts else _best_option(opts, *[x for x in a.text.split("|") if x.strip()])
        if i is None:
            _trace(f"workday list '{label}' ({kind}) level {_depth}: no match for {a.text[:60]!r} in {opts[:15]}")
            return None
        page.locator(f'[data-ja-wdopt="{i}"]').first.click()
        page.wait_for_timeout(900)
        # a category opens a sub-list (e.g. 'Job Board' > 'LinkedIn'); a final choice closes the list
        if kind == "prompt" and sel and page.evaluate(WD_OPTS_JS, kind) and not page.evaluate(
                "(s) => { const e = document.querySelector(s); const c = e && e.closest('[data-automation-id^=formField-]');"
                " return !!c && c.querySelectorAll('[data-automation-id=selectedItem]').length > 0; }", sel):
            continue
        return opts[i]
    return None


def _wd_still_open(page, labels: list) -> list:
    ""
    norm = lambda t: re.sub(r"[\s*]+", " ", re.sub(r"\(.*?\)$", "", str(t or ""))).strip().lower()
    try:
        done = {norm(f["label"]) for f in page.evaluate(WD_FIELDS_JS) if not f["empty"]}
        shown = page.evaluate(WD_SHOWN_JS)
    except Exception:  # noqa: BLE001
        return labels
    out = []
    for u in labels:
        k = norm(u)
        if k in done or (shown.get(k) or {}).get("value"):
            continue
        if k in shown:
            _trace(f"open Workday field '{u}': {shown[k].get('html', '')[:500]}")   # its markup, for the next fix
        out.append(u)
    return out


WD_SHOWN_JS = r"""
() => {
  const out = {};
  document.querySelectorAll('[data-automation-id^="formField-"]').forEach(c => {
    const l = c.querySelector('label, legend');
    if (!l) return;
    const key = (l.innerText || '').replace(/\(.*?\)$/, '').replace(/[\s*]+/g, ' ').trim().toLowerCase();
    const vals = [...c.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]), textarea')].map(i => (i.value || '').trim()).filter(Boolean);
    const pills = [...c.querySelectorAll('[data-automation-id*=selectedItem i], [data-automation-id=promptSelectionLabel], [role=listitem], li')]
                    .map(p => (p.innerText || '').trim()).filter(t => t && !/^(search|select one)$/i.test(t));
    const btn = c.querySelector('button[aria-haspopup=listbox]');
    const bv = btn ? (btn.innerText || '').trim() : '';
    const value = vals[0] || pills[0] || (bv && !/^select one$/i.test(bv) ? bv : '');
    out[key] = {value, html: c.outerHTML.replace(/\s+/g, ' ').slice(0, 700)};
  });
  return out;
}
"""


WD_TODAY_DATE = re.compile(r"^\W*(date|today.?s date|date signed|signature date|date of signature|datum)\W*$|entering today.?s date|"
                           r"(enter|provide|type|insert) (the |today.?s )?(current |today.?s )?date|today.?s date", re.I)


FIELD_OF_STUDY = re.compile(r"field of study|\bmajor\b|discipline|area of study|speciali[sz]ation", re.I)


def _wd_field_ok(opt: str, alts: list[str]) -> bool:
    ""
    o = re.sub(r"\s+", " ", (opt or "").strip().lower())
    for a in alts:
        a = re.sub(r"\s+", " ", a.strip().lower())
        if a and (o == a or re.fullmatch(re.escape(a) + r"\s*(/\s*[\w ]{2,30}|\(general\)|,? general|- general)", o)):
            return True
    return False


def _wd_clear_pills(page, sel: str) -> int:
    """Remove the chosen items of the Workday prompt whose input is sel (its pills' delete charm, else Backspace)."""
    n = 0
    for _ in range(6):
        left = page.evaluate("""(s) => { const e = document.querySelector(s); const c = e && e.closest('[data-automation-id^=formField-]');
            if (!c) return -1; const p = c.querySelector('[data-automation-id=selectedItem]'); if (!p) return 0;
            const x = p.querySelector('[data-automation-id*="DELETE" i], [data-automation-id*="remove" i], [aria-label*="delete" i], [aria-label*="remove" i]');
            if (x) { x.click(); return 2; } return 1; }""", sel)
        if left <= 0:
            break
        if left == 1:
            page.focus(sel); page.keyboard.press("Backspace"); page.keyboard.press("Backspace")
        page.wait_for_timeout(300)
        n += 1
    return n


def _wd_visible(page, sel: str) -> bool:
    """True when an element matching sel is shown (Workday keeps hidden copies of its sign-in form in the page)."""
    try:
        return bool(page.evaluate("""(s) => [...document.querySelectorAll(s)].some(e => { const r = e.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; })""", sel))
    except Exception:  # noqa: BLE001
        return False


def _wd_date(page, f, bank, job) -> str | None:
    ""
    if f.get("day"):
        if not WD_TODAY_DATE.search(f["label"] or ""):
            return None
        import datetime as _dt
        d = _dt.date.today()
        parts = {"Month": f"{d.month:02d}", "Day": f"{d.day:02d}", "Year": str(d.year)}
        order = [o for o in (f.get("order") or []) if o in parts] or ["Month", "Day", "Year"]
        keys = "".join(parts[o] for o in order)
        t = "/".join(parts[o] for o in order)
        want = [str(int(parts[o])) for o in order]
    else:
        a = bank.answer(f["label"], "text", [], job.company, job.title, job.id)
        t = (a.text or "").strip() if a.origin != "pending" else ""
        m = re.fullmatch(r"(\d{1,2})/(\d{4})", t) or re.fullmatch(r"(\d{4})", t)
        if not m:
            return None
        if f.get("month") and m.re.groups < 2:
            return None
        keys = (m.group(1).zfill(2) + m.group(2)) if (f.get("month") and m.re.groups == 2) else m.group(m.re.groups)
        want = [str(int(x)) for x in re.findall(r"\d+", keys if not f.get("month") else keys[:2] + "/" + keys[2:])]
    try:
        page.keyboard.press("Escape")
        page.focus(f["sel"])
        page.keyboard.type(keys, delay=40)
        page.keyboard.press("Tab")
        page.wait_for_timeout(300)
        shown = page.evaluate("""(s) => { const e = document.querySelector(s); const w = e && e.closest('[data-automation-id=dateInputWrapper]');
            if (!w) return ''; return [...w.querySelectorAll('input')].map(i => i.value || '').join('/'); }""", f["sel"])
    except Exception as e:  # noqa: BLE001
        _trace(f"workday date '{f['label']}': {type(e).__name__}")
        return None
    if [str(int(x)) for x in re.findall(r"\d+", shown or "")] != want:
        _trace(f"workday date '{f['label']}': typed {keys!r}, box shows {shown!r}")
        return None
    return t


WD_BLOCKS_JS = r"""
(sec) => {

  // headings are not inside the section's role=group, so Education looked empty and two blocks were added on top of two.
  const want = /^work/i.test(sec) ? /^(work experience|experience)\s+(\d+)$/i : /^education\s+(\d+)$/i;
  const all = [...document.querySelectorAll('h2, h3, h4, h5, h6, [role=heading]')].filter(h => (h.getBoundingClientRect().height > 0));
  const heads = all.filter(h => want.test((h.innerText || '').trim()));
  const g = document.querySelector('[role=group][aria-labelledby="' + sec + '"]');
  const blocks = heads.map((h, k) => {
    const next = all[all.indexOf(h) + 1];
    const inBlock = e => (h.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING) && (!next || (next.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_PRECEDING));
    const fields = [...document.querySelectorAll('[data-automation-id^="formField-"]')].filter(inBlock);
    const filled = fields.some(c => [...c.querySelectorAll('input[type=text], input:not([type]), textarea')].some(i => (i.value || '').trim())
                                    || [...c.querySelectorAll('[data-automation-id=selectedItem], [data-automation-id=promptSelectionLabel]')].some(x => (x.innerText || '').trim()));
    const del = [...document.querySelectorAll('button, [role=button]')].filter(inBlock)
                  .find(b => /^(delete|remove|l[öo]schen|supprimer|eliminar|verwijderen|ta bort|usu[ńn])\b/i.test(((b.innerText || '') + ' ' + (b.getAttribute('aria-label') || '')).trim()));
    if (del) del.setAttribute('data-ja-wddel', sec + '-' + k);
    return {k, filled, del: !!del};
  });
  if (!g && !heads.length) return null;
  return {n: heads.length, blocks, mostRecent: !!g && /most recent/i.test(g.innerText || ''), group: !!g};
}
"""


def _wd_drop_suggested(page) -> int:
    ""
    removed = 0
    for _ in range(40):
        pill = page.locator('[data-automation-id^="formField-"] [data-automation-id="selectedItem"], '
                            '[data-automation-id^="formField-"] [data-automation-id*="selectedItem" i]:not([data-automation-id*="List" i])').filter(
            has_text=re.compile(r"\(Suggested\)", re.I)).first
        try:
            if not pill.count():
                break
            before = page.locator('[data-automation-id^="formField-"] :text("(Suggested)")').count()
            x = pill.locator('[data-automation-id*="DELETE" i], [data-automation-id*="remove" i], [aria-label*="delete" i], '
                             '[aria-label*="remove" i], [role="button"]').first
            if x.count():
                x.evaluate("e => e.click()")
            else:
                pill.click(); page.keyboard.press("Delete")
            page.wait_for_timeout(250)
            if page.locator('[data-automation-id^="formField-"] :text("(Suggested)")').count() >= before:
                pill.click(); page.keyboard.press("Backspace"); page.wait_for_timeout(250)
                if page.locator('[data-automation-id^="formField-"] :text("(Suggested)")').count() >= before:
                    _trace("workday suggested skill not removed: " + pill.evaluate("e => e.outerHTML")[:600])
                    break
            removed += 1
        except Exception as e:  # noqa: BLE001
            _trace(f"workday suggested skills: {type(e).__name__}")
            break
    if removed:
        _trace(f"workday: removed {removed} '(Suggested)' skills")
    return removed


def _wd_add_blocks(page, bank) -> list:
    ""
    added = []
    try:
        hist = len(bank.profile.get("work_history") or [])
        eds = 2 if bank.profile.get("education_bachelor") else 1
        for sec, n in (("Work-Experience-section", hist), ("Education-section", eds)):
            info = page.evaluate(WD_BLOCKS_JS, sec)
            if not info or n <= 0:
                continue
            if sec == "Education-section" and info.get("mostRecent"):
                n = 1
            if info["n"] == 0:

                # can appear a moment after the step loads. Wait and look again, and never add when the section's own button
                # already says 'Add Another' (it has blocks).
                page.wait_for_timeout(2500)
                info = page.evaluate(WD_BLOCKS_JS, sec) or info
                g0 = page.query_selector(f'[role=group][aria-labelledby="{sec}"] [data-automation-id="add-button"]')
                if info["n"] or (g0 and re.search(r"(?i)another|weitere|autre|otro|nog een", g0.inner_text() or "")):
                    continue
                g = page.query_selector(f'[role=group][aria-labelledby="{sec}"]')
                for _ in range(n):
                    b = g.query_selector('[data-automation-id="add-button"]') if g else None
                    if not b:
                        break
                    b.evaluate("e => e.click()"); page.wait_for_timeout(900)
                added.append(f"{sec.split('-section')[0]} +{n}")
                continue
            for blk in reversed(info["blocks"]):           # from the last, so the numbering of the others doesn't move

                # read as a school (a certification, a fellowship), so it goes even when it holds text
                extra_ed = sec == "Education-section" and blk["k"] >= eds
                if ((blk["k"] >= n and not blk["filled"]) or extra_ed) and blk["del"]:
                    try:
                        page.locator(f'[data-ja-wddel="{sec}-{blk["k"]}"]').first.evaluate("e => e.click()")
                        page.wait_for_timeout(900)
                        added.append(f"{sec.split('-section')[0]} -{blk['k'] + 1}" + ("" if blk["filled"] else " (empty)"))
                    except Exception:  # noqa: BLE001
                        pass
    except Exception as e:  # noqa: BLE001
        _trace(f"workday blocks: {type(e).__name__}: {e}")


    try:
        hist0 = (bank.profile.get("work_history") or [{}])[0]
        if str(hist0.get("end") or "present").strip().lower() in ("present", "current", "now", "today", ""):
            if page.evaluate("""() => { const c = document.querySelector('input[type=checkbox][id*="currentlyWorkHere" i], input[type=checkbox][name*="currentlyWorkHere" i], '
                                             + 'input[type=checkbox][data-automation-id*="currentlyWorkHere" i]');
                                         if (c && !c.checked) { c.click(); return true; } return false; }"""):
                page.wait_for_timeout(500)
                added.append("ticked 'I currently work here' (job 1)")
    except Exception:  # noqa: BLE001
        pass
    if added:
        _trace("workday blocks: " + ", ".join(added))
    return added


def _wd_lists(page, bank, job, report) -> None:
    for f in page.evaluate(WD_FIELDS_JS):
        if not f["empty"] and f["kind"] == "prompt" and re.match(r"(?i)education block \d+: ", f["label"]) and FIELD_OF_STUDY.search(f["label"]):
            alts = [x.strip() for x in (bank.answer(f["label"], "text", [], job.company, job.title, job.id).text or "").split("|") if x.strip()]
            if alts and not _wd_field_ok(f.get("value") or "", alts):
                _trace(f"workday '{f['label']}': autofill showed {f.get('value')!r}, not his field {alts[0]!r}: chosen again")
                _wd_clear_pills(page, f["sel"])
                f["empty"] = True
        if not f["empty"]:


            if f["kind"] != "dropdown" or not re.match(r"(?i)education block \d+: degree", f["label"]):
                continue
            want = bank.answer(f["label"], "text", [], job.company, job.title, job.id)
            v = (f.get("value") or "").lower()
            if not want.text or (re.search(r"bachelor|b\.?e\b", want.text, re.I) and re.search(r"bachelor|b\.?\s?e\b|undergrad", v)) or \
                    (re.search(r"master|mba", want.text, re.I) and re.search(r"master|mba|post ?grad", v)):
                continue
        if f["kind"] == "date":
            got = _wd_date(page, f, bank, job)
            if got:
                report["filled"].append({"q": f["label"], "a": got, "origin": "rule"})
            elif f["required"]:
                report["unanswered"].append(f["label"])
            continue
        try:
            page.keyboard.press("Escape")             # close whatever list is still open
            page.wait_for_timeout(200)
            if f["kind"] == "dropdown":
                page.click(f["sel"])
            else:
                page.click(f["sel"]); page.focus(f["sel"])
            got = _wd_choose(page, f["kind"], f["label"], bank, job, f["required"], f["sel"])
            if got:
                report["filled"].append({"q": f["label"], "a": got, "origin": "workday-list"})
            else:
                page.keyboard.press("Escape")
                if f["required"]:
                    report["unanswered"].append(f["label"])
        except Exception as e:  # noqa: BLE001
            try:
                page.keyboard.press("Escape")
            except Exception:  # noqa: BLE001
                pass
            if f["required"]:
                report["unanswered"].append(f"{f['label']} ({type(e).__name__})")


# Steps (nav buttons, each 'complete' / 'incomplete' / 'disabled'): Resume, Basic details, Education, Job-specific questions,
# Work eligibility, Acknowledgement, Voluntary EEO, (military status), Review & submit. Resume/Basic/Education/EEO are kept on


ATOZ_QUESTIONS_JS = r"""
() => {
  const out = [];
  const main = document.querySelector('main') || document.body;
  document.querySelectorAll('[data-ja-az]').forEach(e => e.removeAttribute('data-ja-az'));
  let n = 0;
  main.querySelectorAll('fieldset').forEach(fs => {
    const radios = [...fs.querySelectorAll(':scope input[type=radio]')];
    if (radios.length < 2) return;
    if (radios.some(r => r.closest('fieldset') !== fs)) return;
    const lg = fs.querySelector('legend');
    const q = lg ? lg.innerText.replace(/\s+/g, ' ').trim() : '';
    const opts = radios.map(r => { const l = r.closest('label'); r.setAttribute('data-ja-az', 'r' + n + '_' + radios.indexOf(r));
                                   return l ? l.innerText.replace(/\s+/g, ' ').trim() : (r.value || ''); });
    const vis = fs.getBoundingClientRect().height > 0;
    if (vis) out.push({kind: 'radio', id: n, q, opts, required: /\*/.test(q), done: radios.some(r => r.checked)});
    n++;
  });
  main.querySelectorAll('button[aria-haspopup=listbox]').forEach(b => {
    if (b.closest('header, nav')) return;
    const ids = (b.getAttribute('aria-labelledby') || '').split(/\s+/);
    const lab = ids.map(i => document.getElementById(i)).find(e => e && e !== b);
    const q = lab ? lab.innerText.replace(/\s+/g, ' ').trim() : '';
    const menu = document.getElementById((b.id || '').replace(/-toggle-button$/, '-menu'));
    b.setAttribute('data-ja-az', 'd' + n);
    const v = (b.innerText || '').trim();
    out.push({kind: 'dropdown', id: n, q, menu: menu ? menu.id : '', required: /\*/.test(q), done: !!v && !/^select an option$/i.test(v), value: v});
    n++;
  });
  main.querySelectorAll('input[type=text], input:not([type]), textarea').forEach(t => {
    if (t.closest('header, nav') || t.getBoundingClientRect().width === 0) return;
    const lab = t.id && document.querySelector('label[for="' + CSS.escape(t.id) + '"]');
    const q = lab ? lab.innerText.replace(/\s+/g, ' ').trim() : (t.getAttribute('aria-label') || t.placeholder || '');
    if (/date|yyyy|mm\/|calendar/i.test(q + ' ' + (t.placeholder || ''))) return;
    t.setAttribute('data-ja-az', 't' + n);
    out.push({kind: 'text', id: n, q, required: /\*/.test(q) || t.required, done: !!(t.value || '').trim()});
    n++;
  });
  return out;
}
"""

ATOZ_STEPS_JS = r"""
() => [...(document.querySelector('main') || document.body).querySelectorAll('button')]
        .map((b, i) => { b.setAttribute('data-ja-azstep', String(i));
                         const raw = (b.innerText || '').replace(/\s+/g, ' ').trim();
                         const m = raw.match(/^(.*?)\s+(complete|incomplete|disabled|in progress|not started)$/i);
                         return {i, name: m ? m[1] : raw, status: m ? m[2].toLowerCase() : '', disabled: b.disabled}; })
        .filter(s => /complete|incomplete|disabled|in progress|not started/.test(s.status) || /review/i.test(s.name))
"""


def _atoz_fill(page, bank, job, rep) -> list:
    """Answer the open questions of the current A to Z step. Returns the required ones left open."""
    open_req = []
    for f in page.evaluate(ATOZ_QUESTIONS_JS):
        if f["done"] or not f["q"]:
            continue
        q = re.sub(r"\s*\*\s*$", "", f["q"]).strip()
        try:
            if f["kind"] == "radio":
                bank.field_required = f["required"]
                a = bank.answer(q, "radio", f["opts"], job.company, job.title, job.id)
                i = None if a.origin == "pending" or not a.text else \
                    (f["opts"].index(a.text) if a.text in f["opts"] else _best_option(f["opts"], *[x for x in a.text.split("|") if x.strip()]))
                if i is None:
                    if f["required"]:
                        open_req.append(q)
                    continue
                page.locator(f'[data-ja-az="r{f["id"]}_{i}"]').first.evaluate("e => (e.closest('label') || e).click()")
                rep["filled"].append({"q": q, "a": f["opts"][i], "origin": a.origin, "conf": a.confidence})
            elif f["kind"] == "dropdown":
                page.locator(f'[data-ja-az="d{f["id"]}"]').first.click()
                page.wait_for_timeout(600)
                opts = page.evaluate("(m) => { const u = document.getElementById(m); return u ? [...u.querySelectorAll('li')].map(l => l.innerText.trim()) : []; }", f["menu"])
                bank.field_required = f["required"]
                a = bank.answer(q, "select", opts, job.company, job.title, job.id)
                i = None if a.origin == "pending" or not a.text or not opts else \
                    (opts.index(a.text) if a.text in opts else _best_option(opts, *[x for x in a.text.split("|") if x.strip()]))
                if i is None:
                    page.keyboard.press("Escape")
                    if f["required"]:
                        open_req.append(q)
                    continue
                page.locator(f'#{f["menu"]} li').nth(i).click()
                page.wait_for_timeout(400)
                rep["filled"].append({"q": q, "a": opts[i], "origin": a.origin, "conf": a.confidence})
            else:
                bank.field_required = f["required"]
                a = bank.answer(q, "text", [], job.company, job.title, job.id)
                if a.origin == "pending" or not a.text:
                    if f["required"]:
                        open_req.append(q)
                    continue
                page.fill(f'[data-ja-az="t{f["id"]}"]', a.text.split("|")[0] if len(a.text) < 200 else a.text)
                rep["filled"].append({"q": q, "a": a.text[:2000], "origin": a.origin, "conf": a.confidence})
        except Exception as e:  # noqa: BLE001
            if f["required"]:
                open_req.append(f"{q} ({type(e).__name__})")
    return open_req


ATOZ_LOGIN_RE = re.compile(r"atoz-login\.amazon\.work|idprism-auth\.amazon\.com|/ap/signin|signin\.amazon", re.I)


def _atoz_ready(page, pkg, job, apply_url: str) -> str:
    ""
    for attempt in range(2):
        for _ in range(20):                                      # up to ~30 s for 'Loading job application...'
            try:
                if page.evaluate(ATOZ_STEPS_JS):
                    return "ok"
            except Exception:  # noqa: BLE001
                pass
            if ATOZ_LOGIN_RE.search(page.url or "") or page.query_selector("input[type=password]"):
                break
            page.wait_for_timeout(1500)
        else:
            return "the A to Z application page did not load (still 'Loading job application...')"
        if attempt:
            break
        from .auth import Mailbox, Vault, ensure_logged_in
        _trace("A to Z asked to sign in again")
        ok, why = ensure_logged_in(page, apply_url, Vault(), Mailbox(), has_visible_captcha, shots=pkg)
        if not ok:
            return f"A to Z sign-in did not complete ({why})"
        try:
            page.goto(apply_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
        except Exception:  # noqa: BLE001
            pass
    return "A to Z kept asking to sign in"


def _apply_atoz(page, bank, job, resume_path, pkg, mode, auto_ok, full, handoff, result) -> dict:
    """Amazon A to Z wizard: answer each incomplete step, press Continue, then Review & submit (see ATOZ_* above)."""
    rep = {"filled": [], "unanswered": [], "low_conf": [], "uploaded": True}
    bank.job_location, bank.job_title = getattr(job, "location", "") or "", getattr(job, "title", "") or ""
    bank.job_source = getattr(job, "source", "") or ""


    bank.job_country = getattr(job, "country", "") or ""
    bank.job_desc, bank.job_id = getattr(job, "description", "") or "", getattr(job, "id", "")
    apply_url = page.url
    ready = _atoz_ready(page, pkg, job, apply_url)
    if ready != "ok":
        (pkg / "form.html").write_text(page.content()[:3_000_000], encoding="utf-8")
        result.update(state="queued", detail=f"Amazon: {ready}")
        _shot(page, str(pkg / "page.png"))
        return result
    tries = {}
    for _ in range(14):
        steps = page.evaluate(ATOZ_STEPS_JS)
        if not steps:
            if _atoz_ready(page, pkg, job, apply_url) != "ok":
                rep["unanswered"].append("Amazon A to Z wizard did not come back (signed out?)")
                break
            steps = page.evaluate(ATOZ_STEPS_JS)
            if not steps:
                break
        todo = [s for s in steps if s["status"] == "incomplete" and not re.search(r"review", s["name"], re.I)]
        if not todo:
            break
        s = todo[0]
        tries[s["name"]] = tries.get(s["name"], 0) + 1
        if tries[s["name"]] > 2:
            rep["unanswered"].append(f"step '{s['name']}' stays incomplete")
            break
        page.locator(f'[data-ja-azstep="{s["i"]}"]').first.click()
        page.wait_for_timeout(2000)
        _trace(f"A to Z step '{s['name']}': filling")
        if s["name"].lower().startswith("resume") and page.query_selector("input[type=file]"):
            _upload(page, "input[type=file]", resume_path)
            rep["filled"].append({"q": "Resume", "a": Path(resume_path).name, "origin": "resume"})
            page.wait_for_timeout(2500)
        open_req = _atoz_fill(page, bank, job, rep)
        if open_req:
            rep["unanswered"] += open_req
            break

        # shows 'Saving...' instead of 'Continue' for a while; wait for it rather than giving the step up
        for _w in range(20):
            if not page.locator("main button").filter(has_text=re.compile(r"^\s*saving", re.I)).count():
                break
            page.wait_for_timeout(1000)
        btn = page.locator("main button:has-text('Continue'), main button:has-text('Save and continue')").first
        if btn.count():
            btn.click()
            page.wait_for_timeout(3000)
            for _w in range(10):
                if not page.locator("main button").filter(has_text=re.compile(r"^\s*saving", re.I)).count():
                    break
                page.wait_for_timeout(1000)
    _shot(page, str(pkg / "filled.png"), full_page=True)
    (pkg / "answers.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    (pkg / "link.txt").write_text(page.url + "\n", encoding="utf-8")
    if handoff:
        return _handoff(page, pkg, rep, result, bank, job)
    if rep["unanswered"]:
        result.update(detail=f"Amazon: {len(rep['unanswered'])} required questions unanswered ({'; '.join(rep['unanswered'][:3])[:200]})")
        return result
    if has_visible_captcha(page):
        result.update(state="blocked", detail="Amazon form filled; a 'verify you are human' check is shown: finish it with `python -m jobagent.cli finish`")
        return result
    rv = next((s for s in page.evaluate(ATOZ_STEPS_JS) if re.search(r"review", s["name"], re.I)), None)
    if rv and not rv["disabled"]:
        page.locator(f'[data-ja-azstep="{rv["i"]}"]').first.click()
        page.wait_for_timeout(2500)
    if not (auto_ok and mode == "live" and (full or not rep["low_conf"])):
        result.update(detail="Amazon form filled to the Review step (dry-run or low-confidence answers): not submitted")
        return result
    btn = page.locator("main button").filter(has_text=re.compile(r"^\s*submit( (my )?application)?\s*$", re.I)).first
    if not btn.count():
        (pkg / "form.html").write_text(page.content()[:3_000_000], encoding="utf-8")
        result.update(detail="Amazon: all steps answered but no Submit button found on Review: finish it with `python -m jobagent.cli finish`")
        return result
    from .guard import problems as _untrue
    untrue = _untrue(rep["filled"], getattr(bank, "job_country", "") or job.country or "")
    if untrue:
        rep["untrue"] = untrue
        (pkg / "answers.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
        result.update(state="queued", detail="NOT submitted: an answer would be untrue: " + " | ".join(untrue[:3]))
        return result
    page.wait_for_timeout(random.randint(2000, 4000))
    btn.click()
    page.wait_for_timeout(5000)
    body = page.inner_text("body")
    if re.search(r"application (has been |was )?(successfully )?submitted|thank you for (applying|your application)|you.ve applied|we.ve received your application", body, re.I):
        result.update(state="submitted", detail="Amazon: submitted; confirmation shown")
    else:
        (pkg / "form.html").write_text(page.content()[:3_000_000], encoding="utf-8")
        result.update(state="unconfirmed", detail="Amazon: clicked Submit but no confirmation seen: verify in A to Z 'My applications'")
    _shot(page, str(pkg / "after_submit.png"))
    return result

WD_ACCOUNT_RE = re.compile(r"create account|sign in|anmelden|konto erstellen|cr[ée]er un compte|se connecter|iniciar sesi|crear cuenta", re.I)


def _wd_click(page, aid: str, label: str) -> bool:
    ""
    not_header = ":not(header *):not([data-automation-id*='utility' i] *):not([data-automation-id*='navigation' i] *)"
    btn = page.locator(f'[data-automation-id="{aid}"]').first
    tries = [btn.locator('xpath=..').locator('[data-automation-id="click_filter"]').first, btn,
             page.locator(f'[data-automation-id="click_filter"][aria-label*="{label}" i]{not_header}').first,
             page.locator(f'button:has-text("{label}"){not_header}').first]
    for loc in tries:
        try:
            if loc.count() and loc.is_visible():
                loc.click(timeout=5000)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _wd_account(page, job) -> tuple[bool, str]:
    ""
    import os
    from datetime import datetime, timezone
    from .auth import Mailbox, Vault, site_key
    site = site_key(page.url)
    vault, mb = Vault(), Mailbox()
    addr = os.getenv("JOBAGENT_EMAIL") or ""
    rec = vault.get(site) or vault.create(site, addr)
    if not rec.get("email"):
        return False, "no JOBAGENT_EMAIL for the Workday account"
    since = datetime.now(timezone.utc)

    shot_n = [0]

    def shot(name: str) -> None:
        ""
        shot_n[0] += 1
        try:
            d = Path("queue") / job.id
            d.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(d / f"wd_account_{shot_n[0]}_{name}.png"))
            with open(d / "wd_account.txt", "a", encoding="utf-8") as fh:
                fh.write(f"{shot_n[0]} {name}: {page.url}\n{page.inner_text('body')[:600]}\n---\n")
        except Exception:  # noqa: BLE001
            pass
        _trace(f"Workday account: {name}")

    def put(aid, val):
        loc = page.locator(f'[data-automation-id="{aid}"]').first
        if loc.count():
            loc.fill(val)
            return True
        return False

    def email_option() -> None:


        # the Google/email choice, so nothing was typed and Sign In never happened. Now: normal click, Workday's click
        # overlay, forced click, then a click in the page itself, until the email box shows.
        def email_box() -> bool:
            try:
                return page.locator('[data-automation-id="email"], input[type="email"]').first.is_visible()
            except Exception:  # noqa: BLE001
                return False
        sel = ('[data-automation-id="SignInWithEmailButton"], button:has-text("Sign in with email"), '
               '[role="button"]:has-text("Sign in with email")')
        if email_box() or not page.locator(sel).count():
            return
        b = page.locator(sel).first
        tries = [lambda: b.click(timeout=4000),
                 lambda: b.locator('xpath=..').locator('[data-automation-id="click_filter"]').first.click(timeout=4000),
                 lambda: b.click(force=True, timeout=4000),
                 lambda: b.evaluate("e => e.click()")]
        for t in tries:
            try:
                t()
            except Exception:  # noqa: BLE001
                pass
            for _ in range(6):
                if email_box():
                    return
                page.wait_for_timeout(500)

    def submit_sign_in() -> None:

        # (same label, earlier on the page), which opened the Google/email choice again. Press the form's own button
        # (its click layer, then the button), else Enter in the password box.
        btn = page.locator('[data-automation-id="signInSubmitButton"]').first
        for t in (lambda: btn.locator('xpath=..').locator('[data-automation-id="click_filter"]').first.click(timeout=4000),
                  lambda: btn.click(timeout=4000), lambda: btn.click(force=True, timeout=4000)):
            try:
                if not btn.count():
                    break
                t()
                return
            except Exception:  # noqa: BLE001
                continue
        try:
            page.locator('[data-automation-id="password"]').first.press("Enter")
        except Exception:  # noqa: BLE001
            pass

    def on_sign_in_form() -> bool:
        return bool(page.locator('[data-automation-id="signInSubmitButton"], [data-automation-id="click_filter"][aria-label*="Sign In" i]').count()) \
            and not page.locator('[data-automation-id="verifyPassword"]').count()

    def sign_in() -> None:
        email_option()


        # checked now and the link is pressed again (normal click, then an in-page click) until the Sign In form shows.
        for k in range(3):
            if on_sign_in_form():
                break
            if k == 0:
                _wd_click(page, "signInLink", "Sign In")
            else:
                try:
                    page.locator('[data-automation-id="signInLink"]').first.evaluate("e => e.click()")
                except Exception:  # noqa: BLE001
                    pass
            page.wait_for_timeout(2000)
            email_option()
        put("email", rec["email"]); put("password", rec["password"])
        shot("sign_in_filled")
        submit_sign_in(); page.wait_for_timeout(4000)
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        if _wd_ack_dialog(page):
            shot("acknowledged")
        shot("after_sign_in")

    def refused() -> bool:
        return bool(re.search(r"(wrong|incorrect|invalid) (email|password|credentials)|sign in failed|email address or password",
                              page.inner_text("body"), re.I))

    def reset_password() -> bool:
        ""
        if not mb.configured:
            return False
        new_pw = os.getenv("JOBAGENT_WORKDAY_PASSWORD") or os.getenv("JOBAGENT_PASSWORD") or rec["password"]
        t0 = datetime.now(timezone.utc)
        cur = page.url
        email_option()
        if not _wd_click(page, "forgotPasswordLink", "Forgot your password?"):
            return False
        page.wait_for_timeout(2000)
        put("email", rec["email"])
        _wd_click(page, "resetPasswordButton", "Reset Password"); page.wait_for_timeout(3000)
        got = mb.wait_for(t0, sender_hint="workday", timeout=180, prefer=getattr(job, "company", ""))
        if not got or not got.get("link"):
            return False
        page.goto(got["link"], wait_until="domcontentloaded", timeout=45000); page.wait_for_timeout(3500)
        boxes = page.locator('input[type="password"]')
        if not boxes.count():
            return False
        for i in range(boxes.count()):
            boxes.nth(i).fill(new_pw)
        btn = page.locator('button').filter(has_text=re.compile(r"reset|submit|save|change|update|continue|confirm", re.I)).first
        if btn.count():
            btn.click()
        else:
            page.keyboard.press("Enter")
        page.wait_for_timeout(3500)
        vault.mark(site, password=new_pw, existed=True)
        rec["password"] = new_pw
        page.goto(cur, wait_until="domcontentloaded", timeout=45000); page.wait_for_timeout(3500)
        sign_in()
        return not refused()

    def create() -> tuple[bool, str] | None:
        if not page.locator('[data-automation-id="verifyPassword"]').count():
            _wd_click(page, "createAccountLink", "Create Account"); page.wait_for_timeout(2000)
        put("email", rec["email"]); put("password", rec["password"]); put("verifyPassword", rec["password"])
        cb = page.locator('[data-automation-id="createAccountCheckbox"]').first
        if cb.count():
            try:
                cb.check(timeout=3000)
            except Exception:  # noqa: BLE001
                cb.click()
        _wd_click(page, "createAccountSubmitButton", "Create Account"); page.wait_for_timeout(4500)
        body = page.inner_text("body")
        if re.search(r"already (in use|exists|registered)|existing account|email address is in use", body, re.I):
            vault.mark(site, existed=True)
            sign_in()
        elif re.search(r"verif|confirm your (email|account)|check your (email|inbox)", body, re.I) and mb.configured:
            got = mb.wait_for(since, sender_hint="workday", timeout=180, prefer=getattr(job, "company", ""))
            if got and got.get("link"):
                cur = page.url
                page.goto(got["link"], wait_until="domcontentloaded", timeout=45000); page.wait_for_timeout(3000)
                vault.mark(site, verified=True)
                page.goto(cur, wait_until="domcontentloaded", timeout=45000); page.wait_for_timeout(3000)
                sign_in()
            else:
                return False, "Workday sent a verification email that did not arrive in time"
        else:
            vault.mark(site, verified=True)
        return None

    shot("start")
    email_option()
    if rec.get("verified") or rec.get("existed"):
        sign_in()
    else:
        r_ = create()
        if r_:
            return r_


    try:
        if re.search(r"verify your account before you sign in|account may need verification", page.inner_text("body"), re.I) and mb.configured:
            shot("unverified")
            t0 = datetime.now(timezone.utc)
            lk = page.get_by_text(re.compile(r"resend (account )?verification", re.I)).first
            if lk.count():
                lk.evaluate("e => e.click()"); page.wait_for_timeout(2500)
                got = mb.wait_for(t0, sender_hint="workday", timeout=180, prefer=getattr(job, "company", ""))
                if got and got.get("link"):
                    cur = page.url
                    page.goto(got["link"], wait_until="domcontentloaded", timeout=45000); page.wait_for_timeout(3000)
                    vault.mark(site, verified=True)
                    page.goto(cur, wait_until="domcontentloaded", timeout=45000); page.wait_for_timeout(3000)
                    email_option()
                    sign_in()
                else:
                    shot("gave_up")
                    return False, "Workday account not verified: the verification email did not arrive in time"
    except Exception as e:  # noqa: BLE001
        _trace(f"Workday account verification: {type(e).__name__}")

    def recover() -> None:

        from .auth import env_password_for
        for pw in dict.fromkeys(x for x in (env_password_for(site), os.getenv("JOBAGENT_WORKDAY_PASSWORD"), os.getenv("JOBAGENT_PASSWORD"))
                                if x and x != rec["password"]):
            rec["password"] = pw
            sign_in()
            if not refused():
                vault.mark(site, password=pw, existed=True)
                break
        if refused():
            reset_password()

    if refused() and not has_visible_captcha(page):
        recover()
    body = page.inner_text("body")
    if has_visible_captcha(page):
        return False, "CAPTCHA on the Workday sign-in"
    if re.search(r"(wrong|incorrect|invalid) (email|password|credentials)|sign in failed|account (is )?locked", body, re.I):
        return False, "Workday sign-in refused every password and the reset email did not complete"
    if not WD_ACCOUNT_RE.search(_wd_step_name(page)):
        page.wait_for_timeout(2500)
    if WD_ACCOUNT_RE.search(_wd_step_name(page)) or _wd_visible(page, '[data-automation-id="password"]'):
        shot("still_on_account_step")

        if _wd_visible(page, '[data-automation-id="SignInWithEmailButton"]') or _wd_visible(page, '[data-automation-id="signInSubmitButton"]'):
            sign_in()
            page.wait_for_timeout(3000)
            if refused() and not has_visible_captcha(page):


                recover()


        if (WD_ACCOUNT_RE.search(_wd_step_name(page)) or _wd_visible(page, '[data-automation-id="password"]')) and not refused() \
                and not has_visible_captcha(page):
            if not _wd_visible(page, '[data-automation-id="verifyPassword"]'):
                _wd_click(page, "createAccountLink", "Create Account"); page.wait_for_timeout(2000)
            if _wd_visible(page, '[data-automation-id="verifyPassword"]'):
                shot("create_account_instead")
                r_ = create()
                if r_:
                    return r_
                page.wait_for_timeout(2500)
        if WD_ACCOUNT_RE.search(_wd_step_name(page)) or _wd_visible(page, '[data-automation-id="password"]'):
            shot("gave_up")
            return False, "Workday account step did not complete"
    vault.mark(site, last_ok=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return True, "signed in"


def _wd_ack_dialog(page) -> bool:
    ""
    try:
        dlg = page.locator('[role="dialog"], [data-automation-id*="popUp" i], [data-automation-id*="modal" i]').filter(
            has_text=re.compile(r"acknowledg|privacy (statement|notice|policy)|terms (and|&) conditions|consent", re.I)).first
        if not dlg.count() or not dlg.is_visible():
            return False
        boxes = dlg.locator('input[type="checkbox"]')
        for i in range(boxes.count()):
            b = boxes.nth(i)
            lab = (b.evaluate("e => (e.closest('label') || e.parentElement || {}).innerText || ''") or "")
            if MARKETING_BOX.search(lab):
                continue
            try:
                if not b.is_checked():
                    b.check(timeout=3000)
            except Exception:  # noqa: BLE001
                try:
                    b.click(force=True, timeout=3000)
                except Exception:  # noqa: BLE001
                    pass
        btn = dlg.locator('button').filter(has_text=re.compile(r"^\s*(i )?(accept|agree|acknowledge|understand|continue|ok|okay|confirm|submit|done)\b", re.I)).first
        if btn.count():
            btn.click(timeout=5000)
            page.wait_for_timeout(2500)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _wd_step_name(page) -> str:
    try:
        return (page.inner_text('[data-automation-id="progressBarActiveStep"]') or "").replace("\n", " ")
    except Exception:  # noqa: BLE001
        return ""


def _wd_errors(page) -> list[str]:
    try:

        errs = [t.strip()[:160] for t in page.locator('[data-automation-id="errorMessage"], [data-automation-id="errorBanner"], '
                                                      '[data-automation-id*="errorWidget" i], [data-automation-id*="errorSummary" i]').all_inner_texts() if t.strip()]
        if not errs:

            body = page.inner_text("body")
            if re.search(r"Errors? Found", body):
                errs = list(dict.fromkeys(m.group(1).strip()[:160] for m in re.finditer(r"Error\s*[-\u2010-\u2014:]\s*([^\n]+)", body.replace("\u00a0", " "))
                                          if not re.match(r"(?i)\s*the field ", m.group(1))))
        return errs
    except Exception:  # noqa: BLE001
        return []


def _apply_workday(page, bank, job, resume_path, pkg, mode, auto_ok, full, handoff, result) -> dict:
    """Workday wizard: Apply -> (Autofill with Resume | Apply Manually) -> account if the site insists -> steps -> Submit."""
    bank.job_country = getattr(job, "country", "") or ""
    bank.job_desc, bank.job_id = getattr(job, "description", "") or "", getattr(job, "id", "")
    bank.job_location, bank.job_title = getattr(job, "location", "") or "", getattr(job, "title", "") or ""
    bank.job_source = getattr(job, "source", "") or ""
    try:
        body_ = page.inner_text("body")[:3000]
    except Exception:  # noqa: BLE001
        body_ = ""
    if re.search(r"page you are looking for (doesn.t|does not) exist|job (posting )?(is )?no longer available|no longer accepting applications", body_, re.I):
        result.update(state="closed", detail="posting closed (Workday: page doesn't exist)")
        return result

    for sel in ('[data-automation-id="adventureButton"]', 'a[data-automation-id="adventureButton"]', '[data-automation-id="continueButton"]'):
        if page.query_selector(sel):
            page.click(sel); page.wait_for_timeout(2500); break
    auto = page.query_selector('[data-automation-id="autofillWithResume"]')
    manual = page.query_selector('[data-automation-id="applyManually"]')
    if auto:
        auto.click(); page.wait_for_timeout(3000)
    elif manual:
        manual.click(); page.wait_for_timeout(3000)
    # many companies put 'Create Account / Sign In' first (as step 1 of the wizard, or as its own page)
    page.wait_for_timeout(1500)
    if WD_ACCOUNT_RE.search(_wd_step_name(page)) or page.locator('[data-automation-id="createAccountLink"], [data-automation-id="signInLink"], '
                                                                   '[data-automation-id="password"], [data-automation-id="verifyPassword"], '
                                                                   '[data-automation-id="SignInWithEmailButton"]').count():
        ok, why = _wd_account(page, job)
        if not ok:
            result.update(state="blocked" if "CAPTCHA" in why else "queued", detail=f"Workday account step: {why}")
            _shot(page, str(pkg / "page.png"))
            return result
        page.wait_for_timeout(2500)
    rep = {"filled": [], "unanswered": [], "low_conf": [], "uploaded": False}
    if auto:                                           # the autofill page: upload the resume, then continue to the form
        fi = page.query_selector('input[type=file]')
        if fi:
            _upload(page, 'input[type=file] >> nth=0', resume_path)
            rep["uploaded"] = True
            rep["filled"].append({"q": "Autofill with Resume", "a": Path(resume_path).name, "origin": "autofill"})
            page.wait_for_timeout(4000)
            nxt = page.query_selector('[data-automation-id="pageFooterNextButton"], [data-automation-id="bottom-navigation-next-button"]')
            if nxt:
                nxt.click(); page.wait_for_timeout(3500)
    bank.ai_allowed = True
    bank.start_form()
    seen_steps = []
    acct_retry = [0]
    for _ in range(10):
        step = _wd_step_name(page)

        # content loads after its progress bar; wait for its name or its Next button (up to 20 s)
        for _w in range(10):
            if re.search(r"step \d+ of \d+\s+\S", step) or page.query_selector(
                    '[data-automation-id="pageFooterNextButton"], [data-automation-id="bottom-navigation-next-button"]'):
                break
            page.wait_for_timeout(2000)
            step = _wd_step_name(page)
        if (WD_ACCOUNT_RE.search(step) or _wd_visible(page, '[data-automation-id="password"]')) and acct_retry[0] < 1:
            acct_retry[0] += 1                        # the sign-in form came back (session ended, or an unverified account)
            ok, why = _wd_account(page, job)
            if not ok:
                rep["unanswered"].append(why)
                break
            page.wait_for_timeout(2000)
            step = _wd_step_name(page)
        seen_steps.append(step)
        _trace(f"Workday step '{step}': filling")
        _wd_add_blocks(page, bank)
        _wd_drop_suggested(page)
        r = fill_form(page, bank, job, resume_path)
        rep["uploaded"] = rep["uploaded"] or r["uploaded"]
        _wd_lists(page, bank, job, r)

        # the record nor the pre-submit truth check saw them; they are copied after the lists are answered now
        rep["filled"] += r["filled"]
        _wd_add_blocks(page, bank)
        if r["unanswered"]:
            bank.final_pass = True
            r2 = _second_pass(page, bank, job, resume_path, {"filled": [], "unanswered": r["unanswered"], "low_conf": [], "uploaded": rep["uploaded"]}, force=True)
            bank.final_pass = False
            _wd_lists(page, bank, job, r2)
            rep["filled"] += r2["filled"]
            r["unanswered"] = r2["unanswered"]
        rep["low_conf"] += r["low_conf"]
        r["unanswered"] = _wd_still_open(page, r["unanswered"])
        try:
            _present = {re.sub(r"[\s*]+", " ", f["label"]).strip().lower() for f in page.evaluate(WD_FIELDS_JS)}
            r["unanswered"] = [u for u in r["unanswered"] if not re.match(r"(?i)\s*(education|employment) block \d+:", u)
                               or re.sub(r"[\s*]+", " ", re.sub(r"\s*\(\w+Error\)$", "", u)).strip().lower() in _present]
        except Exception:  # noqa: BLE001
            pass
        empty = _wd_still_open(page, _required_empty(page) + [f["label"] for f in page.evaluate(WD_FIELDS_JS) if f["empty"] and f["required"]])
        if r["unanswered"] or empty:
            rep["unanswered"] += list(dict.fromkeys(r["unanswered"] + empty))
            break
        btn = page.query_selector('[data-automation-id="pageFooterNextButton"], [data-automation-id="bottom-navigation-next-button"]')
        if not btn:
            rep["unanswered"].append(f"no Next/Submit button on step '{step}'")
            break
        is_submit = bool(re.search(r"submit|absenden|soumettre|enviar|indienen", btn.inner_text() or "", re.I))
        if is_submit:
            break
        btn.click(); page.wait_for_timeout(3500)
        errs = _wd_errors(page)
        if _wd_step_name(page) == step and (any(re.search(r"phone", e, re.I) for e in errs) or re.search(r"Error - Phone Number", page.inner_text("body"))):


            ph = page.evaluate("""() => { for (const c of document.querySelectorAll('[data-automation-id^="formField-"]')) {
                const l = c.querySelector('label'); const i = c.querySelector('input[type=text], input[type=tel], input:not([type])');
                if (l && i && /phone number|telefon|t[ée]l[ée]phone|mobile/i.test(l.innerText) && !/code|extension|type/i.test(l.innerText)) {
                  i.setAttribute('data-ja-wdph', '1'); return true; } } return false; }""")
            if ph:
                a_ = bank.answer("Phone Number", "text", [], job.company, job.title, job.id)
                got = _fill_phone(page, '[data-ja-wdph="1"]', a_.text or "")
                rep["filled"].append({"q": "Phone Number (refilled)", "a": got, "origin": "rule"})
                page.wait_for_timeout(500)
                btn = page.query_selector('[data-automation-id="pageFooterNextButton"], [data-automation-id="bottom-navigation-next-button"]')
                if btn:
                    btn.click(); page.wait_for_timeout(3500)
                errs = _wd_errors(page)
        if errs:
            rep["unanswered"] += [f"Workday: {e}" for e in errs]
            try:
                shown = page.evaluate(WD_SHOWN_JS)
                for e in errs:
                    k = re.sub(r"[\s*]+", " ", e.split(":")[0]).strip().lower()
                    for key, v in shown.items():
                        if key.endswith(k):
                            _trace(f"Workday error field '{e[:60]}': {v.get('html', '')[:700]}")
                            break
            except Exception:  # noqa: BLE001
                pass
            break
        if _wd_step_name(page) == step and len(seen_steps) > 2 and seen_steps[-2] == step:
            rep["unanswered"].append(f"stuck on step '{step}'")
            try:
                (pkg / "form.html").write_text(page.content()[:3_000_000], encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
            break
    _shot(page, str(pkg / "filled.png"), full_page=True)
    (pkg / "answers.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    (pkg / "link.txt").write_text(page.url + "\n", encoding="utf-8")
    if handoff:
        return _handoff(page, pkg, rep, result, bank, job)
    if rep["unanswered"]:
        result.update(detail=f"Workday: {len(rep['unanswered'])} required questions unanswered ({'; '.join(rep['unanswered'][:3])[:200]})")
        return result
    if has_visible_captcha(page):
        result.update(state="blocked", detail="Workday form filled; a 'verify you are human' check is shown: finish it with `python -m jobagent.cli finish`")
        return result
    if not (auto_ok and mode == "live" and (full or not rep["low_conf"])):
        result.update(detail="Workday form filled to the Review step (dry-run or low-confidence answers): not submitted")
        return result
    btn = page.query_selector('[data-automation-id="pageFooterNextButton"], [data-automation-id="bottom-navigation-next-button"]')
    if not btn:
        result.update(detail="Workday: reached the end but found no Submit button: finish it with `python -m jobagent.cli finish`")
        return result
    try:
        if re.search(r"\(Suggested\)", page.inner_text("body")) and not _wd_drop_suggested(page) and re.search(r"\(Suggested\)", page.inner_text("body")):
            result.update(state="queued", detail="NOT submitted: Workday's '(Suggested)' skills (guessed from the resume) could not be removed")
            return result
    except Exception:  # noqa: BLE001
        pass
    from .guard import problems as _untrue
    untrue = _untrue(rep["filled"], getattr(bank, "job_country", "") or job.country or "")
    if untrue:                                      # last check before Submit (Workday)
        rep["untrue"] = untrue
        (pkg / "answers.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
        result.update(state="queued", detail="NOT submitted: an answer would be untrue: " + " | ".join(untrue[:3]))
        return result
    page.wait_for_timeout(random.randint(2500, 5000))
    _click_submit(page, btn)
    state, detail = _after_submit(page, btn, pkg)


    # loaded', so a submitted application was logged as failed and would have been sent again. Workday's own confirmation wins.
    try:
        body_after = page.inner_text("body")
    except Exception:  # noqa: BLE001
        body_after = ""
    if state != "submitted" and re.search(r"application (has )?(been )?(successfully )?(been )?submitted|thank you for applying|successfully (been )?submitted|"
                                          r"congratulations!?\s+your application", body_after, re.I):
        state, detail = "submitted", "submitted; Workday confirmation shown"
    elif state != "submitted" and re.search(r"page is loaded", detail or "", re.I):
        state, detail = "unconfirmed", "Submit pressed and Workday left the form (no error shown): check your inbox"   # never re-sent
    result.update(state=state, detail="Workday: " + detail)
    _shot(page, str(pkg / "after_submit.png"))
    return result
