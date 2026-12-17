"""Self-check for hunt/circle.py. Offline: the free web search, Facebook's people search, the signed-in search and the
post readers are all faked; every person is fictional. Nothing here reaches Apify (Hunt doesn't use it)."""

import asyncio
import json
import os
import sqlite3
import tempfile

os.environ.setdefault("HUNT_OFFLINE", "1")  # run alone it would otherwise reach the real signed-in search and hang
os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # leave no temp case data behind

from pathlib import Path  # noqa: E402

import sys  # noqa: E402
import types  # noqa: E402

import hunt  # noqa: E402
from hunt import circle, posts  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

# the free readers, faked: PEOPLE[name] = [(url, title, snippet)] is what the web shows for that name; FB[name] what
# Facebook's own people search shows; POSTS what the free post readers return
PEOPLE, FB, POSTS, searched, posts_read = {}, {}, [], [], []


async def _websearch(queries, results=10):
    searched.extend(queries)
    out = {}
    for q in queries:
        host = q.split()[0].removeprefix("site:")
        out[q] = [{"url": u, "title": ti, "snippet": sn} for n, hits in PEOPLE.items() if f'"{n}"' in q
                  for u, ti, sn in hits if host in u]
    return out


async def _fbsearch(text, kind="profile", limit=10):
    return [{"url": u, "name": n} for u, n in FB.get(text, [])]


async def _posts(case, urls, emit, most=12):
    posts_read.append(list(urls))
    return [{k: v for k, v in r.items() if k != "_by"} for r in POSTS]


sys.modules["hunt.websearch"] = hunt.websearch = types.SimpleNamespace(search=_websearch)
sys.modules["hunt.fbfree"] = hunt.fbfree = types.SimpleNamespace(search=_fbsearch)
real_free_posts, circle.free_posts = circle.free_posts, _posts



# what she typed
k = circle.known("Mara Quill (wife); Tobias Quill, brother; @quill.sr (dad)")
assert [(p["name"], p["relation"]) for p in k] == [("Mara Quill", "spouse"), ("Tobias Quill", "sibling"), ("@quill.sr", "parent")]
assert k[2]["handles"] == ["quill.sr"]

# obituary survived-by list naming the subject
said = circle.survived_by("Edith Quill, 81, of Ocala. She is survived by her sons Dorian (Mara) and Tobias; "
                          "grandson Leo. Services Friday.", "Dorian Quill")
assert said and "Tobias Quill" in said[0], said
assert circle.survived_by("She is survived by her son Paul.", "Dorian Quill") is None

# the tax roll: co-owner at the subject's address, from a table shaped like _bulk's
db = Path(tempfile.mkdtemp()) / "fl.sqlite"
atexit.register(shutil.rmtree, db.parent, ignore_errors=True)
with sqlite3.connect(db) as conn:
    conn.executescript("CREATE TABLE records(id INTEGER PRIMARY KEY, url TEXT, body TEXT, attrs TEXT); "
                       "CREATE VIRTUAL TABLE people USING fts5(name, role UNINDEXED, record UNINDEXED, attrs UNINDEXED);")
    conn.execute("insert into records values (1, 'https://floridarevenue.com/property/dataportal/#Marion:123', '', '{}')")
    for n in ("QUILL DORIAN", "QUILL MARA"):
        conn.execute("insert into people values (?, 'owner', 1, ?)", (n, json.dumps({"address": "12 North Elm Street, Ocala"})))
roll = circle.tax_roll(["12 N Elm St"], "Dorian Quill", db)
assert [p["name"] for p in roll] == ["Quill Mara"] and roll[0]["source_url"].endswith("Marion:123"), roll

# who keeps showing up, and posts by others showing the subject
rows = [
    {"_by": "Mara Quill", "ownerUsername": "mara.q", "url": "https://instagram.com/p/a", "timestamp": "2026-07-04T18:00:00Z",
     "caption": "Fourth with Dorian!", "taggedUsers": ["dq_boats"], "locationName": "Clearwater Beach", "latestComments": []},
    {"_by": "Tobias Quill", "ownerUsername": "tob.q", "url": "https://instagram.com/p/b", "timestamp": "2026-07-04T19:00:00Z",
     "caption": "fireworks", "taggedUsers": [{"username": "dq_boats", "full_name": "D"}], "locationName": "Clearwater Beach",
     "latestComments": [{"ownerUsername": "dq_boats", "text": "great night bro"}]},
    {"_by": "Tobias Quill", "ownerUsername": "tob.q", "url": "https://instagram.com/p/c", "timestamp": "2026-08-01T12:00:00Z",
     "caption": "boat day", "mentions": ["dorian.quill"], "latestComments": [{"ownerUsername": "mara.q", "text": "fun"}]},
]
res = circle.analyse(rows, "Dorian Quill", {"dorian.quill"}, {"mara.q", "tob.q"})
assert [p["url"] for p in res["by_others"]] == ["https://instagram.com/p/c"], res["by_others"]
top = res["showing_up"][0]
assert top["handle"] == "dq_boats" and top["members"] == ["Mara Quill", "Tobias Quill"] and top["count"] >= 3, top
assert "appears" in top["why"]
d = circle.days(rows, res["by_others"], [])
assert d and d[-1]["text"].startswith("2026-07-04, Clearwater Beach: 2 relatives posted"), d
# their own posts are worded as one possible account's, never "the subject posted" (exports travel as court documents)
d2 = circle.days([{"timestamp": "2026-07-04T12:00:00", "locationName": "Clearwater Beach", "_by": "Mara Quill", "url": "https://x.test/m"}],
                 [], [{"posted_at": "2026-07-04T15:00:00", "url": "https://www.instagram.com/p/z/",
                           "account_url": "https://www.instagram.com/dq_boats/", "extra": {"place": "Clearwater Beach"}},
                          {"posted_at": "2026-07-04T16:00:00", "url": "https://x.test/1", "account_url": "",
                           "extra": {"place": "Clearwater Beach"}}])
assert d2[0]["text"] == "2026-07-04, Clearwater Beach: 1 relative posted, the Instagram account @dq_boats (one possible account) posted 2", d2
assert "subject" not in d2[0]["text"] and "subject" not in " ".join(x["text"] for x in d)

# stored: the by-others post (post_extra.by_others) and the showing-up handle as a candidate with a circle clue
case = Case.create("Circle test")
case.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
assert circle.store(case, res, []) == 1
f = case.rows("select source, url, attrs from findings")[0]
clue = json.loads(f["attrs"])["clues"][0]
assert f["source"] == "circle" and clue["type"] == "circle" and clue["url"] and clue["quote"], f
p = posts.list_posts(case)[0]
assert p["extra"]["by_others"] is True and p["extra"]["posted_by"] == "tob.q", p

# routine
r = circle.routine([{"posted_at": "2026-07-04T18:30:00+00:00"}, {"posted_at": "2026-07-05"}])
assert r["hours"][18] == 1 and sum(r["hours"]) == 1

# the whole job with Apify mocked: typed people → accounts → posts → stored
PEOPLE.update({"Tobias Quill": [("https://www.instagram.com/tob.q/", "Tobias Quill (@tob.q) • Instagram photos", "Ocala, FL")],
               "Mara Quill": [("https://www.instagram.com/mara.q/", "Mara Quill (@mara.q)", ""),
                              ("https://www.instagram.com/p/xyz/", "Mara Quill on Instagram: a post", ""),  # a post, not a profile
                              ("https://www.instagram.com/tob.q2/", "Tobias Quill (@tob.q2)", "")]})  # the name isn't hers
POSTS[:] = rows
case2 = Case.create("Circle job")
case2.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL"), Seed("username", "dorian.quill")])
circle.set_known(case2, "Mara Quill (wife); Tobias Quill (brother); Leo Quill (son, 9)")
case2.db.commit()
events = []
out = asyncio.run(circle.run(case2, events.append))
assert 'site:instagram.com "Mara Quill" "Ocala"' in searched and not [q for q in searched if "Leo" in q], searched  # Leo (9) never searched
assert posts_read and set(posts_read[0]) == {"https://www.instagram.com/mara.q/", "https://www.instagram.com/tob.q/"}, posts_read
assert {p["name"]: p["accounts"] for p in out["people"] if p["name"] in ("Mara Quill", "Tobias Quill")} == {
    "Mara Quill": ["https://www.instagram.com/mara.q/"], "Tobias Quill": ["https://www.instagram.com/tob.q/"]}, out["people"]
assert out["showing_up"][0]["handle"] == "dq_boats" and out["by_others"], out
assert circle.load(case2)["people"][0]["name"] == "Mara Quill"
assert all(p["accounts"] for p in out["people"] if p["name"] in ("Mara Quill", "Tobias Quill"))
print("ok")

# over HTTP: the saved circle, and the records map for the case's own place
import warnings  # noqa: E402
warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server  # noqa: E402

web = TestClient(server.make_app("t", 8123), base_url="http://127.0.0.1:8123", follow_redirects=False).__enter__()
web.get("/login?t=t")
got = web.get(f"/api/cases/{case2.name}/circle").json()
assert got["showing_up"][0]["handle"] == "dq_boats", got
m = web.get(f"/api/cases/{case2.name}/records-map", params={"county": "Marion"}).json()
assert m["state"] == "FL" and m["county"] == "Marion" and (m["free"] or m["blocked"]), m
print("ok http")

# "People they know" from the first screen (meta 'people', JSON list) drives the circle
case3 = Case.create("Typed people")
case3.db.execute("insert or replace into meta values ('people', ?)", (json.dumps(["Luis Mercer (spouse)", "Ana Mercer, sister"]),))
assert [(p["name"], p["relation"]) for p in circle.known(circle.typed(case3))] == [("Luis Mercer", "spouse"), ("Ana Mercer", "sibling")]

# the people-around pivot: the subject's TikTok tags @deskco; @deskco's Instagram tags @dorianquill_media → a candidate
assert circle.like_subject("dorianquill_media", "", "Dorian Quill", {"dqtech"}) == "the handle contains 'dorian' and 'quill'"
assert circle.like_subject("dqtechstudio", "", "Dorian Quill", {"dqtech"}) is None  # stem under 5 letters
assert circle.like_subject("quillyfilms", "", "Dorian Quill", {"quillytech"}) == "the handle shares 'quilly' with @quillytech"


async def around_posts(case, urls, emit, most=12):
    posts_read.append(list(urls))
    if any("tiktok.com" in u for u in urls):
        return [{"caption": "new desk drop", "mentions": ["deskco"], "ownerUsername": "quillytech"}]
    return [{"ownerUsername": "deskco", "url": "https://www.instagram.com/p/z", "caption": "shot by @dorianquill_media",
             "mentions": ["dorianquill_media", "someoneelse"]}]


circle.free_posts = around_posts
posts_read.clear()
case4 = Case.create("Around")
got = asyncio.run(circle.around(case4, events.append, "Dorian Quill", ["https://www.tiktok.com/@quillytech"], {"quillytech"}))
assert [g["handle"] for g in got] == ["dorianquill_media"] and "@deskco" in got[0]["why"], got
assert posts_read[1] == ["https://www.instagram.com/deskco/"], posts_read
circle.free_posts = _posts
f4 = json.loads(case4.rows("select attrs from findings")[0]["attrs"])["clues"][0]
assert f4["type"] == "circle" and f4["url"] == "https://www.instagram.com/p/z" and f4["weight"] > 2
print("ok around")

# plain words, closest first
v = circle.people_view([{"name": "Ana Mercer", "relation": "sibling", "source": "typed", "quote": "", "accounts": [], "minor": False},
                        {"name": "Luis Mercer", "relation": "spouse", "source": "post", "quote": "my husband Luis", "accounts": ["x"], "minor": False},
                        {"name": "Leo Mercer", "relation": "child", "source": "typed", "quote": "", "accounts": [], "minor": True, "under_18": True}])
assert [(p["name"], p["label"]) for p in v] == [("Luis Mercer", "Spouse"), ("Ana Mercer", "Brother or sister"), ("Leo Mercer", "Child")], v
assert v[0]["how"].startswith("A post or profile in the case says: “my husband Luis”") and v[0]["found"] == "1 account found"
assert v[1]["how"] == "You told us." and v[2]["found"] == "Under 18: not searched"
print("ok plain")

# --- the investigator's family search ---
# city parsing on "People they know"
kp = circle.known("Luis Mercer (brother), Tampa FL; Zinnia Okonkwo, sister, Ocala; James Smith, cousin")
assert kp[0]["city"] == "Tampa FL" and kp[0]["relation"] == "sibling", kp[0]
assert kp[1]["name"] == "Zinnia Okonkwo" and kp[1]["city"] == "Ocala", kp[1]
assert kp[2]["city"] is None

# pick_relatives: uncommon first name, family, adult; James (common) dropped, minor dropped
rels = circle.pick_relatives([
    {"name": "Zinnia Okonkwo", "relation": "sibling", "source": "typed", "minor": False, "city": "Ocala", "accounts": []},
    {"name": "James Smith", "relation": "sibling", "source": "typed", "minor": False, "city": "Ocala", "accounts": []},
    {"name": "Bode Mercer", "relation": "child", "source": "typed", "minor": True, "under_18": True, "city": "Ocala", "accounts": []},
    {"name": "Thaddeus Mercer", "relation": "child", "source": "post", "minor": True, "city": "Ocala", "accounts": []},
    {"name": "Quill Vane", "relation": "friend", "source": "post", "minor": False, "city": None, "accounts": []}])
# James common, Bode a stated age under 18, Quill a friend; Thaddeus is a son of unknown age: searched
assert sorted(r["name"] for r in rels) == ["Thaddeus Mercer", "Zinnia Okonkwo"], rels

# claimant in a relative's followers: by known handle, and followed back = strong
got = circle.claimant_in_contacts([{"handle": "stranger", "name": "A"}, {"handle": "vellmedia", "name": "Dorian Vell", "follows_back": True, "url": "https://instagram.com/vellmedia"}], "Dorian Vell", {"vellmedia"})
assert got and got["how"].startswith("follows the relative and is followed back")
assert circle.claimant_in_contacts([{"handle": "nobody", "name": "Zed Zed"}], "Dorian Vell", {"vellmedia"}) is None

# liker leads: uncommon name or frequent liker, subject excluded, rarest/most first
leads = circle.liker_leads([{"handle": "vellmedia", "name": "Dorian Vell", "count": 9},
                            {"handle": "jsmith", "name": "John Smith", "count": 1},
                            {"handle": "zolakoto", "name": "Zola Koto", "count": 1},
                            {"handle": "fanacct", "name": "", "count": 5}], "Dorian Vell", {"vellmedia"})
assert [l["handle"] for l in leads] == ["fanacct", "zolakoto"], leads  # John Smith (common, infrequent) dropped; subject dropped

# a tie carries both contracts; `for` is the boolean (evidence FOR identity), weight signed by it
t = circle.tie(True, True, "Follows his sister and is followed back", "https://instagram.com/x", "https://instagram.com/rel", 2.0)
assert t["kind"] == "circle" and t["type"] == "circle" and t["text"] == t["quote"] and t["for"] is True and t["weight"] == 3.0  # strong: lifted to the strong line
assert circle.tie(False, False, "a city they never lived in", "u", "e", 2.0)["weight"] == -2.0  # an AGAINST tie subtracts

# relatives' names in a candidate's own followers — the investigator's "hard definite"
rel_people = [{"name": "Maria Lopez", "relation": "parent"}, {"name": "Luis Lopez", "relation": "sibling"}, {"name": "Al", "relation": "friend"}]
named = circle.relatives_in_contacts([{"name": "Maria Lopez"}, {"name": "Luis Lopez"}, {"name": "Someone Else"}], rel_people)
assert {p["name"] for p in named} == {"Maria Lopez", "Luis Lopez"}, named
assert circle._and_list(named) == "Maria Lopez and Luis Lopez, their parent and sibling"

# family_search with a mock signed-in reader and mocked Apify: claimant found in a sibling's followers
class Reads:
    async def followers(self, acc):
        return [{"handle": "vellmedia", "name": "Dorian Vell", "url": "https://www.instagram.com/vellmedia/", "follows_back": True}]
    async def likers(self, acc, limit): return []
    async def follows(self, a, b): return None

casef = Case.create("Family search")
casef.add_seeds([Seed("name", "Dorian Vell"), Seed("username", "vellmedia")])
casef.db.execute("insert or replace into meta values ('people', ?)", (json.dumps(["Zinnia Okonkwo, sister, Ocala"]),))
casef.db.commit()
PEOPLE["Zinnia Okonkwo"] = [("https://www.instagram.com/zinnia.okonkwo/", "Zinnia Okonkwo (@zinnia.okonkwo)", "")]
POSTS[:] = []
res = asyncio.run(circle.family_search(casef, Reads(), events.append))
assert res["relatives"][0]["name"] == "Zinnia Okonkwo" and res["relatives"][0]["city"] == "Ocala"
assert res["ties"] and res["ties"][0]["strong"] and "Dorian Vell" not in res["ties"][0]["to"], res["ties"]
assert "claimant follows the relative and is followed back" in res["ties"][0]["text"]
clue = json.loads(casef.rows("select attrs from findings where url like '%vellmedia%'")[0]["attrs"])["clues"][0]
assert clue["kind"] == "circle" and clue["weight"] > 2 and clue["for"] is True and clue["url"].endswith("zinnia.okonkwo/"), clue
print("ok family")

# claimant NOT in followers -> likers -> search name -> follows the claimant: a lead and a strong tie
class Reads2:
    async def followers(self, acc): return [{"handle": "nobody", "name": "Zed Stranger"}]
    async def likers(self, acc, limit): return [{"handle": "quillcam", "name": "Quill Vane", "count": 7}]
    async def follows(self, who, target): return "dorianvell_media" in target or "vellmedia" in target

casel = Case.create("Family likers")
casel.add_seeds([Seed("name", "Dorian Vell"), Seed("username", "vellmedia")])
casel.add_finding(Finding("x", Seed("username", "vellmedia"), "Instagram", "https://www.instagram.com/dorianvell_media/", {}))
casel.decide("https://www.instagram.com/dorianvell_media/", "him")
casel.db.execute("insert or replace into meta values ('people', ?)", (json.dumps(["Mina Okafor, sister, Ocala"]),))
casel.db.commit()
PEOPLE["Mina Okafor"] = [("https://www.instagram.com/mina.okafor/", "Mina Okafor (@mina.okafor)", "")]
PEOPLE["Quill Vane"] = [("https://www.instagram.com/quillcam/", "Quill Vane (@quillcam) • Instagram", "")]
res2 = asyncio.run(circle.family_search(casel, Reads2(), events.append))
assert any(l["follows_claimant"] for l in res2["leads"]), res2["leads"]
assert any("follows the claimant" in t["text"] and t["strong"] for t in res2["ties"]), res2["ties"]

# no signed-in reads: relatives ranked, accounts searched, signed-in steps skipped with a note
casen = Case.create("Family no reads")
casen.add_seeds([Seed("name", "Dorian Vell")])
casen.db.execute("insert or replace into meta values ('people', ?)", (json.dumps(["Mina Okafor, sister, Ocala"]),))
casen.db.commit()
events.clear()
resn = asyncio.run(circle.family_search(casen, None, events.append))
assert resn["ties"] == [] and resn["relatives"][0]["name"] == "Mina Okafor"
assert any("need the signed-in browser" in e.get("message", "") for e in events), events
print("ok family likers + no-reads")

# a private claimant account is still a tie, and noted as private; reads.notes is surfaced
class ReadsPriv:
    notes = ["instagram isn't signed in"]
    async def followers(self, acc):
        return [{"handle": "vellmedia", "name": "Dorian Vell", "url": "https://www.instagram.com/vellmedia/", "follows_back": True, "private": True}]
    async def likers(self, acc, limit): return []
    async def follows(self, a, b): return None

casep = Case.create("Family private")
casep.add_seeds([Seed("name", "Dorian Vell"), Seed("username", "vellmedia")])
casep.db.execute("insert or replace into meta values ('people', ?)", (json.dumps(["Zinnia Okonkwo, sister, Ocala"]),))
casep.db.commit()
events.clear()
rp = asyncio.run(circle.family_search(casep, ReadsPriv(), events.append))
assert rp["ties"] and "the possible account is private" in rp["ties"][0]["text"], rp["ties"]
assert any("isn't signed in" in e.get("message", "") for e in events), events
print("ok family private")

# every sentence the circle writes obeys the wording rules (AGENTS.md "What Hunt may say")
from hunt import detective  # noqa: E402
said = [p["how"] for p in v] + [p["label"] for p in v] + [t["text"] for t in rp["ties"]] + [t["text"] for t in res2["ties"]] + \
       [s["why"] for s in out["showing_up"]] + [f4["why"]]
assert not [x for x in said if detective.forbidden(x)], [x for x in said if detective.forbidden(x)]
assert "possible account is private" in rp["ties"][0]["text"]
print("ok circle wording")

# the TLO relatives from search.ranked_relatives lead, in its order, each searched with their own city
from hunt import search as _search  # noqa: E402
_real_ranked = _search.ranked_relatives  # restored below: del would remove the real one for every later caller
_search.ranked_relatives = lambda case: [{"name": "Zinnia Okonkwo", "relation": "sister", "city": "Gainesville", "state": "FL", "uncommon": True, "why": "uncommon first name"},
                                         {"name": "Mary Smith", "relation": "mother", "city": None, "state": None, "uncommon": False, "why": ""}]
searched.clear()
caset = Case.create("TLO family")
caset.add_seeds([Seed("name", "Dorian Vell")])
caset.db.commit()
rt = asyncio.run(circle.family_search(caset, None, events.append))
assert [r["name"] for r in rt["relatives"]][:2] == ["Zinnia Okonkwo", "Mary Smith"], rt["relatives"]
assert searched[0] == 'site:instagram.com "Zinnia Okonkwo" "Gainesville"', searched  # her own city first
_search.ranked_relatives = _real_ranked
print("ok tlo relatives")

# search's tiers read strength from the weight: strong ties >= 3 bits, everything else below
assert circle.tie(True, True, "x", "u", "e", 1.0)["weight"] >= 3.0 and circle.tie(True, False, "x", "u", "e", 4.4)["weight"] < 3.0
for t in rp["ties"] + res2["ties"]:
    assert (t["weight"] >= 3.0) == bool(t["strong"]), t
assert f4["weight"] < 3.0  # tagged around them: a lead, not a hard definite
assert all(json.loads(r["attrs"])["clues"][0]["weight"] < 3.0 for r in case.rows("select attrs from findings where source = 'circle'"))  # keeps showing up
print("ok strong line")

# relatives' Facebook profiles too: the web first; Facebook's own people search when the web shows none; their town first
PEOPLE["Zinnia Okonkwo"] = [("https://www.facebook.com/zinnia.o.tx", "Zinnia Okonkwo | Facebook", "Lives in Austin, Texas"),
                            ("https://www.facebook.com/zinnia.okonkwo", "Zinnia Okonkwo | Facebook", "Lives in Gainesville, Florida"),
                            ("https://www.facebook.com/groups/zinniaart", "Zinnia Okonkwo Art | Facebook", "")]
fbp = [{"name": "Zinnia Okonkwo", "relation": "sibling", "minor": False, "handles": [], "city": "Gainesville, FL"}]
casefb = Case.create("FB relatives")
asyncio.run(circle.accounts(casefb, fbp, events.append))
assert fbp[0]["accounts"][0] == "https://www.facebook.com/zinnia.okonkwo", fbp[0]["accounts"]  # her own city first
assert not [u for u in fbp[0]["accounts"] if "groups" in u]  # a group is not a person
PEOPLE["Zinnia Okonkwo"] = []
FB["Zinnia Okonkwo"] = [("https://www.facebook.com/zokonkwo", "Zinnia Okonkwo"), ("https://www.facebook.com/zed", "Zed Other")]
fbp[0]["handles"] = []
asyncio.run(circle.accounts(casefb, fbp, events.append))
assert fbp[0]["accounts"] == ["https://www.facebook.com/zokonkwo"], fbp[0]["accounts"]
assert circle.profile_url("https://m.facebook.com/profile.php?id=100012345") == ("Facebook", "100012345", "https://www.facebook.com/profile.php?id=100012345")
assert circle.profile_url("https://www.instagram.com/p/abc/") is None and circle.profile_url("https://www.tiktok.com/@a/video/1") is None
print("ok facebook relatives")

# Facebook friendship is two-way, so being in a relative's Facebook friends list is a strong (mutual) tie
fb = circle.claimant_in_contacts([{"handle": "x.y", "url": "https://www.facebook.com/x.y"}], "", {"x.y"})
assert fb["mutual"] and "Facebook friends list" in fb["how"], fb
ig = circle.claimant_in_contacts([{"handle": "x.y", "url": "https://www.instagram.com/x.y"}], "", {"x.y"})
assert not ig["mutual"], ig

# name-only discovery, free: the subject's names in the file's towns on the web, close matches only, wrong birth years out
from hunt import followup  # noqa: E402
from hunt.report import forbidden  # noqa: E402
PAGES = {  # what a free profile read returns, by url
    "https://www.instagram.com/qvarga_media/": {"fullname": "Quill Varga", "bio": "Films • TikTok @quillcuts"},
    "https://www.tiktok.com/@quillcuts": {"fullname": "QuillCuts", "bio": "edits | Florida"},
}


async def fake_read(url):
    return dict(PAGES.get(url, {}))


formed = []


async def fake_forms(case, report, emit):
    formed.append(case.name)
    return []


followup._insite, followup.try_variants = fake_read, fake_forms
PEOPLE.clear()
PEOPLE["Quill Varga"] = [("https://www.instagram.com/qvarga_media/", "Quill Varga (@qvarga_media) • Instagram", "Films"),
                         ("https://www.instagram.com/quillv1961/", "Quill Varga (@quillv1961)", ""),  # born 1961: out
                         ("https://www.instagram.com/qv_home/", "Quill Varga (@qv_home)", "Ocala born and raised"),
                         ("https://www.instagram.com/otherguy/", "Bob Stone (@otherguy)", "follows Quill"),  # not the name
                         ("https://www.facebook.com/quill.varga.9", "Quill Varga | Facebook", "Lives in Ocala"),
                         ("https://www.facebook.com/groups/qvplumb", "Quill Varga Plumbing | Facebook", "")]
events.clear()
searched.clear()
cn = Case.create("name only")
cn.add_seeds([Seed("name", "Quill Varga"), Seed("name", "Quill Brandt"), Seed("dob", "1994-05-02"),
              Seed("address", "12 Oak Lane, Ocala, FL 34470")])
assert circle.name_places(cn) == [("Ocala", "FL")], circle.name_places(cn)
assert circle.place_words(cn) == ["Ocala", "Florida"]
assert circle.wrong_year("quillv1961", [1994]) and not circle.wrong_year("quillv1994", [1994]) and not circle.wrong_year("quillv", [1994])
got = asyncio.run(circle.name_search(cn, events.append, read=fake_read))
assert {'site:instagram.com "Quill Varga" "Ocala"', 'site:tiktok.com "Quill Varga" "Ocala"', 'site:facebook.com "Quill Varga" "Ocala"',
        'site:instagram.com "Quill Brandt" "Ocala"'} <= set(searched), searched  # every site, aliases too
rows = {r["url"]: json.loads(r["attrs"]) for r in cn.rows("select url, attrs from findings where source = 'name_search'")}
urls = set(rows)
assert urls == {"https://www.instagram.com/qvarga_media/", "https://www.instagram.com/qv_home/", "https://www.facebook.com/quill.varga.9"}, urls
assert rows["https://www.instagram.com/qvarga_media/"]["clues"][0]["type"] == "site_search"
assert 'web search for site:instagram.com "Quill Varga" "Ocala"' in rows["https://www.instagram.com/qvarga_media/"]["clues"][0]["quote"]
assert rows["https://www.instagram.com/qv_home/"]["snippet"].startswith("Ocala") and "bio" not in rows["https://www.instagram.com/qv_home/"]
assert got["added"] == 3 and (cn.dir / circle.NAME_FILE).exists() and formed == [cn.name]  # handle forms tried too
assert any("Name search added" in e.get("message", "") for e in events)
print("ok name search")

# the pair: the Instagram with the name names a TikTok whose bio says Florida -> both get a link clue naming the other
assert [(p["from"], p["to"], p["place"]) for p in got["pairs"]] == [("https://www.instagram.com/qvarga_media/", "https://www.tiktok.com/@quillcuts", "Florida")], got["pairs"]
links = {}  # every finding at each url, merged: a re-run puts its clues on the finding already there (search.keep_finding)
for r in cn.rows("select url, attrs from findings"):
    a = json.loads(r["attrs"])
    links.setdefault(r["url"], {"clues": []})["clues"] += [k for k in a.get("clues") or [] if k.get("type") != "site_search"]
qa, qb = links["https://www.instagram.com/qvarga_media/"]["clues"][0], links["https://www.tiktok.com/@quillcuts"]["clues"][0]
assert qa["type"] == qb["type"] == "link" and 2.0 <= qa["weight"] < 3.0, qa
assert "names the TikTok account quillcuts, whose bio says Florida" in qa["quote"] and "shows the name Quill Varga" in qb["quote"], (qa, qb)
assert not forbidden(qa["quote"]) and not forbidden(qb["quote"])
assert {"type": "place", "url": "https://www.tiktok.com/@quillcuts", "quote": "Its bio says Florida"} in links["https://www.tiktok.com/@quillcuts"]["clues"]
assert len(links["https://www.instagram.com/qvarga_media/"]["clues"]) == 1  # its own bio names no place
# no place from the file on either side: no pair (namesakes link their own accounts too)
PAGES["https://www.tiktok.com/@quillcuts"]["bio"] = "edits"
cn2 = Case.create("name only 2")
cn2.add_seeds([Seed("name", "Quill Varga"), Seed("location", "Ocala, FL")])
cn2.add_finding(Finding("x", Seed("name", "Quill Varga"), "Instagram", "https://www.instagram.com/qvarga_media/", {}))
cn2.db.commit()
assert asyncio.run(circle.cross_links(cn2, read=fake_read)) == []
print("ok cross links")

# rarity: a common name + town skips the broad search; a rare one runs it (offline table, hunt/namefreq.py)
common, rare = circle.rarity("Tyler Smith", "Orlando, FL"), circle.rarity("Quill Varga", "Ocala, FL")
assert common["common"] and common["in_town"] > 1 and common["nationwide"] > 1000 and "common name" in common["why"], common
assert not rare["common"] and rare["nationwide"] < 10 and "uncommon" in rare["why"], rare
assert circle.rarity("James Brown", "Ocala, FL")["common"] and not circle.rarity("Zinnia Okonkwo", "Gainesville, FL")["common"]
assert not [x for x in (common["why"], rare["why"]) if forbidden(x)]

# the same search again: not run twice
searched.clear()
again = asyncio.run(circle.name_search(cn, events.append, read=fake_read))
assert not searched and again["added"] == 0 and any("not run again" in e.get("message", "") for e in events), (searched, again)

# a common name with TLO relatives and no username: no broad search for them, it goes through the relatives instead
searched.clear()
events.clear()
_search.ranked_relatives = lambda case: [{"name": "Zinnia Okonkwo", "relation": "sister", "city": "Gainesville", "state": "FL", "why": "uncommon first name"}]
PEOPLE["Zinnia Okonkwo"] = [("https://www.instagram.com/zinnia.o/", "Zinnia Okonkwo (@zinnia.o)", "Gainesville")]
cc = Case.create("common name")
cc.add_seeds([Seed("name", "Tyler Smith"), Seed("location", "Orlando, FL")])
cc.db.commit()


class NoReads:
    async def followers(self, acc):
        return [{"handle": "tyler.s.orl", "name": "Tyler Smith", "url": "https://www.facebook.com/tyler.s.orl", "follows_back": None}]
    async def likers(self, acc, limit): return []
    async def follows(self, a, b): return None


got_c = asyncio.run(circle.name_search(cc, events.append, read=fake_read, reads=NoReads()))
assert got_c["broad"] == [] and got_c["family"]["relatives"] >= 1 and got_c["family"]["ties"] >= 1, got_c  # one per account of hers
assert not [q for q in searched if "Tyler Smith" in q], searched  # no broad search for him
assert any("skipping the broad name search" in e.get("message", "") for e in events)
assert any("going through the relatives" in e.get("message", "") for e in events)
tied = [r for r in cc.rows("select url, attrs from findings where source = 'circle'") if "tyler.s.orl" in r["url"]]
assert tied and json.loads(tied[0]["attrs"])["clues"][0]["weight"] >= 3.0, tied  # a Facebook friend: two-way, strong
# ...but not when a username is known
cu = Case.create("common name with handle")
cu.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Orlando, FL"), Seed("username", "dorian.s.orl")])
cu.db.commit()
assert "family" not in asyncio.run(circle.name_search(cu, events.append, read=fake_read, reads=NoReads()))
_search.ranked_relatives = _real_ranked
print("ok rarity gate")

# the signed-in people search only as a last resort: when the web and Facebook's own search find no one
from hunt import insite  # noqa: E402
free_calls = []


async def fake_insite(seed, narrowing=(), emit=lambda e: None):
    free_calls.append((seed.value, [s.value for s in narrowing]))
    return [Finding("insite", seed, "Instagram", "https://www.instagram.com/quill.v/", {"fullname": seed.value, "bio": "Ocala"}),
            Finding("insite", seed, "Instagram", "https://www.instagram.com/other/", {"fullname": "Pat Doe"})], 0, "Instagram: 2"


fake_insite.fake = True
insite.search = fake_insite
assert [r["url"] for r in asyncio.run(circle.find_people("Quill Varga", "Ocala", events.append))] == [
    "https://www.instagram.com/qvarga_media/", "https://www.instagram.com/quillv1961/", "https://www.instagram.com/qv_home/",
    "https://www.facebook.com/quill.varga.9"]  # find_people keeps every name match; the birth-year check is name_search's
assert not free_calls  # the web found them: no signed-in search
assert [r["url"] for r in asyncio.run(circle.find_people("Nobody Webby", "Ocala", events.append))] == ["https://www.instagram.com/quill.v/"]
assert free_calls == [("Nobody Webby", ["Ocala"])], free_calls
assert asyncio.run(circle.search_name(cn, "Quill Varga", "Ocala, FL"))[0]["url"] == "https://www.instagram.com/qvarga_media/"
assert not [u for u in (r["url"] for r in asyncio.run(circle.search_name(cn, "Quill Varga", "Ocala, FL"))) if "facebook" in u]  # Instagram and TikTok only
# her rules before a hit reaches her: a current state the file never had ("Lives in …", not a bare or hometown place: steer 28ae2bc) rules a namesake out; a past employer in the bio ties
cj = Case.create("judged")
cj.add_seeds([Seed("name", "Quill Varga"), Seed("location", "Ocala, FL"), Seed("employer", "Reel Quill Charters")])
cj.db.commit()
kept, ruled = circle.judge_hits(cj, [
    {"url": "https://www.instagram.com/qv_tx/", "name": "Quill Varga", "handle": "qv_tx", "bio": "Lives in Austin, TX"},
    {"url": "https://www.instagram.com/qv_plain/", "name": "Quill Varga", "handle": "qv_plain", "bio": ""},
    {"url": "https://www.instagram.com/qv_boats/", "name": "Quill Varga", "handle": "qv_boats", "bio": "Captain at Reel Quill Charters"}])
assert [r["handle"] for r in ruled] == ["qv_tx"] and [r["handle"] for r in kept] == ["qv_boats", "qv_plain"], (kept, ruled)
jc = circle.judged_clues(kept[0])
assert jc and jc[0]["type"] == "employer" and jc[0]["weight"] > 2 and "Reel Quill Charters" in jc[0]["quote"] and not forbidden(jc[0]["quote"]), jc
assert circle.judged_clues(kept[1]) == []
print("ok find people")

# obituaries: one free Legacy.com read per surname + town, reused by any case for 30 days
legacy_reads = []


async def fake_legacy(surname, town, state=""):
    legacy_reads.append((surname, town, state))
    return [{"fullName": "Ada Varga", "obituaryUrl": "https://www.legacy.com/x",
             "bio": "Ada Varga, 80, of Ocala. She is survived by her son Quill Varga. Services Friday."}]


real_legacy, circle.legacy_free = circle.legacy_free, fake_legacy
first = asyncio.run(circle.obituaries(cn, "Quill Varga", "Ocala, FL"))
second = asyncio.run(circle.obituaries(cn2, "Quill Varga", "Ocala, FL"))  # another case, same surname and town
assert legacy_reads == [("Varga", "Ocala", "FL")] and first == second and first[0]["source"] == "Legacy.com obituary", (legacy_reads, first)
assert circle._obits_cached("varga", "ocala")
circle.legacy_free = real_legacy
assert asyncio.run(circle.obituaries(cn, "Quill Nobody", "Ocala, FL")) == []  # not cached, and offline: nothing read
print("ok obituary cache")

# posts read free: Instagram's first page in Hunt's browser, TikTok through yt-dlp, in the old row shape
from hunt import collect as _collect  # noqa: E402
read_from = []


async def fake_yt(plat, url, cookies):
    read_from.append(("yt-dlp", plat))
    return [{"url": "https://www.tiktok.com/@rel2/video/1", "posted_at": "2026-07-04T10:00:00+00:00", "text": "boat day w @qv.ocala", "handle": "rel2"}], True


class Blocked(Exception):
    pass


async def fake_ig(url, since=None, limit=400):
    read_from.append(("igfree", url))
    if "walled" in url:
        raise Blocked("login wall")
    return [{"url": f"https://www.instagram.com/p/{i}/", "posted_at": f"2026-0{i}-01T00:00:00+00:00", "text": "with @Quill.V", "handle": "rel",
             "thumb": "https://cdn.example/x.jpg"} for i in range(1, 4)], False


async def fake_browser(case, plat, url, emit):
    read_from.append(("browser", plat))
    return [{"url": "https://www.instagram.com/p/w/", "posted_at": "2026-05-01T00:00:00+00:00", "text": "", "handle": "walled"}], False


async def fake_fb_posts(url, since=None, limit=200, uid=None):
    read_from.append(("fbfree", url))
    return [{"url": "https://www.facebook.com/rel3/posts/pfbid1", "id": "11", "posted_at": "2026-06-01T00:00:00+00:00", "text": "Family day",
             "handle": "rel3"}], "1 post"


async def fake_fb_comments(ref, cap=300):
    return [{"author": "Quill Varga", "handle": "quill.varga.9", "text": "love this"}]


_collect._ytdlp_list, _collect.in_browser, circle.free_posts = fake_yt, fake_browser, real_free_posts
sys.modules["hunt.igfree"] = hunt.igfree = types.SimpleNamespace(posts=fake_ig, Blocked=Blocked)
hunt.fbfree.posts, hunt.fbfree.comments = fake_fb_posts, fake_fb_comments
os.environ["HUNT_OFFLINE"] = "0"
pr = asyncio.run(circle.posts_of(cn, ["https://www.instagram.com/rel/", "https://www.tiktok.com/@rel2", "https://www.instagram.com/walled/",
                                      "https://www.facebook.com/rel3"], events.append, most=2))
os.environ["HUNT_OFFLINE"] = "1"
assert read_from == [("igfree", "https://www.instagram.com/rel/"), ("yt-dlp", "tiktok"), ("igfree", "https://www.instagram.com/walled/"),
                     ("browser", "instagram"), ("fbfree", "https://www.facebook.com/rel3")], read_from  # blocked: the browser read
assert [r["url"] for r in pr][:3] == ["https://www.instagram.com/p/3/", "https://www.instagram.com/p/2/", "https://www.tiktok.com/@rel2/video/1"], pr
assert pr[0]["mentions"] == ["Quill.V"] and pr[0]["ownerUsername"] == "rel" and pr[0]["displayUrl"] and pr[2]["mentions"] == ["qv.ocala"]
assert circle._mentions(pr[2]) == [("qv.ocala", "")]
fbrow = pr[-1]
assert fbrow["latestComments"] == [{"ownerUsername": "quill.varga.9", "name": "Quill Varga", "text": "love this"}], fbrow  # who commented
assert circle._who(fbrow) == [("quill.varga.9", "commented", "love this")]
print("ok free posts")

# side jobs through the free web search
PEOPLE.clear()
sq = circle.site_queries("Quill Varga", "Ocala, FL")


async def side_web(queries, results=10):
    return {q: [{"url": "https://www.etsy.com/shop/qvarga", "title": "Quill Varga woodwork", "snippet": "Handmade by Quill Varga, Ocala. Mar 3, 2026"}]
            if q == sq[0] else [] for q in queries}


hunt.websearch.search = side_web
sj = asyncio.run(circle.side_jobs(cn2, [], events.append))
assert sj and sj[0]["source"] == "web search" and sj[0]["url"].startswith("https://www.etsy.com"), sj
print("ok side jobs")

# family their own posts name joins her family search: a tagged handle is that platform's account, a commenter's name
# is searched like any relative's; a shared surname alone stays out
cf = Case.create("post family")
cf.add_seeds([Seed("name", "Quill Varga")])
cf.db.execute("insert or replace into meta values ('post_family', ?)", (json.dumps([
    {"who": "mara.varga", "relation": "parent", "confidence": "high",
     "evidence": [{"quote": "happy birthday my mom @mara.varga", "url": "https://www.instagram.com/p/AAA/"}]},
    {"who": "ezekiel varga", "relation": "sibling", "confidence": "medium",
     "evidence": [{"quote": "love you bro", "url": "https://www.facebook.com/qv/posts/1"}]},
    {"who": "lil.q", "relation": "child", "confidence": "high", "evidence": [{"quote": "my son @lil.q", "url": "https://www.instagram.com/p/B/"}]},
    {"who": "tom varga", "relation": "relative (shares the surname)", "confidence": "low", "evidence": []}]),))
cf.db.commit()
fp = circle.from_posts(cf)
assert [(p["name"], p["relation"], p["post_accounts"]) for p in fp] == [
    ("mara.varga", "parent", ["https://www.instagram.com/mara.varga/"]), ("Ezekiel Varga", "sibling", []),
    ("lil.q", "child", ["https://www.instagram.com/lil.q/"])], fp  # a son's account is family like any other (most are adults)
picked = circle.pick_relatives(circle.merge(fp))
assert {p["name"] for p in picked} == {"mara.varga", "Ezekiel Varga", "lil.q"}, picked  # a handle needs no name search
print("ok family from their posts")

# HUNT_SKIP=instagram: the circle's and the detective's Instagram reads make no request at all
from hunt import detective, followup, igfree  # noqa: E402
def _boom(*a, **k): raise AssertionError("an Instagram request while HUNT_SKIP=instagram")  # noqa: E302,E704
os.environ["HUNT_SKIP"] = "instagram"
real = (igfree.posts, followup._insite)
igfree.posts, followup._insite = _boom, _boom
assert asyncio.run(circle._ig_posts(None, "https://www.instagram.com/x/", lambda e: None, 5)) == []
assert asyncio.run(detective._open(None, "https://www.instagram.com/x/", lambda e: None)) is None
assert asyncio.run(detective.open_hits(None, lambda e: None, [{"site": "Instagram", "url": "https://www.instagram.com/x/"}])) == []
assert asyncio.run(detective.instagram_names(None, Seed("name", "Dorian Quill"), lambda e: None)) == 0
igfree.posts, followup._insite = real
del os.environ["HUNT_SKIP"]
print("ok instagram skipped")
