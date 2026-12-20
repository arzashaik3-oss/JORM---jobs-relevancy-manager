import json
from types import SimpleNamespace

from jobagent import runlog


def test_record_and_flags(tmp_path, monkeypatch):
    monkeypatch.setattr(runlog, "QUEUE", tmp_path)
    pkg = tmp_path / "j1"; pkg.mkdir()
    (pkg / "answers.json").write_text(json.dumps({"uploaded": False, "unanswered": ["Salary *"], "filled": [
        {"q": "Do you run a business and are you able to issue invoices?", "a": "Yes", "origin": "llm"},
        {"q": "What is your preferred work location?", "a": "Armenia (Yerevan)", "origin": "rule"},
        {"q": "Company name", "a": "Acme Bank", "origin": "rule"}, {"q": "Title", "a": "Lead Product Analyst", "origin": "rule"},
        {"q": "Email", "a": "x@y.z", "origin": "rule"}]}), encoding="utf-8")
    job = SimpleNamespace(id="j1", company="Acme", title="PM", country="PL", ats="recruitee", apply_url="https://x")
    runlog.record(job, {"package": str(pkg), "detail": "d"}, "queued", "b")
    line = json.loads((tmp_path / "run_log.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert len(line["answers"]) == 5
    flags = (tmp_path / "run_flags.txt").read_text(encoding="utf-8")
    assert "business / invoices" in flags and "location not your home" in flags
    assert "no resume uploaded" in flags and "only one job entered" in flags and "unanswered: Salary" in flags
    assert "x@y.z" not in flags
