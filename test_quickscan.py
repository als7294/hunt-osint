"""Self-check for the quick scan routes (hunt/api2/quickscan.py). Run: uv run python test_quickscan.py

Offline: the collector and the scan are stood in for; the accounts are made up.
"""

import asyncio
import json
import atexit
import os
import random
import shutil
import tempfile
import time
import warnings
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # nothing is left on the disk

warnings.filterwarnings("ignore", message="Using `httpx` with")
from PIL import Image  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server, collect, extension, posts, scan  # noqa: E402
from hunt.api2 import quickscan  # noqa: E402
from hunt.case import Case  # noqa: E402

PORT = 8123
BASE = f"http://127.0.0.1:{PORT}"
JSON = {"origin": BASE, "content-type": "application/json"}
tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, ignore_errors=True)


def picture(name: str, seed: int) -> Path:
    rnd = random.Random(seed)
    im = Image.new("RGB", (64, 48))
    im.putdata([tuple(rnd.randrange(256) for _ in range(3)) for _ in range(64 * 48)])
    im.save(tmp / name)
    return tmp / name


def events(c, job) -> list[dict]:
    with c.stream("GET", f"/api/jobs/{job}/events") as r:
        return [json.loads(line[6:]) for line in r.read().decode().splitlines() if line.startswith("data: ")]


async def fake_collect(case, accounts, emit, *, injury=None, **kw):  # two pictures arrive, a moment apart
    emit({"type": "stage", "stage": "collecting"})
    for n in (1, 2):
        await asyncio.sleep(0.3)
        posts.add_files(case, [picture(f"p{n}.jpg", n)], "TikTok", f"2026-04-0{n}T10:00:00")
        emit({"type": "source", "source": "TikTok", "status": "running", "saved": n, "total": 2, "found": n, "checked": 2})
    await asyncio.sleep(0.3)
    return []


passes, kept = [], []


loaded = []  # the picture model: loaded once for a whole review, handed to every pass, closed at the end


class FakeEmbedder:
    def __init__(self):
        loaded.append(self)
        self.closed = False

    def close(self):
        self.closed = True


async def fake_load(emit):
    return FakeEmbedder()


async def fake_scan(case, look_for, limits, injury_date, emit, pause, check_everything=False, clear_faces=True, embedder=None, keep=False, speech=True, look=0):  # every picture is a hit
    kept.append((embedder, keep, clear_faces, speech))
    case.db.executescript(scan.SCHEMA)
    emit({"type": "stage", "stage": "scanning"})
    all_posts = posts.list_posts(case)
    passes.append((list(look_for), injury_date, sum(len(p["media"]) for p in all_posts)))
    for p in all_posts:
        for m in p["media"]:
            scan._hit(case, emit, p, m, look_for[-1], "A person on a jet ski", None, None, 0.7, injury_date, m["file"])


unloaded = []


async def fake_unload():
    unloaded.append(True)
collect.run, scan.run, quickscan.EVERY_S, quickscan._load, quickscan.vlm.unload = fake_collect, fake_scan, 0.1, fake_load, fake_unload
c = TestClient(server.make_app("qs-token", PORT), base_url=BASE, follow_redirects=False).__enter__()
assert c.get("/login?t=qs-token").status_code == 303

# What the screen can offer as chips: Hunt's own categories
opts = c.get("/api/quickscan/options").json()["look_for"]
assert [o["key"] for o in opts] == list(scan.CATEGORIES) and opts[1] == {"key": "lifting", "label": "lifting or carrying"}

# Refused: nothing to collect, nothing to look for
post = lambda body: c.post("/api/quickscan", content=json.dumps(body), headers=JSON)  # noqa: E731
assert post({"links": [], "look_for": ["lifting"]}).status_code == 400
assert post({"links": ["https://example.com/someone"], "look_for": ["lifting"]}).status_code == 400
assert post({"links": ["https://www.tiktok.com/@examplehandle"], "look_for": [" "]}).status_code == 400
assert post({"links": ["https://www.tiktok.com/@examplehandle"], "look_for": ["lifting"], "injury_date": "soon"}).status_code == 400

# Two links and something typed: a case, both accounts confirmed, one job that collects and scans
r = post({"links": ["tiktok.com/@examplehandle", "https://www.instagram.com/example.handle/", "https://example.com/x"],
          "look_for": ["lifting", "jet ski"]})
assert r.status_code == 201, r.text
out = r.json()
assert out["accounts"] == ["https://tiktok.com/@examplehandle", "https://www.instagram.com/example.handle/"]
assert out["skipped"] == ["https://example.com/x"]
for _ in range(200):
    if (evs := events(c, out["job"])) and evs[-1]["type"] in ("done", "error"):
        break
    time.sleep(0.05)
assert evs[-1] == {"type": "done", "ok": True}, evs[-3:]
assert [e["stage"] for e in evs if e["type"] == "stage"] == ["collecting", "scanning", "done"], evs  # one bar, in order
case = Case.open(out["slug"])
d = case.details()
assert d["look_for"] == ["lifting", "jet ski"] and not d["injury_date"] and d["label"].startswith("Quick review: @examplehandle")
assert len(extension.confirmed(case)) == 2 and case.meta("quickscan") == "on"
# The scan ran over what was saved while the rest was still coming, then once more at the end
assert len(passes) >= 2 and passes[0][2] < passes[-1][2] == 2 and passes[-1][:2] == (["lifting", "jet ski"], None), passes
# One picture model for the whole review, closed when it ends; the describer is kept between passes and freed by the last
assert len(loaded) == 1 and loaded[0].closed and all(k[0] is loaded[0] for k in kept), (loaded, kept)
# ...and speech is left to its own track while collecting: a pass of pictures never waits for a transcript
assert all(k[1:] == (True, False, False) for k in kept[:-1]) and kept[-1][1:] == (True, True, True), kept
assert unloaded == [True] and not scan.REVIEWING  # the describer is freed once, when the whole review ends
first_hit = next(i for i, e in enumerate(evs) if e["type"] == "hit")
assert any(e["type"] == "source" for e in evs[first_hit:])  # a hit showed before the collect ended

# With no injury date and no subject details the reel and the report still work
reel = c.get(f"/api/cases/{out['slug']}/reel").json()
assert len(reel["moments"]) == 2 and reel["injury_date"] is None
m = reel["moments"][0]
assert (m["days_after"], m["timing"], m["sentence"], m["categories"], m["platform"]) == (None, None, "A person on a jet ski", ["jet ski"], "TikTok")
assert c.get(f"/api/cases/{out['slug']}/report").status_code == 200
assert c.get(f"/api/cases/{out['slug']}/report.html").status_code == 200

# The reel is read in a worker thread on a sqlite connection of its own (search.threaded): the case's one may be
# serving a scan in another thread ("no such table", "Connection returned NULL" under load)
from hunt import search  # noqa: E402
threads, real_threaded = [], search.threaded


async def watch(fn, case, *a, **k):
    threads.append(fn.__name__)
    return await real_threaded(fn, case, *a, **k)
search.threaded = watch
assert len(c.get(f"/api/cases/{out['slug']}/reel").json()["moments"]) == 2 and \
    c.get(f"/api/cases/{out['slug']}/reel/search?q=jet+ski").status_code == 200 and threads == ["ranked", "ranked"], threads
search.threaded = real_threaded

# With an injury date the moments are dated against it
passes.clear()
r = post({"links": ["https://www.tiktok.com/@other.example"], "look_for": ["ladder"], "label": "Roof claim", "injury_date": "2026-03-01"})
for _ in range(200):
    if (evs := events(c, r.json()["job"])) and evs[-1]["type"] in ("done", "error"):
        break
    time.sleep(0.05)
assert r.json()["slug"] == "roof-claim" and passes[-1][1] == "2026-03-01"
assert c.get("/api/cases/roof-claim/reel").json()["moments"][0]["timing"] == "after"
# A review pass that fails while collecting (no picture model on this computer) never stops the collecting
passes.clear()


async def no_model(case, look_for, limits, injury_date, emit, pause, check_everything=False, clear_faces=True, embedder=None, keep=False, speech=True, look=0):
    if not clear_faces:  # the in-between pass
        raise RuntimeError("the picture model isn't downloaded")
    await fake_scan(case, look_for, limits, injury_date, emit, pause)
scan.run = no_model
out = post({"links": ["tiktok.com/@examplehandle"], "look_for": ["lifting"], "label": "no model while collecting"}).json()
for _ in range(200):
    if (evs := events(c, out["job"])) and evs[-1]["type"] in ("done", "error"):
        break
    time.sleep(0.05)
assert evs[-1] == {"type": "done", "ok": True} and len(passes) == 1, evs[-3:]  # collected to the end, reviewed once at the end
assert sum(e["type"] == "log" and "was skipped: the picture model isn't downloaded" in e["message"] for e in evs) == 1, evs

# Posts listed first, their covers a moment later: the first pass waits for the collector's "covers saved" and then
# sees the whole set, instead of reading words now and the covers after
passes.clear()
scan.run = fake_scan
before_covers = []


async def covers_later(case, accounts, emit, *, injury=None, **kw):
    emit({"type": "stage", "stage": "collecting"})
    case.db.executescript(posts.SCHEMA)
    for n in (1, 2, 3):
        case.db.execute("insert into posts values (null, 'TikTok', ?, ?, ?, 'a caption', 'fetched', null)",
                        (accounts[0], f"{accounts[0]}/video/{n}", f"2026-05-0{n}T10:00:00"))
    await asyncio.sleep(0.5)  # five looks by the review: none may start a pass
    before_covers.append(len(passes))
    for n in (1, 2, 3):
        posts.add_files(case, [picture(f"c{n}.jpg", 10 + n)], "TikTok", f"2026-05-1{n}T10:00:00")
    emit({"type": "source", "source": "TikTok", "seed": accounts[0], "status": "running", "note": "covers saved", "covers": 3, "found": 3, "checked": 3})
    await asyncio.sleep(0.5)
    return []
collect.run = covers_later
out = post({"links": ["tiktok.com/@examplehandle"], "look_for": ["lifting"], "label": "covers a moment later"}).json()
for _ in range(200):
    if (evs := events(c, out["job"])) and evs[-1]["type"] in ("done", "error"):
        break
    time.sleep(0.05)
assert evs[-1] == {"type": "done", "ok": True}, evs[-3:]
assert before_covers == [0] and len(passes) == 2 and passes[0][2] == 3, (before_covers, passes)  # one pass over all three covers, then the last
# tiktok.com/name lists nothing: the link gets its @
from hunt.api2.quickscan import _links
assert _links(["tiktok.com/someone", "https://www.tiktok.com/@other/"])[0] == ["https://tiktok.com/@someone", "https://www.tiktok.com/@other/"], _links(["tiktok.com/someone"])
print("ok")
# a link that lists nothing ends with a reason, not a silent "done" (a wrong link used to finish in 4 s with 0 posts)
async def lists_nothing(case, accounts, emit, **kw):
    return [{"url": accounts[0], "listed": 0, "notes": ["free: profile not found (404)"]}]
collect.run = lists_nothing
out = post({"links": ["tiktok.com/@nobodyhere"], "look_for": ["lifting"]}).json()
for _ in range(200):
    if (evs := events(c, out["job"])) and evs[-1]["type"] in ("done", "error"):
        break
    time.sleep(0.05)
err = next(e for e in evs if e["type"] == "error")
assert "No posts came back" in err["message"] and "not found (404)" in err["message"], err
print("ok: empty")
# the describer was down for the last pass and answers again: one more pass in the same job describes what was picked
collect.run, runs = fake_collect, []
async def down_then_up(case, look_for, limits, injury_date, emit, pause, **kw):
    case.db.executescript(scan.SCHEMA)
    runs.append(kw.get("clear_faces", True))
    for p in posts.list_posts(case):
        for m in p["media"]:
            what = "A person lifts a box." if runs.count(True) > 1 else "Picked by the picture search for “lifting or carrying”, not yet described"
            scan._insert(case, p, m, "lifting", what, None, None, 0.7, None, m["file"])
async def warm():
    return True
scan.run, quickscan.vlm.warm = down_then_up, warm
out = post({"links": ["tiktok.com/@examplehandle"], "look_for": ["lifting"], "label": "describer back"}).json()
for _ in range(200):
    if (evs := events(c, out["job"])) and evs[-1]["type"] in ("done", "error"):
        break
    time.sleep(0.05)
case = Case.open(out["slug"])
assert evs[-1]["type"] == "done" and runs[-2:] == [True, True], (evs[-2:], runs)
assert not quickscan._undescribed(case) and case.rows("select count(*) as n from hits")[0]["n"] >= 1
print("ok: re-described")

# looks: only a tattoo with where it is and the hair colour
from hunt import vlm as _v
assert _v.looks(["A rose tattoo on the right calf", "Dark brown hair", "blue jeans", "no visible tattoos", 3]) == [
    {"kind": "tattoo", "what": "a rose tattoo on the right calf"}, {"kind": "hair", "what": "dark brown hair"}]
print("ok: looks")
