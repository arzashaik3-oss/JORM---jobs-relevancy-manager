"""One place for every Claude API call: no extended thinking (it was eating the token budget and returning nothing), the
candidate facts sent as a cached system block (re-reads cost a fraction of normal input), per-call usage logged to
data/ai_usage.jsonl so `python -m jobagent.cli ai-usage` can show where tokens go."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

USAGE_LOG = Path("data/ai_usage.jsonl")
_session_off = {"reason": ""}


class LLMError(RuntimeError):
    pass


def enabled(purpose: str) -> bool:
    if not os.getenv("ANTHROPIC_API_KEY") or _session_off["reason"]:
        return False
    return os.getenv(f"JOBAGENT_AI_{purpose.upper()}", "1") != "0"


def _log(purpose: str, usage: dict, ok: bool) -> None:
    try:
        USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with USAGE_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "purpose": purpose, "ok": ok,
                                "in": usage.get("input_tokens", 0), "out": usage.get("output_tokens", 0),
                                "cache_read": usage.get("cache_read_input_tokens", 0),
                                "cache_write": usage.get("cache_creation_input_tokens", 0)}) + "\n")
    except OSError:
        pass


def call(user: str, *, purpose: str, system_cached: str = "", max_tokens: int = 600, timeout: int = 90) -> str:
    """Return the reply text. Raises LLMError with the API's own message on failure."""
    import requests
    from .models import llm_text
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise LLMError("no ANTHROPIC_API_KEY")
    if _session_off["reason"]:
        raise LLMError(_session_off["reason"])
    body = {"model": os.getenv("JOBAGENT_MODEL", "claude-haiku-5-5"), "max_tokens": max_tokens,
            "thinking": {"type": "disabled"}, "messages": [{"role": "user", "content": user}]}
    if system_cached:
        body["system"] = [{"type": "text", "text": system_cached, "cache_control": {"type": "ephemeral"}}]
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    for attempt in range(3):
        r = requests.post("https://api.anthropic.com/v1/messages", headers=headers, json=body, timeout=timeout)
        if r.status_code == 400 and "thinking" in body and "thinking" in r.text.lower():
            body.pop("thinking")                       # model doesn't accept the switch: send without it, leave room for its reasoning
            body["max_tokens"] = max_tokens + 1500
            continue
        if r.status_code in (429, 500, 502, 503, 529) and attempt < 2:
            time.sleep(4 * (attempt + 1))
            continue
        break
    if r.status_code in (401, 403) or (r.status_code == 400 and "credit" in r.text.lower()):
        _session_off["reason"] = f"HTTP {r.status_code}: {r.text[:200]}"
    if r.status_code != 200:
        _log(purpose, {}, False)
        try:
            with (USAGE_LOG.parent / "ai_errors.log").open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {purpose} HTTP {r.status_code}: {r.text[:300]}\n")
        except OSError:
            pass
        raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    _log(purpose, data.get("usage") or {}, True)
    txt = llm_text(data).strip()
    if not txt:
        raise LLMError(f"empty reply (stop_reason={data.get('stop_reason')}, blocks={[b.get('type') for b in data.get('content') or []]})")
    return txt


def preflight() -> str:
    ""
    if not os.getenv("ANTHROPIC_API_KEY"):
        return ""                               # no key set: the agent runs without AI on purpose
    try:
        call("Reply with OK.", purpose="preflight", max_tokens=5, timeout=30)
        return ""
    except Exception as e:  # noqa: BLE001
        return str(e)[:300]


def usage_summary(days: float = 1.0) -> dict:
    since = time.time() - days * 86400
    tot = {}
    if not USAGE_LOG.exists():
        return tot
    for line in USAGE_LOG.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e["t"] < since:
            continue
        s = tot.setdefault(e["purpose"], {"calls": 0, "failed": 0, "in": 0, "out": 0, "cache_read": 0, "cache_write": 0})
        s["calls"] += 1
        s["failed"] += 0 if e["ok"] else 1
        for k in ("in", "out", "cache_read", "cache_write"):
            s[k] += e.get(k, 0)
    return tot
