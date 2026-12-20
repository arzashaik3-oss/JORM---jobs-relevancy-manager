""

VISIBLE_CAPTCHA_JS = """
() => {
  const sel = ["iframe[src*='recaptcha/api2/anchor']", "iframe[src*='recaptcha/enterprise/anchor']",
               "iframe[src*='recaptcha/api2/bframe']", "iframe[src*='recaptcha/enterprise/bframe']",
               "iframe[src*='hcaptcha.com']", "iframe[src*='challenges.cloudflare.com']"];
  const shown = el => {
    for (let n = el; n && n !== document.body; n = n.parentElement) {
      const cs = getComputedStyle(n);
      if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return false;
    }
    const r = el.getBoundingClientRect();
    return r.width >= 150 && r.height >= 40 && r.bottom > 0 && r.right > 0;
  };
  // Cloudflare Turnstile draws its 'Verify you are human' box inside a shadow root, out of reach of querySelector:
  // an unsolved Turnstile token field, or a turnstile container on the page, means a person has to tick it.
  const tok = document.querySelector("input[name='cf-turnstile-response']");
  if (tok && !tok.value) { const host = tok.closest('div') || tok.parentElement; if (!host || shown(host) || host.getBoundingClientRect().height >= 40) return true; }
  for (const c of document.querySelectorAll('.cf-turnstile, [class*=turnstile i], div[data-sitekey]')) {
    if (shown(c) && !(c.querySelector("input[name='cf-turnstile-response']") || {}).value) return true;
  }
  for (const h of document.querySelectorAll('*')) {
    if (!h.shadowRoot) continue;
    for (const s of sel) for (const el of h.shadowRoot.querySelectorAll(s)) if (shown(el)) return true;
  }


  const bt = (document.body && document.body.innerText || '').slice(0, 4000);
  if (/we detected unusual activity|slide right to (secure|verify|complete)|press (and|&) hold|verify you are (a )?human|are you a robot/i.test(bt)) return true;
  for (const s of sel) for (const el of document.querySelectorAll(s)) {
    if (el.closest('.grecaptcha-badge')) continue;                 // invisible badge
    if (/bframe/.test(el.src)) { const r = el.getBoundingClientRect(); if (r.height < 150) continue; }   // challenge popup only when expanded
    if (shown(el)) return true;
  }
  return false;
}
"""


def has_visible_captcha(page) -> bool:
    try:
        return bool(page.evaluate(VISIBLE_CAPTCHA_JS))
    except Exception:  # noqa: BLE001
        return False
