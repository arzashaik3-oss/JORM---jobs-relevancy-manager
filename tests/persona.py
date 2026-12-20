"""The fictional applicant the tests use (tests/persona.yaml), never the user's own profile."""
from pathlib import Path

import yaml


def persona() -> dict:
    p = yaml.safe_load((Path(__file__).parent / "persona.yaml").read_text(encoding="utf-8"))
    from jobagent import me
    me.use(p)
    return p
