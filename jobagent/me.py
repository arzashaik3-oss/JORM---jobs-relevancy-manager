"""The applicant's own facts that rules everywhere need: home country, city, nationality, time zone, phone code.

Everything comes from the user's profile (config.yaml `profile:` + profile_private.yaml). Nothing about any real
person is written in the code. `use(profile)` lets the answer bank (and tests) point every module at the same profile.
"""
from __future__ import annotations

import re
from pathlib import Path

_P: dict | None = None
NEVER = re.compile(r"(?!x)x")          # matches nothing (used when a fact is missing)


def _load() -> dict:
    import yaml
    p: dict = {}
    try:
        p.update((yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8")) or {}).get("profile") or {})
    except Exception:  # noqa: BLE001
        pass
    try:
        p.update({k: v for k, v in (yaml.safe_load(Path("profile_private.yaml").read_text(encoding="utf-8")) or {}).items()
                  if v not in (None, "", [], {})})
    except Exception:  # noqa: BLE001
        pass
    return p


def profile() -> dict:
    global _P
    if _P is None:
        _P = _load()
    return _P


def use(p: dict | None) -> None:
    """Point every module at this profile (the answer bank calls this; tests use it with a fictional person)."""
    global _P
    if p:
        _P = p


def _s(v) -> str:
    return str(v or "").strip()


def addr() -> dict:
    return profile().get("address") or {}


def country() -> str:
    """Home country name, e.g. 'Portugal'."""
    return _s(addr().get("country")) or _s(profile().get("country"))


def cc() -> str:
    """Home country ISO code, e.g. 'PT'."""
    return _s(profile().get("home_country")).upper()


def city() -> str:
    return _s(addr().get("city")) or _s(profile().get("location")).split(",")[0].strip()


def state() -> str:
    return _s(addr().get("state"))


def postal() -> str:
    return _s(addr().get("postal_code"))


def nationality() -> str:
    """Adjective, e.g. 'Portuguese'. Falls back to the citizenship country."""
    return _s(profile().get("nationality")) or citizenship()


def citizenship() -> str:
    return _s(profile().get("citizenship")) or country()


def location() -> str:
    """'City, Country' as the user wrote it."""
    return _s(profile().get("location")) or ", ".join(x for x in (city(), country()) if x)


def city_names() -> list[str]:
    """The city and its other names ('Bombay' for 'Mumbai'...), from profile `city_aliases`."""
    out = [city()] + [_s(x) for x in (profile().get("city_aliases") or [])]
    return [x for x in dict.fromkeys(out) if x]


def country_names() -> list[str]:
    """The country, its names in other languages (profile `country_aliases`) and the nationality adjective."""
    out = [country()] + [_s(x) for x in (profile().get("country_aliases") or [])] + [nationality()]
    return [x for x in dict.fromkeys(out) if x]


def location_alternatives() -> list[str]:
    """Ways a location picker may list the user's city, most specific first."""
    full = ", ".join(x for x in (city(), state(), country()) if x)
    return [x for x in dict.fromkeys([location(), full] + city_names() + [country()]) if x]


def phone_cc() -> str:
    """Digits of the phone country code, e.g. '351' from '+351 912 345 678'."""
    m = re.match(r"\s*\+(\d{1,3})", _s(profile().get("phone")))
    return m.group(1) if m else _s(profile().get("phone_country_code")).lstrip("+")


def tz_names() -> list[str]:
    """Time zone names the user's zone goes by (profile `timezone_aliases`, e.g. ['WET', 'Europe/Lisbon', '+00:00'])."""
    return [_s(x) for x in (profile().get("timezone_aliases") or []) if _s(x)]


def _rx(words: list[str]) -> re.Pattern:
    words = [re.escape(w) for w in words if w]
    return re.compile(r"\b(" + "|".join(words) + r")\b", re.I) if words else NEVER


def home_rx() -> re.Pattern:
    """Matches the user's country, nationality, city (and its other names) and state."""
    return _rx(country_names() + city_names() + [state()])


def city_rx() -> re.Pattern:
    return _rx(city_names() + [state()])


def tz_rx() -> re.Pattern:
    return _rx(tz_names()) if tz_names() else NEVER


def employers() -> list[str]:
    return [_s(w.get("company")) for w in (profile().get("work_history") or []) if _s(w.get("company"))]
