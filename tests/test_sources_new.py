""
from jobagent.sources import global_search as G
from jobagent.sources.ats import parse_teamtailor, detect_ats, FETCHERS
from jobagent.resolve import is_aggregator, resolve, PROBE_ORDER
from jobagent.apply import canonical_url
from jobagent.models import Job

WORKABLE = {"title": "x", "totalSize": 2, "nextPageToken": "abc", "jobs": [
    {"id": "2a0c", "title": "Product Manager, Build", "state": "published", "workplace": "hybrid",
     "company": {"id": "5be3", "title": "Learnosity", "website": "https://www.learnosity.com"},
     "location": {"city": "Dublin", "subregion": "County Dublin", "countryName": "Ireland"}, "locations": ["Dublin, County Dublin, Ireland"],
     "description": "<p>Own the roadmap</p>", "requirementsSection": "<ul><li>SQL</li></ul>", "benefitsSection": "",
     "created": "2026-12-08T17:54:38.157Z", "url": "https://jobs.workable.com/view/6caF/hybrid-product-manager"},
    {"id": "9", "title": "Product Manager", "state": "published", "workplace": "on_site", "company": {"title": "Acme"},
     "location": {"city": "Hyderabad", "countryName": "India"}, "locations": ["Hyderabad, India"], "url": "https://jobs.workable.com/view/x/y"}]}


def test_workable_search_parse():
    jobs = G.parse_workable_search(WORKABLE)
    j = jobs[0]
    assert (j.company, j.country, j.source) == ("Learnosity", "IE", "workable_search")
    assert "Own the roadmap" in j.description and "SQL" in j.description
    assert not is_aggregator(j) and j.ats == "workable_jobs"   # 'Apply now' on the listing opens Workable's own form
    assert jobs[1].country == "IN-other"


def test_eures_parse_keeps_named_employers_and_country():
    data = {"numberRecords": 2, "jvs": [
        {"id": "ZmRh", "title": "Product Manager", "description": "<p>Lead the platform</p>", "creationDate": 1796725024000,
         "locationMap": {"FI": [None, "FI1B1"]}, "employer": {"name": "Helen Oy"}, "translations": {}},
        {"id": "Zz", "title": "Product Owner", "description": "x", "locationMap": {"NO": ["NO081"]}, "employer": {"name": ""}}]}
    jobs = G.parse_eures(data)
    assert len(jobs) == 1 and jobs[0].country == "FI" and jobs[0].company == "Helen Oy"
    assert jobs[0].url.startswith("https://europa.eu/eures/portal/jv-se/jv-details/ZmRh")
    assert jobs[0].posted.startswith("2026-")


def test_eures_apply_link_skips_national_boards():
    d = {"jvProfiles": {"en": {"applicationInstructions": [
        '<a href="https://tyomarkkinatori.fi/x/fi">board</a>', 'Apply at https://helen.teamtailor.com/jobs/123-pm.']}}}
    assert G.eures_apply_link(d) == "https://helen.teamtailor.com/jobs/123-pm"
    j = Job(source="eures", company="Helen Oy", title="Product Manager", location="Finland", country="FI",
            url="https://europa.eu/eures/portal/jv-se/jv-details/Z", extra={"aggregator": True, "employer_link": "https://helen.teamtailor.com/jobs/123-pm"})
    hit = resolve(j, probe=False)
    assert hit["ats"] == "teamtailor" and hit["token"] == "helen"
    j.extra["employer_link"] = "https://www.helen.fi/careers/pm"
    assert resolve(j, probe=False)["how"].startswith("employer link in ad")


def test_himalayas_keeps_only_jobs_open_to_india():
    data = {"jobs": [
        {"title": "Senior Product Manager", "companyName": "A", "locationRestrictions": ["India", "Singapore"],
         "applicationLink": "https://himalayas.app/companies/a/jobs/spm?utm_source=api", "guid": "g1", "pubDate": 1796725024, "description": "<p>d</p>"},
        {"title": "Product Manager", "companyName": "B", "locationRestrictions": ["Germany"], "applicationLink": "https://himalayas.app/b", "guid": "g2"},
        {"title": "Product Owner", "companyName": "C", "locationRestrictions": [], "applicationLink": "https://himalayas.app/c", "guid": "g3"}]}
    jobs = G.parse_himalayas(data)
    assert [j.company for j in jobs] == ["A", "C"]
    assert all(j.country == "IN" and "Remote" in j.location for j in jobs)


RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel><title>Tibber</title><link>https://tibber.teamtailor.com/jobs</link>
<item><title>Senior Product Manager</title><description>&lt;p&gt;Own pricing&lt;/p&gt;</description><pubDate>Mon, 07 Dec 2026 11:14:29 +0100</pubDate>
<link>https://tibber.teamtailor.com/jobs/8847905-senior-product-manager</link><remoteStatus>hybrid</remoteStatus><guid>5cbd</guid>
<tt:locations><tt:location><tt:name>Oslo</tt:name><tt:city>Oslo</tt:city><tt:country>Norway</tt:country></tt:location></tt:locations>
<tt:department>Product</tt:department></item></channel></rss>"""


def test_teamtailor_feed_and_form():
    jobs = parse_teamtailor(RSS, "tibber")
    j = jobs[0]
    assert (j.company, j.country, j.ats, j.ext_id) == ("Tibber", "NO", "teamtailor", "8847905")
    assert "Own pricing" in j.description
    assert detect_ats(j.url) == ("teamtailor", "tibber")
    assert "teamtailor" in FETCHERS and "teamtailor" in PROBE_ORDER
    assert canonical_url(j)[0] == "https://tibber.teamtailor.com/jobs/8847905-senior-product-manager/applications/new"
    assert parse_teamtailor("<html>not a feed</html>", "x") == []


def test_eures_pages_stop_when_titles_drift(monkeypatch):
    calls = []

    def fake_post(body):
        calls.append(body["page"])
        titles = ["Product Manager"] * 40 + ["Chef"] * 10 if body["page"] == 1 else ["Chef"] * 50
        return {"jvs": [{"id": f"{body['page']}-{i}", "title": t, "locationMap": {"DK": [None]}, "employer": {"name": "Co"}}
                        for i, t in enumerate(titles)]}
    monkeypatch.setattr(G, "_eures_post", fake_post)
    monkeypatch.setattr(G.http, "get", lambda *a, **k: {})
    jobs = G.fetch_eures(["product manager"], ["DK", "US"], max_pages=4)
    assert calls == [1, 2] and len(jobs) == 40


def test_remote_boards_keep_only_roles_open_to_india():
    rem = {"jobs": [{"id": 1, "title": "Senior Product Manager", "company_name": "A", "candidate_required_location": "Worldwide",
                     "url": "https://remotive.com/remote-jobs/product/spm-1", "description": "<p>x</p>", "publication_date": "2026-12-01"},
                    {"id": 2, "title": "Product Manager", "company_name": "B", "candidate_required_location": "USA Only",
                     "url": "https://remotive.com/remote-jobs/product/pm-2"}]}
    assert [j.company for j in G.parse_remotive(rem)] == ["A"]
    jc = {"jobs": [{"id": 5, "jobTitle": "Product Owner", "companyName": "C", "jobGeo": "APAC", "url": "https://jobicy.com/jobs/5"},
                   {"id": 6, "jobTitle": "Product Owner", "companyName": "D", "jobGeo": "Europe", "url": "https://jobicy.com/jobs/6"}]}
    assert [j.company for j in G.parse_jobicy(jc)] == ["C"]
    rok = [{"legal": "notice"}, {"id": "9", "position": "Product Manager", "company": "E", "location": "Anywhere", "url": "https://remoteok.com/remote-jobs/9"}]
    assert G.parse_remoteok(rok)[0].country == "IN"
    wwr = """<rss><channel><item><title>F Co: Product Manager</title><region>Anywhere in the World</region>
    <link>https://weworkremotely.com/remote-jobs/f-pm</link><description>d</description></item>
    <item><title>G Co: Product Manager</title><region>USA Only</region><link>https://weworkremotely.com/remote-jobs/g</link></item></channel></rss>"""
    assert [j.company for j in G.parse_wwr(wwr)] == ["F Co"]


def test_breezy_board_and_detection(monkeypatch):
    from jobagent.sources import ats as A
    monkeypatch.setattr(A.http, "get", lambda *a, **k: [{"id": "p1", "name": "Product Manager", "url": "https://acme.breezy.hr/p/p1-product-manager",
                                                       "location": {"name": "Toronto, ON", "country": {"name": "Canada"}, "is_remote": False},
                                                       "company": {"name": "Acme"}, "published_date": "2026-12-01"}])
    j = A.fetch_breezy("acme")[0]
    assert (j.company, j.country, j.ats) == ("Acme", "CA", "breezy")
    assert detect_ats("https://acme.breezy.hr/p/p1") == ("breezy", "acme")
    assert detect_ats("https://acme.pinpointhq.com/en/postings/1") == ("pinpoint", "acme")


def test_lmia_employer_column_found_below_title_rows():
    from jobagent.sponsors import _employer_rows
    rows = [["Employers who were issued a positive LMIA, Q2 2026"], [], ["Province/Territory", "Program Stream", "Employer", "Address"],
            ["Ontario", "Global Talent", "Shopify Inc.", "Ottawa"], ["Ontario", "High-wage", "Wealthsimple Technologies Inc.", "Toronto"],
            ["Total", "", "", ""]]
    assert _employer_rows(rows) == ["Shopify Inc.", "Wealthsimple Technologies Inc."]


def test_discovery_probes_in_parallel_and_skips_non_tech(monkeypatch, tmp_path):
    from jobagent import db, discover as D
    from jobagent.sponsors import SponsorRegistry
    con = db.connect(str(tmp_path / "t.db"))
    calls = []

    def fake(ats):
        def f(slug):
            calls.append((ats, slug))
            return [Job(source=ats, company="Shopify", title="Product Manager", url="https://x")] if (ats, slug) == ("ashby", "shopify") else []
        return f
    monkeypatch.setattr(D, "FETCHERS", {a: fake(a) for a in D.PROBE_ORDER})
    reg = SponsorRegistry(); reg.add("CA", ["Shopify", "Happy Valley Farms"], "t")
    st = D.discover(con, reg, limit=10)
    assert st["found"] == 1 and "ashby:shopify" in dict(D.get_learned(con, "boards", {}))
    assert not any("farm" in s for _, s in calls)


ZAL = """<section>...<button aria-label="Next page button"></button></section>
<a href="/en/jobs/2726691-Senior-Product-Manager---Marketplace-Connectors-(a"><article class="x"><div><div><div><div class="flex"><h2 class="font-bold">Senior Product Manager - Marketplace Connectors (all genders)</h2></div><p class="t">Product Management</p></div><div class="loc"><p>Berlin</p></div></div><span>View job</span></div></article></a>
<a href="/en/jobs/2712547-Mitarbeiter-(all-genders)-Teilzeit-in-K%C3%B6ln"><article><h2 class="font-bold">Mitarbeiter (all genders) Teilzeit in Köln</h2><p>Retail</p><p>Cologne</p></article></a>"""


def test_zalando_list_and_fetch(monkeypatch):
    rows = G.parse_zalando_list(ZAL)
    assert rows[0] == {"id": "2726691", "title": "Senior Product Manager - Marketplace Connectors (all genders)",
                       "category": "Product Management", "location": "Berlin"}
    assert rows[1]["location"] == "Cologne"
    pages = {1: ZAL, 2: ""}

    def fake_get(url, params=None, **k):
        if params and "page" in params:
            return pages.get(params["page"], "")
        return "<html><main><h1>About the role</h1><p>Own the connectors roadmap</p></main></html>"
    monkeypatch.setattr(G.http, "get", fake_get)
    jobs = G.fetch_zalando()
    assert len(jobs) == 1                                 # only the product role is kept
    j = jobs[0]
    assert (j.company, j.country, j.url) == ("Zalando", "DE", "https://jobs.zalando.com/en/jobs/2726691")
    assert "connectors roadmap" in j.description and not is_aggregator(j)
