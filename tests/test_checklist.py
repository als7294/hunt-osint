"""Self-check for the search session's work: the platform checklist, a decision as the anchor, clues, handle guesses, the
side door (web search mocked), the records switch, deadlines and the build cache. Run: uv run python test_checklist.py

Offline, fictional people only.
"""

import asyncio
import json
import os
import tempfile
import time
import warnings

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)  # leftovers filled the Mac's disk once
warnings.filterwarnings("ignore", message="Using `httpx` with")

from hunt import app as server, entity, match, pivot, search, sidedoor  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed, from_fields  # noqa: E402

name, handle, place = Seed("name", "Dorian Vell"), Seed("username", "velvetforge77"), Seed("location", "Ocala, FL")
case = Case("checklist test", "self-check, fictional")
case.add_seeds([name, handle, place])
case.add_run("maigret", handle, "found", 3, 700, "")
case.add_run("majors", handle, "nothing found", 0, 3, "")
add = lambda seed, site, url, src="maigret", **attrs: case.add_finding(Finding(src, seed, site, url, attrs))
add(handle, "Instagram", "https://www.instagram.com/velvetforge77/", fullname="Dorian Vell")
add(handle, "TikTok", "https://www.tiktok.com/@velvetforge77", src="social-analyzer")
add(handle, "TikTok", "https://www.tiktok.com/@velvetforge77", src="whatsmyname")  # two engines agree: one candidate
add(handle, "Chess.com", "https://www.chess.com/member/velvetforge77")  # a handle alone: capped
add(name, "Facebook", "https://www.facebook.com/dorian.vell.1", src="sidedoor", fullname="Dorian Vell")
add(name, "Facebook", "https://www.facebook.com/dorian.vell.2", src="sidedoor", fullname="Dorian Vell",
    clues=[{"type": "search_engine", "url": "https://www.google.com/search?q=x", "quote": "Dorian Vell · Ocala, Florida"},
           {"type": "place", "url": "https://www.google.com/search?q=x", "quote": "'Ocala' in the result", "weight": 2.8},
           {"type": "relative"}])  # a clue without a url never counts

# 1. the checklist: main platforms in order, then other sites; each with a status; every candidate ranked, none hidden
snap = asyncio.run(search.snapshot(case))
plat = {p["key"]: p for p in snap["platforms"]}
assert [p["key"] for p in snap["platforms"]] == ["instagram", "facebook", "tiktok", "x", "youtube", "snapchat", "linkedin", "threads", "other"]
assert plat["instagram"]["status"] == "found" and plat["facebook"]["status"] == "found", plat["facebook"]
assert plat["facebook"]["hidden"] == 1  # dorian.vell.1: nothing but the name searched for, a namesake counted, not listed
assert plat["tiktok"]["candidates"][0]["found_by"] == ["social-analyzer", "whatsmyname"]
assert plat["linkedin"]["status"] == "not_checked" and "LinkedIn" in plat["linkedin"]["why_not"], plat["linkedin"]
assert plat["threads"]["status"] == "none"  # majors checked it and found nothing
fb = plat["facebook"]["candidates"]
assert [x["url"][-1] for x in fb] == ["2"], fb  # the one the engine shows in Ocala
assert {"type", "quote", "url"} <= set(fb[0]["clues"][0]) and fb[0]["why"].endswith("."), fb[0]
assert not any(c["type"] == "relative" for c in fb[0]["clues"])
entry = plat["instagram"]["candidates"][0]
assert set(entry) >= {"url", "handle", "name", "photo", "score", "why", "clues", "confirmed"} and entry["handle"] == "velvetforge77"
chess = next(c for c in plat["other"]["candidates"] if "chess" in c["url"])
assert chess["score"] <= 0.5, chess

# 2. her decision is the anchor: confirming Instagram lifts the chess.com account on the same rare handle, and says why
before = chess["score"]


class Req:  # the route itself, past the HTTP layer's sign-in
    path_params = {"slug": case.name}
    app = type("App", (), {"state": type("State", (), {"jobs": {}})})

    async def json(self):
        return {"url": "https://www.instagram.com/velvetforge77/", "decision": "him"}


resp = json.loads(asyncio.run(server.post_decision(Req())).body)
plat = {p["key"]: p for p in resp["platforms"]}
ig = plat["instagram"]["candidates"][0]
assert ig["tier"] == "set" and ig["confirmed"], ig
# a shared handle is one weak channel: chess.com is a "maybe", with a tie that names the account it shares it with
chess = next(c for c in plat["other"]["candidates"] if "chess" in c["url"])
assert chess["tier"] == "maybe" and chess["score"] < 0.6, chess
t = next(t for t in chess["ties"] if "same rare username" in t["text"])
assert t["kind"] == "handle" and t["for"] and not t["strong"] and t["to"] == "https://www.instagram.com/velvetforge77/", t
assert len({t["text"] for c in plat["other"]["candidates"] for t in c["ties"]}) > 1  # not one sentence on every card
assert {p["key"]: p for p in resp["platforms"]}["instagram"]["candidates"][0]["confirmed"]
# her confirmed handle as another account's display name ("VellMedia" on example-user): a handle tie too, so a maybe
gh = Case("display tie", "self-check, fictional")
gh.add_seeds([handle])
gh.add_finding(Finding("maigret", handle, "TikTok", "https://www.tiktok.com/@velvetforge77", {}))
gh.add_finding(Finding("github", handle, "GitHub", "https://github.com/dv7294", {"fullname": "VelvetForge77"}))
gh.decide("https://www.tiktok.com/@velvetforge77", "him")
assert next(x for x in search.build(gh)["candidates"] if "github" in x["url"])["tier"] == "maybe"

# 3. clues and facts in match.score: a birth year in the handle, an employer in the bio, a guessed handle barely counts
subject = [Seed("name", "Dorian Vell"), Seed("dob", "1994-02-03"), Seed("employer", "Ironwood Freight")]
p, _, reasons, tags = match.score(Seed("username", "dvell94"), "https://x.com/dvell94", {"bio": "dispatcher at Ironwood Freight"}, subject)
assert "dob" in tags and "employer" in tags, reasons
g, _, greasons, _ = match.score(Seed("username", "dorianvell"), "https://www.instagram.com/dorianvell/",
                                {"guessed_from": "Dorian Vell"}, subject)
assert g < 0.3 and "guessed from the name" in greasons[0], greasons
assert len(match.clues({"clues": [{"type": "circle", "url": "u"}, {"type": "x"}]})) == 1

# 4. name -> handles: maiden name, nickname, middle, birth year, capped at 40
hs = pivot.handle_guesses("Katherine Ann Moss", ["Katherine Bell"], [1994])
assert len(hs) <= 40 and {"katherinemoss", "katherinemoss1994", "kmoss94", "katherinebell", "annmoss"} <= set(hs), hs
assert any(h.startswith(("kate", "kathy", "katie")) for h in hs), hs
g = search.guesses(case, [name])
assert list(g) == ["Dorian Vell"] and "dorianvell" in g["Dorian Vell"] and len(g["Dorian Vell"]) <= search.GUESSES

# 5. the side door, web search mocked: results -> profiles with a search_engine clue
assert sidedoor.profile_url("https://www.instagram.com/p/abc/") is None
assert sidedoor.profile_url("https://www.tiktok.com/@dvell/video/1")[2] == "https://www.tiktok.com/@dvell"
assert sidedoor.queries("Dorian Vell", "Ocala")[0] == '"Dorian Vell" "Ocala" site:instagram.com' and len(sidedoor.queries("Dorian Vell", "Ocala")) == 18
from hunt import websearch  # noqa: E402


async def fake_web(qs, results=10):  # the free search, offline: one Instagram hit with the town, one stranger
    return {q: ([{"title": "Dorian Vell (@dvell) • Instagram", "url": "https://www.instagram.com/dvell/",
                  "snippet": "Ocala, Florida. Trucks and dogs."},
                 {"title": "Dorian Gillum - Facebook", "url": "https://www.facebook.com/dorian.gillum", "snippet": "Ocala"}]
                if q.endswith("site:instagram.com") and "Ocala" in q else []) for q in qs}
websearch.search = fake_web
free, _, note = asyncio.run(sidedoor.search(name, [place]))  # a stranger's name left out: engines ignore the quotes
assert [f.url for f in free] == ["https://www.instagram.com/dvell/"] and note.endswith("web search: 1 profiles from 18 queries"), note
ig = free[0].attrs
assert {c["type"] for c in ig["clues"]} == {"search_engine", "place"} and ig["fullname"] == "Dorian Vell", ig
assert sidedoor.distinctive("#tbt the long ride home through the hills with my favourite crew today") == "the long ride home through the hills with my favourite"

# 6. records on unless she turns them off; on, a state's sources run for the subject's state only
src = lambda n: type("S", (), {"NAME": n})
case.db.execute("insert or replace into meta values ('records', 'off')")
assert search._skip(src("courts_fl"), case, {"FL"}) == "public records are off for this case"
case.db.execute("delete from meta where key = 'records'")
assert search.subject_states(case) == {"FL"}
assert search._skip(src("courts_fl"), case, {"FL"}) is None and "covers TX only" in search._skip(src("courts_tx"), case, {"FL"})
assert search._skip(src("github"), case, {"FL"}) is None
case.db.execute("insert or replace into meta values ('records', 'off')")

# 7. deadlines: a source past its deadline is a failed run, not a stalled search; accounts are told as each source returns
class Slow:
    NAME, KINDS, DEADLINE = "slowpoke", {"username"}, 0.2
    async def search(seed):
        await asyncio.sleep(5)
class Quick:
    NAME, KINDS = "quick", {"username"}
    async def search(seed):
        return [Finding("quick", seed, "Kick", "https://kick.com/velvetforge77", {})], 1, "ok"
real, search.SOURCES[:] = list(search.SOURCES), [Slow, Quick]
events = []
t = time.monotonic()
asyncio.run(search.fan_out(case, [handle], events.append))
search.SOURCES[:] = real
assert time.monotonic() - t < 3
runs = {r["source"]: r for r in case.rows("select source, status, note from runs where source in ('slowpoke', 'quick')")}
assert runs["slowpoke"]["status"] == "failed" and "longer than 0.2 s" in runs["slowpoke"]["note"], runs
assert any(e["type"] == "account" and e.get("first") and e["url"] == "https://kick.com/velvetforge77" for e in events), events

# collect's shared budget pauses a site (exits.Paused): said once per site per search, every seed marked not asked
class Paused(Exception):
    pass
class Walled:
    NAME, KINDS = "walled-ig", {"username"}
    async def search(seed):
        raise Paused("Instagram paused until 21:40")
paused_case = Case("paused test", "self-check, fictional")
search.SOURCES[:] = [Walled]
logs = []
seeds3 = [Seed("username", h) for h in ("velvetforge77", "velvetforge78", "velvetforge79")]
asyncio.run(search.fan_out(paused_case, seeds3, logs.append))
asyncio.run(search.fan_out(paused_case, [Seed("username", "velvetforge80")], logs.append))  # a second fan-out, same search
search.SOURCES[:] = real
said = [e["message"] for e in logs if e["type"] == "log" and "paused" in e["message"]]
assert said == ["Instagram paused until 21:40"], said
notes = [r["note"] for r in paused_case.rows("select status, note from runs where source = 'walled-ig'") if r["status"] == "skipped"]
assert len(notes) == 4 and sum(n == "not asked: Instagram paused until 21:40" for n in notes) == 1, notes

# a soft fan-out returns at `soft` seconds with the slow sources still running, and they finish after
class Late:
    NAME, KINDS, DEADLINE = "latecomer", {"username"}, 2
    async def search(seed):
        await asyncio.sleep(0.4)
        return [Finding("latecomer", seed, "Kick", "https://late.test/velvetforge77", {})], 1, "ok"
async def soft():
    rest = await search.fan_out(case, [handle], events.append, soft=0.1)
    shown = bool(case.rows("select 1 from runs where source = 'latecomer'"))
    await rest
    return shown
search.SOURCES[:] = [Late]
assert asyncio.run(soft()) is False and case.rows("select status from runs where source = 'latecomer'")[0]["status"] == "found"
search.SOURCES[:] = real

# the whole search: her results are on screen ("done", first_pass) before a slow source answers. A fresh case with no
# places and records off, so nothing before the first pass reads the web; the search is stopped at the first pass,
# because everything after it reads live pages (the soft fan-out check above shows slow sources still land)
class Slowpoke:
    NAME, KINDS, DEADLINE = "slowpoke2", {"username"}, 30
    async def search(seed):
        await asyncio.sleep(20)
        return [Finding("slowpoke2", seed, "Kick", "https://slow.test/velvetforge77", {})], 1, "ok"
class FirstPass(Exception):
    pass
from hunt import followup  # noqa: E402
real_first, real_s = followup.mine_first, search.FIRST_S
async def _none(*a):
    return []
fresh = Case("first pass test", "self-check, fictional")
fresh.db.execute("insert or replace into meta values ('records', 'off')")
followup.mine_first, search.FIRST_S, search.SOURCES[:] = _none, 16, [Slowpoke]  # soft fan-out returns at 1 s
ev, t0, at = [], time.monotonic(), {}
def note(e):
    ev.append(e)
    if e.get("first_pass"):
        at["first_pass"] = time.monotonic() - t0
        raise FirstPass
async def until_first_pass():
    try:
        await search.run(fresh, [handle], note, capture=False)
    except FirstPass:
        pass
asyncio.run(until_first_pass())
followup.mine_first, search.FIRST_S, search.SOURCES[:] = real_first, real_s, real
assert "first_pass" in at and at["first_pass"] < 20, at
assert not any(e.get("type") == "source" and e.get("source") == "slowpoke2" and e.get("status") == "found" for e in ev)
print("first pass before slow sources: ok", round(at["first_pass"], 1), "s")

# 8. build() is cached per case until the case changes, and the copy it returns is the caller's own
a = search.build(case)
a["candidates"].clear()
t = time.monotonic()
b = search.build(case)
assert b["candidates"] and time.monotonic() - t < 0.5
case.decide("https://www.tiktok.com/@velvetforge77", "not him")
assert next(x for x in search.build(case)["candidates"] if "tiktok" in x["url"])["decision"] == "not him"

# 9. the search form's fields -> seeds; a profile URL is a confirmed candidate at once
seeds = from_fields({"name": "Dorian Vell", "names": ["Dorian Bell"], "dob": "02/03/1994", "city": "Ocala", "state": "FL",
                     "profile_url": "instagram.com/dvell"})
assert {(s.kind, s.value) for s in seeds} >= {("name", "Dorian Vell"), ("name", "Dorian Bell"), ("dob", "1994-02-03"),
                                               ("location", "Ocala, FL"), ("url", "https://instagram.com/dvell"), ("username", "dvell")}, seeds
new = Case("form test", "self-check, fictional")
server.confirm_url(new, "https://www.instagram.com/dvell/")
x = search.build(new)["candidates"][0]
assert x["decision"] == "him" and x["site"] == "Instagram" and search.in_person(x)

# 10. following their accounts: a bio naming her handle on another platform is a second identifier; handle variants;
# a confirmed account's link page and GitHub commits give emails; what it names becomes a candidate and a seed
from hunt import followup  # noqa: E402
bio = "Creative Director - @acme.shop\nTiktok 300k+ @ velvetforge77\nig: dv.films"
fs = pivot.facts({"bio": bio}, "https://www.instagram.com/dvell_media/")
assert {(f["value"], f.get("platform")) for f in fs if f["rank"] == 1} == {("velvetforge77", "tiktok"), ("dv.films", "instagram")}, fs
assert not [f for f in pivot.facts({"bio": "insta: instagram.com/x"}, "") if f["value"] == "instagram.com"]
p2, _, r2, _ = match.score(Seed("username", "dvell_media"), "https://www.instagram.com/dvell_media/",
                           {"bio": bio, "guessed_from": "Dorian Vell"}, [Seed("name", "Dorian Vell"), handle])
assert p2 > 0.55 and any("bio names 'velvetforge77'" in r for r in r2), r2
fcase = Case("follow test", "self-check, fictional")
fcase.add_seeds([name, handle])
vs = followup.variants(fcase, {"candidates": []})
assert "dorianvell_media" in vs and "velvetforge77_media" in vs and len(vs) <= followup.VARIANTS, vs
fcase.add_finding(Finding("maigret", handle, "GitHub", "https://github.com/velvetforge77", {"fullname": "Dorian Vell"}))
fcase.add_finding(Finding("maigret", handle, "TikTok", "https://www.tiktok.com/@velvetforge77", {}))
fcase.decide("https://github.com/velvetforge77", "him")


async def fake_profile(http, c, case):
    return {"bio": "ig: dv.films", "website": "https://linktr.ee/dvell"} if "tiktok" in c["url"] else {}


async def fake_commits(http, login, names):
    return [("dorian@vell.example", "https://github.com/velvetforge77/x/commit/1")] if "dorianvell" in names else []


async def fake_page(http, url, subject, own):
    return (["https://www.youtube.com/@dvellclips"], ["hello@vell.example"]) if "linktr.ee" in url else ([], [])
followup.read_profile, followup.commit_emails, followup.read_page = fake_profile, fake_commits, fake_page
again = []


async def second(seeds):
    again.extend(seeds)
out = asyncio.run(followup.run(fcase, search.build(fcase), lambda e: None, second))
assert out["followed"] == 2 and {"dorian@vell.example", "hello@vell.example"} <= set(out["emails"]), out
assert {"https://www.instagram.com/dv.films/", "https://www.youtube.com/@dvellclips"} <= set(out["accounts"]), out
assert {s.value for s in again} >= {"dv.films", "dvellclips", "dorian@vell.example"} and fcase.derived()["dv.films"].endswith("@velvetforge77")
from hunt import emails  # noqa: E402
assert {e["value"] for e in emails.stored(fcase)} >= {"dorian@vell.example", "hello@vell.example"}
# the accounts TikTok names rise through it (entity link from an account tied to hers), so the next run follows them once
assert asyncio.run(followup.run(fcase, search.build(fcase), lambda e: None, second))["followed"] == 2
assert asyncio.run(followup.run(fcase, search.build(fcase), lambda e: None, second))["followed"] == 0  # once per account
# their own account first: old bios and captions name accounts, which become candidates with specific ties
from hunt.sources import wayback  # noqa: E402
mf = Case("mine first", "self-check, fictional")
mf.add_seeds([name, handle])
posts_db = mf.db
posts_db.execute("create table if not exists posts (id integer primary key, url text, account_url text, text text)")
posts_db.execute("insert into posts (url, account_url, text) values ('https://www.tiktok.com/@velvetforge77/video/1', "
                 "'https://www.tiktok.com/@velvetforge77', 'new edit out now\nfollow my insta @ dv.reels')")


async def fake_old(cl, url):
    return {"old_bios": [{"at": "2023-12-08", "bio": "ig: dorian.vell.films", "title": ""}], "old_handles": [], "archive": "a"}


async def fake_read(http, c, case):
    return {"fullname": "VelvetForge77", "bio": "Florida"} if "tiktok" in c["url"] else {}
wayback.old_profile, followup.read_profile = fake_old, fake_read
logs = []
more = asyncio.run(followup.mine_first(mf, [handle], lambda e: logs.append(e.get("message", ""))))
assert {s.value for s in more} >= {"dorian.vell.films", "dv.reels"}, more
assert any("old TikTok bios" in m for m in logs) and any("1 captions" in m for m in logs), logs
cs = {x["url"]: x for x in search.build(mf)["candidates"]}
old = cs["https://www.instagram.com/dorian.vell.films/"]
assert any(t["text"].startswith("Their TikTok bio in 2023") for t in old["ties"]), old["ties"]
assert any(t["text"].startswith("They wrote 'follow my insta @ dv.reels'") for t in cs["https://www.instagram.com/dv.reels/"]["ties"])

# the investigator's order: common name in a big city; email fronts (distinctive searched, generic weighed low)
assert search.common_pair("John Smith", ["Orlando, FL"]) and not search.common_pair("Dorian Vell", ["Orlando, FL"])
assert not search.common_pair("John Smith", ["Ocala, FL"])
good, generic = search.email_fronts([Seed("email", "dv_forge.fit@example.com"), Seed("email", "dorian.vell@example.com"),
                                     Seed("email", "dv1994@example.com")], ["Dorian Vell"])
assert good == ["dv_forge.fit"] and set(generic) == {"dorian.vell", "dv1994"}, (good, generic)

# the subject file (TLO): a wrong middle name rules an account out, a city they never lived in counts against
sfc = Case("subject file", "self-check, fictional")
sfc.add_seeds([name])
sfc.db.execute("insert or replace into meta values ('subject_file', ?)", (json.dumps({
    "name_parts": {"first": "Dorian", "middle": "James", "last": "Vell"}, "middle_names": ["James", "J"],
    "cities": [{"city": "Ocala", "state": "FL"}, {"city": "Tampa", "state": "FL"}]}),))
for i, (shown, place) in enumerate([("Dorian James Vell", "Ocala, FL"), ("Dorian Ray Vell", ""), ("Dorian Vell", "Austin, TX")]):
    sfc.add_finding(Finding("maigret", handle, "Site", f"https://site{i}.test/velvetforge77", {"fullname": shown, "location": place}))
got = {x["url"][8:13]: x for x in search.build(sfc)["candidates"]}
assert any(t["text"].startswith("Middle name 'James' is theirs") and t["for"] for t in got["site0"]["ties"]), got["site0"]["ties"]
ray = next(t for t in got["site1"]["ties"] if t["text"].startswith("Middle name 'Ray'"))
assert not ray["for"] and ray["strong"] and got["site1"]["tier"] != "set", ray
assert any("never lived in TX" in t["text"] and not t["for"] for t in got["site2"]["ties"]), got["site2"]["ties"]

# registrations are facts about the email, never cards; race results and news are mentions; private means stop
rg = Case("piles", "self-check, fictional")
em = Seed("email", "dv@example.com")
rg.add_seeds([em, name])
rg.add_finding(Finding("holehe", em, "Canva", "https://www.canva.com/", {"kind": "registration"}))
rg.add_finding(Finding("athlinks", name, "Athlinks", "https://athlinks.test/r/1", {"fullname": "Dorian Vell"}))
rg.add_finding(Finding("maigret", handle, "Instagram", "https://www.instagram.com/velvetforge77/", {"private": True}))
rg.decide("https://www.instagram.com/velvetforge77/", "him")
b = search.build(rg)
assert b["registrations"] == [{"email": "dv@example.com", "site": "Canva", "url": "https://www.canva.com/"}]
assert [m["site"] for m in b["mentions"]] == ["Athlinks"] and b["all_private"]
assert not any("canva" in c["url"] or "athlinks" in c["url"] for p in b["platforms"] for c in p["candidates"])
assert [p["key"] for p in search.checklist([], [], 30, "insurance")][:4] == ["instagram", "tiktok", "snapchat", "facebook"]
assert [p["key"] for p in search.checklist([], [], None, "insurance")][:2] == ["instagram", "tiktok"]
# A platform switched off on this computer (HUNT_SKIP) is "off", never "nothing there", even when a lookup that covers it ran
import os as _os  # noqa: E402
_runs = [{"source": s, "status": "done", "found": 0, "checked": 1, "note": ""} for s in ("maigret", "user_scanner", "instagram")]
_os.environ["HUNT_SKIP"] = "instagram"
_ig = next(p for p in search.checklist([], _runs, 30) if p["key"] == "instagram")
assert (_ig["status"], _ig["why_not"]) == ("off", "Instagram is switched off on this computer"), _ig
del _os.environ["HUNT_SKIP"]
assert next(p for p in search.checklist([], _runs, 30) if p["key"] == "instagram")["status"] != "off"
assert [p["key"] for p in search.checklist([], [], 60)][0] == "facebook" and [p["key"] for p in search.checklist([], [], 22)][:3] == ["instagram", "tiktok", "snapchat"]
assert followup.anchors(b, rg)  # a private account is followed too: its bio, link and handles are public (lead, 2026-12-05)

# footage's age read: decades older than the date of birth is a strong tie against
ag = Case("age ties", "self-check, fictional")
ag.add_seeds([handle])
ag.add_finding(Finding("maigret", handle, "TikTok", "https://www.tiktok.com/@velvetforge77", {}))
ag.db.execute("insert or replace into meta values ('age_ties', ?)", (json.dumps({"https://www.tiktok.com/@velvetforge77": {
    "kind": "age", "for": False, "strong": True, "text": "Looks decades older than their date of birth"}}),))
t = next(t for t in search.build(ag)["candidates"][0]["ties"] if t["kind"] == "age")
assert not t["for"] and t["strong"] and t["text"] == "Looks decades older than their date of birth", t

# footage's face ties, stored per account, count both ways
fc = Case("face ties", "self-check, fictional")
fc.add_seeds([handle])
fc.add_finding(Finding("maigret", handle, "Facebook", "https://www.facebook.com/velvetforge77", {"fullname": "Vell Media"}))
fc.db.execute("insert or replace into meta values ('face_ties', ?)", (json.dumps({"https://www.facebook.com/velvetforge77": {
    "kind": "face", "for": False, "strong": True, "text": "shows a different face from the face in 37 of the subject's own posts"}}),))
x = search.build(fc)["candidates"][0]
assert any(t["kind"] == "face" and not t["for"] and t["strong"] for t in x["ties"]) and x["tier"] != "set", x["ties"]

sfc.db.execute("insert or replace into meta values ('subject_file', ?)", (json.dumps({"relatives": [
    {"name": "John Vell", "relation": "brother", "city": "Tampa", "state": "FL"},
    {"name": "Thaddeus Vell", "relation": "father", "city": "Gainesville", "state": "FL"}, {"name": "Ines Vell"}]}),))
assert [r["name"] for r in search.ranked_relatives(sfc)] == ["Thaddeus Vell", "Ines Vell", "John Vell"]

# the investigator's report facts: her wording for an email front, the kind of site, counts and the last activity against the loss
ef = Case("email front", "self-check, fictional")
mail = Seed("email", "dv_forge.fit@example.com")
ef.add_seeds([mail, Seed("username", "dv_forge.fit")], {"dv_forge.fit": "mailto:dv_forge.fit@example.com"})
ef.set_details(injury_date="2026-03-01")
ef.add_finding(Finding("maigret", Seed("username", "dv_forge.fit"), "Pinterest", "https://www.pinterest.com/dv_forge.fit/",
                       {"followers": 120, "following": "45", "boards": 7, "last_active": "2025-11-02T10:00:00"}))
ef.add_finding(Finding("maigret", Seed("username", "dv1994"), "Poshmark", "https://poshmark.com/closet/dv1994",
                       {"guessed_from": "the front of an email in the file (dv1994@…)"}))
got = {x["url"]: x for x in search.build(ef)["candidates"]}
pin = got["https://www.pinterest.com/dv_forge.fit/"]
assert any(t["text"].startswith("Username matches the front of an email in the file (dv_forge.fit@example.com)") for t in pin["ties"]), pin["ties"]
assert pin["site_kind"] == "picture and video sharing" and pin["counts"] == {"followers": 120, "following": 45, "boards": 7}
assert pin["last_active"] == {"date": "2025-11-02", "before_loss": True}
assert "more than one person may use" in got["https://poshmark.com/closet/dv1994"]["reasons"][0]
assert search.site_kind({"url": "https://www.linkedin.com/in/x", "site": "LinkedIn"}) == "business connection"
assert search.site_kind({"url": "https://www.strava.com/athletes/1", "site": "Strava"}) == "sports enthusiast"

# choosing an account she already had followed starts a real second pass, and says what changed
sp = Case("second pass", "self-check, fictional")
sp.add_seeds([handle])
sp.add_finding(Finding("maigret", handle, "TikTok", "https://www.tiktok.com/@velvetforge77", {}))
sp.add_finding(Finding("variants", Seed("username", "dv.films"), "Instagram", "https://www.instagram.com/dv.films/",
                       {"named_by": "https://www.tiktok.com/@velvetforge77", "clues": [{"type": "named_by", "url": "https://www.tiktok.com/@velvetforge77",
                        "quote": "Their TikTok bio names the Instagram account 'dv.films'", "weight": 1.6}]}))
sp.db.execute("insert or replace into meta values ('followed', ?)", (json.dumps(["https://www.tiktok.com/@velvetforge77"]),))
read = []


async def fake_read2(http, c, case):
    read.append(c["url"])
    return {}
followup.read_profile = fake_read2
evs = []
sp.decide("https://www.tiktok.com/@velvetforge77", "him")
asyncio.run(search.second_pass(sp, "https://www.tiktok.com/@velvetforge77", evs.append))
assert "https://www.tiktok.com/@velvetforge77" in read  # read again, though followed before
done = next(e for e in evs if e["type"] == "follow")
assert "https://www.instagram.com/dv.films/" in done["set"], done  # what it names counts strongly once she chose it
assert {"accounts", "emails", "seeds", "set", "new", "moved", "same_posts"} <= set(done)  # what the second pass changed on top of her choice
assert isinstance(done["learned"], list) and isinstance(done["digging"], list), done  # what her account taught (casefacts)
print("  follow event: learned", [x["text"] for x in done["learned"]], "| digging", done["digging"])

# what her chosen account names as its own ("ig: x") counts strongly; a link to someone else's account (a brand, an
# employer: the owner's TikTok → four 'iconfactory' strangers at 0.66, scorecard 12-04) is a lead, and so is its handle
br = Case("brand link", "self-check, fictional")
br.add_seeds([handle, Seed("name", "Dorian Vell")])
br.add_finding(Finding("maigret", handle, "TikTok", "https://www.tiktok.com/@velvetforge77", {"fullname": "Dorian Vell"}))
br.decide("https://www.tiktok.com/@velvetforge77", "him")


async def brand_read(http, c, case):
    return {"bio": "ig: kq.films", "website": "https://twitter.com/brandco"}
followup.read_profile = brand_read
asyncio.run(followup.run(br, search.build(br), lambda e: None))
cl = {f["url"]: match.clues(json.loads(f["attrs"]))[0] for f in br.rows("select url, attrs from findings where source = 'followup'")
      if json.loads(f["attrs"]).get("named_by")}
assert next(v for u, v in cl.items() if "kq.films" in u)["weight"] > 6, cl  # its own Instagram, by its own word
assert br.derived()["brandco"].startswith("lead:") and not br.derived()["kq.films"].startswith("lead:"), br.derived()
br.add_finding(Finding("maigret", Seed("username", "brandco"), "Pinterest", "https://www.pinterest.com/brandco/",
                       {"fullname": "Brand Co"}))  # the linked handle searched: a stranger's account under it
br.add_finding(Finding("followup", Seed("username", "velvetforge77"), "TikTok", "https://www.tiktok.com/@velvetforge77",
                       {"website": "https://twitter.com/brandco"}))  # her chosen TikTok links to the brand's Twitter
br.add_finding(Finding("maigret", Seed("username", "brandco"), "Twitter", "https://twitter.com/brandco",
                       {"fullname": "Brand Co", "website": "https://www.pinterest.com/brandco/"}))
built = {c["url"]: c for c in search.build(br)["candidates"]}
for u in ("https://www.pinterest.com/brandco/", "https://twitter.com/brandco"):
    assert built[u]["probability"] < search.LIKELY and not any("linked with" in r for r in built[u]["reasons"]), \
        (u, built[u]["probability"], built[u]["reasons"])
# the same link from an account that links back is one person's: it still ties
assert entity._vouched({"url": "https://www.tiktok.com/@velvetforge77", "attrs": {"website": "https://twitter.com/dvx"},
                        "seed": {"kind": "username", "value": "velvetforge77"}},
                       {"url": "https://twitter.com/dvx", "attrs": {"bio": "https://www.tiktok.com/@velvetforge77"},
                        "seed": {"kind": "username", "value": "dvx"}}, [Seed("name", "Dorian Vell")])

# after the first pass, what only reads her chosen accounts runs beside what finds more accounts, not after it
marks = {}
async def slow_step(name):
    marks[name + " start"] = time.monotonic()
    await asyncio.sleep(1)
    marks[name + " end"] = time.monotonic()
side = Case("side by side", "self-check, fictional")
side.db.execute("insert or replace into meta values ('records', 'off')")
saved = followup.read_candidates, search.giveaways, followup.mine_first
async def reading(*a):
    await slow_step("reading")
async def gifts(*a):
    await slow_step("giveaways")
async def no_first(*a):
    return []
followup.read_candidates, search.giveaways, followup.mine_first, search.SOURCES[:] = reading, gifts, no_first, []
asyncio.run(search.run(side, [handle], lambda e: None, capture=False))
followup.read_candidates, search.giveaways, followup.mine_first = saved
search.SOURCES[:] = real
assert marks["giveaways start"] < marks["reading end"], marks  # side by side, not queued
print("side by side: ok")

# an account whose only tie is the name searched (every namesake has it) is "not enough evidence", never a maybe
only_name = [{"kind": "name", "for": True, "strong": False, "text": search.NAMESAKE}]
assert search.tier({}, only_name) == "no" and search.tier({}, only_name + [{"kind": "city", "for": True, "strong": True, "text": "x"}]) == "maybe"

# the card says what she entered, in her words ("in the file"), never "the subject's"
assert search._say("links to the subject's known profile https://x.com/a") == "Links to a profile in the file https://x.com/a"
assert search._say("bio names the subject's employer 'Acme'") == "Bio names the employer in the file 'Acme'"
assert search._say("date of birth 1990-01-01 matches the subject's") == "Date of birth 1990-01-01 matches the one in the file"
assert search._say("username 'jdoe' is one the subject uses (rare)") == "Username 'jdoe' is in the file (rare)"

# collect's birthday ties and footage's same-post ties land as strong channels; every source's clues are kept
gv = Case("giveaways", "self-check, fictional")
gv.add_seeds([handle])
tt = "https://www.tiktok.com/@velvetforge77"
gv.add_finding(Finding("maigret", handle, "TikTok", tt, {"clues": [{"type": "named_by", "url": "u", "quote": "q", "weight": 1.6}]}))
from hunt import insite  # noqa: E402


async def fake_give(case, cands, emit):
    return [{"kind": "birthday", "for": True, "strong": True, "type": "birthday", "weight": 3.5, "url": tt + "/video/1",
             "quote": "A post on 23 Apr 2022 reads 'birthday boy', the same month and day as the file's birth date", "to": tt}]
insite.giveaway_ties = fake_give
assert asyncio.run(search.giveaways(gv, search.build(gv), lambda e: None)) == 1
gv.db.execute("insert or replace into meta values ('post_ties', ?)", (json.dumps({match.norm_url(tt): {
    "kind": "post", "for": True, "strong": True, "text": "The same photo was posted on both accounts (Instagram, March 3, 2025; TikTok, March 4, 2025)",
    "to": "https://www.instagram.com/dv.films/", "url": tt + "/video/2"}}),))
pt = json.loads(gv.meta("post_ties"))
pt[match.norm_url(tt)]["pics"] = [{"src": "/evidence/x/a.jpg", "site": "TikTok", "date": "2025-03-04", "url": tt + "/video/2"},
                                 {"src": "/evidence/x/b.jpg", "site": "Instagram", "date": "2025-03-03", "url": "u"}]
gv.db.execute("insert or replace into meta values ('post_ties', ?)", (json.dumps(pt),))
x = search.build(gv)["candidates"][0]
assert next(t for t in x["ties"] if t["kind"] == "post")["pics"][0]["src"] == "/evidence/x/a.jpg"  # passed through for the app
kinds = {(t["kind"], t["strong"]) for t in x["ties"] if t["for"]}
assert ("birthday", True) in kinds and ("post", True) in kinds and x["tier"] == "set", x["ties"]
assert len(match.clues(x["attrs"])) == 2  # the named_by and the birthday clue, from two findings

# an email shown on their own site mid-search: its front searched in the same search, tied in her words
fe = Case("found email", "self-check, fictional")
fe.add_seeds([name])
fe.db.execute("insert or replace into meta values ('published_emails', ?)", (json.dumps({"emails": [
    {"value": "dvfilm5@example.com", "source_url": "https://dvfilms.test/", "from_url": "https://www.instagram.com/dv.films/",
     "why": "listed on dvfilms.test's home page"}]}),))


class Kick:
    NAME, KINDS = "kick", {"username"}

    async def search(seed):
        return ([Finding("kick", seed, "Facebook", f"https://www.facebook.com/{seed.value}", {})] if seed.value == "dvfilm5" else []), 1, ""
real, search.SOURCES[:] = list(search.SOURCES), [Kick]
asyncio.run(search.search_found_emails(fe, lambda e: None))
search.SOURCES[:] = real
fb = next(x for x in search.build(fe)["candidates"] if x["url"].endswith("/dvfilm5"))
assert any(t["text"].startswith("Username matches the front of an email found for them (dvfilm5@example.com)") for t in fb["ties"]), fb["ties"]

# capped profile reads: the top Instagram (10) and TikTok (20) candidates, once each
rc = Case("read cap", "self-check, fictional")
for i in range(15):
    rc.add_finding(Finding("sidedoor", name, "Instagram", f"https://www.instagram.com/dv{i}/", {"fullname": "Dorian Vell"}))
seen = []


async def fake_insite(url):
    seen.append(url)
    return {"bio": "hi"}
followup._insite = fake_insite
assert asyncio.run(followup.read_candidates(rc, search.build(rc), lambda e: None)) == 10 and len(seen) == 10
assert asyncio.run(followup.read_candidates(rc, search.build(rc), lambda e: None)) == 5  # the rest next time, never twice
# LinkedIn: the top two read one at a time, their employer and city counting like any profile's
li = Case("linkedin", "self-check, fictional")
li.add_seeds([name, Seed("employer", "Ironwood Freight")])
for i in range(3):
    li.add_finding(Finding("sidedoor", name, "LinkedIn", f"https://www.linkedin.com/in/dorian-vell-{i}", {"fullname": "Dorian Vell",
                   "clues": [{"type": "place", "url": "u", "quote": "Ocala", "weight": 2.8}]}))
reads = []


async def fake_li(url, title="", snippet=""):
    reads.append(url)
    return {"url": url, "name": "Dorian Vell", "headline": "Dispatcher", "city": "Ocala, Florida", "employers": ["Ironwood Freight"],
            "walled": False}
insite.linkedin = fake_li
followup._insite = fake_insite
asyncio.run(followup.read_candidates(li, search.build(li), lambda e: None))
assert len(reads) == 2, reads  # never a sweep
x = next(c for c in search.build(li)["candidates"] if c["url"] == reads[0])
assert x["attrs"]["employer"] == "Ironwood Freight" and any(t["kind"] == "circle" and "employer" in t["text"].lower() or "employer" in t["text"].lower() for t in x["ties"]), x["ties"]
# What Hunt may say: no tie text, in any case built above, uses a word the report may never print
from hunt import report  # noqa: E402
said = [t["text"] for cs in (case, fcase, mf, sfc, gh, fc) for x in search.build(cs)["candidates"] for t in x["ties"]]
assert said and not [t for t in said if report.forbidden(t)], [t for t in said if report.forbidden(t)]
print("ok")

# records that share only the name: their own collapsed pile, never a maybe; a town, age or relative keeps one in the list
rec = {"found_by": ["parcels"], "ties": [{"kind": "name", "for": True}], "reasons": ["+2.0 location 'Ocala' is near 'Ocala, FL' (12 km; …)"], "tags": ["place"]}
assert search.same_name(rec) and search.record_km(rec) == 12.0
assert not search.same_name({**rec, "ties": rec["ties"] + [{"kind": "place", "for": True}]})
assert not search.same_name({**rec, "found_by": ["parcels", "instagram"]}) and not search.same_name({**rec, "decision": "him"})
assert not search.in_person({**rec, "probability": 0.9, "same_name": True})
print("same-name records ok")
# a record tied to the voter roll (+12.0 'record' reason, which builds no tie of its own) is not a same-name record
assert not search.same_name({**rec, "reasons": rec["reasons"] + ["+12.0 same name and street address as the voter roll record"],
                             "tags": ["place", "record"]})
print("record tie ok")
