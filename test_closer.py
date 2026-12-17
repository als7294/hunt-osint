"""Offline self-check for the closer look (hunt/closer.py) and how the Reel shows what it finds: a post held only
as its cover is opened (its video fetched to a temporary folder, read, deleted) and the moment keeps one frame.
No model, no network. Run: uv run python test_closer.py

Everything here is made up.
"""

import asyncio
import atexit
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before importing hunt: never touch the real cases
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # nothing is left on the disk

import numpy as np
from PIL import Image

from hunt import closer, posts, public, reel, scan
from hunt.api2 import reel as reel_api
from hunt.case import Case

tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, ignore_errors=True)
TT = "https://www.tiktok.com/@examplehandle"

case = Case("closer test", purpose="self-check with made-up posts")
case.db.executescript(scan.SCHEMA)


def cover(n: int, colour) -> int:
    """A post as the collector leaves it now: one media row, the video's cover."""
    Image.new("RGB", (90, 160), colour).save(tmp / f"cover{n}.jpg")
    [pid] = posts.add_files(case, [tmp / f"cover{n}.jpg"], "TikTok", f"2026-0{n}-10T10:00:00")
    case.db.execute("update posts set account_url = ?, url = ?, origin = 'fetched' where id = ?", (TT, f"{TT}/video/{n}", pid))
    case.db.execute("update media set kind = 'cover' where post_id = ?", (pid,))
    return pid


def video(n: int, colours) -> Path:
    """Two seconds of one colour, then two of another: a video with two different moments."""
    parts = []
    for k, colour in enumerate(colours):
        Image.new("RGB", (90, 160), colour).save(tmp / f"v{n}_{k}.png")
        parts += ["-loop", "1", "-t", "2", "-i", str(tmp / f"v{n}_{k}.png")]
    subprocess.run([reel.ffmpeg(), "-v", "error", "-y", *parts, "-filter_complex", f"concat=n={len(colours)}:v=1:a=0", "-r", "5",
                    "-pix_fmt", "yuv420p", str(tmp / f"v{n}.mp4")], check=True)
    return tmp / f"v{n}.mp4"


ids = [cover(1, "red"), cover(2, "green"), cover(3, "blue"), cover(4, "white")]
saved = {ids[0]: video(1, ["red", "yellow"]), ids[1]: video(2, ["green", "black"]), ids[2]: video(3, ["blue", "white"])}  # the 4th can't be had
pairs = [(p, p["media"][0]) for p in sorted(posts.list_posts(case), key=lambda p: p["id"])]
assert [m["kind"] for _, m in pairs] == ["cover"] * 4

# The order to open them: a caption that says something first, then the covers the picture search picked, then the rest
jobs = [{"media": pairs[2][1]}, {"media": pairs[0][1]}]  # scan.plan's order: the 3rd post's cover scored best, then the 1st's
order = closer.ranked(pairs, jobs, said={ids[3]})
assert [p["id"] for p, _ in order] == [ids[3], ids[2], ids[0], ids[1]], [p["id"] for p, _ in order]
assert [p["id"] for p, _ in closer.ranked(pairs, [], set())] == ids  # nothing to go on: as given


class Embedder:  # a stand-in for the picture model: a frame's average colour as its vector
    side, name = 32, "test"

    def images(self, pictures):
        v = pictures.reshape(len(pictures), -1, 3).mean(axis=1).astype(np.float32) + 1
        return v / np.linalg.norm(v, axis=1, keepdims=True)


fetched = []


async def fetch(post, folder):
    """The network, stood in for: the post's video is copied to where the fetch would put it."""
    if post["id"] not in saved:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    fetched.append(post["id"])
    return Path(shutil.copyfile(saved[post["id"]], folder / "video.mp4"))


index, videos = asyncio.run(closer.read(case, pairs, Embedder(), "test", tmp / "look", fetch))
assert sorted(fetched) == ids[:3] and [p["id"] for p, _ in videos] == ids[:3]  # the one that can't be had is left out
for (p, m), (_, c) in zip(videos, pairs):
    assert m["id"] == c["id"] and m["kind"] == "video" and Path(m["file"]).exists() and 3.5 < m["duration"] < 4.5, m  # under its cover's id
rows = index.rows()
assert set(rows["media"].tolist()) == {m["id"] for _, m in videos} and set(rows["kind"].tolist()) == {reel.FRAME}
assert all((rows["media"] == m["id"]).sum() >= 2 for _, m in videos), rows  # both moments of each video were read
assert index.path is None and not (case.dir / reel.FILE).exists()  # a throwaway index: never saved into the case
index.save()
assert not (case.dir / reel.FILE).exists()

# yt-dlp runs in this process (no Python started per video), through the exits like public._run: a rate limit rests the
# exit for the platform and the download goes out the next one, with its proxy; a removed video doesn't hop exits
from hunt import exits  # noqa: E402

saved_exits, tries = list(exits._exits), []
exits._exits[:] = [exits.Exit(0, None), exits.Exit(1, "socks5h://127.0.0.1:1081", "vps2")]  # vps1 carries no video (closer.NO_BULK)
real_download = closer._download


def fake_download(page, folder, audio, proxy, gap=1, best=False):
    tries.append((page, audio, proxy))
    if proxy is None:
        return "ERROR: [TikTok] 9: HTTP Error 429: Too Many Requests"
    if page.endswith("/404"):
        return "ERROR: [TikTok] 7: Video not available"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "9.mp4").write_bytes(b"x" * 10)
    return ""
closer._download = fake_download
try:
    got = asyncio.run(closer.fetch({"url": f"{TT}/video/9", "extra": {}}, tmp / "ytdl"))
    assert got and got.name == "9.mp4" and tries == [(f"{TT}/video/9", False, None), (f"{TT}/video/9", False, "socks5h://127.0.0.1:1081")], tries
    assert exits._exits[0].free_at("tiktok") == float("inf")  # the exit TikTok rate-limited rests for TikTok
    tries.clear()
    exits._exits[:] = [exits.Exit(2, "socks5h://127.0.0.1:1082", "vps2")]  # a fresh exit: nothing resting
    assert asyncio.run(closer.fetch({"url": f"{TT}/video/404", "extra": {}}, tmp / "ytdl2")) is None and len(tries) == 1, tries
finally:
    closer._download, exits._exits[:] = real_download, saved_exits

# ...with the options of the command line: the smallest copy at 540p or under that has its sound, through the proxy given
import yt_dlp  # noqa: E402

opened = []


class FakeYDL:
    def __init__(self, opts):
        opened.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def download(self, urls):
        if "gone" in urls[0]:
            raise yt_dlp.utils.DownloadError("ERROR: HTTP Error 429: Too Many Requests")
real_ydl, yt_dlp.YoutubeDL = yt_dlp.YoutubeDL, FakeYDL
try:
    assert closer._download(f"{TT}/video/1", tmp / "o", False, "socks5h://x:1") == ""
    o = opened[-1]
    assert (o["format"], o["format_sort"], o["proxy"], o["noplaylist"]) == ("b/bv*+ba", ["res:540", "+size"], "socks5h://x:1", True), o
    assert o["outtmpl"].startswith(str(tmp / "o")) and o["sleep_interval_requests"] == public.SLEEP and "cookiesfrombrowser" not in o
    assert closer._download(f"{TT}/video/2", tmp / "o", True, None).startswith("") and opened[-1]["format"] == "ba/b" and "proxy" not in opened[-1]
    assert "429" in closer._download(f"{TT}/video/gone", tmp / "o", False, None)  # what yt-dlp said decides what comes next
finally:
    yt_dlp.YoutubeDL = real_ydl

# A post with no video link and no page a tool can fetch: nothing to fetch, nothing asked of the network
assert asyncio.run(closer.fetch({"url": "https://example.com/post/1", "extra": {"media_urls": []}}, tmp / "none")) is None

# What a hit keeps: one frame of the opened video, stored as evidence; then the videos are deleted
p, m = videos[0]
shot = reel.clearest(Path(m["file"]), 3.0, tmp / "kept.jpg")
kept = case._store(shot.read_bytes(), "jpg")[1]
looped = asyncio.run(scan._clip(case, m, 2.0, 3.6))  # ...and a short clip of the moment, what review loops
assert looped and looped.endswith(".mp4") and 0.9 < posts.duration(case.dir / looped) < 5.5, looped
assert asyncio.run(scan._clip(case, m | {"file": "evidence/saved.mp4"}, 2.0, 3.6)) is None  # a saved video plays its own stretch
hit = scan._insert(case, p, m, "lifting", "A person carries a box up a ramp.", 2.0, 3.6, 0.7, None, kept, {"frame_t": 3.0, "clip": looped})
closer.forget(videos)
assert not any(Path(v["file"]).exists() or Path(v["file"]).parent.exists() for _, v in videos)
assert sorted(f.suffix for f in (case.dir / "evidence").iterdir()) == [".jpg"] * 5 + [".mp4"]  # covers, the frame, the clip: no video

# The hit says it is a video's moment and which second its frame is from; the Reel shows that frame, not the cover
h = next(x for x in scan.hits(case) if x["id"] == hit)
assert (h["media_kind"], h["frame_t"], h["t0"], h["t1"], h["file"]) == ("video", 3.0, 2.0, 3.6, kept), h
moments = reel_api.ranked(case, None, 50)["moments"]
mine = [x for x in moments if x["post_id"] == p["id"]]
assert len(mine) == 1 and mine[0]["kind"] == "frame" and mine[0]["hit_id"] == hit, mine
assert mine[0]["thumb"] == f"/evidence/{case.name}/{Path(kept).name}" and mine[0]["url"] == f"{TT}/video/1", mine
assert mine[0]["clip"] == f"/evidence/{case.name}/{Path(looped).name}" and h["clip"] == looped, mine  # review loops the clip
ev = scan._hit_event(case, hit)  # the job event the Fetch pop-up shows: the same clip, where and when it was posted
assert ev["type"] == "hit" and ev["clip"] == mine[0]["clip"] and ev["platform"] == "TikTok" and ev["posted_at"].startswith("2026-01-10"), ev
assert mine[0]["sentence"] == "A person carries a box up a ramp." and mine[0]["t0"] == 2.0

# Listening only: a post that isn't opened but has its own sound is heard from its sound alone; a moment found keeps
# the cover as its picture, and the fetched file is deleted
from hunt import vlm

asked_audio = []


async def fetch_audio(post, folder, audio=False):
    asked_audio.append((post["id"], audio))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "sound.m4a").write_bytes(b"not really sound")
    return folder / "sound.m4a"


async def fake_hear(case, p, m):
    assert Path(m["file"]).exists() and m["still"] == pairs[3][1]["file"]
    return "I was lifting boxes at work today.", [[1.0, " I was lifting boxes at work today."]], "en"


async def says(text, questions):
    return {c: "yes" for c in questions}
real = closer.fetch, scan.hear, vlm.says, vlm.WHISPER_HOST
closer.fetch, scan.hear, vlm.says, vlm.WHISPER_HOST = fetch_audio, fake_hear, says, "http://stub"


class Progress:
    found = 0
emitted = []
asyncio.run(scan._listen(case, [pairs[3]], {"lifting": scan.CATEGORIES["lifting"]}, None, emitted.append, Progress,
                         {"unavailable": None}, tmp / "ears"))
assert asked_audio == [(ids[3], True)] and Progress.found == 1 and [e["type"] for e in emitted] == ["hit"], (asked_audio, emitted)
h = next(x for x in scan.hits(case) if x["post_id"] == ids[3])
assert h["what"].startswith(scan.SAID) and "lifting boxes" in h["what"] and h["file"] == pairs[3][1]["file"] and h["t0"] == 1.0, h
assert not any((tmp / "ears").iterdir()), list((tmp / "ears").iterdir())  # the sound was deleted
vlm.WHISPER_HOST = ""
asyncio.run(scan._listen(case, [pairs[2]], {"lifting": scan.CATEGORIES["lifting"]}, None, emitted.append, Progress, {"unavailable": None}, tmp / "ears"))
assert asked_audio == [(ids[3], True)]  # no speech server: nothing fetched just to listen
closer.fetch, scan.hear, vlm.says, vlm.WHISPER_HOST = real

# Someone else's sound (music, a lip-sync) is not sent to the speech model: not their words; their own sound is
transcribed, real_words = [], scan.words


async def note(case_, p, m, *a):
    transcribed.append(p["id"])
    return 0
scan.words, vlm.WHISPER_HOST = note, "http://stub"
theirs = pairs[0][0] | {"extra": {"sound": {"id": "1", "title": "Example Song", "artist": "Someone", "original": False}}}
mine_ = pairs[1][0] | {"extra": {"sound": {"id": "2", "title": "original sound - examplehandle", "original": True}}}
asyncio.run(scan._spoken(case, [(theirs, pairs[0][1] | {"kind": "video"}), (mine_, pairs[1][1] | {"kind": "video"}),
                                (pairs[2][0], pairs[2][1] | {"kind": "video"})], {}, None, emitted.append, Progress,
                         {"unavailable": None, "waiting": set()}, True))
assert sorted(transcribed) == sorted([ids[1], ids[2]]), transcribed  # their own sound, and a sound nobody named
scan.words, vlm.WHISPER_HOST = real_words, real[3]

# The describer swapped out under a scan by another program on the model server: reloaded once before the next
# batch, and counted, so a slow run says why

answers, warmed = [True, False, True, None], []


async def is_loaded():
    return answers.pop(0)


async def warm():
    warmed.append(1)
    return True
vlm.loaded, vlm.warm = is_loaded, warm
state = {"unavailable": None, "reloads": 0, "reload_s": 0.0}
for _ in range(4):
    asyncio.run(scan._awake(state))
assert warmed == [1] and state["reloads"] == 1 and state["reload_s"] >= 0 and state["seen_loaded"], state
answers[:] = [False]  # never seen loaded in this run: its first load is not a reload
fresh = {"unavailable": None, "reloads": 0, "reload_s": 0.0}
asyncio.run(scan._awake(fresh))
assert warmed == [1] and fresh["reloads"] == 0, fresh
print("ok")
