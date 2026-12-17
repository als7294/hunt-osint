"""Self-check for the detective's own pass (hunt/detective.py think): the investigator's moves, the facts check, the note.
No model, no network: the profile reader and the fan-out are stand-ins. All people fictional."""

import asyncio
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # leave no temp case data behind
os.environ.pop("HUNT_CHAT_HOST", None)

from hunt import detective, followup, search  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402
from hunt import browser  # noqa: E402


async def _no_live_tab(*a, **k):  # a test never opens a real page (people-search sites included)
    raise RuntimeError("no live pages in a test")
browser.tab = _no_live_tab  # noqa: E305
from hunt import recordsmap  # noqa: E402


async def _no_live_records(*a, **k):  # nor a county search page
    return {"free": [], "paid": [], "blocked": []}
real_query_place, recordsmap.query_place = recordsmap.query_place, _no_live_records  # noqa: E305

# reading birthdays as she does: month and day, English or Spanish, only beside a birthday word
assert detective.birthdays("Ocala FL | bday 3/14")[0][:2] == (3, 14)
assert detective.birthdays("cumpleaños 14 de marzo 🎂")[0][:2] == (3, 14)
assert detective.birthdays("Birthday: March 14")[0][:2] == (3, 14)
assert detective.birthdays("open 3/14 to 4/20") == []  # a bare date is anything
assert detective._states_in("Ocala, FL") == {"FL"} and detective._states_in("Denver, Colorado") == {"CO"}
assert detective._states_in("LIVE IN OCALA") == set()  # 'IN' as a word isn't Indiana
# names as people write them: a nickname, an initial, a slip, an emoji; never another real name
from hunt import pivot  # noqa: E402
fits = lambda full, shown: detective.name_fits(detective.subject([full]), pivot._words(shown))  # noqa: E731
assert fits("Elizabeth Beck", "Liz Beck") and fits("Richard Manning", "R. Manning") and fits("Judith Park", "Jduith Park")
assert fits("Steven Perry", "🌴 Steven Perry") and fits("Jessica Morrison", "Jess Morrison")
assert not fits("Mark Smith", "Mary Smith") and not fits("Mark Smith", "Mark Jones")

case = Case.create("Detective next test")
case.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL"), Seed("email", "dquill77@example.com")])
case.set_details(subject_dob="1990-03-14")
seed = Seed("name", "Dorian Quill")
IG = "https://www.instagram.com/dq_boats/"
case.add_finding(Finding("instagram", seed, "Instagram", IG,
                         {"fullname": "Dorian Quill", "bio": "Ocala, FL. Captain of the Reel Quill. tiktok @reelquill · bday 3/14",
                          "location": "Ocala, FL"}))
case.add_finding(Finding("facebook", seed, "Facebook", "https://www.facebook.com/dorian.quill.co",
                         {"fullname": "Dorian Quill", "bio": "Birthday: July 2", "location": "Boulder, Colorado"}))
case.db.commit()

reads, searched = [], []


async def read_profile(http, c, case_):  # TikTok @reelquill exists and names the Instagram back
    reads.append(c["url"])
    return {"fullname": "Dorian Q", "bio": "ig @dq_boats", "private": False} if "reelquill" in c["url"] else {}


async def fan_out(case_, seeds, emit):
    searched.extend(s.value for s in seeds)

async def insite(url):  # the free reader isn't here in tests
    return {}

followup.read_profile, followup._insite, search.fan_out = read_profile, insite, fan_out
events = []
state = asyncio.run(detective.think(case, events.append))

# the investigator's order: the email front first (distinctive: it carries digits), then the bios of the accounts with the name and area
assert searched == ["dquill77"], searched
texts = [m["text"] for m in state["moves"]]
assert texts[0].startswith("Search the email front") and texts[1].startswith("Read 1 account"), texts  # the Colorado one is out
assert all(m["status"] == "done" for m in state["moves"]), state["moves"]
assert any(e.get("type") == "move" for e in events)

report = search.build(case)
by = {c["url"]: c for c in report["candidates"]}
tt = next(c for u, c in by.items() if "tiktok.com/@reelquill" in u)
ig_ties, tt_ties = by[IG]["ties"], tt["ties"]
# the TikTok the Instagram names, and names it back: a strong link both ways
assert any(t["kind"] == "link" and t["for"] and t["strong"] for t in tt_ties), tt_ties
assert any(t["kind"] == "link" and t["for"] for t in ig_ties), ig_ties
# her dead giveaway: the birthday month and day
assert any(t["kind"] == "birthday" and t["for"] for t in ig_ties), ig_ties
# her rule-outs, strong ties against: a birthday on another day, a state she never lived in
fb = by["https://www.facebook.com/dorian.quill.co"]["ties"]
assert any(t["kind"] == "birthday" and not t["for"] and t["strong"] for t in fb), fb
assert any(t["kind"] == "city" and not t["for"] and t["strong"] and "no address in CO" in t["text"] for t in fb), fb
assert by["https://www.facebook.com/dorian.quill.co"]["tier"] != "set"
# the note: plain, describe-only, saved for GET /next
assert state["note"] and not detective.forbidden(state["note"]), state["note"]
assert detective.next_state(case)["note"] == state["note"]
# the one-page brief: who, what fits, what was ruled out, what's unknown, her next three moves; describe-only
b = state["brief"]
assert set(b) == {"who", "fits", "ruled_out", "unknown", "next", "leads", "family"}, b
assert any(r["url"] == "https://www.facebook.com/dorian.quill.co" for r in b["ruled_out"]), b["ruled_out"]
assert any("relatives" in u for u in b["unknown"]), b["unknown"]  # nothing typed under people they know
assert 1 <= len(b["next"]) <= 3 and all(m["action"] in ("search", "likers", "records", "stop") for m in b["next"]), b["next"]
words = json.dumps(b)
assert not detective.forbidden(words) and "is them" not in words, words
assert "is them" not in state["note"] and "1 account shows a detail" in state["note"], state["note"]
# a second pass doesn't repeat what was tried
searched.clear()
asyncio.run(detective.think(case))
assert searched == [] and sum("reelquill" in u for u in reads) == 1, (searched, reads)
print("ok", state["note"])

# her records routes when the socials give nothing: each route's records for the name; a record that fits the file (the
# same date of birth) gives new seeds and the search goes on; a namesake's record gives nothing; "stop" names every route
assert detective.email_guesses("Dorian Quill", "1990-03-14")[:2] == ["dorian.quill90@gmail.com", "dorianquill90@gmail.com"]
assert detective.email_guesses("Dorian Quill", None) == []  # no birth year: a bare name's address is too often someone else's
cr = Case.create("records routes")
cr.add_seeds([Seed("name", "Dorian Quill"), Seed("dob", "1990-03-14"), Seed("location", "Miami, FL")])
cr.db.execute("insert or replace into meta values ('records', 'on')")
cr.db.commit()
ran, fanned = [], []
voter_hit = Finding("voter", Seed("name", "Dorian Quill"), "Florida voter roll", "https://example.test/voter#FL-1",
                    {"fullname": "Dorian Quill", "dob": "1990-03-14", "address": "9 Palm Ave, Ocala, FL 34470", "location": "Ocala, FL"})
namesake = Finding("parcels", Seed("name", "Dorian Quill"), "Parcels", "https://example.test/parcel/2",
                   {"fullname": "Dorian Quill", "dob": "1951-01-01", "address": "1 Elm St, Tampa, FL", "location": "Tampa, FL"})


async def fake_sources(case, names, seeds, emit):
    ran.append((names[0], [x.value for x in seeds]))
    return {"voter": [voter_hit], "parcels": [namesake]}.get(names[0], [])


async def fake_fan_out(case, seeds, emit):
    fanned.extend(x.value for x in seeds)


async def fake_people(case, emit, wait=45):
    ran.append(("people_search", []))
    return []


from hunt import peoplesearch  # noqa: E402
real_sources, real_fan, real_people = detective._run_sources, search.fan_out, peoplesearch.run
detective._run_sources, search.fan_out, peoplesearch.run = fake_sources, fake_fan_out, fake_people  # no live pages in a test
st = {"moves": []}
asyncio.run(detective.records_routes(cr, st, lambda e: None, __import__("time").monotonic() + 60))
assert [r[0] for r in ran] == ["voter", "licences", "people_search", "gravatar", "google_account", "parcels", "registries", "courts_fl"], ran
assert ran[3][1][0] == "dorian.quill90@gmail.com"  # the email route checks guessed addresses
assert fanned == ["9 Palm Ave, Ocala, FL 34470", "Ocala, FL"], fanned  # the voter record fits (same DOB); the namesake's parcel doesn't
assert {x.value for x in cr.seeds()} >= {"Ocala, FL"} and cr.derived().get("ocala, fl") == "https://example.test/voter#FL-1"
assert [m["status"] for m in st["moves"]] == ["done"] * 7, st["moves"]
assert all(not detective.forbidden(m["text"]) for m in st["moves"])
nm = detective.next_moves(cr, search.build(cr))
assert nm[-1]["action"] == "stop" or all(m["action"] != "records" for m in nm), nm  # every route ran: never offered again
assert detective.next_move(detective.case_subject(cr), "", "", [f"route:{r[0]}" for r in detective.ROUTES], [], []) == {
    "action": "stop", "value": "", "why": "every route ran with nothing new: " + ", ".join(r[2] for r in detective.ROUTES)}
# her public-records switch off holds the records routes back (her choice); the email route still runs; stop says so
ran.clear()
co = Case.create("records off")
co.add_seeds([Seed("name", "Dorian Quill"), Seed("dob", "1990-03-14"), Seed("location", "Miami, FL")])
co.db.execute("insert or replace into meta values ('records', 'off')")
co.db.commit()
asyncio.run(detective.records_routes(co, {"moves": []}, lambda e: None, __import__("time").monotonic() + 60))
assert [r[0] for r in ran] == ["gravatar", "google_account"], ran  # only the email route; no address exists, so no holehe
detective._mark(co, ["Dorian Quill Miami"])  # the name + city search ran too
last = detective.next_moves(co, search.build(co))[-1]
assert last["action"] == "stop" and "public records are off for this case" in last["why"] and not detective.forbidden(last["why"]), last
detective._run_sources, search.fan_out = real_sources, real_fan
# a source the first pass already asked (records on) isn't asked again: what it found is read back for the seeds
cp = Case.create("asked already")
cp.add_seeds([Seed("name", "Dorian Quill"), Seed("dob", "1990-03-14"), Seed("location", "Miami, FL")])
cp.add_finding(voter_hit)
cp.add_run("voter", Seed("name", "Dorian Quill"), "found", 1, 1, "")
cp.db.commit()
back = asyncio.run(detective._run_sources(cp, ("voter", "parcels"), [Seed("name", "Dorian Quill")], lambda e: None))
assert [b.url for b in back] == [voter_hit.url] and back[0].attrs["dob"] == "1990-03-14", back
assert [x.value for x, _ in detective.seeds_from(cp, back)] == ["9 Palm Ave, Ocala, FL 34470", "Ocala, FL"]
print("ok records routes")

# email guesses from the name and date of birth: birth-year forms and Gmail first, a nickname's forms, other domains
g = detective.email_guesses("Robert Quill", "1990-03-14")
assert g[0] == "robert.quill90@gmail.com" and "rob.quill90@gmail.com" in g and "robert.quill0314@gmail.com" in g, g[:12]
assert any(x.endswith("@yahoo.com") for x in g) and len(g) == detective.EMAIL_GUESSES == len(set(g)), len(g)
assert detective.email_guesses("Robert Quill", None) == []
# the email route: every guess on Gravatar, the Gmail ones on Google, holehe only on the ones that exist
ce = Case.create("email route")
ce.add_seeds([Seed("name", "Dorian Quill"), Seed("dob", "1990-03-14"), Seed("location", "Miami, FL")])
ce.db.commit()
asked = []


async def email_sources(case, names, seeds, emit):
    asked.append((names, len(seeds)))
    if names == ("gravatar",):
        return [Finding("gravatar", Seed("email", "dorian.quill90@gmail.com"), "Gravatar", "https://gravatar.com/dq90", {"fullname": "Dorian Quill"})]
    return []


real_sources, real_fan = detective._run_sources, search.fan_out
detective._run_sources, search.fan_out = email_sources, fake_fan_out
detective._mark(ce, [f"route:{r[0]}" for r in detective.ROUTES if r[0] != "emails"])
asyncio.run(detective.records_routes(ce, {"moves": []}, lambda e: None, __import__("time").monotonic() + 60))
assert asked == [(("gravatar",), detective.EMAIL_GUESSES), (("google_account",), detective.GOOGLE_GUESSES), (("user-scanner", "holehe"), 1)], asked
assert "dorian.quill90@gmail.com" in {x.value for x in ce.seeds()} and ce.derived()["dorian.quill90@gmail.com"] == detective.LEAD + "https://gravatar.com/dq90"  # made from the name: a lead
detective._run_sources, search.fan_out, peoplesearch.run = real_sources, real_fan, real_people

# the people-search route: read in the Hunt browser (a pasted page still works), never skipped to a stop
from hunt import peoplesearch  # noqa: E402
cps = Case.create("people search")
cps.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Miami, FL")])
cps.set_details(subject_dob=f"{__import__('datetime').date.today().year - 36}-01-02")
cps.db.execute("insert or replace into meta values ('records', 'on')")
cps.db.commit()
ls = {x["site"]: x["url"] for x in peoplesearch.links(cps)}
assert ls["TruePeopleSearch"] == "https://www.truepeoplesearch.com/results?name=Dorian+Quill&citystatezip=Miami%2C+FL", ls
assert ls["FastPeopleSearch"] == "https://www.fastpeoplesearch.com/name/dorian-quill_miami-fl" and ls["IDCrawl"].endswith("/dorian-quill")
detective._mark(cps, ["route:voter", "route:licences", "Dorian Quill Miami"])
nxt = detective.next_moves(cps, search.build(cps))[0]
assert nxt["action"] == "records" and nxt["value"] == "route:people_search", nxt  # read under the hood, no paste needed
page = """<div><h2>Dorian Quill</h2><p>Age 36</p><p>Lives in Hialeah, FL</p><p>Used to live in Ocala, FL</p>
<p>(305) 555-0199</p><p>dq.mia@example.test</p><p>Usernames: dq_mia</p><p>Relatives: Mara Quill</p></div>
<div><h2>Dorian Quill</h2><p>Age 71</p><p>Lives in Tampa, FL</p><p>(813) 555-0100</p></div>"""
got = peoplesearch.parse(page, cps)
assert [(p["age"], p["age_fits"]) for p in got] == [(36, True), (71, False)], got
assert got[0]["places"] == ["Hialeah, FL", "Ocala, FL"] and got[0]["phones"] == ["(305) 555-0199"] and got[0]["emails"] == ["dq.mia@example.test"]
assert got[0]["usernames"] == ["dq_mia"], got[0]
took = peoplesearch.take(cps, "TruePeopleSearch", page)
assert took["listings"] == 2 and took["fitting"] == 1 and {s["value"] for s in took["seeds"]} == {"Hialeah, FL", "Ocala, FL", "(305) 555-0199", "dq.mia@example.test", "dq_mia"}, took
assert "(813) 555-0100" not in {x.value for x in cps.seeds()}  # the 71-year-old namesake gives nothing
assert cps.derived()["dq_mia"] == ls["TruePeopleSearch"] and "route:people_search" in detective._tried(cps)
# a listing 2-3 years off (a stale listing) is a lead to confirm, never dropped; nearest age first; every listing counted
page2 = """<div><h2>Dorian Quill</h2><p>Age 39</p><p>Lives in Doral, FL</p><p>(305) 555-0177</p></div>
<div><h2>Dorian Quill</h2><p>Age 35</p><p>Lives in Kendall, FL</p></div><div><h2>Dorian Quill</h2><p>Lives in Miami, FL</p></div>"""
assert [p["age_off"] for p in peoplesearch.parse(page2, cps)] == [1, 3, None]
t2 = peoplesearch.take(cps, "FastPeopleSearch", page2)
assert (t2["listings"], t2["fitting"], t2["near"], t2["no_age"]) == (3, 1, 1, 1), t2
assert {(s["value"], s["lead"]) for s in t2["seeds"]} == {("Kendall, FL", False), ("Doral, FL", True), ("(305) 555-0177", True)}, t2
assert cps.derived()["doral, fl"] == detective.LEAD + ls["FastPeopleSearch"]
print("ok email guesses and people search")

# under the hood: the Hunt browser reads each site; a bot check goes to Help Hunt and is never touched
import asyncio  # noqa: E402

class _Page:
    def __init__(self, body): self.body = body
    async def wait_for_timeout(self, ms): pass
    async def inner_text(self, sel, timeout=0): return self.body
    async def content(self): return f"<html><body>{self.body}</body></html>"


class _Tab:
    def __init__(self, body): self.id, self.page = "t1", _Page(body)


real_tab, real_call = browser.tab, browser.call
listing = "<h2>Dorian Quill</h2><p>Age 36</p><p>Lives in Coral Gables, FL</p><p>@dq_reel</p>" + "x" * 1000
bodies = {"TruePeopleSearch": "Just a moment... Verifying you are human", "FastPeopleSearch": listing,
          "IDCrawl": "Sorry, this page is not available."}  # a near-empty page is a block, not "nobody listed"
async def fake_tab(platform=None, url=None): return _Tab(bodies.get(platform, "nobody by that name " * 60))  # noqa: E302
async def fake_call(fn, *a, **k): return await fn(*a, **k)  # noqa: E302
browser.tab, browser.call, peoplesearch.WALL_S = fake_tab, fake_call, 0  # a fake page never clears: no wait
cr = Case.create("people search auto")
cr.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Miami, FL")])
cr.set_details(subject_dob=f"{__import__('datetime').date.today().year - 36}-01-02")
cr.db.commit()
evs = []
got = asyncio.run(peoplesearch.run(cr, evs.append, wait=5))
browser.tab, browser.call = real_tab, real_call
assert {x.value for x in got} == {"Coral Gables, FL", "dq_reel"}, got
assert not [e for e in evs if e["type"] == "needs_human"], evs  # a walled site is never handed to her
held = json.loads(cr.meta(peoplesearch.KEY))
assert {x["site"] for x in held if not x.get("walled")} == {"FastPeopleSearch", "ThatsThem", "ZabaSearch"}
assert {x["site"] for x in held if x.get("walled")} == {"IDCrawl", "TruePeopleSearch"}  # skipped, noted quietly
print("ok people search under the hood")

# the source-finder in her property and court routes: a row with the file's date of birth gives its town; a namesake's nothing
rows = [{"cells": ["QUILL, DORIAN", "03/14/1990", "Ocala, FL"], "text": "QUILL, DORIAN | 03/14/1990 | Ocala, FL"},
        {"cells": ["QUILL, DORIAN", "01/01/1951"], "text": "QUILL, DORIAN | 01/01/1951 | Tampa, FL"}]
cs2 = Case.create("county pages")
cs2.add_seeds([Seed("name", "Dorian Quill"), Seed("dob", "1990-03-14"), Seed("location", "Miami, FL")])
cs2.db.commit()
async def fake_place(st, county, name, types=None):  # noqa: E302
    assert (st, types) == ("FL", ("court",)), (st, types)
    return {"free": [{"type": "court", "name": "Clerk", "url": "https://clerk.test", "results": {"rows": rows, "url": "https://clerk.test/r", "site": "clerk.test", "shot": b"\x89PNG fake"}},
                     {"type": "court", "name": "Walled", "url": "https://w.test", "results": {"rows": [], "needs_human": "https://w.test"}}],
            "paid": [], "blocked": []}
recordsmap.query_place, evs = fake_place, []
found = asyncio.run(detective.records_sites(cs2, ("court",), "Dorian Quill", evs.append, 30))
recordsmap.query_place = _no_live_records
assert [(f.attrs["dob"], f.attrs["location"]) for f in found] == [("1990-03-14", "Ocala, FL"), ("1951-01-01", "Tampa, FL")], found
assert [x.value for x, _ in detective.seeds_from(cs2, found)] == ["Ocala, FL"]
# the results page's screenshot rides on that site's source event as `doc` (the Hunting page shows it in the tile)
doc = next(e["doc"] for e in evs if e["type"] == "source" and e.get("source") == "Clerk")
assert doc.startswith(f"/evidence/{cs2.name}/") and doc.endswith(".png") and (cs2.dir / "evidence" / doc.rsplit("/", 1)[1]).is_file()
assert json.loads(cs2.meta("records_searched"))[0]["results"]["doc"] == doc  # and in her records list, never the bytes
# a records source's finding with a saved page shot: its event carries that doc too
cs2.add_finding(Finding("courts_fl", Seed("name", "Dorian Quill"), "Court", "https://court.test/c/1", {}))
cs2.add_capture(cs2.rows("select id from findings where url = 'https://court.test/c/1'")[0]["id"], b"\x89PNG court", "<p>x</p>")
assert detective.record_doc(cs2, "https://court.test/c/1").endswith(".png") and detective.record_doc(cs2, "https://none.test") is None
# a county's own page: every row is in the county, so only the file's town (or date of birth) fits, and only with her full name
cty = detective.site_rows([{"text": "QUILL DORIAN | 9 Elm St | Hialeah, FL"}], "https://pa.test", "pa.test")  # Miami-Dade, not Miami
assert detective.seeds_from(cs2, cty) == []
assert detective._names_row({"text": "QUILL DORIAN J | Ocala, FL"}, "Dorian Quill") and not detective._names_row({"text": "QUILL MAX"}, "Dorian Quill")
parcel = detective.site_rows([{"text": "QUILL DORIAN | 100 FICTION AVE | Ocala, FL", "address": "100 FICTION AVE"}], "https://pa.test", "pa.test")
assert parcel[0].attrs["address"] == "100 Fiction Ave, Ocala, FL" and parcel[0].attrs["location"] == "Ocala, FL"
assert not [e for e in evs if e["type"] == "needs_human"] and any("Walled asked for a human check" in str(e.get("message")) for e in evs)  # noted, never handed to her
assert {x["name"] for x in json.loads(cs2.meta("records_searched"))} == {"Clerk", "Walled"}  # kept for her report
print("ok county search pages")

# a licence (FL DFS) with no date of birth fits when its business town is in the file's county: Doral is in Miami-Dade
cl2 = Case.create("dfs licence")
cl2.add_seeds([Seed("name", "Dorian Quill"), Seed("dob", "1990-03-14"), Seed("location", "Miami, FL")])
cl2.db.commit()
lic = [Finding("licences", Seed("name", "Dorian Quill"), "Florida insurance licence (DFS)", "https://dfs.test#W1",
               {"location": "Doral, FL", "county": "Miami-Dade", "email": "dquill@agency.test", "phone": "(305) 555-0101"}),
       Finding("licences", Seed("name", "Dorian Quill"), "Florida insurance licence (DFS)", "https://dfs.test#W2",
               {"location": "Tampa, FL", "county": "Hillsborough", "email": "other@agency.test"}),
       Finding("licences", Seed("name", "Dorian Quill"), "Florida insurance licence (DFS)", "https://dfs.test#W3",
               {"location": "Hialeah, FL", "email": "dq2@agency.test"})]  # no county field: from the town
pairs = detective.seeds_from(cl2, lic)
got = {x.value for x, _ in pairs}
assert got == {"Doral, FL", "dquill@agency.test", "(305) 555-0101", "Hialeah, FL", "dq2@agency.test"}, got
assert all(src.startswith(detective.LEAD) for _, src in pairs) and dict((x.value, s) for x, s in pairs)["dquill@agency.test"] == "lead:https://dfs.test#W1"
# a place alone may be a namesake's: a lead to confirm; a record with the file's date of birth is hers to search plainly
voter = [Finding("voter", Seed("name", "Dorian Quill"), "Florida voter roll", "https://voter.test#1",
                 {"dob": "1990-03-14", "location": "Tampa, FL", "email": "dq@voter.test"})]
assert {s for _, s in detective.seeds_from(cl2, voter)} == {"https://voter.test#1"}
crowd = lic + [Finding("licences", Seed("name", "Dorian Quill"), "Florida insurance licence (DFS)", "https://dfs.test#W4",
                       {"location": "Miami, FL", "email": "dq4@agency.test"})]
assert detective.seeds_from(cl2, crowd) == []  # three strangers fit by place: a common name, none of them is a lead
assert {s for _, s in detective.seeds_from(cl2, crowd + voter)} == {"https://voter.test#1"}  # the date-of-birth match still counts
print("ok licences in the file's county")

# email → Facebook: the Google account behind an email from the file gives a reference photo; every same-name profile
# is face-checked against it, however low it ranks; a guessed email's Google photo is not a reference
from hunt import face  # noqa: E402
cg = Case.create("google face")
cg.add_seeds([Seed("name", "Dorian Quill"), Seed("email", "dq.file@example.test")], typed=True)
cg.add_seeds([Seed("email", "dorian.quill90@gmail.com")], {"dorian.quill90@gmail.com": "https://gravatar.com/dq90"})
cg.add_finding(Finding("google_account", Seed("email", "dq.file@example.test"), "Google", "https://maps.google.com/c/1",
                       {"fullname": "Dorian Quill", "image": "https://lh3.example.test/file.jpg", "facts": []}))
cg.add_finding(Finding("google_account", Seed("email", "dorian.quill90@gmail.com"), "Google", "https://maps.google.com/c/2",
                       {"fullname": "Dorian Quill", "image": "https://lh3.example.test/guess.jpg", "facts": []}))
for url, full in (("https://www.facebook.com/dorian.quill.583921", "Dorian Quill"), ("https://www.facebook.com/mquill", "Mara Quill"),
                  ("https://www.tiktok.com/@dq", "Dorian Quill")):
    cg.add_finding(Finding("facebook_people", Seed("name", "Dorian Quill"), "Facebook", url,
                           {"fullname": full, "image": url.replace("https://www.", "https://img.") + ".jpg"}))
cg.db.commit()
assert detective.google_photos(cg) == [("dq.file@example.test", "https://lh3.example.test/file.jpg")]


class _Resp:
    content = b"\xff\xd8 a photo"
    def raise_for_status(self): pass  # noqa: E301


class _Client:
    def __init__(self, **k): pass
    async def __aenter__(self): return self  # noqa: E301
    async def __aexit__(self, *a): pass  # noqa: E301
    async def get(self, url): return _Resp()  # noqa: E301


async def fake_avatars(case, report, emit, top=40, most=150):
    for c in report["candidates"]:
        case.add_avatar(search.avatar_url(c["attrs"]), b"\xff\xd8 avatar " + c["url"].encode(), "0" * 16)
checked = []
def fake_verify(case, items):  # noqa: E301
    checked.extend(u for u, _ in items)
    return []
real = (detective.httpx.AsyncClient, search.avatars, face.verify_all)
detective.httpx.AsyncClient, search.avatars, face.verify_all = _Client, fake_avatars, fake_verify
st = {"moves": []}
n = asyncio.run(detective.google_faces(cg, search.build(cg), st, lambda e: None))
detective.httpx.AsyncClient, search.avatars, face.verify_all = real
assert sorted(checked) == ["https://www.facebook.com/dorian.quill.583921", "https://www.tiktok.com/@dq"] and n == 2, checked
assert len(json.loads(cg.meta("face_references"))) == 1 and json.loads(cg.meta("google_photos")) == ["https://lh3.example.test/file.jpg"]
assert st["moves"][-1]["status"] == "done" and not detective.forbidden(st["moves"][-1]["text"])
print("ok email google photo face check")

# over HTTP: the links, and a pasted page read into seeds (a job searches them)
import warnings  # noqa: E402
warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server  # noqa: E402

web = TestClient(server.make_app("t", 8124), base_url="http://127.0.0.1:8124", follow_redirects=False).__enter__()
web.get("/login?t=t")
JSON = {"origin": "http://127.0.0.1:8124", "content-type": "application/json"}
cw2 = Case.create("people search http")
cw2.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Miami, FL")])
cw2.db.commit()
got = web.get(f"/api/cases/{cw2.name}/people-search").json()
assert [x["site"] for x in got["links"]] == list(peoplesearch.SITES) and got["read"] == [], got
assert web.post(f"/api/cases/{cw2.name}/people-search", headers=JSON, json={"site": "IDCrawl", "text": " "}).status_code == 400
r = web.post(f"/api/cases/{cw2.name}/people-search", headers=JSON, json={"site": "IDCrawl", "text": "Dorian Quill\nOcala, FL\n@dq_boats"}).json()
assert r["listings"] == 1 and r["fitting"] == 1 and r.get("job"), r  # no date of birth in the file: a listing with no age counts
print("ok people search http")

# her order : LinkedIn early with the past employers in the file; a generic email front is checked too
from hunt import ids  # noqa: E402
cl = Case.create("linkedin")
cl.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Miami, FL"), Seed("employer", "Reel Quill Charters")])
cl.db.commit()


async def li_rows(queries):
    assert queries == ['site:linkedin.com/in "Dorian Quill" "Reel Quill Charters"'], queries
    return [{"searchQuery": {"term": queries[0]}, "organicResults": [
        {"url": "https://www.linkedin.com/in/dorianquill?trk=x", "title": "Dorian Quill - Captain - Reel Quill Charters | LinkedIn", "description": "Miami"},
        {"url": "https://www.linkedin.com/in/other", "title": "Pat Doe - Reel Quill Charters", "description": ""}]}]


real_rows, ids.web_rows = ids.web_rows, li_rows
sl = {"moves": []}
assert asyncio.run(detective.linkedin(cl, sl, lambda e: None)) == 1
li = json.loads(cl.rows("select attrs from findings where source = 'linkedin_employer'")[0]["attrs"])
assert [c["type"] for c in li["clues"]] == ["site_search", "employer"] and "Reel Quill Charters" in li["clues"][1]["quote"], li
assert asyncio.run(detective.linkedin(cl, sl, lambda e: None)) == 0  # once a case
ids.web_rows = real_rows
m = detective.next_move(detective.case_subject(cl), "Dorian Quill", "", [], [], ["info@reelquill.test"])
assert m["action"] == "search" and m["value"] == "info" and "carefully" in m["why"], m
print("ok her order")

# the post reader: what their own posts keep naming, ranked by platforms; family from family words, tags and commenters
from hunt import postleads  # noqa: E402
fake_posts = [
    {"platform": "facebook", "url": "https://www.facebook.com/p/1", "posted_at": "2026-07-04", "text": "Lake day with Sinker and the crew at Wekiwa Springs",
     "comments": [{"handle": "mara.quill", "author": "Mara Quill", "text": "love you son"}], "tagged": [], "place": "", "sound": ""},
    {"platform": "instagram", "url": "https://www.instagram.com/p/2", "posted_at": "2026-08-01", "text": "Sinker caught the big one @reelquill",
     "comments": [], "tagged": ["tob.q"], "place": "Wekiwa Springs", "sound": ""},
    {"platform": "instagram", "url": "https://www.instagram.com/p/3", "posted_at": "2026-09-01", "text": "Happy birthday to my brother @tob.q",
     "comments": [{"handle": "zed99", "author": "Zed", "text": "nice"}], "tagged": [], "place": "", "sound": ""},
    {"platform": "tiktok", "url": "https://www.tiktok.com/@dq/video/4", "posted_at": "2026-09-02", "text": "new desk setup @reelquill",
     "comments": [], "tagged": [], "place": "", "sound": ""}]
cpl = Case.create("post leads")
cpl.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL"), Seed("username", "dorian.quill")])
cpl.db.commit()
ld = asyncio.run(postleads.leads(cpl, fake_posts, use_model=False))
top = {x["text"]: x for x in ld}
assert top["Sinker"]["platforms"] == ["facebook", "instagram"] and top["Sinker"]["posts"] == 2, ld
assert top["reelquill"]["platforms"] == ["instagram", "tiktok"] and top["reelquill"]["kind"] == "handle", ld
assert ld[0]["text"] in ("Sinker", "reelquill", "Wekiwa Springs") and "Dorian" not in top and "Happy" not in top, ld
fam = postleads.family(cpl, fake_posts)
byw = {f["who"]: f for f in fam}
assert byw["tob.q"]["relation"] == "sibling" and byw["mara.quill"]["relation"] == "parent", fam  # "my brother @tob.q"; "love you son"
assert "zed99" not in byw and all(not detective.forbidden(e["quote"]) for f in fam for e in f["evidence"])
# a commenter who only shares the surname stays low however often (common surnames); a family word lifts them
sur = [{"platform": "instagram", "url": f"https://www.instagram.com/p/S{i}/", "text": "beach day", "tagged": [], "place": "",
        "sound": "", "comments": [{"handle": "rita.quill", "author": "Rita Quill", "text": "nice"}]} for i in range(5)]
assert {f["who"]: f["confidence"] for f in postleads.family(cpl, sur)}["rita.quill"] == "low"
sur[0]["comments"].append({"handle": "rita.quill", "author": "Rita Quill", "text": "love you son"})
r = {f["who"]: f for f in postleads.family(cpl, sur)}["rita.quill"]
assert (r["relation"], r["confidence"]) == ("parent", "medium"), r
real_rows2, real_fan2 = ids.web_rows, search.fan_out


async def one_hit(qs):
    return [{"searchQuery": {"term": qs[0]}, "organicResults": [{"url": "https://example.test/sinker", "title": "Sinker", "description": ""}]}]


ids.web_rows, search.fan_out = one_hit, fake_fan_out
evs = []
done_ = asyncio.run(postleads.follow(cpl, ld, evs.append, most=2))
sk = next(x for x in done_ if x["text"] == "Sinker")
assert sk["status"] == "done" and [m["text"] for m in sk["moves"]][:2] == ['Web search "Sinker" "Ocala"', "Check sinker as a username"], sk
assert any(e["type"] == "lead" and e["id"] == "sinker" and e["status"] == "checking" for e in evs)
assert json.loads(cpl.meta("post_leads"))[0]["status"] in ("done", "nothing")
ids.web_rows, search.fan_out = real_rows2, real_fan2
print("ok post leads and family")
