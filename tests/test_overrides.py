import json

from jobagent import resolve as R
from jobagent.models import Job


def test_board_override_used_and_matched(tmp_path, monkeypatch):
    (tmp_path / "company_boards.json").write_text(json.dumps({"HighLevel": ["lever", "gohighlevel"]}), encoding="utf-8")
    j2 = Job(source="adzuna", company="Acme", title="PM", location="Pune", url="https://adzuna.in/1")
    (tmp_path / "resolved_links.json").write_text(json.dumps({j2.id: "https://jobs.lever.co/acme/123"}), encoding="utf-8")
    monkeypatch.setattr(R, "_OVR", R.load_overrides(tmp_path))
    seen = []

    def fake_lever(slug):
        seen.append(slug)
        return [Job(source="lever", company="Gohighlevel", title="Sr. Product Manager - Conversations", location="India",
                    url="https://jobs.lever.co/gohighlevel/x", apply_url="https://jobs.lever.co/gohighlevel/x/apply")]
    monkeypatch.setitem(R.FETCHERS, "lever", fake_lever)
    j = Job(source="himalayas", company="HighLevel", title="Sr. Product Manager - Conversations", location="Remote (India)",
            url="https://himalayas.app/x")
    hit = R.resolve(j, cache={})
    assert seen == ["gohighlevel"] and hit and "gohighlevel" in hit["apply_url"]
    assert R.resolve(j2, cache={})["apply_url"] == "https://jobs.lever.co/acme/123"


def test_search_finds_employer_posting_and_checks_title(monkeypatch):
    monkeypatch.setattr(R, "_OVR", ({}, {}))
    board = [Job(source="greenhouse", company="Acme Robotics", title="Senior Product Manager, Platform", location="Pune",
                 url="https://job-boards.greenhouse.io/acmerobotics/jobs/1", apply_url="https://job-boards.greenhouse.io/acmerobotics/jobs/1")]
    monkeypatch.setitem(R.FETCHERS, "greenhouse", lambda slug: board if slug == "acmerobotics" else [])
    for a in R.PROBE_ORDER:
        if a != "greenhouse":
            monkeypatch.setitem(R.FETCHERS, a, lambda slug: [])
    j = Job(source="adzuna", company="Acme Robotics Pvt Ltd", title="Senior Product Manager - Platform", location="Pune",
            url="https://www.adzuna.in/details/1")
    urls = ["https://www.adzuna.in/details/1", "https://www.linkedin.com/jobs/view/1", "https://job-boards.greenhouse.io/acmerobotics/jobs/1"]
    hit = R.resolve(j, cache={}, probe=False, search_fn=lambda q: urls)
    assert hit and hit["ats"] == "greenhouse" and hit["apply_url"].endswith("/jobs/1")
    # a different role at the same company is never taken
    j2 = Job(source="adzuna", company="Acme Robotics", title="Data Engineer", location="Pune", url="https://www.adzuna.in/details/2")
    assert R.resolve(j2, cache={}, probe=False, search_fn=lambda q: urls) is None


def test_ddg_result_parsing():
    from jobagent.websearch import parse_results
    page = ('<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fjobs.lever.co%2Facme%2F123&amp;rut=x">A</a>'
            '<a class="result__a" href="https://acme.com/careers/pm">B</a>')
    assert parse_results(page) == ["https://jobs.lever.co/acme/123", "https://acme.com/careers/pm"]
