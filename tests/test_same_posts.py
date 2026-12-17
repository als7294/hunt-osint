"""Offline self-check for similar.same_posts(): the same picture or video posted on two of a case's accounts, found
by perceptual hash and settled by lining the two up. No model. Run: uv run python test_same_posts.py

Everything here is made up.
"""

import atexit
import os
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before importing hunt: never touch the real cases
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # nothing is left on the disk

import numpy as np
from PIL import Image

from hunt import posts, reel, similar
from hunt.case import Case

tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, ignore_errors=True)
TT, IG, FB = "https://www.tiktok.com/@examplehandle", "https://www.instagram.com/example.handle", "https://www.facebook.com/example.page"


def scene(name: str, seed: int, size=(360, 640)) -> Path:
    """A picture with something in it: big blocks of colour, different for every seed."""
    rnd = random.Random(seed)
    small = Image.new("RGB", (6, 10))
    small.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(60)])
    small.resize(size, Image.Resampling.NEAREST).save(tmp / name, quality=92)
    return tmp / name


def video(name: str, still: Path, seconds: int = 3) -> Path:
    subprocess.run([reel.ffmpeg(), "-v", "error", "-y", "-loop", "1", "-i", str(still), "-t", str(seconds), "-r", "5",
                    "-pix_fmt", "yuv420p", str(tmp / name)], check=True)
    return tmp / name


case = Case("same posts test", purpose="self-check with made-up posts")
case.db.executescript(posts.SCHEMA + posts.EXTRA)


def post(file: Path, account: str, site: str, when: str | None, text: str = "") -> int:
    [pid] = posts.add_files(case, [file], site, when)
    case.db.execute("update posts set account_url = ?, url = ?, text = ?, origin = 'fetched' where id = ?",
                    (account, f"{account}/post/{pid}", text, pid))
    return pid


# One account posts a video and two photos; a second posts that video's frame as a smaller, rougher photo a day
# earlier; a third posts something else and a blank card
clip = post(video("clip.mp4", scene("clip.jpg", 1)), TT, "TikTok", "2025-03-04T10:00:00", "Sunday at the lake with the whole crew, what a day")
tall = post(scene("tall.jpg", 2), TT, "TikTok", "2025-04-02T10:00:00")
post(scene("other.jpg", 3), TT, "TikTok", "2025-05-01T10:00:00")
Image.open(tmp / "clip.jpg").resize((225, 400)).save(tmp / "copy.jpg", quality=55)
copy = post(tmp / "copy.jpg", IG, "Instagram", "2025-03-03T10:00:00", "Sunday at the lake with the whole crew, what a day!! #lake")
post(scene("else.jpg", 4), FB, "Facebook", "2025-03-04T10:00:00")
Image.new("RGB", (400, 400), (20, 20, 20)).save(tmp / "blank.png")
post(tmp / "blank.png", FB, "Facebook", "2025-03-05T10:00:00")
Image.new("RGB", (300, 500), (22, 22, 22)).save(tmp / "blank2.png")
post(tmp / "blank2.png", IG, "Instagram", "2025-03-06T10:00:00")  # two blank cards are not "the same picture"

found = similar.same_posts(case)
assert len(found) == 1 and found[0]["accounts"] == [IG, TT], found  # only the two accounts that share a post; never the third
pair = found[0]
assert pair["count"] == 1 and pair["posts"] == [f"{IG}/post/{copy}", f"{TT}/post/{clip}"] and pair["what"] == "picture", pair
assert pair["dates"] == ["2025-03-03", "2025-03-04"] and pair["platforms"] == ["Instagram", "TikTok"] and pair["caption"] is True
text = "The same picture was posted on both accounts, with the same caption (Instagram, March 3, 2025; TikTok, March 4, 2025)"
# ...and each tie carries the two pictures for the app to show side by side: this account's first, then the other's
mine = {"src": f"/evidence/{case.name}/{Path(next(p for p in posts.list_posts(case) if p['id'] == copy)['media'][0]['file']).name}", "site": "Instagram", "date": "2025-03-03", "url": f"{IG}/post/{copy}"}
theirs = {"src": f"/api/cases/{case.name}/reel/frame?media=1&t=0.0", "site": "TikTok", "date": "2025-03-04", "url": f"{TT}/post/{clip}"}
assert pair["ties"] == {IG: {"kind": "post", "for": True, "strong": True, "text": text, "to": TT, "url": f"{IG}/post/{copy}", "pics": [mine, theirs]},
                        TT: {"kind": "post", "for": True, "strong": True, "text": text, "to": IG, "url": f"{TT}/post/{clip}", "pics": [theirs, mine]}}, pair["ties"]
assert pair["differ"] <= similar.HASH_SAME and pair["lines_up"] is None  # a saved-again copy: the hash alone settles it
assert similar.same_posts(case, accounts=[TT, IG]) == found

# A square cut of the tall photo, a little off centre and undated: found through its shape, settled by lining the two up
Image.open(tmp / "tall.jpg").crop((0, 120, 360, 480)).resize((300, 300)).save(tmp / "square.jpg", quality=80)
square = post(tmp / "square.jpg", IG, "Instagram", None)
both = similar.same_posts(case)[0]
assert both["count"] == 2 and both["ties"][IG]["text"].endswith(". 2 posts match in all"), both
case.db.execute("delete from posts where id = ?", (copy,))
[crop] = similar.same_posts(case)
assert crop["posts"] == [f"{IG}/post/{square}", f"{TT}/post/{tall}"] and crop["what"] == "photo" and crop["count"] == 1, crop
assert similar.HASH_SAME < crop["differ"] <= similar.HASH_NEAR and crop["lines_up"] >= similar.ALIGN_MIN and crop["caption"] is False, crop
assert crop["ties"][TT]["text"] == "The same photo was posted on both accounts (TikTok, April 2, 2025; Instagram, date not shown)"

# The hashes are kept in the case and made once; one account alone has nothing to compare
made = (case.dir / similar.HASHES).stat().st_mtime_ns
assert similar.same_posts(case) == [crop] and (case.dir / similar.HASHES).stat().st_mtime_ns == made
assert similar.same_posts(case, accounts=[TT]) == []
# An intro that opens three of one account's videos is theirs alone: it never ties them to an account that has it too
intro = scene("intro.jpg", 9)
for n in range(3):
    post(video(f"intro{n}.mp4", intro, 2 + n), TT, "TikTok", f"2025-06-0{n + 1}T10:00:00")
post(video("their_intro.mp4", intro, 6), FB, "Facebook", "2025-06-09T10:00:00")
assert [r["accounts"] for r in similar.same_posts(case)] == [[IG, TT]]
# Two different end cards, a line of small text on black, hash almost alike: too plain to say "the same picture"
from PIL import ImageDraw, ImageFont

for n, (words, account, site) in enumerate([("examplestudio.com", IG, "Instagram"), ("See you soon", FB, "Facebook")]):
    card = Image.fromarray(np.random.default_rng(n).integers(0, 9, (640, 360, 3), dtype=np.uint8))  # a video's black: not one flat colour
    ImageDraw.Draw(card).text((60 + 10 * n, 300 + 5 * n), words, fill=(255, 255, 255), font=ImageFont.load_default(size=30 + 6 * n))
    card.save(tmp / f"card{n}.jpg", quality=95)
    post(tmp / f"card{n}.jpg", account, site, f"2025-07-0{n + 1}T10:00:00")
assert [r["accounts"] for r in similar.same_posts(case)] == [[IG, TT]], [r["accounts"] for r in similar.same_posts(case)]
h = similar.hashes(case, posts.list_posts(case))
assert h["bits"].shape[1] == similar.HASH ** 2 and set(h["src"].tolist()) == {similar.FRAME, similar.PHOTO} and len(h["post"]) == len(h["bits"])
assert np.all(similar._apart(h["bits"][:1], h["bits"][:1]) == 0)

# The search runs it once an account is chosen: the tie lands on the other account and every build reads it
import asyncio

from hunt import search
from hunt.seed import Finding, Seed

case.add_seeds([Seed("username", "examplehandle")])
case.add_finding(Finding("maigret", Seed("username", "examplehandle"), "TikTok", TT, {}))
case.add_finding(Finding("maigret", Seed("username", "example.handle"), "Instagram", IG, {}))
case.add_finding(Finding("maigret", Seed("username", "example.page"), "Facebook", FB, {}))
case.decide(TT, "him")
asyncio.run(search.same_posts(case, lambda e: None))  # search's step (its file): whatever it stores, the build shows the tie
built = {c["url"]: c for c in search.build(case)["candidates"]}
tie = next(t for t in built[IG]["ties"] if t["kind"] == "post")
assert tie["for"] and tie["strong"] and tie["text"] == "The same photo was posted on both accounts (TikTok, April 2, 2025; Instagram, date not shown)", tie
assert not any(t["kind"] == "post" for t in built[FB]["ties"])
assert [x["site"] for x in tie["pics"]] == ["Instagram", "TikTok"] and all(x["src"].startswith(("/evidence/", "/api/cases/")) for x in tie["pics"]), tie  # the search passes the pictures on
print("ok")
