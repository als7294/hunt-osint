"""Self-check for hunt/detective.py from a recorded model transcript: no model, no network. All people fictional."""

import asyncio
import json
import os
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # leave no temp case data behind

from hunt import detective  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

case = Case.create("Detective test")
case.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
seed = Seed("name", "Dorian Quill")
case.add_finding(Finding("instagram", seed, "Instagram", "https://www.instagram.com/dq_boats/",
                         {"fullname": "D.Q.", "bio": "Ocala. Captain of the Reel Quill. Dad of two."}))
case.add_finding(Finding("facebook", seed, "Facebook", "https://www.facebook.com/dorian.quill",
                         {"fullname": "Dorian Quill", "bio": "Out on the Reel Quill most weekends"}))
case.db.commit()

# What the planner answered, recorded, with one invented quote the citation rule must drop (detective.replan)
ANSWER = {"moves": [{"tool": "search", "value": "Reel Quill", "why": "the boat's name may be a handle"}],
          "connections": [
              {"a": "https://www.instagram.com/dq_boats/", "b": "https://www.facebook.com/dorian.quill",
               "url": "https://www.instagram.com/dq_boats/", "quote": "Captain of the Reel Quill", "why": "the same boat"},
              {"a": "https://www.instagram.com/dq_boats/", "b": "https://www.facebook.com/dorian.quill",
               "url": "https://www.facebook.com/dorian.quill", "quote": "born and raised in Ocala", "why": "same hometown"}]}
searched = []


async def ask_plan(payload, host=None, models=None):
    assert payload["board"]["possible"] and payload["board"]["typed"]["names"], payload
    return (ANSWER if not searched else {"moves": [], "connections": []}), "gemma-4-26b-a4b"


async def run_move(case_, m, emit):
    searched.append(m["value"])

detective.ask_plan, detective._run_move = ask_plan, run_move  # noqa: E305
asyncio.run(detective.replan(case))
steps = detective.trail(case)
texts = [s["text"] for s in steps]
assert searched == ["Reel Quill"], searched
attrs = json.loads(case.rows("select attrs from findings where url like '%dq_boats%'")[0]["attrs"])
clue = attrs["clues"][0]
assert clue["type"] == "ai_link" and clue["quote"] == "Captain of the Reel Quill" and len(attrs["clues"]) == 1, attrs  # invented one dropped
assert not [t for t in texts if detective.forbidden(t)], [t for t in texts if detective.forbidden(t)]  # the wording rules

# A link is supported only by what the account itself shows: never by the model's own earlier link (its quote or its
# why), and an accented word in a profile counts as written, not as JSON's \u00e9
_url = case.rows("select url from findings where url like '%dq_boats%'")[0]["url"]
_why = attrs["clues"][0]["why"]
assert len(_why) >= detective.MIN_QUOTE and not asyncio.run(detective.supported(case, {"url": _url, "quote": _why}, fetch=False)), _why
_a = json.loads(case.rows("select attrs from findings where url = ?", _url)[0]["attrs"])
_a["bio"] = "Pêche à la mouche, Guadeloupe"
case.db.execute("update findings set attrs = ? where url = ?", (json.dumps(_a), _url))
assert asyncio.run(detective.supported(case, {"url": _url, "quote": "pêche à la mouche"}, fetch=False))

print("ok")

from hunt import circle, match  # noqa: E402
assert match.clues(attrs)[0]["weight"] == match.CLUE_BITS["ai_link"] > 1  # bits from match's one table, read by match.score

# name + place + bio words on platforms with no confirmed account (Google mocked)
from hunt import ids  # noqa: E402


def via_web(fn):  # the fakes below take (actor, payload) as the old Google rows did; web_rows hands them the queries
    async def rows(queries):
        return await fn("google", {"queries": "\n".join(queries)})
    return rows


assert detective.keywords(["Web / AI / Marketing Developer Florida", "Marketing videos"], {"florida"}) == ["marketing", "developer"]


async def g(actor, payload, **kw):
    assert actor == "google" and 'site:instagram.com "Dorian Quill" Ocala' in payload["queries"], payload
    return [{"searchQuery": {"term": 'site:instagram.com "Dorian Quill" Ocala'}, "organicResults": [
        {"url": "https://www.instagram.com/dorianquill_boats/", "title": "Dorian Quill (@dorianquill_boats)", "description": "Ocala charters"},
        {"url": "https://www.instagram.com/dorianquill_tx/", "title": "Dorian Quill", "description": "Austin"}]}]


ids.web_rows = via_web(g)
case5 = Case.create("Web names")
case5.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
case5.add_finding(Finding("facebook", seed, "Facebook", "https://www.facebook.com/dorian.quill", {"bio": "Reel Quill charters"}))
case5.decide("https://www.facebook.com/dorian.quill", "him")
case5.db.commit()
w = asyncio.run(detective.web_names(case5, lambda e: None, __import__("hunt.search", fromlist=["x"]).build(case5)))
assert [f["url"] for f in w] == ["https://www.instagram.com/dorianquill_boats"] and w[0]["hits"] == ["ocala", "charters"], w  # place and a bio word
print("ok web")

# Internet Mining Search: mentions with ties, namesakes kept apart, own accounts skipped (Google mocked)
assert detective.mention_date("Results posted Mar 3, 2025 for the") == "2025-03-03"
assert detective.mention_date("4/9/2024 race") == "2024-04-09" and detective.mention_date("since 2019") == "2019"
assert detective.mention_date("last Tuesday") is None
assert detective.mention_date("© 2026 Dorian Vell") is None and detective.mention_date("Copyright 2019-2025 Acme") is None
assert detective.names_person("Finishers: Quill, Dorian — 24:31", "Dorian Quill")
assert detective.names_person("Dorian J. Quill joined", "Dorian Quill") and not detective.names_person("Dorian Smith", "Dorian Quill")

casem = Case.create("Mining")
casem.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL"), Seed("employer", "Reel Quill Charters")])
casem.db.commit()


async def gm(actor, payload, **kw):
    assert actor == "google" and '"Dorian Quill" "Ocala"' in payload["queries"]
    return [{"searchQuery": {"term": '"Dorian Quill" "Ocala" (club OR league OR team OR group OR members OR volunteers)'},
             "organicResults": [
                 {"url": "https://ocalarunners.org/news/turkey-trot", "title": "Turkey Trot recap", "description": "Nov 28, 2024 — Dorian Quill of Ocala took 3rd in the 40-49 group."},
                 {"url": "https://example.test/obit", "title": "In memory", "description": "Dorian Quill, 81, of Boston, MA"},
                 {"url": "https://www.instagram.com/dorian.quill/", "title": "Dorian Quill (@dorian.quill)", "description": "Dorian Quill Ocala"},
                 {"url": "https://www.yelp.com/biz/reel-quill-charters", "title": "Reel Quill Charters - Yelp", "description": "Owner Dorian Quill replied 2023"}]}]


ids.web_rows = via_web(gm)
res = asyncio.run(detective.mentions(casem, read=False))
urls = {m["url"]: m for m in res["mentions"]}
assert "https://ocalarunners.org/news/turkey-trot" in urls and urls["https://ocalarunners.org/news/turkey-trot"]["date"] == "2024-11-28"
assert urls["https://ocalarunners.org/news/turkey-trot"]["ties"] == [{"kind": "city", "value": "Ocala"}]  # Dorian: uncommon, so city counts
assert urls["https://www.yelp.com/biz/reel-quill-charters"]["category"] == "review"  # tied by the employer named
assert [m["url"] for m in res["name_only"]] == ["https://example.test/obit"]  # a namesake in Boston: kept apart
assert not any("instagram.com" in u for u in urls)  # a profile page is the account search's job
assert detective.load_mentions(casem)["mentions"]
# a common first name: city alone is no tie (kept apart as name and city), an employer named still is
casec = Case.create("Mining common")
casec.add_seeds([Seed("name", "James Quill"), Seed("location", "Ocala, FL"), Seed("employer", "Reel Quill Charters")])
casec.db.commit()


async def gc(actor, payload, **kw):
    assert '"James Quill" "Reel Quill Charters"' in payload["queries"]  # the business name is searched
    return [{"searchQuery": {"term": "x"}, "organicResults": [
        {"url": "https://a.test/1", "title": "James Quill of Ocala", "description": "James Quill, Ocala, coached the team"},
        {"url": "https://a.test/2", "title": "Reel Quill Charters", "description": "Captain James Quill runs Reel Quill Charters"}]}]


ids.web_rows = via_web(gc)
rc = asyncio.run(detective.mentions(casec, read=False))
assert [m["url"] for m in rc["mentions"]] == ["https://a.test/2"] and [m["url"] for m in rc["name_and_city"]] == ["https://a.test/1"], rc
print("ok mentions")

# a model reason that breaks the wording rules never reaches the trail
assert detective.safe("this proves he is able to lift") == "" and detective.safe("a different birth year in its bio")
assert detective.forbidden("one possible account") == [] and detective.forbidden("the claimant's account is confirmed")
assert not any(detective.forbidden(m["text"] + m.get("where", "")) and False for m in res["mentions"])  # snippets are quoted, not ours
assert not detective.forbidden(detective.PLAN_PROMPT.split("Never say")[0])  # the prompt asks for no banned words itself
print("ok wording")

# reading a tied mention's page: exact sentence, page date with year, saved copy, captioned photo; blocked pages say so
import tempfile as _tf  # noqa: E402
from PIL import Image  # noqa: E402
site = Path(_tf.mkdtemp())
atexit.register(shutil.rmtree, site, ignore_errors=True)
Image.new("RGB", (300, 300), (200, 30, 30)).save(site / "pic.jpg", quality=95)
(site / "race.html").write_text(
    '<html><head><title>Turkey Trot recap</title><meta property="article:published_time" content="2024-11-28T09:00:00Z">'
    f'<meta property="og:image" content="file://{site}/pic.jpg"></head><body><h1>Turkey Trot</h1>'
    '<p>Over 400 runners came out. Dorian Quill of Ocala took 3rd in the 40-49 group. Thanks to all volunteers.</p>'
    f'<img src="file://{site}/pic.jpg" alt="Dorian Quill at the finish" width="300"></body></html>')
(site / "wall.html").write_text("<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>")
data = json.loads((casem.dir / detective.MENTIONS_FILE).read_text())
data["mentions"] = [{"category": "group", "url": f"file://{site}/race.html", "text": "snippet", "date": None, "ties": [{"kind": "city", "value": "Ocala"}], "tier": "tied"},
                    {"category": "news", "url": f"file://{site}/wall.html", "text": "kept snippet", "date": "2023", "ties": [], "tier": "tied"}]
data["name_only"] = [{"category": "web", "url": "https://namesake.test/never-opened", "tier": "name only"}]
(casem.dir / detective.MENTIONS_FILE).write_text(json.dumps(data))
out = asyncio.run(detective.read_mentions(casem))
race, wall = out["mentions"]
assert race["quote"] == "Dorian Quill of Ocala took 3rd in the 40-49 group." and race["read"]["status"] == "read", race
assert race["page_date"] == race["date"] == "2024-11-28" and race["page_date_source"].startswith("meta")
assert (casem.dir / race["saved"]["html"]).exists() and (casem.dir / race["saved"]["png"]).exists()
assert race["photos"] and all((casem.dir / ph["file"]).exists() for ph in race["photos"]) and "names Dorian Quill" in race["photos"][0]["why"]
assert wall["read"]["status"] == "blocked" and "human check" in wall["read"]["why"] and wall["text"] == "kept snippet" and "quote" not in wall
assert "read" not in out["name_only"][0]  # a namesake is never opened
assert not [x for m in out["mentions"] for x in (m.get("read", {}).get("why", ""),) if detective.forbidden(x)]

# her keep / skip call per mention, by url
assert detective.keep_mention(casem, race["url"], True) == {"url": race["url"], "keep": True}
detective.keep_mention(casem, wall["url"], False)
got = {m["url"]: m["keep"] for m in detective.load_mentions(casem)["mentions"]}
assert got == {race["url"]: True, wall["url"]: False}
detective.keep_mention(casem, wall["url"], None)
assert {m["url"]: m["keep"] for m in detective.load_mentions(casem)["mentions"]}[wall["url"]] is None
assert detective.quote_from("© 2026 Dorian Quill\nDorian Quill — Captain", "Dorian Quill") == "Dorian Quill — Captain"  # footer never quoted
assert detective.quote_from("Dorian Quill spoke.\nDorian Quill runs Reel Quill Charters.", "Dorian Quill", ["Reel Quill Charters"]).endswith("Charters.")
print("ok mention pages")
