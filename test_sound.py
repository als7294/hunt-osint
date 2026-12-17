"""Offline self-check for hunt/sound.py: what a reused sound is used for, read once and cached, how it changes which
videos are opened first, and the one line the Reel shows. The model and the web search are stood in for.
Run: uv run python test_sound.py

Everything here is made up.
"""

import asyncio
import atexit
import json
import os
import shutil
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before importing hunt: never touch the real cases
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # nothing is left on the disk

from PIL import Image

from hunt import closer, posts, scan, sound, vlm, websearch
from hunt.api2 import reel as reel_api
from hunt.case import Case

tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, ignore_errors=True)
DANCE = {"id": "701", "title": "Example Shuffle", "artist": "DJ Example", "original": False, "uses": 120000,
         "captions": ["learning the shuffle dance, day 3", "my knees after this dance"], "hashtags": ["dancechallenge", "shuffle"]}
CHAT = {"id": "702", "title": "Quiet Piano", "artist": "Example Keys", "original": False, "captions": ["morning coffee"], "hashtags": ["calm"]}
OWN = {"id": "703", "title": "original sound - examplehandle", "artist": "examplehandle", "original": True}
asked, searched = [], []


async def fake_chat(body):  # the local model, stood in for: it reads what it is shown
    asked.append(body["messages"][1]["content"])
    dance = "dance" in body["messages"][1]["content"].lower()
    return {"use": "a dance challenge." if dance else "", "kind": "dance" if dance else "other",
            "physical": "yes" if dance else "no", "claim": "no", "known": "yes" if dance else "no"}


async def fake_search(queries, results=10):
    searched.extend(queries)
    return {q: [{"title": "Trend explained", "url": "https://example.com/trend", "snippet": "The shuffle dance challenge took off"}]
            if "Shuffle" in q else [] for q in queries}
vlm._chat, websearch.search = fake_chat, fake_search

post = lambda n, s: {"id": n, "extra": {"sound": s} if s else {}}  # noqa: E731
a, b, c_, d = post(1, DANCE), post(2, CHAT), post(3, OWN), post(4, None)
assert sound.of(a) == DANCE and sound.of(d) is None and sound.original(c_) and not sound.original(a)
assert not sound.matters(a) and sound.read(DANCE) is None  # not read yet: it weighs nothing
assert asyncio.run(sound.fill([a, b, c_, d, post(5, DANCE)])) == 2  # the two reused sounds, once each; never the original
assert len(asked) == 2 and searched == ['"Example Shuffle" DJ Example TikTok sound trend', '"Quiet Piano" Example Keys TikTok sound trend',
                                        "Quiet Piano Example Keys TikTok trend"]  # the exact name first; nothing found, the words alone
assert "learning the shuffle dance, day 3" in asked[0] and "dancechallenge" in asked[0] and "The shuffle dance challenge took off" in asked[0]
got = sound.read(DANCE)
assert (got["use"], got["kind"], got["physical"], got["claim"], got["known"]) == ("a dance challenge", "dance", "yes", "no", True), got
assert got["evidence"] == {"captions": 2, "hashtags": 2, "web": 1}
assert sound.matters(a) and not sound.matters(b) and not sound.matters(c_) and not sound.matters(d)
assert sound.read(CHAT)["known"] is False and sound.read(CHAT)["physical"] == "unclear"  # nothing says what it is used for
assert asyncio.run(sound.fill([a, b, post(6, DANCE)])) == 0 and len(asked) == 2  # kept per sound: no second reading

# Read from its name alone, before the collector had the sound page's captions: read again once they are there
bare = {"id": "705", "title": "Late Captions", "artist": "Example", "original": False, "captions": [], "hashtags": []}
assert asyncio.run(sound.fill([post(7, bare)])) == 1 and sound.read(bare)["evidence"]["captions"] == 0
later = bare | {"captions": ["the dance everyone is doing"], "hashtags": ["dance"]}
assert sound.read(later) is None and asyncio.run(sound.fill([post(7, later)])) == 1
assert sound.read(later)["use"] == "a dance challenge" and sound.matters(post(7, later))

# The collector's own shape (hunt/sounds.py on collect: album, how, reused, context beside the flat keys), and another
# account's "original sound - x": reused, read from its captions, never searched for by that empty name
theirs = {"title": "original sound - otherhandle", "artist": "otherhandle", "album": None, "id": "706", "original": False,
          "reused": True, "how": "TikTok's post page", "uses": 900, "captions": ["dance with me"], "hashtags": ["dance"],
          "url": "https://www.tiktok.com/music/original-sound-706", "context": {"top": []}}
n = len(searched)
assert sound.of(post(8, theirs)) == theirs and asyncio.run(sound.fill([post(8, theirs)])) == 1 and len(searched) == n
assert sound.matters(post(8, theirs)) and "about 900 videos" in asked[-1]

# The line the app shows: what the sound is and what people use it for, never that the person is doing it
assert sound.shown(a)["line"] == "Sound: “Example Shuffle” by DJ Example, used for a dance challenge."
assert sound.shown(b)["line"] == "Sound: “Quiet Piano” by Example Keys." and sound.shown(c_)["line"] == "Sound: original audio."
assert sound.shown(d) is None and sound.shown(a)["physical"] == "yes" and sound.shown(c_)["original"] is True

# With the model down nothing is kept, so a later scan asks again
async def down(body):
    raise vlm.VLMUnavailable("not running")
vlm._chat = down
other = {"id": "704", "title": "Another Sound", "artist": "Someone", "original": False}
assert asyncio.run(sound.context(other)) is None and sound.read(other) is None
vlm._chat = fake_chat

# Which videos are opened first: a caption that says it, a sound whose use matters, then covers the picture search
# picked and posts with their own sound turn about, then the rest
pairs = [({"id": n}, {"id": 100 + n, "kind": "cover"}) for n in range(1, 9)]
jobs = [{"media": pairs[5][1]}, {"media": pairs[6][1]}, {"media": pairs[1][1]}]  # the picture search's picks, best first: posts 6, 7, 2
order = closer.ranked(pairs, jobs, said={8}, trend={2, 4}, voice={1, 3, 7})
assert [p["id"] for p, _ in order] == [8, 2, 4, 6, 1, 7, 3, 5], [p["id"] for p, _ in order]

# On the Reel: the moment of a post carries its sound's line, and a sound whose use matters lifts it a little
case = Case("sound test", purpose="self-check with made-up posts")
case.db.executescript(scan.SCHEMA)
made = []
for n, s in ((1, DANCE), (2, CHAT)):
    Image.new("RGB", (90, 160), (40 * n, 90, 120)).save(tmp / f"p{n}.jpg")
    [pid] = posts.add_files(case, [tmp / f"p{n}.jpg"], "TikTok", f"2026-0{n}-10T10:00:00")
    case.db.execute("insert or replace into post_extra values (?, ?)", (pid, json.dumps({"sound": s})))
    p = next(x for x in posts.list_posts(case) if x["id"] == pid)
    scan._insert(case, p, p["media"][0], "sport", "A person dances in a kitchen.", None, None, 0.5, None, p["media"][0]["file"])
    made.append(pid)
moments = reel_api.ranked(case, None, 50)["moments"]
assert [m["post_id"] for m in moments] == made, moments  # the same score: the dance-challenge sound comes first
assert moments[0]["sound"]["line"] == "Sound: “Example Shuffle” by DJ Example, used for a dance challenge." and moments[0]["sentence"] == "A person dances in a kitchen."
assert moments[1]["sound"]["line"] == "Sound: “Quiet Piano” by Example Keys." and moments[1]["sound"]["use"] is None
print("ok")
