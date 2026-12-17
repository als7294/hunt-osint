"""Self-check for hunt/extract: every fictional page and document in fixtures/extract reads into typed facts with quotes,
the SSN never comes out, the diff between two reads says what changed, the cache answers a second read, and the model
pass keeps only what it can quote. Offline (the model is a stub). Run: python test_extract.py
"""

import asyncio
import json
import os
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
tempfile.tempdir = os.environ["HUNT_HOME"]
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)

from hunt import extract, vlm  # noqa: E402
from hunt.extract import llm  # noqa: E402

F = Path(__file__).parent.parent / "fixtures" / "extract"
TRUTH = json.loads((F / "truth.json").read_text())


def read(name: str) -> dict:
    return extract.parse((F / name).read_bytes(), url=TRUTH[name].get("url", ""), name=name)


def values(page, kind):
    return [f["value"] for f in page["facts"] if f["kind"] == kind]


# 1. every fixture: the right type, and every fact has a kind, a quote (or low confidence), a url and a time
for name, truth in TRUTH.items():
    if name == "_":
        continue
    p = read(name)
    assert p["type"] == truth["type"], (name, p["type"])
    for f in p["facts"]:
        assert f["kind"] in extract.KINDS, f
        assert f["quote"] or f["confidence"] <= 0.6, f
        assert f["read_at"] and "url" in f
    json.dumps(p)  # it is JSON as is

# 2. the obituary: name, age, both dates with their years, where he lived, every relative with relation and city
o = read("obituary.html")
assert values(o, "name") == ["Harold James Penwick"] and values(o, "age") == [78]
assert values(o, "birth") == ["1947-05-12"] and values(o, "death") == ["2026-03-03"]
assert values(o, "home")[0].startswith("Ocala")
rel = {r["name"]: r for r in o["relatives"]}
assert set(rel) == {"Marjorie Penwick", "Dale Penwick", "Curtis Penwick", "Renee Alvarado", "Opal Driggers"}, rel
assert rel["Dale Penwick"]["relation"] == "son" and rel["Dale Penwick"]["city"] == "Tampa"
assert o["size"]["brief"] < o["size"]["raw"] / 20  # the page's 95 kB → a short brief

# 3. the people-search page: relatives' ages stay theirs (the subject is 38), past addresses marked past
ps = read("people_search.html")
assert values(ps, "age") == [38], values(ps, "age")
assert {r["name"]: r.get("age") for r in ps["relatives"] if r.get("relation") != "associate"} == \
    {"Marisol Vell": 36, "Roland Vell": 64, "Bettina Okafor-Vell": 61}
assert sum(1 for a in values(ps, "address") if a.get("past")) == 2
assert set(values(ps, "phone")) == {"+19185550142", "+19185550199"}

# 4. a social profile from its meta tags, and TikTok's embedded JSON (counts, verified, private)
ig = read("instagram.html")
assert ig["profile"]["handle"] == "dorian.lifts" and ig["profile"]["followers"] == 1204 and ig["profile"]["posts_count"] == 96
tt = read("../public/tiktok_profile.html")
assert tt["profile"]["verified"] is True and tt["profile"]["private"] is False and tt["profile"]["followers"] == 2100000
post = read("../capture/tiktok_video.mhtml")["posts"][0]
assert post["posted_at"] == "2026-10-24" and post["url"].endswith("/video/7700312432961076301"), post  # the date has its year

# 5. documents: a TLO PDF (never the SSN), a scanned sheet by OCR
tlo = read("tlo.pdf")
assert tlo["document"]["kind"] == "tlo" and "6789" not in json.dumps(tlo) and "123-45" not in json.dumps(tlo)
assert {r["name"] for r in tlo["relatives"]} >= {"Mara Ellen Vell", "Thaddeus Vell", "Zinnia Vell-Ortega"}
assert all(f["quote"] for f in tlo["facts"] if f["kind"] in ("relative", "phone", "address"))
sheet = read("sheet_scan.jpg")
if sheet["text"]:  # RapidOCR (or Apple Vision) present
    assert values(sheet, "birth") == ["1988-05-14"] and values(sheet, "case_number") == ["WC-2026-00417"], sheet["facts"]
    assert all(f["confidence"] <= 0.6 for f in sheet["facts"])  # an OCR read is never as sure as a text layer

# 6. a result table: one record per row
table = extract.parse("<html><body><h1>Case search</h1><table><tr><th>Case Number</th><th>Defendant</th><th>Filed</th></tr>"
                      "<tr><td>2026-CF-001</td><td>VELL, DORIAN</td><td>03/04/2026</td></tr></table></body></html>",
                      url="https://court.example/search")
assert table["type"] == "record" and table["records"][0]["Case Number"] == "2026-CF-001"

# 7. the diff: what's new since the last look
old = read("instagram.html")
new_html = (F / "instagram.html").read_text().replace("1,204 Followers", "1,310 Followers").replace(
    "Movers by day, iron by night.", "Movers by day, iron by night. New PR 405!")
new = extract.parse(new_html, url=TRUTH["instagram.html"]["url"])
d = extract.diff(old, new)
changed = {c["kind"]: (c["before"], c["after"]) for c in d["changed"]}
assert changed["followers"] == (1204, 1310) and "bio" in changed and d["since"] == old["read_at"], d
assert extract.diff(old, old) == {"since": old["read_at"], "added": [], "removed": [], "changed": []}


# 8. read(): the model only for what's missing, its answer kept only when quoted; the cache answers a second read
async def stub(body):
    text = body["messages"][1]["content"]
    assert text.startswith("<untrusted>"), "page text goes in as data"
    return {"facts": [{"kind": "name", "value": "Wendell Q. Sample", "quote": "Wendell Q. Sample passed away"},
                      {"kind": "name", "value": "Somebody Else", "quote": "words that are not on the page"}]}, "stub"
llm._ask = stub
page_html = ("<html><head><title>Remembering Wendell</title></head><body><main><p>Wendell Q. Sample passed away on Saturday, "
             "June 6, 2026 at home, after a long life of fishing and woodwork on the north bank.</p></main></body></html>")
r = asyncio.run(extract.read(page_html, url="https://obits.example/wendell"))
assert r["model"]["kept"] == 1 and r["model"]["dropped"] == 1, r["model"]
r2 = asyncio.run(extract.read(page_html, url="https://obits.example/wendell"))
assert r2.get("cached") is True
assert extract.last("https://obits.example/wendell")["sha256"] == r["sha256"]


async def none(body):
    raise vlm.VLMUnavailable("off")
llm._ask = none
off = asyncio.run(extract.read(page_html.replace("Saturday", "Sunday"), url="https://obits.example/wendell"))
assert off["model"]["error"] == "VLMUnavailable" and off["changes"] is not None  # no model: readers' facts stand
# 9. a source's own attrs as facts (no reading again), and the whole main text is kept beside the facts
fs = extract.from_finding("https://www.tiktok.com/@nasa", {"fullname": "NASA", "username": "nasa", "follower_count": "2.1M",
                                                         "is_private": False, "clues": [{"type": "x"}]})
assert {(f["kind"], f["value"]) for f in fs} == {("name", "NASA"), ("handle", "nasa"), ("followers", 2100000), ("private", False)}
assert extract.full_text(r).startswith("Wendell Q. Sample passed away") and Path(r["text_file"]).exists()
# 10. keep(): a reader that already has the page stores it in the shared cache, never raising
k1 = extract.keep((F / "people_search.html").read_text(), url="https://peoplefinder.example/dv")
k2 = extract.keep((F / "people_search.html").read_text().replace("Age 38", "Age 39"), url="https://peoplefinder.example/dv")
assert k1["changes"] is None and {c["kind"]: c["after"] for c in k2["changes"]["changed"]}.get("age") == 39, k2["changes"]
assert extract.keep(None, url="x") is None and extract.docs.warm() in (True, False)
# 11. each hook's own input, through keep(): the one line rank (people-search, Legacy, news) and ids (records) add
H = F / "heldout2"
res = extract.keep((H / "ps_results.html").read_text(), url="https://truepeople.example/results?name=dorian-vell")
assert [(p["name"], p["age"], p["home"]) for p in res["people"]] == [("Dorian Vell", 38, "Tulsa, OK"), ("Dorian M Vell", 61, "Phoenix, AZ")]
assert res["people"][1]["relative_names"] == ["Gwen Vell"]  # one listing's relatives never mix into another's
det = extract.keep((H / "fps_detail.html").read_text(), url="https://fastpeople.example/dv")
assert sum(1 for a in values(det, "address") if a.get("past")) == 2 and len(det["relatives"]) == 3
ob = extract.keep((H / "legacy_obit.html").read_text(), url="https://www.legacy.com/us/obituaries/x/name/harold-penwick-obituary")
assert ob["type"] == "obituary" and values(ob, "birth") == ["1947-05-12"] and "Marjorie" in ob["people"][0]["relative_names"]
ct = extract.keep((H / "court_results.html").read_text(), url="https://clerk.example/search?party=vell")
assert ct["type"] == "record" and [r["Case Number"] for r in ct["records"]] == ["2024-SC-001882", "2019-TR-044120"]
nw = extract.keep((H / "news_graph.html").read_text(), url="https://daily.example/2025/09/14/pickleball")
assert nw["profile"]["published"] == "2025-09-14" and nw["profile"]["author"] == "Rae Example"
# 12. places: every place a page ties to its person, with its role and date, and a quote that names it
def places(name, url):
    p = extract.parse((F / name).read_bytes(), url=url, name=name)
    for x in p["places"]:  # provenance: the quote names the place (never a neighbouring fact's words)
        assert x["city"].lower() in (p["facts"][x["f"]]["quote"] or "").lower() or x["role"] == "record_address", (name, x)
    return {(x["city"], x["role"], x["date"]) for x in p["places"]}
assert places("heldout3/about.html", "https://k.example/about") >= {("Spokane", "from", None), ("Boise", "lives", "2019"),
                                                                    ("Meridian", "work", None), ("Pullman", "school", None)}
assert places("heldout3/news_formerly.html", "https://g.example/a") == {("Boise", "lives", "2026-02-11"), ("Spokane", "lived", None)}
assert ("Tempe", "lived", "2021-04") in places("tlo.pdf", "")
assert places("ig_post.html", "https://www.instagram.com/dorian.lifts/") == {("Tulsa", "visited", "2026-05-10"), ("Destin", "visited", "2026-04-10")}
assert places("property_results.html", "https://assessor.example/s") == {("Tulsa", "record_address", "2021-08-15"),
                                                                         ("Joplin", "record_address", "2004-03-02")}
ob_pl = places("obituary.html", "https://obits.example/h")
assert ("Ocala", "lives", "2026-03-03") in ob_pl and not any(r == "mentioned" for _, r, _ in ob_pl)  # not the chapel's address
res_pl = extract.parse((F / "heldout2/ps_results.html").read_bytes(), url="https://t.example/r")["places"]
assert {(x["city"], x["person"]) for x in res_pl if x["role"] == "lives"} == {("Tulsa", 0), ("Phoenix", 1)}
# 13. text in photos: plates (with their state), signs, business names, screenshots; a box for each
if extract.docs.warm():
    P = F / "photos"
    seen = lambda name, **kw: {(f["value"]["text"], f["value"]["role"], f["value"].get("state")) for f in extract.image_text(P / name, **kw)}
    assert ("DVL 4821", "plate", "Oklahoma") in seen("plate_near.jpg")
    assert {("E Example St", "sign", None), ("S Sample Ave", "sign", None)} <= seen("street_sign.jpg")
    assert ("EXIT 231", "sign", None) in seen("highway_sign.jpg")  # a plate's shape, a sign's word
    assert ("EXAMPLE IRON GYM", "business_name", None) in seen("storefront.jpg")
    assert ("OCALA", "sign", None) in seen("town_sign.jpg")  # beside "WELCOME TO": the sign, not a business
    assert {r for _, r, _ in seen("screenshot.png")} == {"screen"}
    assert any(t == "7KPM392" and r == "plate" for t, r, _ in seen("plate_far.jpg", fine=True))  # the tiled read for small text
    van = extract.image_text((F.parent / "demo" / "moving-day.jpg").read_bytes())
    v = next(f for f in van if f["value"]["text"] == "VELL MOVING")
    assert v["value"]["role"] == "business_name" and v["kind"] == "text_in_image" and v["confidence"] <= 0.6
    assert all(0 <= c <= 1 for c in v["value"]["box"])
# 14. a comment thread as facts: who the commenters are to the subject, the birthday from the wishes, towns said
for name in ("dev", "heldout"):
    d = json.loads((F / "comments" / f"{name}.json").read_text())
    got = [f for t in d["threads"] for f in extract.comments(t["thread"], t["post"], d["subject"])]
    rel = {f["value"].get("handle") or f["value"]["name"]: f["value"]["relation"] for f in got if f["kind"] == "relative"}
    assert rel == {k: v for k, v in d["truth"]["relative"].items() if v}, (name, rel)  # strangers and coaches: nothing
    assert [(f["value"]["month"], f["value"]["day"]) for f in got if f["kind"] == "birthday"] == [tuple(d["truth"]["birthday"])]
    assert {f["value"]["city"] for f in got if f["kind"] == "place"} == set(d["truth"]["place"])
    assert all(f["url"] and f["date"] and f["quote"] for f in got)
slang = [f for f in extract.comments([{"handle": "kstrout", "text": "hbd bro", "posted_at": "2026-05-14T13:40:00"}],
                                     {"url": "https://x.example/p"}, {"handles": ["dorian.lifts"]}) if f["kind"] == "relative"]
assert slang == []  # friends say "bro": no family from slang alone
kin = [f for f in extract.comments([{"handle": "kstrout", "author": "Keegan Vell", "text": "hbd bro", "posted_at": "2026-05-14T13:40:00"}],
                                   {"url": "https://x.example/p"}, {"handles": ["dorian.lifts"], "names": ["Dorian Vell"]}) if f["kind"] == "relative"]
assert kin[0]["value"]["slang"] is True and kin[0]["confidence"] == 0.5  # the same words from someone with their surname
# 15. an API's JSON answer saved as .html (most saved evidence on the host PC) is data: no invented claim fields
api = extract.parse(json.dumps({"results": [{"date_of_injury": "x", "address": "1 Main St", "adjuster": "n/a",
                                              "username": "dvell", "name": "Dorian Vell", "bio": "mover"}]}).encode(), name="e.html")
assert api["type"] == "data" and not any(f["kind"] in ("claim", "address") for f in api["facts"]), api["facts"]
assert {"handle", "name"} <= {f["kind"] for f in api["facts"]}
assert not extract.docs.looks_like_sheet("The adjuster said the claim was fine.") and extract.docs.looks_like_sheet(
    "Claimant Name: A B\nDate of Loss: 03/02/2026\n")
# 16. steer's asks: `about` beside confidence; birthday without a year; alias; tagged people; facts per account; digest
ob = read("obituary.html")
assert {f["about"] for f in ob["facts"] if f["kind"] == "relative"} == {"other"}
assert next(f for f in ob["facts"] if f["kind"] == "name")["about"] == "subject"
assert all(f["about"] == "unknown" for f in ob["facts"] if f["kind"] == "address")  # the chapel's, not his
assert all(f["about"] == "unknown" for f in read("heldout2/ps_results.html")["facts"] if f["kind"] == "name")  # which listing: steer's call
bio = extract.parse('<html><head><meta property="og:title" content="DJ (@dj.vell)"></head><body><main><p>Tulsa mover. bday 5/14. '
                    'Goes by DJ. Harold "Hal" Penwick is my grandpa.</p></main></body></html>', url="https://www.instagram.com/dj.vell/")
assert ("birthday", {"month": 5, "day": 14}) in [(f["kind"], f["value"]) for f in bio["facts"]]
assert {"DJ", "Hal"} <= {f["value"] for f in bio["facts"] if f["kind"] == "alias"}
tagged = extract.parse(json.dumps({"items": [{"id": "9", "caption": "gym day", "taken_at": 1778400000,
                                              "usertags": {"in": [{"user": {"username": "kstrout", "full_name": "Keegan"}}]}}]}).encode(), name="x.html")
assert [(f["value"]["handle"], f["about"]) for f in tagged["facts"] if f["kind"] == "tagged_person"] == [("kstrout", "other")]
asyncio.run(extract.read((F / "instagram.html").read_bytes(), url="https://www.instagram.com/dorian.lifts/", model=False))
extract.keep('<html><body><main><p>Follow me: <a href="https://www.instagram.com/dorian.lifts/">my Instagram</a></p></main></body></html>',
             url="https://dorian.example/links")
ff = extract.facts_for("https://instagram.com/dorian.lifts", extra=extract.from_finding("https://www.instagram.com/dorian.lifts/", {"location": "Tulsa"}))
assert {"followers", "handle", "link", "home"} <= {f["kind"] for f in ff}, {f["kind"] for f in ff}
assert next(f for f in ff if f["kind"] == "link").get("label") == "my Instagram"
dg = extract.digest(ob["facts"] + read("tlo.pdf")["facts"], tokens=200)
assert len(dg) < 200 * 4 + 400 and "relative:" in dg and "[u1]" in dg and "left out" in dg, dg
# the dig's own learned facts (worknotes: {kind, value, quote, url}, no confidence) go on the board's digest too
dl = extract.digest([{"kind": "employer", "value": "Vell Moving", "quote": "Owner at Vell Moving", "url": "https://x.example/a"},
                     {"kind": "city", "value": "Tucson, AZ", "quote": "Tucson", "url": "https://x.example/a", "about": "subject"}])
assert dl.startswith("employer: Vell Moving") and "city: Tucson, AZ" in dl and dl.endswith("[u1] https://x.example/a"), dl
# 17. what a video says aloud, from scan's own transcript lines: each fact with its second and the whole sentence
for name in ("dev", "heldout"):
    d = json.loads((F / "speech" / f"{name}.json").read_text())
    fs = extract.transcript(d["lines"], d["url"], d["posted_at"])
    assert all(f["where"].startswith("video ") and f["quote"] and f["url"] == d["url"] for f in fs)
    got = {(f["kind"], (f["value"].get("category") or f["value"].get("name") or f["value"].get("city") or f["value"].get("iso")
                        or f"{f['value'].get('month')}-{f['value'].get('day')}") if isinstance(f["value"], dict) else f["value"]) for f in fs}
    assert {tuple(t) for t in d["truth"]} <= got, (name, {tuple(t) for t in d["truth"]} - got)
lift = next(f for f in extract.transcript(json.loads((F / "speech" / "dev.json").read_text())["lines"]) if f["value"].get("category") == "lifting")
assert lift["value"]["first_person"] is True and lift["where"] == "video 0:03" and lift["at"] == 3.2
assert extract.transcripts({"transcript_times": {"5": [[0, " I lifted boxes all day."]]}})[0]["media_id"] == "5"
# 18. a recheck's changes in plain words: only what changed, never the page's dressing
html = (F / "linkedin.html").read_text()
later = html.replace('"addressLocality":"Tulsa, Oklahoma"', '"addressLocality":"Boise, Idaho"')
lines = extract.changes_text(extract.diff(extract.parse(html, url="https://www.linkedin.com/in/d"),
                                          extract.parse(later, url="https://www.linkedin.com/in/d")), "2026-12-05")
assert len(lines) == 1 and lines[0].startswith("Where the page says they live: Boise, Idaho on December 5, 2026 (was Tulsa, Oklahoma on "), lines
ads = (F / "obituary.html").read_text()
assert extract.changes_text(extract.diff(extract.parse(ads, url="u"), extract.parse(ads.replace("Story number", "Top story"), url="u"))) == []
# 19. bios and About text line by line: employer by handle, degree, cross-linked accounts, causes, sites, schools with
# level and years, a high school's town as a lead
B = json.loads((F / "bios" / "bios.json").read_text())
for b in B["dev"] + B["heldout"]:
    fs = extract.bio(b["bio"], url=f"https://{b['site']}.example/x", site=b["site"])
    have = {(f["kind"], json.dumps(f["value"], sort_keys=True)) for f in fs}
    for k, v in b["truth"]:
        if k == "account":
            assert any(f["kind"] == "account" and f"{f['value']['platform']}:{f['value']['handle']}" == v for f in fs), (k, v)
        elif k == "school":
            name, level, *yr = v.split("|")
            assert any(f["kind"] == "school" and f["value"]["name"] == name and f["value"]["level"] == level
                       and (not yr or f["value"].get("from") == yr[0]) for f in fs), (k, v)
        elif k == "place":
            c, r = v.split("|")
            assert any(f["kind"] == "place" and f["value"]["city"] == c and f["value"]["role"] == r for f in fs), (k, v)
        elif k == "degree":
            assert any(f["kind"] == "degree" and f["value"]["degree"] == v for f in fs), (k, v)
        else:
            assert any(f["kind"] == k and v.lower() in str(f["value"]).lower() for f in fs), (k, v)
    assert not any(f["kind"] == "employer" and f["value"] in ("tulsafoodbank", "trailsforall") for f in fs)  # causes, not jobs
assert extract.bio.__module__ and extract.bio("Went to Central High School")[0]["value"]["level"] == "high school"
assert not any(f["kind"] == "place" for f in extract.bio("Went to Central High School"))  # a generic name gives no town
src = extract.from_finding("https://www.tiktok.com/@erin.vh", {"bio": "MSN, RN | IG @erin.vh.pb"})
assert {("degree", "MSN"), ("account", "erin.vh.pb")} <= {(f["kind"], f["value"].get("degree") or f["value"].get("handle"))
                                                          for f in src if isinstance(f["value"], dict)}
hl = extract.parse(json.dumps({"user": {"username": "dorian.x", "full_name": "A", "highlight_reels": [{"id": 1, "title": "2 Wheels"}]}}).encode(),
                   name="h.html")
assert [f["value"]["title"] for f in hl["facts"] if f["kind"] == "highlight"] == ["2 Wheels"]
# 20. every place says when: hometown (from, born, a high school), current (lives, a present-tense job or school), else unknown
W = {(f["value"]["city"], f["value"]["when"]) for f in extract.bio("Grew up in Joplin, Missouri\nLives in Tulsa, OK\nWorks at Acme Corp in Tulsa, OK\nFormerly of Wichita, Kansas")
     if f["kind"] == "place"}
assert {("Joplin", "hometown"), ("Tulsa", "current"), ("Wichita", "unknown")} <= W, W
# 21. obituaries and people-search pages as family facts: relation, spouse in parentheses, town, died first, funeral home
# and service date, the deceased's town as a hometown; a results page's relatives, associates and addresses with years
O = json.loads((F / "family" / "obits.json").read_text())
for o in O["dev"] + O["heldout"]:
    html = f"<html><body><article><p>{o['text']}</p></article></body></html>"
    fs = extract.parse(html.encode(), url="https://obits.example/x", name="o.html")["facts"]
    rel = [f["value"] for f in fs if f["kind"] == "relative"]
    for name, relation, spouse, city, dead in o["truth"]["relatives"]:
        assert any(r["name"] == name and r["relation"] == relation and r.get("spouse") == spouse and r.get("city") == city
                   and bool(r.get("deceased")) == dead for r in rel), (name, rel)
    assert any(f["kind"] == "place" and f["value"]["city"] == o["truth"]["home"] and f["value"]["when"] == "hometown" for f in fs)
    assert [f["value"] for f in fs if f["kind"] == "funeral_home"] == [{"name": o["truth"]["funeral"], "date": o["truth"]["service"]}]
assert extract.survivors("Survived by five grandchildren and many friends.") == []  # a count names no one
assert [f["value"]["city"] for f in extract.survivors("Survived by his daughter Mary O'Brien of St. Augustine.")] == ["St. Augustine"]
P = json.loads((F / "family" / "people.json").read_text())
for p in P["dev"] + P["heldout"]:
    fs = extract.parse(p["html"].encode(), url="https://people.example/x", name="p.html")["facts"]
    assert {f["value"]["name"] for f in fs if f["kind"] == "relative"} == set(p["truth"]["relatives"])
    assert {f["value"]["name"] for f in fs if f["kind"] == "associate"} == set(p["truth"]["associates"])
    got = {(a["city"], a.get("from"), a.get("to")) for f in fs if f["kind"] == "address" for a in [f["value"]]}
    assert {tuple(x) for x in p["truth"]["addresses"]} <= got, got
# 22. vehicles and routines from an account's posts: make, model, year, colour, what happened and when; a plate from its
# photos; routines said ("every Sunday at 10", "night shift 7p-7a") and places checked in at across months
L = json.loads((F / "profile" / "captions.json").read_text())
for c in L["dev"] + L["heldout"]:
    vs = [f["value"] for f in extract.vehicles(c["posts"])]
    rs = [f["value"] for f in extract.routines(c["posts"])]
    for typ, make, model, year, colour, event, date in c["truth"]["vehicles"]:
        assert any(v["type"] == typ and v["make"] == make and v["model"] == model and v["year"] == year and v["date"] == date
                   and (colour is None or v["colour"] == colour) and (event is None or v["event"] == event) for v in vs), (model, vs)
    for plate, state in c["truth"]["plates"]:
        assert any(v.get("plate") == plate and v.get("state") == state for v in vs)
    for what, day, time_, place in c["truth"]["routines"]:
        assert any(what in r["what"] or r["what"] in what for r in rs if (day is None or day in r["days"]) and
                   (time_ is None or r["time"] == time_) and (place is None or r["place"] == place)), (what, rs)
for t in ["Fit check before the party", "Need to focus this week", "Golf with dad every Sunday", "Edge of the world",
          "Monster energy and a nap", "Model 3 years in a row", "The scout troop camped out", "Kicks on fire"]:
    assert extract.vehicles([{"url": "u", "posted_at": "2026-01-01", "text": t}]) == [], t  # everyday words, not vehicles
for t in ["Shift happens", "Always late to class", "Sunday funday", "I swim in debt every month"]:
    assert extract.routines([{"url": "u", "posted_at": "2026-01-01", "text": t}]) == [], t
# 23. contact facts, each mine or not: disguised emails, phones with their region, accounts, domains; CVs as PDFs
CP = json.loads((F / "contact" / "pages.json").read_text())
for pg in CP["dev"] + CP["heldout"]:
    fs = extract.parse(pg["html"].encode(), url=pg["url"], name="p.html")["facts"]
    key = lambda f: f"{f['value']['platform']}:{f['value']['handle']}".lower() if f["kind"] == "account" else str(f["value"]).lower()
    have = {(f["kind"], key(f)): f for f in fs if f["kind"] in ("email", "phone", "account", "domain")}
    for kind, items in (("email", pg["truth"]["emails"]), ("account", pg["truth"]["accounts"]), ("domain", pg["truth"]["domains"])):
        for v, mine in items:
            assert have[(kind, v.lower())]["mine"] is mine, (pg["url"], kind, v)
    for v, mine, region in pg["truth"]["phones"]:
        if v != "+447700900123":  # a number from the UK's range kept for TV and film: never a valid number
            assert have[("phone", v)]["mine"] is mine and have[("phone", v)]["region"] == region
    mine_truth = {(k, v.lower()) for k, items in (("email", pg["truth"]["emails"]), ("account", pg["truth"]["accounts"]),
                                                   ("domain", pg["truth"]["domains"])) for v, m in items if m}
    assert not [k for k, f in have.items() if f["mine"] is True and k[0] != "phone" and k not in mine_truth], pg["url"]
assert extract.deobfuscate("dev dot okonkwo at gmail dot com") == "dev.okonkwo@gmail.com"
assert extract.deobfuscate("j o r d a n @ p i x e l f o x . c o") == "jordan@pixelfox.co"
assert not [f for f in extract.contacts("TikTok - 52.1K Likes | on Instagram and TikTok", mine=True) if f["kind"] == "account"]
CV = json.loads((F / "contact" / "cvs.json").read_text())
for i, cv in enumerate(CV["dev"] + CV["heldout"]):
    split, n = ("dev", i + 1) if i < len(CV["dev"]) else ("heldout", i + 1 - len(CV["dev"]))
    pg = extract.parse((F / "contact" / f"cv_{split}_{n}.pdf").read_bytes(), name="cv.pdf")
    fs, t = pg["facts"], cv["truth"]
    assert pg["document"]["kind"] == "cv" and any(f["kind"] == "name" and f["value"] == t["name"] for f in fs)
    assert any(f["kind"] == "email" and f["value"] == t["email"] and f["mine"] for f in fs)
    assert any(f["kind"] == "phone" and f["value"] == t["phone"] and f["mine"] for f in fs)
    for org, a, b in t["employers"]:
        assert any(f["kind"] == "employer" and f["value"] == org and f.get("from") == a and f.get("to") == b for f in fs), org
    for nm, a, b in t["schools"]:
        assert any(f["kind"] == "school" and f["value"]["name"] == nm and f["value"].get("from") == a and f["value"].get("to") == b
                   for f in fs), nm
# 24. every kind as a dig lead for steer, and an account's own posts as facts (transcripts, slide text, photos, comments)
post = {"url": "https://ig.example/p/z", "posted_at": "2026-05-01", "text": "Sunday ride IG: @rider.two",
        "extra": {"slide_text": ["Bookings: zed [at] zedrides [dot] com"],
                  "transcript_times": {"m1": [[3.0, "Me and my brother Jake took the new R6 out."], [6.0, "We ride every Sunday at Lake Eola."]]},
                  "facts": [{"kind": "text_in_image", "value": {"text": "QRT 58K", "role": "plate", "state": "Florida"}, "quote": "QRT 58K"},
                            {"kind": "text_in_image", "value": {"text": "IRON TEMPLE", "role": "business_name"}, "quote": "IRON TEMPLE"}]},
        "visible_comments": [{"author": "Rosa Vale", "handle": "rosav", "text": "Love you son, be safe!", "posted_at": "2026-05-01"}]}
got = {(x["kind"], x["value"]) for x in extract.leads(extract.from_posts([post], {"handles": ["zed"]}))}
assert {("relative", "Jake"), ("relative", "Rosa Vale"), ("vehicle", "Yamaha R6"), ("vehicle", "plate QRT 58K (Florida)"),
        ("venue", "IRON TEMPLE"), ("venue", "Lake Eola"), ("handle", "rider.two"), ("email", "zed@zedrides.com"),
        ("link", "https://zedrides.com")} <= got, got
obit = extract.parse(f"<html><body><p>{O['dev'][0]['text']}</p></body></html>".encode(), url="https://obits.example/x")["facts"]
assert {"Dorian Penwick", "Ruth Ames"} <= {x["value"] for x in extract.leads(obit) if x["kind"] == "relative"}  # about "other", still a lead
foot = extract.parse(CP["dev"][0]["html"].encode(), url=CP["dev"][0]["url"])["facts"]
assert "support@linkhub.example" not in {x["value"] for x in extract.leads(foot)}  # a footer's email is never a lead
# 25. the cache is UTF-8 on every machine: Windows' default (cp1252) broke reading back pages with ’ ° – (3 of 9 on the PC)
import re as _re
for src in (Path(extract.__file__).parent).glob("*.py"):
    for m in _re.finditer(r"\.(read_text|write_text)\(([^()]*(?:\([^()]*\))?[^()]*)\)", src.read_text(encoding="utf-8")):
        assert "encoding" in m[2] or m[1] == "read_text" and "f.name" in m[2], (src.name, m[0])
# 26. family the way people write it in comments: possessive, vocative, own replies, Spanish; slang flagged; fans kept out
K = json.loads((F / "comments" / "kin.json").read_text())
for key in ("normal", "big", "heldout"):
    t = K[key]
    got = {(f["value"].get("handle"), f["value"]["relation"]): f["value"] for f in
           extract.comments(t["thread"], t["post"], K["subject"], size=t.get("size")) if f["kind"] == "relative"}
    want = {(h, r): (sl, po) for h, r, sl, po in t["truth"]}
    assert set(got) <= set(want), (key, set(got) - set(want))  # nothing that isn't family
    assert len(set(want) - set(got)) <= (1 if key == "heldout" else 0), (key, set(want) - set(got))
    assert all(bool(got[k].get("slang")) == want[k][0] and bool(got[k].get("possible")) == want[k][1] for k in got)
# 27. a creator's life story from their own videos (model stubbed): only quoted, first-person facts survive; cached
import asyncio
from hunt.extract import model as _llm
_posts = [{"url": "https://tt.example/v/1", "posted_at": "2026-02-03", "caption": "storytime",
           "transcript": "I grew up in Wichita, Kansas. My dad drove trucks for Coleman. I'm from Spokane, Washington, but I live in "
                         "Portland now with my boyfriend Sam. Maybe someday I'll move to Austin. I'm 29 and my birthday is April 23rd."}]
_answer = {"facts": [
    {"post": "P1", "kind": "place", "value": "Wichita", "quote": "I grew up in Wichita"},
    {"post": "P1", "kind": "employer", "value": "Coleman", "quote": "My dad drove trucks for Coleman"},  # the dad's job
    {"post": "P1", "kind": "place", "value": "Portland", "quote": "I live in Portland now"},
    {"post": "P1", "kind": "place", "value": "Austin", "quote": "Maybe someday I'll move to Austin"},  # a maybe
    {"post": "P1", "kind": "relative", "value": "Sam", "relation": "boyfriend", "quote": "my boyfriend Sam"},
    {"post": "P1", "kind": "employer", "value": "Boeing", "quote": "I work at Boeing"},  # not in the post
    {"post": "P1", "kind": "age", "value": "29", "quote": "I'm 29"},
    {"post": "P1", "kind": "birthday", "value": "", "quote": "my birthday is April 23rd"}]}
_calls = []
async def _fake(body, model=None):
    _calls.append(model)
    return _answer, "stub"
_llm._ask = _fake
from hunt import vlm as _vlm, detective as _det
async def _free():
    return False
_was = (_vlm.CHAT_HOST, _det._describer_loaded)
_vlm.CHAT_HOST, _det._describer_loaded = "http://pc.example:8090", _free
fs, st = asyncio.run(extract.life_story(_posts))
got = {(f["kind"], json.dumps(f["value"], sort_keys=True) if isinstance(f["value"], dict) else str(f["value"])) for f in fs}
places = {f["value"]["city"]: f["value"]["when"] for f in fs if f["kind"] == "place"}
assert places == {"Wichita": "hometown", "Portland": "current"}, places
assert not any(f["kind"] == "employer" for f in fs) and st["dropped"] == 3
assert ("age", "29") in got and any(f["kind"] == "birthday" and f["value"] == {"month": 4, "day": 23} for f in fs)
assert any(f["kind"] == "relative" and f["value"] == {"name": "Sam", "relation": "boyfriend"} for f in fs)
assert all(f["quote"] in _posts[0]["transcript"] and f["url"] == "https://tt.example/v/1" and f["date"] == "2026-02-03" for f in fs)
fs2, st2 = asyncio.run(extract.life_story(_posts))
assert st2["cached"] == 1 and len(_calls) == 1 and len(fs2) == len(fs)  # a re-run reads nothing twice
assert callable(extract.story) and len(asyncio.run(extract.story(_posts, {"names": ["X"]}))) == len(fs)  # creator mode's call
assert extract.story.stats["cached"] == 1
import importlib as _il
_st = _il.import_module("hunt.extract.story")
_p2 = [{**_posts[0], "url": "https://tt.example/v/2", "extra": {"frame_text": [[1.0, "I'm 29"], [2.0, "I'm 29"], [3.0, "Wichita kid"]]}}]
assert _st._words(_p2[0]).endswith("on screen: I'm 29 / Wichita kid")  # on-screen words through the video are read too
async def _busy():
    return True
_vlm.CHAT_HOST, _det._describer_loaded = "http://pc.example:8090", _busy  # a footage scan holds the PC's card
_n = len(_calls)
fs3, st3 = asyncio.run(extract.life_story(_p2))
assert len(_calls) == _n and fs3 == [] and str(st3["stopped"]).startswith("the PC's card holds the picture describer"), st3
_det._describer_loaded = _free
fs3, st3 = asyncio.run(extract.life_story(_p2))
assert _calls[-1] == _vlm.CHAT_MODEL and fs3, (_calls[-1], st3)  # the chat model reads it, never the describer
async def _empty(body, model=None):
    return None, model
_llm._ask = _empty
_p3 = [{**_posts[0], "url": "https://tt.example/v/3", "caption": "part 2"}]
fs4, st4 = asyncio.run(extract.life_story(_p3))
assert fs4 == [] and "gave no answer" in st4.get("error", ""), st4  # a model that answers nothing is an error, not "kept 0"
_vlm.CHAT_HOST = ""
fs4, st4 = asyncio.run(extract.life_story(_p3))
assert st4["calls"] == 0 and "HUNT_CHAT_HOST unset" in st4.get("error", ""), st4  # no chat server: never the describer
# 27b. the investigator's usual claimants: Facebook text posts, and what family and friends wrote on their page (model stubbed)
_W = json.loads((Path(__file__).parent.parent / "fixtures/extract/story/wall.json").read_text())["people"][0]
_vlm.CHAT_HOST = "http://pc.example:8090"
_seen_prompts = []
async def _wall(body, model=None):
    text, sys_ = body["messages"][1]["content"], body["messages"][0]["content"]
    _seen_prompts.append(("others" if "THE SUBJECT (Marco Ruiz)" in sys_ else "own", text.count("[P")))
    import re as _re
    blocks = {m[1]: m[2] for m in _re.finditer(r"\[P(\d+)\]([^\[]*)", text)}
    at = lambda q: next((f"P{i}" for i, t in blocks.items() if q.lower() in t.lower()), "P9")  # the post that holds the quote
    fix = lambda r: {"facts": [{**f, "post": at(f["quote"])} for f in r["facts"]]}
    if "THE SUBJECT" not in sys_:  # their own posts: the CDL post, Omaha winters, the Silverado
        return fix({"facts": [{"post": "P1", "kind": "employer", "value": "Werner Enterprises", "quote": "Starting at Werner Enterprises on Monday"},
                          {"post": "P3", "kind": "place", "value": "Grand Island", "quote": "Grew up in Grand Island"},
                          {"post": "P3", "kind": "place", "value": "Omaha", "quote": "Omaha is home now"}]}), model
    return fix({"facts": [  # Linda's, Sofia's, Dan's
        {"post": "P1", "kind": "employer", "value": "Werner", "relation": "son", "quote": "he passed his CDL test and just got hired at Werner"},
        {"post": "P1", "kind": "milestone", "value": "passed his CDL test", "relation": "son", "quote": "he passed his CDL test"},
        {"post": "P1", "kind": "milestone", "value": "buy a house", "relation": "son", "quote": "Next he wants to buy a house"},  # a plan
        {"post": "P2", "kind": "age", "value": "31", "relation": "brother", "quote": "Happy 31st birthday little brother"},
        {"post": "P2", "kind": "employer", "value": "the bank", "relation": "", "quote": "I'm stuck at the bank all week"},  # Sofia's own
        {"post": "P3", "kind": "employer", "value": "UPS", "relation": "", "quote": "My buddy Chris just started at UPS too"}]}), model  # Chris's
_llm._ask = _wall
fw, sw = asyncio.run(extract.life_story(_W["posts"], subject=_W["subject"]))
assert [k for k, _ in _seen_prompts] == ["own", "others"] and sw["by_others"] == 3, (_seen_prompts, sw)
by = {(f["kind"], json.dumps(f["value"], sort_keys=True) if isinstance(f["value"], dict) else str(f["value"])): f for f in fw}
assert ("employer", "Werner") in by and by[("employer", "Werner")]["written_by"] == "Linda Ruiz" and by[("employer", "Werner")]["current"] is True, (sorted(by), sw, [(f["kind"], f["value"], f.get("current")) for f in fw])
assert by[("employer", "Werner")]["about"] == "subject" and by[("employer", "Werner")]["writer_calls_them"] == "son"
assert by[("age", "31")]["written_by"] == "Sofia Ruiz"
kin = {f["value"]["name"]: f["value"]["relation"] for f in fw if f["kind"] == "relative"}
assert kin == {"Linda Ruiz": "parent", "Sofia Ruiz": "sibling"}, kin  # "my son" by Linda; "Happy birthday little brother" by Sofia
assert not any(str(f["value"]) in ("UPS", "the bank") or "house" in str(f["value"]) for f in fw), fw  # others' lives, a plan
assert not any(f.get("written_by") for f in fw if f["url"].endswith(("/101", "/102", "MRZ106/")))  # their own posts stay theirs
assert _st.said(by[("employer", "Werner")]) == ("A post by Linda Ruiz dated February 20, 2026 says: \u201cSo proud of my son Marco, he passed his "
                                               "CDL test and just got hired at Werner!\u201d")
assert _st.said(by[("employer", "Werner Enterprises")]).startswith("A post dated January 14, 2026 says:")
_pet = {"kind": "pet", "value": "Biscuit", "quote": "Biscuit loves the desert already"}
_dp = {"url": "https://www.instagram.com/p/DWH205/", "posted_at": "2026-02-14", "text": "Biscuit loves the desert already. Best rescue pup ever."}
assert _st._check(_pet, _st._words(_dp)) and _st._facts(_pet, _dp, "m")[0]["value"] == {"name": "Biscuit", "species": "dog"}  # no "my" needed
_pp = extract.story_parts(fw)
assert {r["name"] for r in _pp["relatives"]} == {"Linda Ruiz", "Sofia Ruiz"} and any("by Linda Ruiz" in w for w in _pp["work"])
_llm._ask = _fake
_vlm.CHAT_HOST, _det._describer_loaded = _was
_stored = [{"url": "https://tt.example/v/1", "posted_at": "2026-02-03", "text": "", "extra": {"facts": fs}}]  # as creator mode keeps them
_l = {(x["kind"], x["value"]) for x in extract.leads(extract.from_posts(_stored))}
assert {("hometown", "Wichita"), ("city", "Portland"), ("relative", "Sam")} <= _l, _l
# 28. vehicles in their own pictures (describer stubbed): kept only when theirs, described, merged with what they said
import subprocess as _sp
from PIL import Image as _Im
_dir = Path(os.environ["HUNT_HOME"]) / "seen-case"
(_dir / "media").mkdir(parents=True, exist_ok=True)
for _n, _c in (("truck", (240, 240, 240)), ("street", (200, 30, 30)), ("bike", (30, 30, 200))):
    _Im.new("RGB", (64, 48), _c).save(_dir / "media" / f"{_n}.jpg")
from hunt import reel as _reel
_sp.run([_reel.ffmpeg(), "-v", "error", "-loop", "1", "-i", str(_dir / "media" / "truck.jpg"), "-t", "4", "-r", "5",
         "-pix_fmt", "yuv420p", "-vf", "scale=64:48", "-y", str(_dir / "media" / "drive.mp4")], check=True)
_ford = {"vehicle": "yes", "type": "pickup truck", "colour": "white", "make": "Ford", "model": "", "years": "2015-2019",
         "plate": "", "person": "beside", "who": "man"}
async def _look(path):
    name = Path(path).name
    if name.startswith(("truck", "drive")):
        return _ford
    if name.startswith("street"):
        return {**_ford, "colour": "red", "make": "", "type": "car", "person": "none"}  # someone else's car behind them
    return {"vehicle": "yes", "type": "motorcycle", "colour": "blue", "make": "", "model": "", "years": "", "plate": "",
            "person": "none", "who": "person"}
_vposts = [{"url": "https://tt.example/v/1", "posted_at": "2026-03-03", "text": "storytime", "media": [{"kind": "image", "file": "media/truck.jpg"}]},
           {"url": "https://tt.example/v/2", "posted_at": "2026-03-04", "text": "coffee run", "media": [{"kind": "image", "file": "media/street.jpg"}]},
           {"url": "https://tt.example/v/3", "posted_at": "2026-03-05", "text": "my new bike is here", "media": [{"kind": "image", "file": "media/bike.jpg"}]},
           {"url": "https://tt.example/v/4", "posted_at": "2026-03-06", "text": "", "media": [{"kind": "video", "file": "media/drive.mp4", "duration": 4}]}]
_vposts[2]["extra"] = {"slide_text": ["nnja 400"]}
_hints = {}
async def _look2(path, words=""):
    _hints[Path(path).name] = words
    return await _look(path)
seen_facts, seen_st = asyncio.run(extract.vehicles_seen(_vposts, _dir, ask=_look2))
assert _hints.get("bike.jpg") == "nnja 400" and not _hints.get("truck.jpg"), _hints  # the OCR'd badge goes to the describer
by_url = {f["url"]: f for f in seen_facts}
assert set(by_url) == {"https://tt.example/v/1", "https://tt.example/v/3", "https://tt.example/v/4"} and seen_st["not_theirs"] == 1, seen_st
assert by_url["https://tt.example/v/1"]["quote"] == "A photo posted March 3, 2026 shows a man standing beside a white Ford pickup truck."
assert by_url["https://tt.example/v/3"]["quote"].endswith("The post says \u201cmy new bike\u201d.")
assert by_url["https://tt.example/v/4"]["quote"].startswith("A video posted March 6, 2026 shows") and by_url["https://tt.example/v/4"]["media"]["at"] is not None
assert sum(f["url"] == "https://tt.example/v/4" for f in seen_facts) == 1  # three frames of one truck: one sighting
_suv = _dir / "media" / "suv.jpg"
_Im.new("RGB", (64, 48), (90, 90, 90)).save(_suv)
async def _look3(path, words=""):
    return {"vehicle": "yes", "type": "SUV", "colour": "grey", "make": "", "model": "", "years": "", "plate": "", "person": "beside", "who": "woman"}
_pv = [{"url": "https://tt.example/v/5", "posted_at": "2026-03-07", "text": "loading up the Honda Pilot for the trip", "media": [{"kind": "image", "file": "media/suv.jpg"}]}]
_order = []
async def _look4(path, words=""):
    _order.append(Path(path).name)
    return await _look3(path)
_pv2 = [{"url": "https://tt.example/v/6", "posted_at": "2026-03-08", "text": "coffee", "media": [{"kind": "image", "file": "media/street.jpg"}]}] + _pv
asyncio.run(extract.vehicles_seen(_pv2, _dir, ask=_look4, most=1))
assert _order == ["suv.jpg"], _order  # a post that names a vehicle is looked at first, before the budget runs out
_f5 = asyncio.run(extract.vehicles_seen(_pv, _dir, ask=_look3))[0]
_bk = [{"url": "https://tt.example/v/7", "posted_at": "2026-03-09", "text": "sunday", "extra": {"slide_text": ["@ridergram nnja 400"]},
        "media": [{"kind": "image", "file": "media/bike.jpg"}]}]
async def _look5(path, words=""):
    return {"vehicle": "yes", "type": "motorcycle", "colour": "green", "make": "", "model": "", "years": "", "plate": "", "person": "on", "who": "man"}
_f7 = asyncio.run(extract.vehicles_seen(_bk, _dir, ask=_look5))[0][0]
assert (_f7["value"]["make"], _f7["value"]["model"]) == ("Kawasaki", "Ninja") and _f7["quote"].endswith("Text read on screen near it: \u201cnnja\u201d."), _f7
_seen = _il.import_module("hunt.extract.seen")
assert _seen._badge("nnja", "car") is None and _seen._badge("stay focus", "car") is None  # wrong kind; an everyday word alone
assert _f5[0]["value"]["make"] == "Honda" and _f5[0]["value"]["model"] == "Pilot", _f5  # no badge seen: the post's words name it
assert _f5[0]["quote"] == "A photo posted March 7, 2026 shows a woman standing beside a grey Honda Pilot SUV. The post says \u201cloading up the Honda Pilot for the trip\u201d.", _f5[0]["quote"]
spoken = {"kind": "vehicle", "value": {"make": "Ford", "model": "F-250", "year": 2016}, "by": "model:gemma",
          "quote": "It's just me and my truck right now, a 2016 Ford F-250.", "url": "https://tt.example/v/9", "date": "2026-01-08"}
veh = extract.story_parts([spoken] + seen_facts)["vehicles"]
assert len(veh) == 2, veh  # the Ford said and seen is one vehicle; the blue motorcycle its own
assert veh[0].startswith("A video posted January 8, 2026 says: \u201cIt's just me and my truck right now, a 2016 Ford F-250.\u201d")
assert "white Ford pickup truck" in veh[0] and "blue Kawasaki Ninja motorcycle" in veh[1], veh  # its slide reads "nnja 400"
print("ok")
