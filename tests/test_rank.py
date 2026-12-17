"""Ranking rules the rank session added : a birthday with no year against the file's date of birth,
in English or Spanish; a display name that is a form of the subject's own name is no tie between two accounts."""

import os
import subprocess
import sys
import tempfile

os.environ.setdefault("HUNT_HOME", tempfile.mkdtemp(prefix="hunt-test-rank-"))

from hunt import entity, match  # noqa: E402
from hunt.seed import Seed  # noqa: E402

subject = [Seed("name", "Frank Lucas"), Seed("dob", "1963-07-26")]
by = Seed("name", "Frank Lucas")


def bday_reasons(attrs):
    return [r for r in match.score(by, "https://tiktok.example/@x", attrs, subject)[2] if "the profile gives a birthday" in r]


assert bday_reasons({"fullname": "Frank Lucas", "birthday": "July 26"})[0].startswith("+3.5"), "same month and day counts"
assert bday_reasons({"fullname": "Frank Lucas", "birthday": "August 26"})[0].startswith("-3.5"), "another month rules out"
assert bday_reasons({"fullname": "Frank Lucas", "birthday": "July 12"})[0].startswith("-1.5"), "another day counts against"
assert bday_reasons({"fullname": "Frank Lucas", "bio": "Cumpleaños 26 de julio · Vivo en LA"})[0].startswith("+3.5"), "Spanish bio"
assert bday_reasons({"fullname": "Frank Lucas", "bio": "🎂 July 26"})[0].startswith("+3.5"), "English bio"
assert not bday_reasons({"fullname": "Frank Lucas", "birthday": "July 26",
                         "clues": [{"type": "birthday", "url": "https://tiktok.example/@x", "weight": 3.5}]}), "insite's read counts once"
p_with = match.score(by, "https://tiktok.example/@x", {"fullname": "Frank Lucas", "birthday": "July 26"}, subject)[0]
p_without = match.score(by, "https://tiktok.example/@x", {"fullname": "Frank Lucas"}, subject)[0]
assert p_with > p_without

# two namesakes both showing "R. Manning" (a form of Richard Manning) are not tied by it
c = lambda u, n: {"url": u, "attrs": {"fullname": n}, "seed": {"kind": "name", "value": "Richard Manning"}, "probability": 0.5}
assert entity._their_name(c("https://a.example/r1", "R. Manning"), ["Richard Manning"])
assert not entity._their_name(c("https://a.example/r2", "SailorDan77"), ["Richard Manning"])

# the offline yardstick still runs end to end
out = subprocess.run([sys.executable, "scripts/rankcheck.py", "selftest"], capture_output=True, text=True)
assert out.returncode == 0 and "ok" in out.stdout, out.stderr[-500:]
print("ok")

# a personal website whose address carries the whole name, beside the town, from a plain name + town web search
from hunt import sidedoor  # noqa: E402
assert sidedoor.personal_site("https://dorianvellfilm.com/about", "Dorian Vell") == "https://dorianvellfilm.com/"
assert sidedoor.personal_site("https://www.facebook.com/dorianvell", "Dorian Vell") is None
assert sidedoor.personal_site("https://vellsupply.com/", "Dorian Vell") is None
rows = [{"searchQuery": {"term": '"Dorian Vell" "Tampa"'}, "organicResults": [
    {"url": "https://dorianvellfilm.com/about", "title": "Dorian Vell Film | Tampa video", "description": "Wedding films in Tampa"},
    {"url": "https://dorianvell.net/", "title": "Dorian Vell", "description": "an Ohio painter"}]}]
sites = sidedoor.google_findings(Seed("name", "Dorian Vell"), rows, "Tampa")
assert [f.url for f in sites] == ["https://dorianvellfilm.com/"], "only the one beside the town"
assert any(c["type"] == "site_name" for c in sites[0].attrs["clues"])
print("ok")

# handle variants Instagram blocked are "not checked", never "exist"
import asyncio  # noqa: E402
from hunt import followup  # noqa: E402
from hunt.case import Case  # noqa: E402


async def blocked(url):
    return {"read": "blocked", "how": "test"} if "real" not in url else {"fullname": "Frank Lucas", "url": url}
followup._insite, followup.variants, followup.off = blocked, lambda case, report: ["guess1", "realone"], lambda site: False
vc = Case("variants", "test")
vc.add_seeds([Seed("name", "Frank Lucas")], typed=True)
logs = []
got = asyncio.run(followup.try_variants(vc, {"candidates": []}, logs.append))
assert [f.url for f in got] == ["https://www.instagram.com/realone/"], got
assert "1 not checked" in logs[-1]["message"], logs
print("ok")

# circle: a "keeps showing up" handle Hunt already has gets the clue; three relatives make it strong
import json  # noqa: E402
from hunt import circle  # noqa: E402
from hunt.seed import Finding  # noqa: E402
cc = Case("circle store", "test")
cc.add_seeds([Seed("name", "Frank Lucas")], typed=True)
cc.add_finding(Finding("majors", Seed("username", "flucas"), "Instagram", "https://www.instagram.com/flucas/", {}))
q = [{"url": "https://www.instagram.com/p/abc/", "quote": "with @flucas"}]
show = lambda h, members: {"handle": h, "url": f"https://www.instagram.com/{h}/", "count": 4, "members": members,
                           "why": "x", "known": False, "quotes": q}
added = circle.store(cc, {"by_others": [], "showing_up": [show("flucas", ["a", "b", "c"]), show("fl_two", ["a", "b"])]},
                     [{"url": "https://www.instagram.com/flucas/"}])
assert added == 1
w = {r["url"]: json.loads(r["attrs"])["clues"][0]["weight"] for r in cc.rows("select url, attrs from findings")}
assert w["https://www.instagram.com/flucas/"] >= 3.0 > w["https://www.instagram.com/fl_two/"], w
print("ok")

# relatives she typed under "People they know" among an account's friends: a relative clue; never on a relative's own account
from hunt import search  # noqa: E402
fc = Case("friends", "test")
fc.add_seeds([Seed("name", "Frank Lucas")], typed=True)
circle.set_known(fc, "Tommy Lucas (mother)")
fs = [("https://ig.example/flucas", {"fullname": "Frank Lucas", "friends": ["https://ig.example/tlucas"]}),
      ("https://ig.example/tlucas", {"fullname": "Tommy Lucas", "friends": ["https://ig.example/flucas"]}),
      ("https://ig.example/mlucas", {"fullname": "Manuel Lucas", "friends": [{"url": "https://x.example/t", "name": "Tommy Lucas"}]})]
for u, a in fs:
    fc.add_finding(Finding("eval", Seed("name", "Frank Lucas"), "ig", u, a))
rows = {c["url"]: c for c in search.build(fc)["candidates"]}
assert any("Tommy Lucas (named as parent in the case file)" in r for r in rows["https://ig.example/flucas"]["reasons"])
assert not any("friends or followers" in r for u in ("https://ig.example/tlucas", "https://ig.example/mlucas") for r in rows[u]["reasons"])
assert not any("linked with" in r for r in rows["https://ig.example/tlucas"]["reasons"]), "a friends list is no link"
print("ok")

# two full first names sharing only a nickname are two people; spellings and nicknames of one name are not
assert match.compare_names("Joshua Cervantes", "Joseph Cervantes")[0] < 0
assert match.compare_names("Steven Hall", "Stephen Hall")[0] > 0 and match.compare_names("Bill Gray", "William Gray")[0] > 0
print("ok")

# the family search's relatives reach GET /circle (the People card re-reads it after the job), in plain words
from hunt import search as _s  # noqa: E402
ff = Case("family save", "test")
ff.add_seeds([Seed("name", "Frank Lucas")], typed=True)
circle.set_known(ff, "Tommy Lucas (mother)")
_s.ranked_relatives = lambda case: []


async def _no_accounts(case, rels, emit):
    return None
circle.accounts, _real_accounts = _no_accounts, circle.accounts
asyncio.run(circle.family_search(ff, None, lambda e: None))
circle.accounts = _real_accounts
saved = circle.load(ff)
assert [p["name"] for p in saved["people"]] == ["Tommy Lucas"] and saved["people"][0]["how"] and saved["people"][0]["label"], saved
print("ok")

# the people around them as their own list, each with their own possible accounts; a relative's account listing an
# account among its friends ties that account
rc = Case("relatives list", "test")
rc.add_seeds([Seed("name", "Frank Lucas")], typed=True)
circle.set_known(rc, "Tommy Lucas (mother); Amy Lucas (cousin)")
for u, a in [("https://ig.example/fl", {"fullname": "Frank R. Lucas"}),
             ("https://ig.example/tl", {"fullname": "Tommy Lucas", "following": ["https://ig.example/fl"]}),
             ("https://ig.example/other", {"fullname": "Frank Lucas"})]:
    rc.add_finding(Finding("eval", Seed("name", "Frank Lucas"), "ig", u, a))
rep = search.build(rc)
rel = {r["name"]: [a["url"] for a in r["accounts"]] for r in rep["relatives"]}
assert rel == {"Tommy Lucas": ["https://ig.example/tl"], "Amy Lucas": []}, rel
byu = {c["url"]: c for c in rep["candidates"]}
assert any("possible account of Tommy Lucas" in r for r in byu["https://ig.example/fl"]["reasons"])
assert not any("Tommy" in r for r in byu["https://ig.example/other"]["reasons"])
assert not any(c["url"] == "https://ig.example/tl" for p in rep["platforms"] for c in p["candidates"]), "a relative's account isn't theirs"
print("ok")

# a circle step that runs out of time keeps the people it had already found
tc = Case("circle timeout", "test")
tc.add_seeds([Seed("name", "Frank Lucas")], typed=True)
circle.set_known(tc, "Tommy Lucas (mother)")


async def _slow(case, people, emit):
    await asyncio.sleep(5)
_saved_accounts, _saved_s = circle.accounts, circle.PART_S
circle.accounts, circle.PART_S = _slow, 0.5
try:
    got = asyncio.run(circle.run(tc, lambda e: None))
finally:
    circle.accounts, circle.PART_S = _saved_accounts, _saved_s
assert [p["name"] for p in got["people"]] == ["Tommy Lucas"], got["people"]
print("ok")

# "That's them" on an account found by name: its own handle is searched everywhere, its photo searched, and the
# follow event says what started
from hunt import photosearch  # noqa: E402
sc = Case("steer", "test")
sc.add_seeds([Seed("name", "Frank Lucas")], typed=True)
sc.add_finding(Finding("sidedoor", Seed("name", "Frank Lucas"), "TikTok", "https://www.tiktok.com/@flucas88", {"fullname": "Frank Lucas"}))
fanned, evs = [], []


async def _fan(case, seeds, emit, soft=None):
    fanned.extend(s.value for s in seeds)


async def _nothing(*a, **k):
    return {"followed": 1, "accounts": [], "emails": [], "seeds": []} if a and isinstance(a[1], dict) and "candidates" in a[1] else []


async def _pics(case, url, emit=None, fetch=None):
    return {"searched": True, "candidates": ["https://www.instagram.com/x/"]}
saved_fns = (search.fan_out, followup.run, photosearch.run, search.avatars, search.gallery_faces, search.same_posts, search.giveaways)
search.fan_out, followup.run, photosearch.run = _fan, _nothing, _pics
search.avatars = search.gallery_faces = search.same_posts = search.giveaways = _nothing
try:
    asyncio.run(search.after_confirm(sc, "https://www.tiktok.com/@flucas88", evs.append))
finally:
    search.fan_out, followup.run, photosearch.run, search.avatars, search.gallery_faces, search.same_posts, search.giveaways = saved_fns
follow = next(e for e in evs if e["type"] == "follow")
assert fanned == ["flucas88"] and any("flucas88" in s for s in follow["started"]) and any("photo" in s for s in follow["started"]), follow
print("ok")

# namesakes are sent as their own list ("Other people with this name"), each with the one reason it was left out
nm = Case("namesakes", "test")
nm.add_seeds([Seed("name", "Dorian Vell")], typed=True)
for i in range(3):
    nm.add_finding(Finding("sidedoor", Seed("name", "Dorian Vell"), "Facebook", f"https://www.facebook.com/dorian.vell.{i}", {"fullname": "Dorian Vell"}))
fb = next(p for p in search.build(nm)["platforms"] if p["key"] == "facebook")
assert fb["hidden"] == len(fb["namesakes"]) == 3 and all(n["why"] and n["url"] for n in fb["namesakes"]), fb
print("ok")

# two full names sharing neither first nor last name are two people, whatever the letters; a form of the surname isn't
assert match.compare_names("Sam Ortiz", "Dorian Vell")[0] < 0
assert match.compare_names("Vell Media", "Dorian Vell")[0] > 0
print("ok")

# a handle form made from the name that exists and shows the name is listed as possible; one showing another name is not
tf = Case("threads forms", "test")
tf.add_seeds([Seed("name", "Dorian Vell")], typed=True)
for h, n in [("dorianvell_media", "Dorian Vell"), ("dvell", "Sam Ortiz")]:
    tf.add_finding(Finding("instagram_threads", Seed("name", "Dorian Vell"), "Instagram", f"https://www.instagram.com/{h}/",
                           {"fullname": n, "clues": [{"type": "variant", "weight": 0.0, "url": f"https://www.threads.com/@{h}", "quote": h}]}))
ig = next(p for p in search.build(tf)["platforms"] if p["key"] == "instagram")
assert [x["url"] for x in ig["candidates"]] == ["https://www.instagram.com/dorianvell_media/"], ig["candidates"]
assert [n["url"] for n in ig["namesakes"]] == ["https://www.instagram.com/dvell/"]
print("ok")

# Facebook's people search: among 200 namesakes, the one whose Intro says it lives in her town comes first on Facebook
fp = Case("facebook people", "test")
fp.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Orlando, FL")], typed=True)
for i in range(1, 201):
    a = {"fullname": "Dorian Vell", "clues": [{"type": "site_search", "url": "https://www.facebook.com/search/people/?q=x", "quote": f"#{i}"}]}
    a |= {149: {"location": "Orlando, Florida"}, 20: {"location": "Miami, Florida"}, 60: {"hometown": "Orlando, Florida"}}.get(i, {})
    fp.add_finding(Finding("facebook-people", Seed("name", "Dorian Vell"), "Facebook", f"https://www.facebook.com/as.{i}", a))
from hunt import geo  # noqa: E402


async def _offline(*a, **k):
    raise ValueError("offline")
geo._fetch = _offline
fbp = next(p for p in search.build(fp, asyncio.run(geo.locate(["Orlando, FL", "Miami, Florida", "Orlando, Florida"])))["platforms"]
           if p["key"] == "facebook")
assert [x["url"] for x in fbp["candidates"]][:3] == ["https://www.facebook.com/as.149", "https://www.facebook.com/as.20",
                                                      "https://www.facebook.com/as.60"], [x["url"] for x in fbp["candidates"]][:5]
assert fbp["hidden"] == 197
print("ok")

# without a sign-in, who comments on a relative's Facebook posts stands in for likers: the claimant there is a tie,
# frequent or rare-named commenters are leads
_real_fbposts = circle._fb_posts


async def _posts(url, emit, most):
    return [{"url": f"{url}/posts/{i}", "posted_at": f"2025-0{i + 1}-01", "comments_by": [
        {"ownerUsername": "homebox.lucas.77", "name": "Frank Lucas", "text": "love you mom"},
        {"ownerUsername": "zebediah.q", "name": "Zebediah Quill", "text": "nice"}]} for i in range(3)]
circle._fb_posts = _posts
leads_ = []
got = asyncio.run(circle._commenters({"name": "Tommy Lucas", "relation": "parent", "accounts": ["https://www.facebook.com/tommy.lucas.1"]},
                                     "Frank Lucas", set(), leads_, lambda e: None))
circle._fb_posts = _real_fbposts
assert got and got[0]["to"] == "https://www.facebook.com/homebox.lucas.77" and "3 of Tommy Lucas's" in got[0]["text"] and "2025" in got[0]["text"], got
assert got[0]["weight"] < 3.0 and [l["handle"] for l in leads_] == ["zebediah.q"], leads_
print("ok")

# each possible account says what is known of its friends list: listed / private / not listed / not read
assert search.friends_list({"friends": []}) == "listed" and search.friends_list({"friends_status": "private"}) == "private"
assert search.friends_list({}) == "not read"
print("ok")

# the photo link: among 200 Facebook "Dorian Vell"s from a name search, the one whose picture is the picture of an
# account she chose (6 of 64 bits apart, as live) comes first and joins the set; the namesakes don't move
import random  # noqa: E402
rnd = random.Random(7)
ph = Case("photo link", "test")
ph.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Orlando, FL"), Seed("username", "vellx")], typed=True)
mine = rnd.getrandbits(64)
ph.add_finding(Finding("majors", Seed("username", "vellx"), "Instagram", "https://www.instagram.com/vellx/",
                       {"fullname": "Dorian Vell", "image": "https://cdn.example/ig.jpg"}))
ph.add_avatar("https://cdn.example/ig.jpg", b"x", f"{mine:016x}")
for i in range(1, 201):
    u, pic = f"https://www.facebook.com/dorian.vell.{i}", f"https://cdn.example/fb{i}.jpg"
    ph.add_finding(Finding("facebook_people", Seed("name", "Dorian Vell"), "Facebook", u, {"fullname": "Dorian Vell", "image": pic,
                   "clues": [{"type": "site_search", "url": "https://www.facebook.com/search/people/?q=x", "quote": f"#{i}"}]}))
    near = mine ^ sum(1 << b for b in rnd.sample(range(64), 6))  # the same photo, cropped and recompressed
    ph.add_avatar(pic, b"x", f"{near if i == 149 else rnd.getrandbits(64):016x}")
ph.decide("https://www.instagram.com/vellx/", "him")
fbs = next(p for p in search.build(ph)["platforms"] if p["key"] == "facebook")
assert fbs["candidates"][0]["url"] == "https://www.facebook.com/dorian.vell.149", [c["url"] for c in fbs["candidates"][:3]]
assert len(fbs["candidates"]) == 1 and fbs["hidden"] == 199 and fbs["candidates"][0]["score"] > 0.3, fbs["candidates"][0]["score"]
assert any("same profile photo" in t["text"].lower() for t in fbs["candidates"][0]["ties"])
print("ok")

# face ties (hunt-ai 899466d): the same face strong +4.0, a similar face weak +1.5, a different face -3.0
fc2 = Case("face ties", "test")
fc2.add_seeds([Seed("name", "Frank Lucas")], typed=True)
for h in ("a", "b", "c"):
    fc2.add_finding(Finding("eval", Seed("name", "Frank Lucas"), "ig", f"https://ig.example/{h}", {"fullname": "Frank Lucas"}))
fc2.db.execute("insert or replace into meta values ('face_ties', ?)", (json.dumps({
    "https://ig.example/a": {"for": True, "strong": True, "text": "the same face as …"},
    "https://ig.example/b": {"for": True, "strong": False, "text": "a similar face to …"},
    "https://ig.example/c": {"for": False, "strong": True, "text": "a different face from …"}}),))
fr = {c["url"]: c for c in search.build(fc2)["candidates"]}
w = lambda u: [r for r, t in zip(fr[u]["reasons"], fr[u]["tags"]) if t == "face"][0]
assert w("https://ig.example/a").startswith("+4.0") and w("https://ig.example/b").startswith("+1.5") and w("https://ig.example/c").startswith("-3.0")
assert [t["strong"] for t in fr["https://ig.example/b"]["ties"] if t["kind"] == "face"] == [False]
print("ok")

# web search walks every exit and every engine before saying nothing; the engine that answered is asked first next time
from hunt import exits as _exits, websearch  # noqa: E402


class _E:
    def __init__(self, name):
        self.name, self.proxy, self.rested = name, name, []

    def rest(self, site, seconds=None, why=""):
        self.rested.append(why)
lines = [_E("direct"), _E("vps1"), _E("vps2")]


def _pick(site, skip=(), reserve=True):
    left = [e for e in lines if e not in skip]
    if not left:
        raise _exits.Blocked("none")
    return left[0]
asked = []


class _D:
    def __init__(self, proxy=None, timeout=10):
        self.proxy = proxy

    def text(self, q, max_results=10, backend="auto"):
        asked.append((self.proxy, backend))
        if (self.proxy, backend) == ("vps2", "yahoo"):
            return [{"title": "T", "href": "https://example.com/a", "body": "b"}]
        raise RuntimeError("No results found")
_real_pick, _exits.pick = _exits.pick, _pick
try:
    got = websearch._ask("q1", 10, ddgs=_D)
    first = len(asked)
    asked.clear()
    again = websearch._ask("q2", 10, ddgs=_D)
finally:
    _exits.pick = _real_pick
assert got and got[0]["url"] == "https://example.com/a" and first == 2 * len(websearch.ENGINES) + 1, (got, first)
assert again and asked == [("vps2", "yahoo")], asked  # the quiet pairs skipped, the winner first
print("ok")

# a LinkedIn profile with the name and a second tie lends its photo as a reference face (never on the name alone)
lr = {"candidates": [
    {"url": "https://www.linkedin.com/in/a", "attrs": {"image": "https://cdn.example/li.jpg"}, "decision": None, "tier": "maybe",
     "probability": 0.2, "found_by": [], "reasons": ["+6.5 name 'Frank Lucas' matches", "+3.0 location 'Tampa'"], "tags": ["name", "place"]},
    {"url": "https://www.linkedin.com/in/b", "attrs": {"image": "https://cdn.example/lb.jpg"}, "decision": None, "tier": "maybe",
     "probability": 0.3, "found_by": [], "reasons": ["+6.5 name 'Frank Lucas' matches"], "tags": ["name"]}]}
assert search.linkedin_reference(lr)["url"] == "https://www.linkedin.com/in/a"
assert search.linkedin_reference({"candidates": lr["candidates"][1:]}) is None
print("ok")

# Hunt's own SearXNG answers first; ddgs only when it is down or empty
_real_sx = websearch._searxng
websearch._searxng = lambda q, n: [{"title": "S", "url": "https://sx.example/", "snippet": ""}]
os.environ.pop("HUNT_OFFLINE", None)
try:
    assert websearch._ask("q3", 10) == [{"title": "S", "url": "https://sx.example/", "snippet": ""}]
finally:
    os.environ["HUNT_OFFLINE"] = "1"
    websearch._searxng = _real_sx
print("ok")

# after That's them, the case's known face is matched against the open pictures (face.match) and the ties scored
import types  # noqa: E402
_stub = types.ModuleType("hunt.face")
_stub.match = lambda case, items: {u: ({"for": True, "strong": True, "weight": 4.0, "text": "the same face as her chosen accounts"}
                                       if u.endswith(".149") else None) for u, _ in items}
import hunt  # noqa: E402
_had, _had_attr = sys.modules.get("hunt.face"), getattr(hunt, "face", None)
sys.modules["hunt.face"], hunt.face = _stub, _stub
try:
    n = asyncio.run(search.match_faces(ph, search.build(ph), lambda e: None))
finally:
    sys.modules.pop("hunt.face")
    if _had:
        sys.modules["hunt.face"] = _had
    if _had_attr:
        hunt.face = _had_attr
    else:
        del hunt.face
fm = {c["url"]: c for c in search.build(ph)["candidates"]}
assert n == 30 and any(r.startswith("+4.0") for r, t in zip(fm["https://www.facebook.com/dorian.vell.149"]["reasons"],
                                                           fm["https://www.facebook.com/dorian.vell.149"]["tags"]) if t == "face")
print("ok")

# the ids session's locked record: its clues reach the account they name
import hunt.recordsmap as _rm  # noqa: E402
_lk = types.ModuleType("hunt.recordsmap.lockin")
_lk.clues = lambda lock, attrs: [{"type": "record_address", "weight": 4.0, "url": "https://records.example/1",
                                  "quote": "123 Main St"}] if "Main St" in str(attrs) else []
sys.modules["hunt.recordsmap.lockin"], _had_lk = _lk, getattr(_rm, "lockin", None)
_rm.lockin = _lk
lc = Case("locked", "test")
lc.add_seeds([Seed("name", "Frank Lucas")], typed=True)
lc.db.execute("insert or replace into meta values ('locked_id', ?)", (json.dumps({"url": "https://records.example/1"}),))
lc.add_finding(Finding("eval", Seed("name", "Frank Lucas"), "ig", "https://ig.example/m", {"fullname": "Frank Lucas", "bio": "123 Main St"}))
lcand = search.build(lc)["candidates"][0]
sys.modules.pop("hunt.recordsmap.lockin")
if _had_lk:
    _rm.lockin = _had_lk
else:
    del _rm.lockin
assert any(r.startswith("+4.0") for r, t in zip(lcand["reasons"], lcand["tags"]) if t == "record_address"), lcand["reasons"]
assert any(t["kind"] == "home" and t["strong"] for t in lcand["ties"])
print("ok")

# obituaries: a grown person's children are adults, "wife of 52 years, X" is caught; a young person's child stays withheld
from hunt.sources import _kin  # noqa: E402
ob = _kin.from_text("Harold Penwick, 78, of Ocala, died March 3, 2026. He is survived by his wife of 52 years, Marjorie "
                    "Penwick; his sons Dale Penwick of Tampa and Craig Penwick; his daughter Ellen Ross (Gainesville).")
assert {(r["name"], r["relation"], r["minor"]) for r in ob} == {("Marjorie Penwick", "partner", False), ("Dale Penwick", "child", False),
                                                                ("Craig Penwick", "child", False), ("Ellen Ross", "child", False)}, ob
assert [r["minor"] for r in _kin.from_text("Jimmy Vell, 34, of Ocala, is survived by his son Toby Vell.")] == [True]
print("ok")

# no shared picture: her chosen account ties a low name-only account on another site by a copied bio phrase and two
# shared friends (two kinds: the set), a username family alone only lifts it, a plain namesake stays out
tc = Case("ties", "test")
tc.add_seeds([Seed("name", "Dorian Vell")], typed=True)
_by = Seed("name", "Dorian Vell")
_fr = ["https://tt.example/kai.r", "https://tt.example/mo.b", "https://tt.example/zed"]
tc.add_finding(Finding("eval", _by, "TikTok", "https://tt.example/dvell", {"fullname": "Dorian Vell", "friends": _fr,
                       "bio": "restoring old wooden sailboats in Ocala every weekend"}))
tc.decide("https://tt.example/dvell", "him")
for u, a in [("https://other.example/u5", {}), ("https://other.example/dvell_media", {}),
             ("https://other.example/u7", {"bio": "restoring old wooden sailboats in Ocala every weekend", "friends": _fr[:2]})]:
    tc.add_finding(Finding("eval", _by, "Other", u, {"fullname": "Dorian Vell", **a}))
tr = {c["url"]: c for c in search.build(tc)["candidates"]}
assert tr["https://other.example/u7"]["tier"] == "set", tr["https://other.example/u7"]["reasons"]
assert {"bio", "overlap"} <= set(tr["https://other.example/u7"]["tags"]), tr["https://other.example/u7"]["reasons"]
assert tr["https://other.example/u5"]["tier"] != "set" and tr["https://other.example/dvell_media"]["tier"] != "set"
print("ok")

# possible current area: her chosen accounts put him in Orlando and at UCF (the typed town is an old one); That's them asks
# Facebook's people search with those, where his profile (never in the first 200 for the typed town) is listed, and his
# picture, the chosen Instagram's, puts it first; a namesake who went to the same school gets a place reason
import asyncio as _aio  # noqa: E402
from hunt import fbfree as _fbf, geo as _geo  # noqa: E402
rnd = random.Random(11)
ar = Case("area", "test")
ar.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Miami, FL")], typed=True)
mine = rnd.getrandbits(64)
ar.add_finding(Finding("majors", Seed("name", "Dorian Vell"), "Instagram", "https://www.instagram.com/vellx/",
                       {"fullname": "Dorian Vell", "image": "https://cdn.example/ig.jpg", "last_post_at": "2026-11-30"}))
ar.add_finding(Finding("majors", Seed("name", "Dorian Vell"), "LinkedIn", "https://www.linkedin.com/in/asmith-x",
                       {"fullname": "Dorian Vell", "location": "Orlando, Florida", "studied_at": "University of Central Florida",
                        "last_update": "2026-10-01"}))
ar.add_avatar("https://cdn.example/ig.jpg", b"x", f"{mine:016x}")
for u in ("https://www.instagram.com/vellx/", "https://www.linkedin.com/in/asmith-x"):
    ar.decide(u, "him")
asked = []


async def _people(text, kind, limit):
    asked.append(text)
    rows = [{"url": f"https://www.facebook.com/as.{text[12:15]}{i}", "name": "Dorian Vell", "uid": str(i),
             "picture": f"https://cdn.example/{text[12:15]}{i}.jpg"} for i in range(40)]
    if "Orlando" in text:
        rows[2] = {"url": "https://www.facebook.com/dorian.vell.572", "name": "Dorian Vell", "uid": "572",
                   "picture": "https://cdn.example/his.jpg"}
    return rows


_was_people, _fbf.search = _fbf.search, _people
_geo_was, _geo._fetch = _geo._fetch, (lambda *a, **k: (_ for _ in ()).throw(ValueError("offline")))
try:
    got = _aio.run(search.area_search(ar, lambda e: None))
finally:
    _fbf.search, _geo._fetch = _was_people, _geo_was
assert got == ["Orlando", "University of Central Florida"] and asked == ["Dorian Vell Orlando", "Dorian Vell University of Central Florida"], (got, asked)
for r in ar.rows("select url, attrs from findings where source = 'facebook_people'"):
    pic = json.loads(r["attrs"])["image"]
    ar.add_avatar(pic, b"x", f"{(mine ^ 0b111111) if pic.endswith('his.jpg') else rnd.getrandbits(64):016x}")
ar.add_finding(Finding("facebook", Seed("name", "Dorian Vell"), "Facebook", "https://www.facebook.com/as.Uni3",
                       {"fullname": "Dorian Vell", "studied_at": "University of Central Florida"}))
places = _aio.run(_geo.locate(["Miami, FL", "Orlando, Florida"]))
rep = search.build(ar, places)
assert rep["area"]["place"] == "Orlando, Florida" and rep["area"]["pieces"][0]["url"] == "https://www.linkedin.com/in/asmith-x", rep["area"]
fbx = next(p for p in rep["platforms"] if p["key"] == "facebook")
assert fbx["candidates"][0]["url"] == "https://www.facebook.com/dorian.vell.572", [c["url"] for c in fbx["candidates"][:3]]
uni = next(c for c in rep["candidates"] if c["url"] == "https://www.facebook.com/as.Uni3")
assert any("the school the chosen account names" in r for r in uni["reasons"]), uni["reasons"]
print("ok")

# SearXNG: a site: query goes only to the engines that honour site:, and keeps only that site's results
import httpx as _hx  # noqa: E402
from hunt import websearch as _ws  # noqa: E402
_sent = {}


class _R:
    status_code = 200

    def json(self):
        return {"results": [{"url": "https://www.facebook.com/a.b", "title": "A"}, {"url": "https://bing.example/x", "title": "B"}]}


def _get(url, params=None, timeout=None):
    _sent.update(params)
    return _R()


_hget, _hx.get = _hx.get, _get
try:
    got = _ws._searxng('"Dorian Vell" site:facebook.com', 10)
finally:
    _hx.get = _hget
assert _sent["engines"] == _ws.SITE_ENGINES and [g["url"] for g in got] == ["https://www.facebook.com/a.b"], (_sent, got)
print("ok")

# possible relatives Hunt finds without her typing them: a partner from the chosen account's relationship line, a sister
# from "my sister @x" in its posts, a surname in its friends list; a son never (a possible minor); her That's her makes
# the person known (their account's list ties another possible account), Not her drops the card
from hunt import posts as _posts  # noqa: E402
pr = Case("possible relatives", "test")
pr.add_seeds([Seed("name", "Dorian Vell")], typed=True)
_d = Seed("name", "Dorian Vell")
pr.add_finding(Finding("eval", _d, "Instagram", "https://www.instagram.com/dvell.x/",
                       {"fullname": "Dorian Vell", "bio": "Married to Lena Okafor · proud dad of @tiny.vell",
                        "friends": ["https://www.facebook.com/rhea.vell.9"]}))
pr.add_finding(Finding("eval", _d, "Facebook", "https://www.facebook.com/rhea.vell.9", {"fullname": "Rhea Vell"}))
pr.add_finding(Finding("eval", _d, "TikTok", "https://www.tiktok.com/@dvell_q",
                       {"fullname": "Dorian Vell", "followers": ["https://www.facebook.com/rhea.vell.9"]}))
pr.decide("https://www.instagram.com/dvell.x/", "him")
_posts.add_posts(pr, [{"source": "Instagram", "url": "https://www.instagram.com/p/x1/", "account_url": "https://www.instagram.com/dvell.x/",
                       "posted_at": "2026-03-03", "text": "Happy birthday to my sister @mara.vell, love you"}], origin="added")
rel = {r["name"]: r for r in search.build(pr)["possible_relatives"]}
assert set(rel) == {"Lena Okafor", "@mara.vell", "Rhea Vell", "@tiny.vell"}, rel  # the child too, marked
assert rel["@tiny.vell"]["minor"] and rel["@tiny.vell"]["said"] == "possible child (possible minor)", rel["@tiny.vell"]
assert not rel["Rhea Vell"]["minor"]
assert rel["Lena Okafor"]["said"] == "possible spouse" and rel["@mara.vell"]["relation"] == "sister"
assert rel["@mara.vell"]["accounts"] == ["https://www.instagram.com/mara.vell/"] and all(x["url"] for r in rel.values() for x in r["reasons"])
assert "shares the surname Vell" in rel["Rhea Vell"]["reasons"][0]["text"], rel["Rhea Vell"]
# what the bio says, as written and from a possible account: "proud dad of @tiny.vell" names tiny.vell the child, so the
# reason never reads backwards ("calls @tiny.vell 'dad'") and never says "chosen" (History's walk, 2026-12-05)
assert [x["text"] for x in rel["@tiny.vell"]["reasons"]] == ['the possible Instagram account says "proud dad of @tiny.vell"'], rel["@tiny.vell"]
assert rel["Lena Okafor"]["reasons"][0]["text"] == "the possible Instagram account says 'Married to Lena Okafor'", rel["Lena Okafor"]
assert not any("chosen" in x["text"] or " calls " in x["text"] for r in rel.values() for x in r["reasons"]), rel
# a circle find's source is where it was read, never the finder's own word ("listed with them on named")
assert search._circle_said({"source": "named", "quote": "proud dad of @tiny.vell"}) == 'named on a page: "proud dad of @tiny.vell"'
assert search._circle_said({"source": "bio", "quote": "married to Lena Okafor"}) == 'named on their profile: "married to Lena Okafor"'
assert search._circle_said({"source": "FastPeopleSearch", "quote": ""}) == "listed with them on FastPeopleSearch"
# one quote once: the same bio line from two finders is one reason, not two identical chips
assert search._quotes('x says "Married to Lena Okafor" and \'proud dad of @tiny\'') == ["married to lena okafor", "proud dad of @tiny"]
tq = lambda: next(c for c in search.build(pr)["candidates"] if c["url"] == "https://www.tiktok.com/@dvell_q")
assert "relative" not in tq()["tags"]
search.decide_relative(pr, rel["Rhea Vell"] | {"relation": "mother"}, "her")
search.decide_relative(pr, rel["@mara.vell"], "not her")
after = search.build(pr)
assert any("Rhea Vell (possible mother, confirmed by the investigator)" in r for r in tq()["reasons"]), tq()["reasons"]
assert next(r for r in after["possible_relatives"] if r["name"] == "@mara.vell")["decision"] == "not her"  # kept, last, for undo
assert after["possible_relatives"][-1]["name"] == "@mara.vell"
assert next(r for r in after["possible_relatives"] if r["name"] == "Rhea Vell")["decision"] == "her"
print("ok")
assert [(k, h) for k, _, h in search.KIN_AT.findall("Happy anniversary to my love @lena.ok and happy mother's day @rhea.v")] == \
    [("anniversary", "lena.ok"), ("mother's day", "rhea.v")]
print("ok")

# extract.comments' relative facts on a chosen account's comments become possible relatives (a stub until extract merges)
_had_ex = sys.modules.get("hunt.extract")
_ex = types.ModuleType("hunt.extract")
sys.modules["hunt.extract"] = _ex
_ex.comments = lambda thread, post, subject: [{"kind": "relative", "quote": t["text"], "url": t["url"], "value": {
    "name": t["author"], "handle": t["handle"], "account_url": t["account_url"], "relation": "parent", "possible_minor": False}}
    for t in thread if "son" in t["text"]] + [{"kind": "relative", "quote": "x", "url": "u", "value": {"name": "Kid V", "possible_minor": True}}]
_pid = pr.rows("select id from posts where url = 'https://www.instagram.com/p/x1/'")[0]["id"]
pr.db.execute("insert into comments (post_id, author, handle, account_url, text, url) values (?, ?, ?, ?, ?, ?)",
              (_pid, "Jon Pike", "jpike", "https://www.instagram.com/jpike/", "love you son", "https://www.instagram.com/p/x1/c/1"))
cr = {r["name"]: r for r in search.build(pr)["possible_relatives"]}
if _had_ex:
    sys.modules["hunt.extract"] = _had_ex
else:
    del sys.modules["hunt.extract"]
assert cr["Jon Pike"]["relation"] == "parent" and cr["Jon Pike"]["reasons"][0]["url"].endswith("/c/1"), cr.get("Jon Pike")
assert cr["Kid V"]["minor"], cr.get("Kid V")
print("ok")

# each tie carries a short label, a line and its source (ui)
_t = next(c for c in search.build(ph)["candidates"] if c["url"] == "https://www.facebook.com/dorian.vell.149")["ties"]
assert any(t["label"] == "Same photo as Instagram" and t["line"] and t["url"] for t in _t), _t
assert all(len(t["label"].split()) <= 5 for t in _t)
_r = next(c for c in search.build(pr)["candidates"] if c["url"] == "https://www.tiktok.com/@dvell_q")["ties"]
assert any(t["label"] == "Relative in friends" for t in _r), _r
print("ok")
_a = {a["name"]: a for a in search.asks(search.build(pr))}
assert _a["Rhea Vell"]["answer"] == "yes" and _a["Lena Okafor"]["label"] == "Possible spouse" and _a["Lena Okafor"]["url"]
_res = asyncio.run(search.answer_ask(pr, _a["Lena Okafor"]["id"], "no"))
assert next(a for a in search.asks(search.build(pr)) if a["name"] == "Lena Okafor")["answer"] == "no" and set(_res) == {"started", "found", "moved"}
print("ok")

# aliases: her file's other names are searched like the name; Hunt's finds ("née", a chosen account's other full name)
# are asked; a yes makes the name a seed and an account in only that name then matches it
al = Case("aliases", "test")
al.add_seeds([Seed("name", "Dorian Vell")], typed=True)
al.db.execute("insert or replace into meta values ('subject_file', ?)", (json.dumps({"aliases": ["DORIAN Q VELL", "Dorian Marsh", "D Vell"]}),))
assert search.file_aliases(al) == ["Dorian Marsh"], search.file_aliases(al)
_v = Seed("name", "Dorian Vell")
al.add_finding(Finding("eval", _v, "Instagram", "https://www.instagram.com/dv.q/", {"fullname": "Dorian Vell", "bio": "Ocala · née Penrose"}))
al.add_finding(Finding("eval", _v, "TikTok", "https://www.tiktok.com/@dq.films", {"fullname": "Dee Kestrel"}))
al.add_finding(Finding("eval", Seed("name", "Dorian Penrose"), "Facebook", "https://www.facebook.com/d.penrose.4", {"fullname": "Dorian Penrose"}))
al.decide("https://www.instagram.com/dv.q/", "him")
al.decide("https://www.tiktok.com/@dq.films", "him")
pa = {a["name"]: a for a in search.build(al)["possible_aliases"]}
assert set(pa) == {"Dorian Penrose", "Dee Kestrel"}, pa
assert pa["Dorian Penrose"]["said"] == "also known as" and "née Penrose" in pa["Dorian Penrose"]["reasons"][0]["text"]
fb = lambda: next(c for c in search.build(al)["candidates"] if c["url"] == "https://www.facebook.com/d.penrose.4")
assert not any(t == "name" and r.startswith("+6") for r, t in zip(fb()["reasons"], fb()["tags"]))
_res = asyncio.run(search.answer_ask(al, f"alias:{pa['Dorian Penrose']['key']}", "yes"))
assert _res["search"] == ["Dorian Penrose"] and "Dorian Penrose" in {s.value for s in al.seeds() if s.kind == "name"}
assert next(a for a in search.build(al)["possible_aliases"] if a["name"] == "Dorian Penrose")["decision"] == "yes"
assert any(t == "name" and "matches 'Dorian Penrose'" in r for r, t in zip(fb()["reasons"], fb()["tags"])), fb()["reasons"]
search.decide_alias(al, pa["Dee Kestrel"], "no")
assert [a["decision"] for a in search.build(al)["possible_aliases"]] == ["yes", "no"]
# a nickname form counts a little less than the very name
assert 0 < match.compare_names("Jim Vell", "James Vell")[0] < match.compare_names("James Vell", "James Vell")[0]
print("ok")
from hunt.seed import from_fields  # noqa: E402
assert Seed("name", "Dorian Penrose") in from_fields({"name": "Dorian Vell", "aliases": ["Dorian Penrose"]})
print("ok")

# followers and following: a shared private account counts, a shared celebrity nothing, a mutual follow more; alt-shaped
# accounts in her chosen account's own list become possible second accounts; a surname that follows back a possible relative
ls = Case("lists", "test")
ls.add_seeds([Seed("name", "Dorian Vell")], typed=True)
_n = Seed("name", "Dorian Vell")
_star = {"handle": "megastar", "url": "https://www.instagram.com/megastar/", "verified": True}
_close = [{"handle": f"pal{i}", "url": f"https://www.instagram.com/pal{i}/", "private": True} for i in range(3)]
ls.add_finding(Finding("eval", _n, "Instagram", "https://www.instagram.com/dvell.x/", {"fullname": "Dorian Vell"}))
ls.decide("https://www.instagram.com/dvell.x/", "him")


class _Reads:
    async def followers(self, url):
        return [_star, *_close, {"handle": "dvell.priv", "name": "D. Vell", "url": "https://www.instagram.com/dvell.priv/",
                                 "private": True, "follows_back": True},
                {"handle": "rhea.vell", "name": "Rhea Vell", "url": "https://www.instagram.com/rhea.vell/", "follows_back": True},
                {"handle": "x_q", "name": "Sam Ortiz", "url": "https://www.instagram.com/x_q/"}]


from hunt import circle as _circ  # noqa: E402
_cr, _circ._collect_reads = _circ._collect_reads, lambda case: _Reads()
try:
    assert asyncio.run(search.read_lists(ls, "https://www.instagram.com/dvell.x/", lambda e: None)) == 7
finally:
    _circ._collect_reads = _cr
ls.add_finding(Finding("eval", _n, "TikTok", "https://www.tiktok.com/@dv_tt", {"fullname": "Dorian Vell", "followers": _close[:2]}))
ls.add_finding(Finding("eval", _n, "TikTok", "https://www.tiktok.com/@dv_fan", {"fullname": "Dorian Vell", "followers": [_star]}))
assert search.second_accounts(ls, search.build(ls)["candidates"]) == 1
lb = {c["url"]: c for c in search.build(ls)["candidates"]}
tt, fan = lb["https://www.tiktok.com/@dv_tt"], lb["https://www.tiktok.com/@dv_fan"]
assert "overlap" in tt["tags"] and "overlap" not in fan["tags"], (tt["reasons"], fan["reasons"])
assert any("@pal0, @pal1" in r for r in tt["reasons"]) and any(t["label"] == "Same close people" for t in tt["ties"])
alt = lb["https://www.instagram.com/dvell.priv/"]
assert any(t["label"] == "Possible second account" for t in alt["ties"]) and "burner" not in str(alt).lower()
assert "https://www.instagram.com/x_q/" not in lb
rv = next(r for r in search.build(ls)["possible_relatives"] if r["name"] == "Rhea Vell")
assert "follow each other" in rv["reasons"][0]["text"]
print("ok")
lb = {c["url"]: c for c in search.build(ls)["candidates"]}
assert lb["https://www.tiktok.com/@dv_tt"]["overlap"]["count"] == 2 and lb["https://www.tiktok.com/@dv_tt"]["overlap"]["via"] == "chosen"
# a small account with one strong tie to her chosen account (close people in common) is in the set; a big one isn't
_tt = lb["https://www.tiktok.com/@dv_tt"]
assert search.tier({**_tt, "attrs": {**_tt["attrs"], "followers_count": 300}}, [{"kind": "circle", "for": True, "strong": True, "text": "x"}]) == "set"
assert search.tier({**_tt, "attrs": {**_tt["attrs"], "followers_count": 50_000}}, [{"kind": "circle", "for": True, "strong": True, "text": "x"}]) == "maybe"
print("ok")

# undo: a confirmed relative taken back stops tying; an alias yes taken back loses its seed; "Not right" on one clue
# drops it until undone; That's them undone retracts the seeds taken from the account
_q = lambda: next(c for c in search.build(pr)["candidates"] if c["url"] == "https://www.tiktok.com/@dvell_q")
assert any("Rhea Vell" in r for r in _q()["reasons"])
asyncio.run(search.answer_ask(pr, "relative:rheavell", None))
assert not any("Rhea Vell" in r for r in _q()["reasons"]) and "rheavell" not in search.relative_decisions(pr)
asyncio.run(search.answer_ask(pr, "relative:rheavell", "yes"))
assert any("Rhea Vell" in r for r in _q()["reasons"])
search.clue_off(pr, "https://www.tiktok.com/@dvell_q", "relative", "Rhea Vell")
assert not any("Rhea Vell" in r for r in _q()["reasons"])
search.clue_off(pr, "https://www.tiktok.com/@dvell_q", "relative", "Rhea Vell", undo=True)
assert any("Rhea Vell" in r for r in _q()["reasons"])
asyncio.run(search.answer_ask(al, "alias:dorianpenrose", "unsure"))
assert "Dorian Penrose" not in {s.value for s in al.seeds()}
al.add_seeds([Seed("username", "dvq_taken")], {"dvq_taken": "https://www.instagram.com/dv.q/"})
assert search.retract(al, "https://www.instagram.com/dv.q/") == 1 and "dvq_taken" not in {s.value for s in al.seeds()}
print("ok")

# account size decides what frequent commenters mean: on a big account 96 fans on several posts give no possible relative,
# a commenter with the surname still does; on a small one a frequent commenter is a lead
import hunt.collect as _col  # noqa: E402
sz = Case("size", "test")
sz.add_seeds([Seed("name", "Dorian Vell")], typed=True)
sz.add_finding(Finding("eval", Seed("name", "Dorian Vell"), "TikTok", "https://www.tiktok.com/@dvell", {"fullname": "Dorian Vell", "followers_count": 480_000}))
sz.decide("https://www.tiktok.com/@dvell", "him")
_fans = [{"handle": f"fan{i}", "name": f"Fan Person{i}", "platform": "TikTok", "comments": 5, "tagged": 0, "mentions": 0,
          "tagged_them": 0, "posts": {1, 2, 3}, "first": "2025-03-01", "last": "2026-11-20"} for i in range(96)]
_kin2 = {"handle": "ana.vell", "name": "Ana Vell", "platform": "TikTok", "comments": 2, "tagged": 0, "mentions": 0, "tagged_them": 0,
         "posts": {1, 2}, "first": "2025-03-01", "last": "2026-11-20"}
_ps, _col.people_seen = getattr(_col, "people_seen", None), lambda case: _fans + [_kin2]
try:
    big = search.build(sz)["possible_relatives"]
    assert [r["name"] for r in big] == ["Ana Vell"] and "March 1, 2025" in big[0]["reasons"][0]["text"], big
    sz.add_finding(Finding("eval", Seed("name", "Dorian Vell"), "TikTok", "https://www.tiktok.com/@dvell", {"followers_count": 240}))
    assert len(search.build(sz)["possible_relatives"]) == 1 + search.SEEN_MOST
finally:
    if _ps:
        _col.people_seen = _ps
    else:
        del _col.people_seen
print("ok")

# altlink's style and hours ties reach the account (a stub until research's altlink merges): weak, labelled
_alt = types.ModuleType("hunt.altlink")
_alt.link = lambda posts, chosen: {"https://www.tiktok.com/@dv_fan": [{"type": "style", "weight": 1.5, "url": chosen[0],
                                   "quote": "Its posts' wording is the closest of 3 accounts compared"}]}
import hunt as _hunt  # noqa: E402
sys.modules["hunt.altlink"], _hunt.altlink = _alt, _alt
_posts.add_posts(ls, [{"source": "Instagram", "url": f"https://www.instagram.com/p/s{i}/", "account_url": "https://www.instagram.com/dvell.x/",
                       "posted_at": "2026-03-03", "text": "x"} for i in range(2)], origin="added")
try:
    _f = next(c for c in search.build(ls)["candidates"] if c["url"] == "https://www.tiktok.com/@dv_fan")
finally:
    del sys.modules["hunt.altlink"], _hunt.altlink
assert any(t["label"] == "Writes alike" and not t["strong"] for t in _f["ties"]), _f["ties"]
print("ok")
search.clue_off(pr, "https://www.tiktok.com/@dvell_q", "relative", "Rhea Vell")
_off = [t for t in _q()["ties"] if t.get("off")]
assert len(_off) == 1 and _off[0]["type"] == "relative" and _off[0]["quote"] == "Rhea Vell"
search.clue_off(pr, "https://www.tiktok.com/@dvell_q", "relative", "Rhea Vell", undo=True)
print("ok")

# hometown apart from the current area: the chosen account's high school town and "From" give the hometown; a relative's
# account there adds a family piece; an account listing that town gets "In their hometown", never "lives in"; a possible
# relative listed there is put first with the reason
hm = Case("hometown", "test")
hm.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Miami, FL")], typed=True)
hm.add_finding(Finding("eval", _d, "Facebook", "https://www.facebook.com/dvell.h", {"fullname": "Dorian Vell", "hometown": "Ocala, Florida",
                       "location": "Miami, Florida", "friends": ["https://www.facebook.com/tess.vell", "https://www.facebook.com/omar.vell"]}))
hm.add_finding(Finding("eval", _d, "Facebook", "https://www.facebook.com/tess.vell", {"fullname": "Tess Vell", "location": "Ocala, Florida"}))
hm.add_finding(Finding("eval", _d, "Facebook", "https://www.facebook.com/omar.vell", {"fullname": "Omar Vell", "location": "Denver, Colorado"}))
hm.add_finding(Finding("eval", _d, "Instagram", "https://www.instagram.com/dv.oc/", {"fullname": "Dorian Vell", "location": "Ocala, Florida"}))
hm.decide("https://www.facebook.com/dvell.h", "him")
_hp = asyncio.run(_geo.locate(["Miami, FL", "Miami, Florida", "Ocala, Florida", "Denver, Colorado"]))
hr = search.build(hm, _hp)
assert hr["hometown"]["read"].startswith("Ocala") and hr["area"]["read"].startswith("Miami"), (hr["hometown"], hr["area"])
assert all("lives in" not in p["text"] and "is from" not in p["text"] for p in hr["hometown"]["pieces"])
_oc = next(c for c in hr["candidates"] if c["url"] == "https://www.instagram.com/dv.oc/")
assert any(t["label"] == "In their hometown" for t in _oc["ties"]) and "hometown" in _oc["tags"], _oc["reasons"]
_prs = [r["name"] for r in hr["possible_relatives"]]
assert _prs[0] == "Tess Vell" and "Omar Vell" in _prs, _prs
assert any("possible hometown" in x["text"] for x in hr["possible_relatives"][0]["reasons"])
print("ok")
from hunt import clues_off as _co  # noqa: E402
search.clue_off(pr, "https://www.tiktok.com/@dvell_q", "relative", "Rhea Vell")
assert _co.is_off(pr, "https://www.tiktok.com/@dvell_q", {"type": "relative", "quote": "its friends include Rhea Vell"})
assert not _co.is_off(pr, "https://www.tiktok.com/@dvell_q", {"type": "photo", "quote": "x"})
search.clue_off(pr, "https://www.tiktok.com/@dvell_q", "relative", "Rhea Vell", undo=True)
print("ok")
from hunt import sidedoor as _sd  # noqa: E402
_tc = Case("trades", "test")
_tc.add_seeds([Seed("name", "Dorian Vell"), Seed("employer", "Vell Films LLC")], typed=True)
_tc.add_finding(Finding("eval", _d, "TikTok", "https://www.tiktok.com/@dvf", {"bio": "Filmmaker and director in Ocala"}))
_tc.decide("https://www.tiktok.com/@dvf", "him")
assert _sd.trades(_tc) == ["filmmaker", "director"], _sd.trades(_tc)
assert 'site:instagram.com "Dorian Vell" filmmaker' in _sd.queries("Dorian Vell", "Ocala", _sd.trades(_tc))
print("ok")

# the running area: weighed by kind and how new; a newer chosen account and a picture's sign agree on Orlando and outweigh
# an older Miami listing; lena's possible_area meta follows it, described only
ra = Case("running area", "test")
ra.add_seeds([Seed("name", "Dorian Vell")], typed=True)
ra.add_finding(Finding("eval", _d, "Facebook", "https://www.facebook.com/dv.ra", {"fullname": "Dorian Vell", "location": "Miami, Florida",
                       "last_post_at": "2021-01-10"}))
ra.add_finding(Finding("eval", _d, "Instagram", "https://www.instagram.com/dv.ra/", {"fullname": "Dorian Vell", "location": "Orlando, Florida",
                       "last_post_at": "2026-11-02"}))
ra.decide("https://www.facebook.com/dv.ra", "him")
_rp = asyncio.run(_geo.locate(["Miami, Florida", "Orlando, Florida", "Orlando, FL"]))
assert search.build(ra, _rp)["area"]["read"].startswith("Miami")  # only the old listing so far
ra.decide("https://www.instagram.com/dv.ra/", "him")
ra.db.execute("insert or replace into meta values ('photo_places', ?)", (json.dumps([{"place": "Orlando, FL", "level": "city", "confidence": 0.6,
              "url": "https://www.instagram.com/p/sign1/", "image": "a.jpg", "posted_at": "2026-10-01", "quote": "A sign in the picture reads 'Orlando Ave'."}]),))
_ar = search.build(ra, _rp)["area"]
assert _ar["read"].startswith("Orlando") and not _ar["strong"] and _ar["count"] == 1, _ar  # one picture alone doesn't count
_pa = json.loads(ra.meta("possible_area"))
assert _pa["place"].startswith("Orlando") and len(_pa["signals"]) == 1 and all("lives in" not in s["what"] for s in _pa["signals"]), _pa
print("ok")

# her documents' clues (ids' lockin.doc_clues, stubbed): an agreeing DOB is a strong tie; a conflicting one sinks the account
import hunt.recordsmap as _rm2  # noqa: E402
_dl = types.ModuleType("hunt.recordsmap.lockin")
_dl.clues = lambda lock, attrs: []
_dl.doc_clues = lambda case, attrs, url: ([{"type": "doc_dob", "weight": 5, "url": url, "quote": "the date of birth agrees with her file"}]
                                           if attrs.get("dob") == "1990-04-09" else
                                           [{"type": "doc_dob_conflict", "weight": -8, "url": url, "quote": "the date of birth differs from her file"}]
                                           if attrs.get("dob") else [])
sys.modules["hunt.recordsmap.lockin"], _had_dl = _dl, getattr(_rm2, "lockin", None)
_rm2.lockin = _dl
try:
    dc = Case("doc clues", "test")
    dc.add_seeds([Seed("name", "Dorian Vell")], typed=True)
    for u, dob in (("https://records.example/a", "1990-04-09"), ("https://records.example/b", "1971-02-02")):
        dc.add_finding(Finding("eval", _d, "Records", u, {"fullname": "Dorian Vell", "dob": dob, "location": "Ocala, FL"}))
    dr = {c["url"]: c for c in search.build(dc)["candidates"]}
finally:
    sys.modules.pop("hunt.recordsmap.lockin")
    if _had_dl:
        _rm2.lockin = _had_dl
    else:
        del _rm2.lockin
assert "doc_dob" in dr["https://records.example/a"]["tags"] and dr["https://records.example/a"]["probability"] > dr["https://records.example/b"]["probability"]
assert dr["https://records.example/b"]["tier"] == "no" and "differs from her file" in dr["https://records.example/b"]["ruled_out"], dr["https://records.example/b"]
print("ok")

# "Not right" on one of the account's own reasons (a link to a profile in the file): the original goes, one off copy stays
nr = Case("not right", "test")
nr.add_seeds([Seed("name", "Dorian Vell"), Seed("url", "https://instagram.example/dorianvell/")], typed=True)
nr.add_finding(Finding("eval", _d, "Bluesky", "https://bsky.example/profile/dorianvell",
                       {"fullname": "Dorian Vell", "links": ["https://instagram.example/dorianvell/"]}))
_b = lambda: next(c for c in search.build(nr)["candidates"] if c["url"] == "https://bsky.example/profile/dorianvell")
_lt = next(t for t in _b()["ties"] if t["kind"] == "link")
_p0 = _b()["probability"]
search.clue_off(nr, "https://bsky.example/profile/dorianvell", _lt["kind"], _lt["line"])
_ts = [t for t in _b()["ties"] if t["kind"] == "link"]
assert len(_ts) == 1 and _ts[0]["off"] and not _ts[0]["for"] and _b()["probability"] < _p0, (_ts, _b()["probability"], _p0)
search.clue_off(nr, "https://bsky.example/profile/dorianvell", _lt["kind"], _lt["line"], undo=True)
assert any(t["kind"] == "link" and t["for"] and not t.get("off") for t in _b()["ties"]) and _b()["probability"] == _p0
print("ok")
from hunt import demo as _demo  # noqa: E402
_dmc = Case("demo relatives", "test")
_dmc.add_seeds([Seed("name", "Dorian Vell")], typed=True)
_dmc.add_finding(Finding("maigret", Seed("username", "dorianvell"), "TikTok", _demo.TT, {"fullname": "Dorian Vell",
                 "bio": "moving day vlogs · married to Mira Quellan · proud dad of @pip.vell.demo"}))
_dmc.decide(_demo.TT, "him")
_da = {a["name"]: a for a in search.asks(search.build(_dmc))}
assert _da["Mira Quellan"]["url"] == _demo.TT and not _da["Mira Quellan"]["minor"]
assert _da["@pip.vell.demo"]["minor"] and [a["url"] for a in _da["@pip.vell.demo"]["accounts"]] == ["https://tiktok.example/@pip.vell.demo"], _da
print("ok")
# a re-run adds its clue once to the finding already there, not one more row
_kc = lambda: _kp.rows("select count(*) n from findings where url = 'https://ig.example/k'")[0]["n"]
_kp = Case("keep", "test")
_kp.add_seeds([Seed("name", "Dorian Vell")], typed=True)
for _ in range(3):
    search.keep_finding(_kp, Finding("giveaway", _d, "ig", "https://ig.example/k", {"clues": [{"type": "birthday", "weight": 3.5,
                                     "url": "https://ig.example/p/1", "quote": "Happy birthday Dorian"}]}))
assert _kc() == 1 and len(json.loads(_kp.rows("select attrs from findings")[0]["attrs"])["clues"]) == 1
print("ok")
# a site that refused every read is "blocked", not "none"
_bl = search.checklist([], [{"source": "instagram_free", "seed_kind": "username", "seed": "x", "status": "failed",
                             "note": "Instagram refused the logged-out read (HTTP 429): rate limited"}])
assert next(p for p in _bl if p["key"] == "instagram")["status"] in ("blocked", "not_checked")
_bl2 = search.checklist([], [{"source": s, "seed_kind": "username", "seed": "x", "status": "failed", "found": 0,
                              "note": "Instagram walled every exit (login wall)"} for s in search.CHECKS.get("instagram", ())])
assert next(p for p in _bl2 if p["key"] == "instagram")["status"] == "blocked", next(p for p in _bl2 if p["key"] == "instagram")
print("ok")
# each tie carries its grade and the rule behind it
_g = next(t for c in search.build(ph)["candidates"] if c["url"].endswith(".149") for t in c["ties"] if t["kind"] == "photo")
assert _g["grade"] == "strong" and _g["bits"] >= 3 and "bits" in _g["rule"], _g
assert search.grade(-1.5, False, "place")["grade"] == "against" and search.grade(1.0, False, "name")["grade"] == "weak"
print("ok")

# TikTok covers reach face.others as items {account: [(post url, picture)]} (collect and face stubbed)
_col2 = sys.modules.get("hunt.collect")


async def _covers(url, folder, n=12):
    return [(f"{url}/video/1", folder / "c1.jpg"), (f"{url}/video/2", folder / "c2.jpg")]


_cv, _col.covers_of = getattr(_col, "covers_of", None), _covers
try:
    _items = asyncio.run(search.tiktok_covers(ls, {"candidates": [{"url": "https://www.tiktok.com/@dv_tt", "decision": None, "tier": "maybe"},
                                                                  {"url": "https://www.instagram.com/x/", "decision": None, "tier": "maybe"}]}, lambda e: None))
finally:
    if _cv:
        _col.covers_of = _cv
    else:
        del _col.covers_of
assert list(_items) == ["https://www.tiktok.com/@dv_tt"] and _items["https://www.tiktok.com/@dv_tt"][0][0].endswith("/video/1")
print("ok")
# a "no" stays listed (last) for her undo; ids reads meta hometown
search.decide_relative(hm, {"key": "tessvell", "name": "Tess Vell"}, "not her")
assert search.build(hm, _hp)["possible_relatives"][-1]["name"] == "Tess Vell"
assert json.loads(hm.meta("hometown"))["place"].startswith("Ocala")
print("ok")

# read order: the name-form, personal-sized account is read first whatever its score
from hunt import followup as _fu  # noqa: E402
_cands = [{"url": f"https://www.instagram.com/dorian.vell.{i}/", "probability": 0.3, "attrs": {"followers": 90_000}} for i in range(9)]
_cands.insert(7, {"url": "https://www.instagram.com/dorianvell_media/", "probability": 0.0, "attrs": {"followers": 373}})
_cands.append({"url": "https://www.instagram.com/coffee_lover/", "probability": 0.35, "attrs": {}})
_order = sorted(_cands, key=lambda c: _fu.read_first(c, ["dorian", "vell"]))
assert _order[0]["url"].endswith("dorianvell_media/") and _order[-1]["url"].endswith("coffee_lover/"), [c["url"] for c in _order]
print("ok")

# a record clearly theirs: the same name, the very date of birth and the town go to the set on their own
ar2 = Case("record auto", "test")
ar2.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Ocala, FL"), Seed("dob", "1990-04-09")], typed=True)
ar2.add_finding(Finding("licences", _d, "Licences", "https://records.example/lic/1", {"fullname": "Dorian Vell", "dob": "1990-04-09",
                        "location": "Ocala, FL"}))
ar2.add_finding(Finding("licences", _d, "Licences", "https://records.example/lic/2", {"fullname": "Dorian Vell", "dob": "1971-02-02",
                        "location": "Ocala, FL"}))
_ap = asyncio.run(_geo.locate(["Ocala, FL"]))
_rr = {c["url"]: c for c in search.build(ar2, _ap)["candidates"]}
assert _rr["https://records.example/lic/1"]["tier"] == "set", _rr["https://records.example/lic/1"]["ties"]
assert _rr["https://records.example/lic/2"]["tier"] == "no"
print("ok")
# ids' same_person: a record clearly the locked person goes to the set with its tie named; her "not him" still wins
_sp = types.ModuleType("hunt.recordsmap.lockin")
_sp.clues = lambda lock, attrs: []
_sp.doc_clues = lambda case, attrs, url: []
_sp.same_person = lambda case: {"https://records.example/lic/2": "the same name and street address as the locked licence"}
sys.modules["hunt.recordsmap.lockin"], _had_sp = _sp, getattr(_rm2, "lockin", None)
_rm2.lockin = _sp
try:
    _s2 = {c["url"]: c for c in search.build(ar2, _ap)["candidates"]}
    assert _s2["https://records.example/lic/2"]["tier"] == "no", (_s2["https://records.example/lic/2"]["tier"], _s2["https://records.example/lic/2"]["ties"], _s2["https://records.example/lic/2"]["reasons"])
    _sp.same_person = lambda case: {"https://records.example/lic/3": "the same name and street address as the locked licence"}
    ar2.add_finding(Finding("licences", _d, "Licences", "https://records.example/lic/3", {"fullname": "Dorian Vell", "location": "Miami, FL"}))
    _s3 = next(c for c in search.build(ar2, _ap)["candidates"] if c["url"] == "https://records.example/lic/3")
    assert _s3["tier"] == "set" and any(t["label"] == "Same as the locked record" for t in _s3["ties"]), _s3["ties"]
finally:
    sys.modules.pop("hunt.recordsmap.lockin")
    if _had_sp:
        _rm2.lockin = _had_sp
    else:
        del _rm2.lockin
print("ok")

# initials: "example-user" is a weak name form once the middle initial is known (here from the account she chose), never alone
it = Case("initials", "test")
it.add_seeds([Seed("name", "Dorian Vell")], typed=True)
it.add_finding(Finding("eval", _d, "Instagram", "https://www.instagram.com/dv_x/", {"fullname": "Dorian Q Vell"}))
it.add_finding(Finding("eval", _d, "GitHub", "https://github.com/dqv7294", {"fullname": "Dorian Vell"}))
_gh = lambda: next(c for c in search.build(it)["candidates"] if c["url"] == "https://github.com/dqv7294")
assert not any("initials" in r for r in _gh()["reasons"])  # middle initial not known yet
it.decide("https://www.instagram.com/dv_x/", "him")
assert any("initials (D. Q. V.) with digits" in r for r in _gh()["reasons"]) and _gh()["tier"] != "set", _gh()["reasons"]
print("ok")
# the owner's "auto link anything clearly mine", live-shaped: Instagram confirmed; its GitHub (initials handle, the same first
# name, 14 followers) linked from the personal site in his bio goes in with no question; another initials GitHub with no
# link stays out, and a linked one showing another first name (a conflict) stays out too
_site = {"type": "link", "url": "https://dorianvell.example/", "quote": "the personal website named in the chosen Instagram account's bio links to it"}
it.add_finding(Finding("eval", _d, "GitHub", "https://github.com/dqv7295", {"fullname": "Dorian", "followers_count": 9}))
it.add_finding(Finding("eval", _d, "GitHub", "https://github.com/mqv7294", {"fullname": "Marcus Vell", "followers_count": 5, "clues": [_site]}))
it.add_finding(Finding("eval", _d, "GitHub", "https://github.com/dqv7294", {"fullname": "Dorian", "followers_count": 14, "clues": [_site]}))
_at = {c["url"]: c for c in search.build(it)["candidates"]}
assert _at["https://github.com/dqv7294"]["tier"] == "set", _at["https://github.com/dqv7294"]["ties"]
assert _at["https://github.com/dqv7295"]["tier"] != "set" and _at["https://github.com/mqv7294"]["tier"] != "set"
print("ok")
# one picture alone never sets the area; two pictures from different posts that agree do count (weakly)
_one = [{"place": "Orlando, FL", "said": "a picture", "url": "https://p.example/1", "date": "2026-10-01", "kind": "photo", "weight": 0.25}]
assert search.current_area(_one, _rp) is None
assert search.current_area(_one + [dict(_one[0], url="https://p.example/2")], _rp)["read"].startswith("Orlando")
print("ok")
# an email front that is only their name run together is generic, never searched as theirs
_g, _gen = search.email_fronts([Seed("email", "dorianvell@gmail.com"), Seed("email", "dvell@gmail.com"),
                                Seed("email", "velvetforge77@mail.example")], ["Dorian Vell"])
assert _g == ["velvetforge77"] and set(_gen) == {"dorianvell", "dvell"}, (_g, _gen)
print("ok")

# a locked employer: the namesake naming it rises with a strong work tie, the one naming another employer drops
em = Case("employer", "test")
em.add_seeds([Seed("name", "Dorian Vell")], typed=True)
em.db.execute("insert or replace into meta values ('locked_employer', ?)", (json.dumps({"name": "Quillfeather Studios LLC",
              "domain": "quillfeather.example", "handle": "quillfeather", "role": "Creative Director",
              "sources": [{"text": "the chosen Instagram account's bio names @quillfeather", "url": "https://www.instagram.com/dv.q/"}]}),))
em.decide("https://www.instagram.com/dv.q/", "him")  # the account the employer was read from: hers
em.add_finding(Finding("eval", _d, "LinkedIn", "https://linkedin.example/in/dv1", {"fullname": "Dorian Vell", "works_at": "Quillfeather Studios"}))
em.add_finding(Finding("eval", _d, "LinkedIn", "https://linkedin.example/in/dv2", {"fullname": "Dorian Vell", "works_at": "Acme Freight Corp"}))
em.add_finding(Finding("eval", _d, "Facebook", "https://facebook.example/dv3", {"fullname": "Dorian Vell"}))
_er = search.build(em)
_e = {c["url"]: c for c in _er["candidates"]}
assert _e["https://linkedin.example/in/dv1"]["probability"] > _e["https://facebook.example/dv3"]["probability"] > _e["https://linkedin.example/in/dv2"]["probability"]
assert any(t["kind"] == "work" and t["strong"] for t in _e["https://linkedin.example/in/dv1"]["ties"])
assert _er["employer"]["name"] == "Quillfeather Studios LLC" and len(_er["employer"]["sources"]) == 1

# birthday posts already collected: "thanks for the wishes" the day after the file's date lifts an account above a
# same-town namesake whose "Happy birthday Mom!" is someone else's; a birthday post on another day counts against
from hunt import posts as _posts, search as _search  # noqa: E402
from hunt.case import Case as _Case  # noqa: E402
from hunt.seed import Finding as _F  # noqa: E402
_bc = _Case("bday posts", "fixture")
_bc.add_seeds([Seed("name", "Orla Fenwick"), Seed("dob", "1980-06-04")], typed=True)
_bc.db.executescript(_posts.SCHEMA)
for _u, _ps in {"https://facebook.example/orla.f": [("2025-06-05", "Thank you everyone for all the birthday wishes yesterday"),
                                                    ("2024-06-05", "Belated birthday dinner, thank you all")],
                "https://instagram.example/orlafenwick": [("2025-07-04", "Happy birthday Mom! love you")],
                "https://x.example/orla_fenwick": [("2025-09-12", "Thanks for the birthday love everyone")]}.items():
    _bc.add_finding(_F("eval", Seed("name", "Orla Fenwick"), _u.split("/")[2].split(".")[0], _u, {"fullname": "Orla Fenwick"}))
    for _k, (_d, _x) in enumerate(_ps):
        _bc.db.execute("insert into posts (source, account_url, url, posted_at, text, origin, fetched_at) values ('t', ?, ?, ?, ?, 'fetched', '')",
                       (_u, f"{_u}/p/{_k}", _d, _x))
_bt = _search.post_birthdays(_bc, [{"url": u, "attrs": {}} for u in ("https://facebook.example/orla.f",
                                    "https://instagram.example/orlafenwick", "https://x.example/orla_fenwick")])
_bf = _bt[match.norm_url("https://facebook.example/orla.f")]
assert _bf[0] == 3.5 and "June 5, 2025" in _bf[2] and "June 4" in _bf[2], _bf
assert match.norm_url("https://instagram.example/orlafenwick") not in _bt, _bt
assert _bt[match.norm_url("https://x.example/orla_fenwick")][0] == -3.5, _bt  # another month: the investigator's rule-out
# her window: the day itself to a week after ("born Feb 2, posts Feb 5, my birthday weekend"), a day before for time zones
assert search._bday_window((2, 5), (2, 2)) and search._bday_window((2, 9), (2, 2)) and search._bday_window((1, 1), (12, 31))
assert search._bday_window((2, 1), (2, 2)) and not search._bday_window((2, 10), (2, 2)) and not search._bday_window((1, 30), (2, 2))
print("ok")

# a town from their history: ids' address hits and a chosen account's own "I grew up in" count for an account there,
# below the current town, and "a different region" from where they live now no longer counts against it
_pc = _Case("past towns", "fixture")
_pc.db.execute("insert or replace into meta values ('address_hits', ?)", (__import__("json").dumps(
    [{"address": "12 Larch Way, Dunmore, PA 18512", "route": "people_search", "site": "a people-search site",
      "url": "https://people.example/x", "quote": "lists Orla Fenwick formerly at 12 Larch Way", "past": True}]),))
_pp = _search.past_places(_pc, [])
assert _pp and _pp[0]["city"] == "Dunmore" and _pp[0]["state"] == "PA", _pp
_pt = _search.past_tie({"url": "https://facebook.example/of", "attrs": {"location": "Dunmore, PA"}}, _pp)
assert _pt and _pt[0] == _search.PAST_BITS < 1.1 and "matches a past address from a people-search site (a past address)" in _pt[2], _pt
assert _search.past_tie({"url": "https://facebook.example/of2", "attrs": {"location": "Dunmore, TX"}}, _pp) is None
assert _search.past_tie({"url": "https://facebook.example/of3", "attrs": {"location": "Scranton, PA"}}, _pp) is None
_pc.db.executescript(_posts.SCHEMA)
_pc.db.execute("create table if not exists post_extra (post_id integer primary key, extra text)")
_pid = _pc.db.execute("insert into posts (source, account_url, url, posted_at, text, origin, fetched_at) values "
                      "('t', 'https://tiktok.example/@orlaf', 'https://tiktok.example/@orlaf/video/1', '2026-01-02', '', 'fetched', '')").lastrowid
_pc.db.execute("insert into post_extra values (?, ?)", (_pid, __import__("json").dumps({"facts": [
    {"kind": "place", "value": {"place": "Kettle Falls, WA", "city": "Kettle Falls", "state": "WA", "role": "from", "when": "hometown"},
     "quote": "I grew up in Kettle Falls"}]})))
_ls = _search.past_places(_pc, [{"url": "https://tiktok.example/@orlaf", "site": "TikTok", "decision": "him", "attrs": {}}])
assert any(x["city"] == "Kettle Falls" and x["source"] == "the chosen TikTok account's own post" for x in _ls), _ls
print("ok")

# a handle family past the name: glendavex19 → glendavex19_media is one family; …vex4 → …vex42 is just another number
_k = lambda h, p: {"platform": p, "handle": h, "stem": entity._stem(h), "bio": set(), "people": set()}
assert entity._shared(_k("orlavex19", "tiktok"), [_k("orlavex19media", "other")], {"orlavex"}) == ["family"]
assert entity._shared(_k("orlavex4", "tiktok"), [_k("orlavex42", "other")], {"orlavex"}) == []
assert entity._shared(_k("orlavex", "tiktok"), [_k("orlavexmedia", "other")], {"orlavex"}) == []  # the name alone is anyone's
print("ok")

# where a relative was seen, per reason, for the screen's label ("In a video")
assert search._where("A video posted March 3, 2026 says: “my sister Kit”", "https://www.tiktok.com/@maya.builds/video/1") == "video"
assert search._where("x", "https://www.instagram.com/reel/abc/") == "video"
assert search._where("x", "https://www.instagram.com/p/abc/") == "post" and search._where("x", "https://www.facebook.com/x/posts/1") == "post"
assert search._where("A comment on a post of the chosen account", "https://x.example/p/1") == "comment"
assert search._where("calls them 'mom'", "https://bsky.example/profile/x") == "profile"
_ak = search.asks({"possible_relatives": [{"key": "k", "name": "Kit V", "relation": "sister", "accounts": [], "reasons": [
    {"text": "A video posted March 3, 2026 says: “my sister Kit”", "url": "https://www.tiktok.com/@maya.builds/video/1"},
    {"text": "calls them 'sis'", "url": "https://www.tiktok.com/@maya.builds"}]}]})
assert _ak[0]["where"] == "video" and [x["where"] for x in _ak[0]["reasons"]] == ["video", "profile"], _ak
print("ok")

# the owner's timed run, 2026-12-05: three strangers set by three scoring bugs
from hunt import pivot  # noqa: E402
tr = Case("timed run traps", "test")
_dn = Seed("name", "Dorian Vell")
tr.add_seeds([Seed("name", "Dorian Vell"), Seed("username", "dorianvell")], typed=True)
tr.add_seeds([Seed("username", "dorian.vell"), Seed("username", "dvell")])  # name-only forms Hunt guessed
tr.add_finding(Finding("eval", Seed("username", "dorianvell"), "Substack", "https://substack.com/@dorianvell",
                       {"fullname": "Dorian Vell", "links": ["https://dorianvell.substack.com"]}))
tr.add_finding(Finding("eval", _dn, "Loforo", "https://loforo.com/u/blogdv", {"fullname": "Dorian Vell", "links": ["https://blogdv.loforo.com"]}))
tr.add_finding(Finding("eval", _dn, "GitHub", "https://github.com/dorianvelltv",
                       {"fullname": "Dorian Vell", "website": "https://dorianvell.tv", "company": "Quillfeather"}))
tr.add_finding(Finding("eval", _dn, "X", "https://x.com/dv_elsewhere", {"fullname": "Dorian Vell", "website": "https://dvell.example/about"}))
# 2) the GitHub namesake's own employer, learned from a possible account she never chose, must not confirm it
tr.add_seeds([Seed("employer", "Quillfeather")], {"Quillfeather": "https://www.instagram.com/dorianvell_media/"})
tr.db.execute("insert or replace into meta values ('locked_employer', ?)", (json.dumps({"name": "Quillfeather", "sources": [
    {"text": "the GitHub account lists Quillfeather", "url": "https://github.com/dorianvelltv"}]}),))
_tr = {c["url"]: c for c in search.build(tr)["candidates"]}
for _u in _tr:
    assert _tr[_u]["tier"] != "set", (_u, _tr[_u]["reasons"])
# 1) a link to its own subdomain or site under its own handle, or one carrying a name-only handle, is no tie
assert not any("links to" in r for r in _tr["https://substack.com/@dorianvell"]["reasons"]), _tr["https://substack.com/@dorianvell"]["reasons"]
assert not any("links to" in r for r in _tr["https://loforo.com/u/blogdv"]["reasons"])
assert not any("links to" in r for r in _tr["https://github.com/dorianvelltv"]["reasons"])
assert not any("links to" in r for r in _tr["https://x.com/dv_elsewhere"]["reasons"]), _tr["https://x.com/dv_elsewhere"]["reasons"]
assert not any("employer" in r for r in _tr["https://github.com/dorianvelltv"]["reasons"]), _tr["https://github.com/dorianvelltv"]["reasons"]
assert match.self_link("https://dorianvell.substack.com", "dorianvell") and not match.self_link("https://dorianvell.substack.com", "vellmusic")
# once she chooses the account it was learned from, the employer counts again
tr.decide("https://www.instagram.com/dorianvell_media/", "him")
tr.add_finding(Finding("eval", _dn, "Instagram", "https://www.instagram.com/dorianvell_media/", {"fullname": "Dorian Vell"}))
assert any("employer" in r for r in next(c for c in search.build(tr)["candidates"] if c["url"] == "https://github.com/dorianvelltv")["reasons"])
# 3) a role mailbox found on a page never becomes their email, nor its front a username
assert pivot.role_email("blog@wordpress.com") and pivot.role_email("no-reply-7@x.example") and not pivot.role_email("dvell88@x.example")
tr.add_seeds([Seed("email", "blog@wordpress.com"), Seed("email", "dvell88@mail.example")], {"blog@wordpress.com": "https://x.example/"})
assert "blog@wordpress.com" not in {s.value for s in tr.seeds()} and "dvell88@mail.example" in {s.value for s in tr.seeds()}
assert search.email_fronts([Seed("email", "blog@wordpress.com"), Seed("email", "info@dv.example")], ["Dorian Vell"]) == ([], [])
print("ok")

# a business page named with a first name and 's ("Dorian's", a logo) is no name match and not worth a look on that alone;
# the full name, or the surname beside other words, still is
bp = Case("first name only", "test")
_bn = Seed("name", "Dorian Vell")
bp.add_seeds([_bn], typed=True)
bp.add_finding(Finding("eval", _bn, "Instagram", "https://www.instagram.com/dorians/", {"fullname": "Dorian's", "username": "dorians"}))
bp.add_finding(Finding("eval", _bn, "Instagram", "https://www.instagram.com/dorian/", {"fullname": "Dorian", "username": "dorian"}))
bp.add_finding(Finding("eval", _bn, "Instagram", "https://www.instagram.com/dorianvell_media/", {"fullname": "Dorian Vell", "username": "dorianvell_media"}))
bp.add_finding(Finding("eval", _bn, "Instagram", "https://www.instagram.com/vell_designs/", {"fullname": "Vell", "username": "vell_designs"}))
_bp = {c["url"]: c for c in search.build(bp)["candidates"]}
for _u in ("https://www.instagram.com/dorians/", "https://www.instagram.com/dorian/"):
    assert _bp[_u]["tier"] == "no" and not any(t["kind"] == "name" and t["for"] for t in _bp[_u]["ties"]), (_u, _bp[_u]["ties"])
assert any(t["kind"] == "name" and t["for"] for t in _bp["https://www.instagram.com/dorianvell_media/"]["ties"])
assert any("is part of" in r for r in _bp["https://www.instagram.com/vell_designs/"]["reasons"]), _bp["https://www.instagram.com/vell_designs/"]["reasons"]
print("ok")

# who she is asked about: someone only on 2 posts is a quiet
# lead linked to a post, never a question; a shared surname or a regular across years is asked; 5 open questions at most
qa = Case("asks", "test")
qa.add_seeds([Seed("name", "Dorian Vell")], typed=True)
qa.add_finding(Finding("eval", Seed("name", "Dorian Vell"), "Instagram", "https://www.instagram.com/dvell.q/", {"fullname": "Dorian Vell", "followers_count": 300}))
qa.decide("https://www.instagram.com/dvell.q/", "him")
_posts.add_posts(qa, [{"source": "Instagram", "url": f"https://www.instagram.com/p/q{i}/", "account_url": "https://www.instagram.com/dvell.q/",
                       "posted_at": f"2025-0{i + 1}-01", "text": "x"} for i in range(6)], origin="added")
_pid = [r["id"] for r in qa.rows("select id from posts order by posted_at")]
_seen = lambda h, nm, ps, a, b: {"handle": h, "name": nm, "platform": "Instagram", "comments": 0, "tagged": 0, "mentions": 0,
                                 "tagged_them": 0, "posts": set(ps), "first": a, "last": b}
_people = [_seen("hb_friend", "", _pid[:2], "2024-10-07", "2025-06-27"),
           _seen("lifer", "", _pid, "2023-02-01", "2025-06-01")] + \
          [_seen(f"kin{i}", f"Kin{chr(97 + i)} Vell", _pid[:1], "2025-01-01", "2025-01-01") for i in range(7)]
_ps, _col.people_seen = getattr(_col, "people_seen", None), lambda case: _people
try:
    _qr = search.build(qa)
    _pr = {r["name"]: r for r in _qr["possible_relatives"]}
    assert _pr["@hb_friend"]["quiet"] and not _pr["@lifer"]["quiet"], _pr
    assert _pr["@hb_friend"]["reasons"][0]["url"].startswith("https://www.instagram.com/p/q"), _pr["@hb_friend"]
    _as = search.asks(_qr)
    assert "relative:hbfriend" not in {a["id"] for a in _as} and len(_as) == search.ASK_MOST, [a["id"] for a in _as]
    assert all(a["where"] == "post" for a in _as if a["id"] == "relative:lifer")
    assert [a["id"] for a in _as][0].startswith("relative:kin"), [a["id"] for a in _as]  # the surname first, the regular after
    assert search._where("@hb_friend appears on 2 posts of the chosen Instagram account", "https://www.instagram.com/dvell.q/") == "post"
    # the pop-up's picture and post links: the relative's own account picture when the case has it, else people_seen's
    qa.add_finding(Finding("eval", Seed("name", "Dorian Vell"), "Instagram", "https://www.instagram.com/kin0/",
                           {"fullname": "Kina Vell", "image": "https://cdn.example/kin0.jpg"}))
    _people[1]["pic"] = "https://cdn.example/lifer.jpg"
    _as2 = {a["id"]: a for a in search.asks(search.build(qa))}
    _k0 = _as2["relative:kinavell"]
    assert _k0["photo"] == _k0["pics"][0] == _k0["accounts"][0]["photo"] == "https://cdn.example/kin0.jpg", _k0
    assert _k0["reasons"][0]["posts"] and _k0["reasons"][0]["posts"][0].startswith("https://www.instagram.com/p/q"), _k0["reasons"]
    if "relative:lifer" in _as2:
        assert _as2["relative:lifer"]["photo"] == "https://cdn.example/lifer.jpg" and len(_as2["relative:lifer"]["reasons"][0]["posts"]) == 3
finally:
    if _ps:
        _col.people_seen = _ps
    else:
        del _col.people_seen
print("ok")

# an account two people share (steer's joint): never a name conflict, and its people listed one by one (made-up names)
assert match.compare_names("The Quellans", "Rina Quellan")[0] > 0 and match.compare_names("Jo & Rina Quellan", "Rina Quellan")[0] > 0
assert match.compare_names("Jo & Rina Quellan", "Dorian Quellan") is None  # neutral, never -3.3
jt = Case("joint", "test")
jt.add_seeds([Seed("name", "Dorian Quellan")], typed=True)
jt.add_finding(Finding("eval", Seed("name", "Dorian Quellan"), "Instagram", "https://www.instagram.com/dquellan/",
                       {"fullname": "Dorian Quellan", "following": [{"url": "https://www.instagram.com/thequellans/", "name": "The Quellans"}]}))
jt.decide("https://www.instagram.com/dquellan/", "him")
jt.add_finding(Finding("eval", Seed("name", "Dorian Quellan"), "Facebook", "https://www.facebook.com/jo.rina.quellan",
                       {"fullname": "Jo & Rina Quellan", "bio": "Proud parents, married 34 years",
                        "friends": [{"url": "https://www.instagram.com/dquellan/"}]}))
_jr = {r["name"]: r for r in search.build(jt)["possible_relatives"]}
assert "Jo & Rina Quellan" not in _jr and {"Jo Quellan", "Rina Quellan"} <= set(_jr), list(_jr)
assert _jr["Rina Quellan"]["relation"] == "parent" and "https://www.facebook.com/jo.rina.quellan" in _jr["Jo Quellan"]["accounts"], _jr["Rina Quellan"]
assert "shared account" in _jr["Jo Quellan"]["reasons"][0]["text"], _jr["Jo Quellan"]["reasons"]
print("ok")

# the investigator's interview: "moved here" to a place the file never lists rules an account out; a past employer on LinkedIn that
# matches the file's counts for it (made-up names)
lv = Case("jane signals", "test")
lv.add_seeds([Seed("name", "Orla Fenwick"), Seed("location", "Tulsa, OK")], typed=True)
lv.db.execute("insert or replace into meta values ('subject_file', ?)", (json.dumps({"employers": ["Brightline Roofing LLC"]}),))
for _u, _a in {"https://x.example/orla_moved": {"fullname": "Orla Fenwick", "bio": "Just moved to Denver, CO!"},
               "https://x.example/orla_ok": {"fullname": "Orla Fenwick", "bio": "Finally moved to Tulsa"},
               "https://linkedin.example/in/orla-f": {"fullname": "Orla Fenwick", "employers": ["Acme Freight", "Brightline Roofing"]},
               "https://linkedin.example/in/orla-g": {"fullname": "Orla Fenwick", "employers": ["Quillfeather Studios"]}}.items():
    lv.add_finding(Finding("eval", Seed("name", "Orla Fenwick"), _u.split("/")[2], _u, _a))
_lv = {c["url"]: c for c in search.build(lv)["candidates"]}
assert _lv["https://x.example/orla_moved"]["tier"] == "no" and any("a place not in the file" in r for r in _lv["https://x.example/orla_moved"]["reasons"])
assert not any("not in the file" in r for r in _lv["https://x.example/orla_ok"]["reasons"])
assert any("an employer in the file" in r for r in _lv["https://linkedin.example/in/orla-f"]["reasons"]), _lv["https://linkedin.example/in/orla-f"]["reasons"]
assert _lv["https://linkedin.example/in/orla-f"]["probability"] > _lv["https://linkedin.example/in/orla-g"]["probability"]
# past employers against an employer seed too, and maiden and married names both count
_r = match.score(Seed("name", "Orla Fenwick"), "https://linkedin.example/in/x", {"fullname": "Orla Fenwick", "employers": ["Brightline Roofing"]},
                 [Seed("name", "Orla Fenwick"), Seed("employer", "Brightline Roofing")])[2]
assert any("past employer 'Brightline Roofing'" in r for r in _r), _r
_mm = [Seed("name", "Orla Fenwick"), Seed("name", "Orla Hartigan")]
assert match.score(Seed("name", "Orla Hartigan"), "https://x.example/oh", {"fullname": "Orla Hartigan"}, _mm)[2][0].startswith("+") and \
    match.score(Seed("name", "Orla Fenwick"), "https://x.example/of", {"fullname": "Orla Fenwick"}, _mm)[2][0].startswith("+")
print("ok")

# Lena: everything is "possible". No reason, tie, suggestion, possible relative or ask on her screen carries a certainty
# word (the demo case: every kind of account, record and relative it has)
import re as _re  # noqa: E402
from hunt import pivot as _pv  # noqa: E402
_dc = _demo.build(reset=True)
_rep = search.build(_dc)
_texts = [r for c in _rep["candidates"] for r in c["reasons"]] + [t["text"] for c in _rep["candidates"] for t in c["ties"]] + \
    [s["why"] for s in _pv.suggestions(_rep, 0.0)] + \
    [x["text"] for r in _rep.get("possible_relatives") or [] for x in r["reasons"]] + \
    [a["line"] for a in search.asks(_rep)] + [x["text"] for a in search.asks(_rep) for x in a["reasons"]]
_sure = _re.compile(r"\((?:likely|almost certain|very likely|unlikely|roughly even)\)|\b(?:a|the) (?:likely|almost certain|very likely) \w+ (?:account|record)", _re.I)
assert _texts and not [x for x in _texts if _sure.search(x)], [x for x in _texts if _sure.search(x)][:5]
print("ok")

# the live birthday read (insite.birthday_ties) uses the same window: a first-person post 3 days late counts, 10 days late not
from hunt import insite as _ins  # noqa: E402
_on = _ins.birthday_ties("https://x.example/a", {"hits": [{"date": "2025-02-05", "text": "my birthday weekend", "kind": "post",
                                                           "url": "https://x.example/p/1"}]}, (2, 2))
assert _on and _on[0]["for"] and "within a week of February 2" in _on[0]["text"], _on
_off = _ins.birthday_ties("https://x.example/a", {"hits": [{"date": "2025-02-12", "text": "my birthday", "kind": "post", "url": "u"}]}, (2, 2))
assert _off and not _off[0]["for"], _off
assert search._label("circle", True, "Its friends include …", None, {}) in ("Tied to people they know", "Relative in friends")
print("ok")
