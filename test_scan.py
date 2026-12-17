"""Offline self-check for hunt/scan.py: the picture model, the head, the describer, OCR and the face step are
stubbed; video frames are real (ffmpeg on a generated clip). Run: uv run python test_scan.py

All posts and people here are made up. In this toy world a red picture "is lifting" and a blue one "is a kayak".
"""

import asyncio
import hashlib
import json
import atexit
import os
import random
import subprocess
import shutil
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before importing hunt: never touch the real cases
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # nothing is left on the disk

import imageio_ffmpeg
import numpy as np
from PIL import Image

from hunt import face, photo, posts, reel, scan, vlm
from hunt.case import Case
from hunt.seed import now

tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, ignore_errors=True)
ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
TINT = {None: (255, 255, 255), "red": (255, 60, 60), "blue": (60, 60, 255)}


def picture(name: str, seed: int, tint: str | None = None) -> Path:
    rnd, top = random.Random(seed), TINT[tint]
    im = Image.new("RGB", (96, 72))
    im.putdata([tuple(rnd.randrange(t) for t in top) for _ in range(96 * 72)])
    im.save(tmp / name)
    return tmp / name


def video(name: str, seconds: int, still: bool = False, red=()) -> Path:
    for i in range(seconds):  # one distinct picture per second, or the same one throughout
        picture(f"f{i:03d}.png", 0 if still else i, "red" if i in red else None)
    subprocess.run([ffmpeg, "-v", "error", "-y", "-framerate", "1", "-i", str(tmp / "f%03d.png"), "-pix_fmt", "yuv420p",
                    "-r", "5", str(tmp / name)], check=True)
    for f in tmp.glob("f*.png"):
        f.unlink()
    return tmp / name


class FakeEmbedder:
    """8 numbers per picture: red, plain, blue, then five that differ per picture (so two red pictures are alike,
    not the same)."""
    made, side, name = 0, 32, reel.MODEL

    def __init__(self, name=reel.MODEL, device=None):
        FakeEmbedder.made += 1

    def images(self, pictures):
        out = []
        for a in pictures:
            r, g, b = a.reshape(-1, 3).mean(axis=0)
            base = [1, 0, 0] if r > g + 40 else [0, 0, 1] if b > g + 40 else [0, 1, 0]
            noise = np.random.default_rng(int(hashlib.sha1(a.tobytes()).hexdigest()[:8], 16)).normal(size=5)
            v = np.array(base + list(0.5 * noise / np.linalg.norm(noise)), np.float32)
            out.append(v / np.linalg.norm(v))
        return np.array(out, np.float32).reshape(len(out), 8)

    def text(self, texts):
        return np.array([[0, 0, 1, 0, 0, 0, 0, 0] if "kayak" in t.lower() else [0, 0.6, 0.8, 0, 0, 0, 0, 0] for t in texts],
                        np.float32)

    def close(self):
        pass


reel.Embedder = FakeEmbedder
reel.head = lambda model: {"layers": [(np.array([[8, 0, 0, 0, 0, 0, 0, 0]], np.float32), np.array([-6], np.float32))],
                           "cats": ["lifting"], "any": (0.5, 0.5)}

# Pure helpers
assert scan.capped(0.95) == (0.79, "likely") and scan.capped(scan.P_YES_MANY)[1] == "likely"  # never above likely
assert scan._unweighed("A person lifting about 25.5 kg of bricks") == "A person lifting bricks"
assert scan._unweighed("Carrying a 40lb sack, 2 kids") == "Carrying a sack, 2 kids"
assert scan._unweighed("A man lifts a very heavy barbell while others watch.") == "A man lifts a barbell while others watch."
assert scan.capped(scan.P_YES_ONCE)[1] == "roughly even chance" and scan.capped(scan.P_UNCLEAR)[1] == "unlikely"
assert scan.timing("2026-05-01T10:00:00Z", "2026-03-01") == ("after", 61)
assert scan.timing("2026-02-27", "2026-03-01") == ("before", -2) and scan.timing("2026-03-01", "2026-03-01") == ("after", 0)
assert scan.timing(None, "2026-03-01") == (None, None) and scan.timing("2026-03-01", None) == (None, None)
assert list(scan.categories(["lifting", "kayak", " "])) == ["lifting", "kayak"]
assert list(scan.CATEGORIES) == ["activity", "lifting", "sport", "walks", "travel", "other_job", "driving", "injury"]
assert all({"label", "prompts", "keywords", "question"} <= set(c) for c in scan.CATEGORIES.values())
assert scan.THROWBACK.search("#tbt to the summer") and scan.THROWBACK.search("3 years ago today") \
    and not scan.THROWBACK.search("Back at the gym today")

# Video frames: at most one a second, near-duplicates dropped, timestamps kept
clip = video("clip.mp4", 40, red=(10, 12, 14, 30))
shots = reel.frames(clip, posts.duration(clip), 32)
assert [round(t) for t, _ in shots] == list(range(40)) and shots[0][1].shape == (32, 32, 3), [t for t, _ in shots]
assert len(reel.frames(video("still.mp4", 12, still=True), 12.0, 32)) == 1
assert reel.picture(tmp / "missing.jpg") is None

# A case: an injury on 1 March, posts before and after it
case = Case("scan test", purpose="self-check with made-up posts")
case.db.executescript(posts.SCHEMA)


def post(text, when):
    return case.db.execute("insert into posts values (null, 'Bluesky', 'https://bsky.app/profile/x', ?, ?, ?, 'fetched', ?)",
                           (f"https://bsky.app/profile/x/post/{when}", when, text, now())).lastrowid


def files():
    return {p["id"]: p["media"][0]["file"] for p in posts.list_posts(case) if p["media"]}


deadlift = post("Deadlifted 140kg today, new PB", "2026-05-01T10:00:00Z")
advert = post("Heavy lifting belts on sale this week", "2026-05-05T10:00:00Z")
hike = post("Lovely hike up the hill", "2026-01-15T10:00:00Z")
[vid] = posts.add_files(case, [clip], "instagram", "2026-04-01T10:00:00")
[carry] = posts.add_files(case, [picture("carry.jpg", 101, "red")], "instagram", "2026-04-02T10:00:00")
[food] = posts.add_files(case, [picture("food.jpg", 102)], "instagram", "2026-04-03T10:00:00")
[shot] = posts.add_files(case, [picture("shot.png", 103)], "instagram", "2026-04-04T10:00:00")
file_of, calls, events = files(), [], []
answer = {"shows": "A person carrying a 20 kg box", "image": "photo", "people": "adults", "text": ["AB12 CDE"]}


async def fake_describe(frames, questions, limits="", times=None):
    calls.append((frames, questions, limits, times))
    return answer | {"child_visible": False, "answers": {key: "yes" for key in questions}}


async def nothing():
    pass


async def no_text(path):
    return ["Kayak trip, 12 km paddle"] if str(path).endswith(".png") else []


read = []


async def fake_says(caption, questions):
    read.append(caption)
    return {key: "no" if "sale" in caption else "yes" for key in questions}


vlm.describe, vlm.unload, vlm.read, vlm.says = fake_describe, nothing, no_text, fake_says
photo.read_text = lambda path: ["Kayak trip, 12 km paddle"] if path.endswith(".png") else []
kid = [0.1, 0.1, 0.2, 0.2]
compared = []
face.people = lambda refs, images, compare=True: compared.append(compare) or [
    {"who": "unknown", "children": [kid] if Path(i).name == Path(file_of[carry]).name else [], "faces": 1} for i in images]


def go(look_for=("lifting", "walks", "kayak"), **kw):
    running = asyncio.Event()
    running.set()
    return scan.run(case, list(look_for), "can't lift more than 5 kg", "2026-03-01", events.append, running, **kw)


asyncio.run(go())
hits = scan.hits(case)
found = {(h["post_id"], h["category"], h["t0"], h["t1"]): h for h in hits}
assert set(found) == {(deadlift, "lifting", None, None), (hike, "walks", None, None), (vid, "lifting", 10.0, 14.0),
                      (vid, "lifting", 30.0, 30.0), (carry, "lifting", None, None), (shot, "kayak", None, None),
                      (shot, "walks", None, None)}, sorted(found)

# Keyword hits, with timing either side of the injury
d = found[(deadlift, "lifting", None, None)]
assert d["what"] == "Caption: “Deadlifted 140kg today, new PB”" and (d["timing"], d["days_after"]) == ("after", 61)
assert d["verdict"] == "roughly even chance" and d["who"] == "unknown" and d["status"] == "new" and d["blur"] is False
assert d["caption"] == "Deadlifted 140kg today, new PB" and d["source"] == "Bluesky" and d["url"].endswith("2026-05-01T10:00:00Z")
h = found[(hike, "walks", None, None)]
assert (h["timing"], h["days_after"]) == ("before", -45)
assert found[(shot, "kayak", None, None)]["what"].startswith("Screenshot text:")  # a screenshot's words, custom item
# A caption is read before it is listed: the advert matched "heavy" and "lift", and says nothing about the writer
assert len(read) == 3 and not [h for h in hits if h["post_id"] == advert]
# Video: 0:10, 0:12, 0:14 merged into one stretch seen in 3 frames ("likely"); 0:30 alone, seen once
long, single = found[(vid, "lifting", 10.0, 14.0)], found[(vid, "lifting", 30.0, 30.0)]
assert (long["verdict"], long["p"]) == ("likely", 0.7) and (single["verdict"], single["p"]) == ("roughly even chance", 0.5)
assert long["file"].startswith("evidence/") and long["file"].endswith(".jpg") and (case.dir / long["file"]).exists()
assert long["what"] == "A person carrying a box"  # the describer's sentence, its guessed weight removed
assert long["text"] == ["AB12 CDE"] and long["throwback"] is None  # a readable plate or sign is kept with the hit
# A child's face: its box is kept with the hit (for pixelating just that face); the picture itself is untouched
c = found[(carry, "lifting", None, None)]
assert c["children"] == [kid] and c["blur"] is True and long["children"] == [] and long["blur"] is False
assert c["verdict"] == "roughly even chance"  # one photo, and the classifier isn't sure (under scan.SURE)
# The describer saw only candidates (not the food photo): the after-injury photo first, then the two stretches
assert len(calls) == 3 and Path(file_of[carry]).name in calls[0][0][0], calls  # the name: Windows writes the folders with backslashes
assert sorted(len(f) for f, *_ in calls) == [1, 2, 6] and all(t is None or len(t) == len(f) for f, _, _, t in calls)
assert calls[0][1] == {"lifting": scan.CATEGORIES["lifting"]["question"]} and calls[0][2] == "can't lift more than 5 kg"
# Progress: scan events up to checked == total, a hit event per hit
assert {"type": "stage", "stage": "scanning"} in events
progress = [e for e in events if e["type"] == "scan"]
assert progress[-1]["checked"] == progress[-1]["total"] == 7 and progress[-1]["found"] == 7 and progress[-1]["eta_s"] == 0
assert (progress[0]["photos"], progress[0]["videos"]) == (3, 1)
assert sorted(e["id"] for e in events if e["type"] == "hit") == sorted(h["id"] for h in hits)
assert next(e for e in events if e["type"] == "hit" and e["post_id"] == carry)["children"] == [kid]  # shown with its boxes

# The index is beside case.db; a rescan finds nothing new, loads no model and doesn't ask the describer again
assert (case.dir / reel.FILE).exists() and FakeEmbedder.made == 1
calls.clear(), events.clear(), read.clear()
asyncio.run(go())
assert len(scan.hits(case)) == 7 and not calls and not [e for e in events if e["type"] == "hit"] and FakeEmbedder.made == 1
assert not read  # captions aren't read twice either
# A new look-for item on the same media: the index answers it, nothing is decoded or embedded again
asyncio.run(go(("lifting", "walks", "kayak", "sport")))
assert len(reel.Index(case).done) == 4

# Describer down: candidates are still listed, as unclear and undescribed, and described next time
[box] = posts.add_files(case, [picture("box.jpg", 104, "red")], None, "2026-04-05T10:00:00")
file_of = files()


async def down(frames, questions, limits="", times=None):
    raise vlm.VLMUnavailable("the vision model isn't reachable")

vlm.describe = down
events.clear()
asyncio.run(go())
u = [h for h in scan.hits(case) if h["post_id"] == box]
assert len(u) == 1 and (u[0]["verdict"], u[0]["p"]) == ("unlikely", 0.3) and "not yet described" in u[0]["what"], u
assert any(e["type"] == "log" and "unavailable" in e["message"] for e in events)
assert u[0]["blur"] is False  # no child's face was found in it: nothing to pixelate
vlm.describe = fake_describe
calls.clear()
asyncio.run(go())
u = [h for h in scan.hits(case) if h["post_id"] == box]
assert len(calls) == 1 and len(u) == 1 and u[0]["what"] == "A person carrying a box"  # described now, in place

# Pause is respected between items
[late] = posts.add_files(case, [picture("late.jpg", 105, "red")], None, "2026-04-06T10:00:00")


async def paused():
    gate = asyncio.Event()  # cleared: paused
    task = asyncio.create_task(scan.run(case, ["lifting"], "", "2026-03-01", events.append, gate))
    await asyncio.sleep(0.2)
    stalled = (len(calls), task.done())
    gate.set()
    await task
    return stalled

calls.clear()
assert asyncio.run(paused()) == (0, False) and len(calls) == 1

# Nobody in the picture: what only a person can show is dropped. A poster, collage or old photo gets no hits.
[empty] = posts.add_files(case, [picture("empty.jpg", 106, "red")], None, "2026-04-07T10:00:00")
answer["people"] = "none"
asyncio.run(go(("lifting",)))
[poster] = posts.add_files(case, [picture("poster.jpg", 107, "red")], None, "2026-04-08T10:00:00")
answer.update(people="adults", image="poster or advert")
asyncio.run(go(("lifting",)))
assert not [h for h in scan.hits(case) if h["post_id"] in (empty, poster)]
answer["image"] = "photo"

# Throwbacks: the caption says so, or the same picture is in an older post. Listed, marked, and never "likely".
[tbt] = posts.add_files(case, [picture("tbt.jpg", 108, "red")], None, "2026-04-09T10:00:00")
case.db.execute("update posts set text = '#tbt moving day' where id = ?", (tbt,))
[once] = posts.add_files(case, [picture("once.bmp", 109, "red")], None, "2026-04-10T10:00:00")
[again] = posts.add_files(case, [picture("again.tif", 109, "red")], None, "2026-04-20T10:00:00")  # the same pixels, reposted
asyncio.run(go(("lifting",)))
t, o, r = ([h for h in scan.hits(case) if h["post_id"] == x and h["media_id"]] for x in (tbt, once, again))
assert "tbt" in t[0]["throwback"] and t[0]["verdict"] == "unlikely" and "may be an old picture" in t[0]["what"], t
assert o[0]["throwback"] is None and r[0]["throwback"] == "the same picture was posted on 2026-04-10", (o, r)
assert r[0]["verdict"] == "unlikely"

# Who is shown is compared only when the case has a picture of the subject and face comparison isn't switched off
ref = picture("ref.jpg", 300)
face.add_reference(case, ref)
[p1] = posts.add_files(case, [picture("who1.jpg", 301, "red")], None, "2026-04-21T10:00:00")
assert compared and not any(compared)  # until now the case had no picture of the subject
compared.clear()
asyncio.run(go(("lifting",)))
face.disable(case)
[p2] = posts.add_files(case, [picture("who2.jpg", 302, "red")], None, "2026-04-22T10:00:00")
asyncio.run(go(("lifting",)))
assert compared == [True, False], compared  # with a reference photo; then switched off
face.enable(case)

# check_everything: the describer is asked about every photo and stretch, whatever the classifier thinks
calls.clear()
asyncio.run(go(("lifting",), check_everything=True))
assert any(Path(file_of[food]).name in f[0] for f, *_ in calls)

# A hit on a grid thumbnail says so, for the app's "open the post to confirm"
case.db.executescript(posts.EXTRA)
case.db.execute("insert or replace into post_extra values (?, ?)", (carry, json.dumps({"from": "grid"})))
assert all(h["from_grid"] for h in scan.hits(case) if h["post_id"] == carry)
assert not any(h["from_grid"] for h in scan.hits(case) if h["post_id"] == box)

# The investigator's decision
hid = found[(deadlift, "lifting", None, None)]["id"]
assert scan.set_status(case, hid, "kept")["status"] == "kept"
assert json.loads(case.rows("select detail from audit where action = 'hit status'")[-1]["detail"]) == {"hit": hid, "status": "kept"}
for bad, error in (("maybe", ValueError), ("kept", KeyError)):
    try:
        scan.set_status(case, 999999 if error is KeyError else hid, bad)
        raise AssertionError(f"expected {error.__name__}")
    except error:
        pass

# A stuck text-reading call is given up, not waited on
import threading
stuck = threading.Event()
photo.read_text, scan.OCR_TIMEOUT, logged = (lambda path: stuck.wait(5) and []), 0.2, []


async def slow(path):
    await asyncio.sleep(5)

vlm.read = slow
assert asyncio.run(scan._ocr(tmp / "shot.png", logged.append)) == [] and "timed out" in logged[0]["message"]
stuck.set()

# Hits carry the post's audience; a post marked not about the subject isn't scanned
other = post("Deadlifted 200kg, my knee injury is fine now", "2026-05-02T10:00:00Z")
case.db.execute("insert into post_extra values (?, ?)", (other, '{"not_subject": true}'))
case.db.execute("insert or replace into post_extra values (?, ?)", (deadlift, '{"audience": "Friends", "audience_flag": true}'))
knee = post("My knee injury still hurts after the fall", "2026-05-03T10:00:00Z")
asyncio.run(go(("lifting", "injury")))
mine = scan.hits(case)
assert not any(h["post_id"] == other for h in mine)
assert {(h["audience"], h["audience_flag"]) for h in mine if h["post_id"] == deadlift} == {("Friends", 1)}
assert any(h["post_id"] == knee and h["category"] == "injury" for h in mine)
print("ok")
