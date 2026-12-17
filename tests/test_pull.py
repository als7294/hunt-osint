"""Offline check for "Get their media" (hunt/api2/pull.py): links and a start date make a case whose accounts are kept from
that date, the job collects them (collect stubbed: no network), the ticked posts are saved, and the report keeps only those.
Run: python test_pull.py
"""

import os
import re
import tempfile
import time
import warnings

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
tempfile.tempdir = os.environ["HUNT_HOME"]
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)

warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server, collect, posts as postsmod, report  # noqa: E402
from hunt.case import Case  # noqa: E402

TT = "https://www.tiktok.com/@example_user"
ran = []


async def fake_run(case, urls, emit, *, injury=None, **kw):  # what collect saves: three posts, one before the start date
    ran.append((urls, injury))
    postsmod.add_posts(case, [{"source": "TikTok", "account_url": TT, "url": f"{TT}/video/{n}", "posted_at": d, "text": f"post {n}"}
                              for n, d in ((1, "2026-01-05T10:00:00+00:00"), (2, "2026-03-02T10:00:00+00:00"),
                                           (3, "2026-04-09T10:00:00+00:00"), (4, "2026-04-20T10:00:00+00:00"))])
    import json as j
    pid4 = case.rows("select id from posts where url like '%/video/4'")[0]["id"]
    case.db.execute("update post_extra set extra = ? where post_id = ?", (j.dumps({"thumbnail": "evidence/" + "a" * 64 + ".jpg",
                    "thumbnail_url": "https://cdn.example/c1.jpg", "media_urls": [["image", "https://cdn.example/c1.jpg"],
                    ["image", "https://cdn.example/c2.jpg"], ["image", "https://cdn.example/c3.jpg"]]}), pid4))
    for u in ("https://cdn.example/c2.jpg", "https://cdn.example/c3.jpg"):  # media=True: every photo saved
        postsmod.attach(case, pid4, "image", f"evidence/{u[-6:-4]:0>64}.jpg", f"{u[-6:-4]:0>64}", u)
    pid3 = case.rows("select id from posts where url like '%/video/3'")[0]["id"]  # a video: its file saved, its cover the still
    case.db.execute("update post_extra set extra = ? where post_id = ?", (j.dumps({"thumbnail": "evidence/" + "b" * 64 + ".jpg",
                    "media_urls": [["video", f"{TT}/video/3"]]}), pid3))
    postsmod.attach(case, pid3, "video", "evidence/" + "d" * 64 + ".mp4", "d" * 64, f"{TT}/video/3")
    case.db.commit()
    ran[-1] += (kw.get("media"),)
    return []
collect.run = fake_run

TOKEN, PORT = "test-token", 8137
BASE = f"http://127.0.0.1:{PORT}"
JSON = {"origin": BASE, "content-type": "application/json"}
c = TestClient(server.make_app(TOKEN, PORT), base_url=BASE, follow_redirects=False).__enter__()
assert c.get(f"/login?t={TOKEN}").status_code == 303

assert c.post("/api/pull", json={"links": ["example.com/nobody"], "since": "2026-02-01"}, headers=JSON).status_code == 400
assert c.post("/api/pull", json={"links": [TT], "since": "soon"}, headers=JSON).status_code == 400
r = c.post("/api/pull", json={"links": [TT, "example.com/x"], "since": "2026-02-01"}, headers=JSON)
assert r.status_code == 201, r.text
slug, job = r.json()["slug"], r.json()["job"]
assert r.json()["accounts"] == [TT] and r.json()["skipped"] == ["https://example.com/x"], r.json()
for _ in range(100):  # the job runs in the app's loop
    if c.get(f"/api/cases/{slug}/posts").json()["posts"]:
        break
    time.sleep(0.05)
assert ran == [([TT], "2026-02-01", True)], ran  # media=True: the videos are saved so they play and a frame can be picked
case = Case.open(slug)
assert [k["from"] for k in report.kept_accounts(case)] == ["2026-02-01"]
assert c.get(f"/api/cases/{slug}/picked").json() == {"posts": None, "since": "2026-02-01"}

# One still per photo or video since the start date; the carousel gives one per photo, each saved (the first is its cover)
for _ in range(100):
    st = c.get(f"/api/cases/{slug}/stills").json()["stills"]
    if any(s_["item"] == 2 and s_["file"] for s_ in st):
        break
    time.sleep(0.05)
pid = {p["url"].rsplit("/", 1)[-1]: p["id"] for p in c.get(f"/api/cases/{slug}/posts").json()["posts"]}
assert sorted((s_["post_id"], s_["item"]) for s_ in st) == sorted([(pid["2"], 0), (pid["3"], 0), (pid["4"], 0), (pid["4"], 1), (pid["4"], 2)]), st
assert all(s_["handle"] == "example_user" and s_["posted_at"] for s_ in st) and [s_["of"] for s_ in st if s_["post_id"] == pid["4"]] == [3, 3, 3]
# Nothing picked yet: the account is kept from her start date; picked: exactly the items she ticked, each its own exhibit
kept = lambda: sorted(h["id"] for h in report._keep_all(case, postsmod.list_posts(case), [], "2020-01-01", None))
assert kept() == sorted([f"p{pid['2']}", f"p{pid['3']}", f"p{pid['4']}"]), kept()
assert c.post(f"/api/cases/{slug}/picked", json={"posts": [1, 2]}, headers=JSON).status_code == 400
r = c.post(f"/api/cases/{slug}/picked", json={"posts": [[pid["3"], 0], [pid["4"], 2]]}, headers=JSON).json()
assert r["posts"] == [[pid["3"], 0], [pid["4"], 2]], r
assert kept() == sorted([f"p{pid['3']}", f"p{pid['4']}-2"]), kept()
two = next(h for h in report._keep_all(case, postsmod.list_posts(case), [], "2020-01-01", None) if h["id"].endswith("-2"))
assert two["file"].endswith("c3".rjust(64, "0") + ".jpg") and two["item"] == 2, two
# A video: its tile carries the saved video; the frame she picks (seconds in) becomes the exhibit's picture, with its time
v = next(s_ for s_ in c.get(f"/api/cases/{slug}/stills").json()["stills"] if s_["post_id"] == pid["3"])
assert v["kind"] == "video" and v["video"].endswith(".mp4") and v["file"].endswith(".jpg") and v["frame"] is None, v
# What the page plays: a small H.264 copy of the saved video (TikTok's own is HEVC, which her browser may not play), made once
import shutil  # noqa: E402
from pathlib import Path  # noqa: E402
shutil.copy(Path(__file__).parent.parent / "hunt/static/v2/dev/mock-clip.mp4", case.dir / "evidence" / ("d" * 64 + ".mp4"))
assert v["clip"] == f"/api/cases/{slug}/preview?post={pid['3']}&item=0", v
r = c.get(v["clip"])
assert r.status_code == 200 and r.headers["content-type"] == "video/mp4" and b"avc1" in r.content[:4000], (r.status_code, r.content[:200])
made = (case.dir / "previews" / ("d" * 64 + ".mp4")).stat().st_mtime
assert c.get(v["clip"]).status_code == 200 and (case.dir / "previews" / ("d" * 64 + ".mp4")).stat().st_mtime == made  # made once
assert c.get(f"/api/cases/{slug}/preview?post={pid['2']}&item=0").status_code == 404 and c.get(f"/api/cases/{slug}/preview?post=x").status_code == 400
assert c.post(f"/api/cases/{slug}/frame", json={"post_id": pid["2"], "item": 0, "t": 3}, headers=JSON).status_code == 404  # no video
assert c.post(f"/api/cases/{slug}/frame", json={"post_id": pid["3"], "item": 0, "t": -1}, headers=JSON).status_code == 400
assert c.post(f"/api/cases/{slug}/frame", json={"post_id": pid["3"], "item": 0, "t": 12.4}, headers=JSON).json()["t"] == 12.4
c.post(f"/api/cases/{slug}/picked", json={"posts": [[pid["3"], 0]]}, headers=JSON)
f = report._keep_all(case, postsmod.list_posts(case), [], "2020-01-01", None)
assert [(h["file"].endswith(".mp4"), h["t0"], h["frame"]) for h in f] == [(True, 12.4, True)], f
from hunt import exhibit  # noqa: E402
assert "chose the frame at 0:12 of the video" in __import__("asyncio").run(exhibit._real({"url": "https://x", "platform": "TikTok", "frame": True, "t0": 12.4}))["why"]
assert c.post(f"/api/cases/{slug}/frame", json={"post_id": pid["3"], "item": 0, "t": None}, headers=JSON).json()["t"] is None
print("ok: get their media (pull, picked, the report keeps the ticked posts)")
rep = report.compose(case, __import__("hunt.search", fromlist=["build"]).build(case), postsmod.list_posts(case), [], case.verify())
words = __import__("html").unescape(report.to_html(case, rep, layout="investigator"))
assert "SYNOPSIS" not in words and "REPORT FINDINGS" not in words and "SOCIAL MEDIA RESULTS" in words, words[:600]
assert "CASE STATUS" not in words and "Appendix A" not in words and "Appendix B" not in words  # nor the last pages  # a pull's document opens on its results
assert "Media:" not in words
assert "<a class=post href=" in words, "each exhibit links to its post"
print("ok: a pull's report opens on the results, no intro or findings pages, each exhibit links to its post")

# The document: real screenshots of each post's page, shot ahead in the background once the pull is read, so the export
# reuses them; cold, the export shoots them itself
# faster way"). The PDF comes on its own before the zip is packed, for the page's pop-up.
import asyncio  # noqa: E402
import io as _io  # noqa: E402
import json as _j  # noqa: E402
from PIL import Image as _Image  # noqa: E402
from hunt import postshot  # noqa: E402

SHOT_S, shots = 1.0, []  # a stand-in for one live page capture (offline: no site is read)


async def fake_shoot(url, platform, emit=lambda e: None, signed=None, last_resort=True):
    shots.append((url, last_resort))
    await asyncio.sleep(SHOT_S)
    b = _io.BytesIO()
    _Image.effect_noise((64, 48), 60).convert("RGB").save(b, "PNG")  # a picture with detail: blank() passes it
    return {"png": b.getvalue(), "how": "logged out, via exit 1", "date_shown": "2w", "media": [{"x": 0, "y": 0, "width": 64, "height": 48}]}
postshot.shoot = fake_shoot


async def fake_real(x):  # the export's own path to postshot (offline, _real stops before the page)
    return await fake_shoot(x["url"], "tiktok")
exhibit._real = fake_real
for _ in range(600):  # the pull's own job ends first
    if not c.get(f"/api/cases/{slug}").json().get("active_job"):
        break
    time.sleep(0.1)
c.post(f"/api/cases/{slug}/picked", json={"posts": [[pid["2"], 0], [pid["4"], 0]]}, headers=JSON)  # two photo posts


def export() -> tuple[float, list]:
    case.db.execute("delete from meta where key = 'exhibit_cards'")  # nothing made by an earlier export
    case.db.commit()
    t0, shots[:] = time.monotonic(), []
    r = c.post(f"/api/cases/{slug}/download", json={}, headers=JSON)
    assert r.status_code == 200, r.text
    job = r.json()["job"]
    for _ in range(1200):
        with c.stream("GET", f"/api/jobs/{job}/events") as r:
            evs = [_j.loads(line[6:]) for line in r.read().decode().splitlines() if line.startswith("data: ")]
        if evs and evs[-1]["type"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert evs[-1] == {"type": "done", "ok": True}, evs[-3:]
    return time.monotonic() - t0, evs


cold, evs = export()
assert len(shots) == 2, shots  # each picked post's page, shot at export
stages = [e for e in evs if e["type"] == "stage"]
pdf = next(e for e in stages if e.get("url", "").endswith(".pdf"))
assert stages.index(pdf) < next(i for i, e in enumerate(stages) if e["stage"] == "zip") < next(i for i, e in enumerate(stages) if e["stage"] == "ready")
r = c.get(pdf["url"])
assert r.status_code == 200 and r.content[:5] == b"%PDF-", r.status_code
r = c.get(pdf["url"] + "?view=1")  # the pop-up's frame: inline, framed by Hunt's own page only
assert r.headers["content-disposition"].startswith("inline") and "frame-ancestors 'self'" in r.headers["content-security-policy"], r.headers

shots[:] = []
assert asyncio.run(exhibit.preshoot(Case.open(slug))) == 3  # every post since her start date (2, 3, 4), never post 1
assert sorted(u.rsplit("/", 1)[-1] for u, _ in shots) == ["2", "3", "4"] and not any(lr for _, lr in shots), shots  # no last-resort line
warm, evs = export()
assert shots == [], shots  # nothing left to shoot: the pre-shots are the exhibits
caps = Case.open(slug).meta("exhibit_cards")
assert caps.count("screenshot of the post's page, logged out, via exit 1") == 2, caps
# A pre-shot taken before its picture loaded (black where the media sits) is dropped and shot again at export; every
# exhibit's posted line carries the full date with the year (the page shows "January 1"; Lena: every date with the year)
pre = _j.loads(Case.open(slug).meta("preshots"))
black = _io.BytesIO()
_Image.new("RGB", (900, 500), "black").save(black, "PNG")
u2 = next(u for u in pre if u.endswith("/2"))
pre[u2] |= {"file": exhibit._save(case, black.getvalue()), "media": [{"x": 0, "y": 0, "width": 500, "height": 500}]}
case.db.execute("insert or replace into meta values ('preshots', ?)", (_j.dumps(pre),))
case.db.commit()
again, evs = export()
assert [u for u, _ in shots] == [u2], shots  # only the black one is shot again
lines = [v["posted_line"] for v in _j.loads(Case.open(slug).meta("exhibit_cards")).values() if v.get("posted_line")]
assert lines and all(re.search(r"[A-Z][a-z]+ \d{1,2}, 20\d\d", ln) for ln in lines), lines
print(f"ok: the document with real screenshots: cold {cold:.1f} s, pre-shot {warm:.1f} s ({SHOT_S:.0f} s a page, 2 posts)")

# History's "Run again" on a MediaPuller case: the same account read again from the same start date
before = len(ran)
r = c.post(f"/api/cases/{slug}/repull", json={}, headers=JSON)
assert r.status_code < 300 and r.json()["job"], r.text
for _ in range(100):
    if len(ran) > before:
        break
    time.sleep(0.05)
assert len(ran[-1][0]) == 1 and ran[-1][0][0].endswith("tiktok.com/@example_user") and ran[-1][1:] == ("2026-02-01", True), ran  # the account as the case keeps it
print("ok: run again reads the same accounts from the same date")
