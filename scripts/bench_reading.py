"""How long the post-reading steps take on a case the size of a real person's accounts (lead, 2026-12-05: family and
vehicle tells from a chosen account within 2 minutes of it being set).

    python scripts/bench_reading.py [--model-s 1.2] [--live-describer]

A made-up case: 3 accounts, ~100 posts, ~150 slides with words, commenters. Times tells/telling_first, slide_text (real
OCR when extract.image_text is here), people_seen and vehicle_clues. The describer is a stub that waits --model-s
seconds a call (its measured time on the helpers) unless --live-describer; the image index is a stub, so the time is
Hunt's own work plus the model's, not the GPU's. Prints JSON: seconds per step and how many model calls it made.
"""
import argparse
import asyncio
import json
import os
import random
import sys
import tempfile
import time
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # always a throwaway home: never the service's cases
os.environ.setdefault("HUNT_OFFLINE", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from hunt import collect, posts, reel, similar, vlm  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

ACCOUNTS = ["https://www.instagram.com/dana.test/", "https://www.tiktok.com/@dana.t", "https://www.instagram.com/dana.alt/"]
WORDS = ["A DAY IN MY LIFE", "MY DESK SETUP", "CLASS OF 2024", "Acme Media LLC", "ORLANDO FEST", "sunset", "new ride",
         "Use code DANA10", "with my sister", "first day at work"]
CAPTIONS = ["", "lol", "story of my life", "with my girlfriend", "#ad thanks @brand for sending", "room update", "mood",
            "day in the life #videographer", "📍 orlando", "new bike day"]


def font():
    for f in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"):
        if Path(f).exists():
            return ImageFont.truetype(f, 56)
    return ImageFont.load_default()


def fixture(n_posts: int = 100) -> Case:
    rnd, f, d = random.Random(7), font(), Path(tempfile.mkdtemp())
    c = Case("reading bench", purpose="speed check with made-up accounts")
    collect._ensure(c)
    for i in range(n_posts):
        u = ACCOUNTS[i % 3]
        files = []
        for j in range(1 + (i % 3 == 0)):  # every third post a two-slide carousel
            im = Image.new("RGB", (1080, 1080), (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
            ImageDraw.Draw(im).text((80, 480), rnd.choice(WORDS), font=f, fill="white")
            p = d / f"{i}_{j}.jpg"
            im.save(p)
            files.append(str(p))
        posts.add_posts(c, [{"source": "Instagram" if "instagram" in u else "TikTok", "url": f"{u}p{i}", "account_url": u,
                             "text": rnd.choice(CAPTIONS), "media": files, "posted_at": f"2026-{1 + i % 12:02d}-{1 + i % 27:02d}"}])
    for u in ACCOUNTS:
        c.add_finding(Finding("bench", Seed("name", "Dana Test"), "x", u, {}))
    for r in c.rows("select id from posts"):
        collect._set_extra(c, r["id"], commenters=[{"handle": f"friend{k}", "name": None, "n": 1 + k % 3} for k in range(rnd.randrange(12))])
    c.decide(ACCOUNTS[0], "him")
    c.db.commit()
    return c


class StubIndex:
    def __init__(self, case):
        m = case.rows("select id, post_id from media order by id")
        self.model, self.post, self.media = "stub", [r["post_id"] for r in m], [r["id"] for r in m]
        self.t, self.kind = [-1.0] * len(m), [reel.KINDS.index("photo")] * len(m)
        self._E = np.random.default_rng(1).normal(size=(len(m), 8)).astype(np.float32)

    def matrix(self):
        return self._E


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-s", type=float, default=1.2)
    ap.add_argument("--live-describer", action="store_true")
    args = ap.parse_args()
    t0 = time.monotonic()
    case = fixture()
    out = {"fixture_s": round(time.monotonic() - t0, 1), "posts": len(case.rows("select 1 from posts")),
           "slides": len(case.rows("select 1 from media"))}
    rows = case.rows("select p.id, p.text, p.posted_at, e.extra from posts p join post_extra e on e.post_id = p.id order by p.posted_at desc")
    t = time.monotonic()
    collect.telling_first(rows)
    out["tells_s"] = round(time.monotonic() - t, 3)
    t = time.monotonic()
    st = await asyncio.to_thread(collect.slide_text, case)
    out["slide_text_s"], out["slide_text"] = round(time.monotonic() - t, 1), {k: st.get(k) for k in ("slides", "read", "lines")}
    t = time.monotonic()
    ps = collect.people_seen(case)
    out["people_seen_s"], out["people"] = round(time.monotonic() - t, 3), len(ps)
    calls = [0]
    if not args.live_describer:
        async def stub(path):
            calls[0] += 1
            await asyncio.sleep(args.model_s)
            return {"type": "motorcycle", "colour": "black", "make_model": "", "marks": "", "plate": "", "box": [100, 100, 900, 900]}
        vlm.vehicle = stub
    reel.Index = StubIndex
    reel.text_vectors = lambda case, texts, model, emb=None: np.random.default_rng(2).normal(size=(len(texts), 8)).astype(np.float32)
    similar.of_case = lambda case: []
    t = time.monotonic()
    got = await similar.vehicle_clues(case)
    out["vehicle_clues_s"], out["vehicle_model_calls"], out["vehicle_clues"] = round(time.monotonic() - t, 1), calls[0], len(got)
    print(json.dumps(out))


if __name__ == "__main__":
    asyncio.run(main())
