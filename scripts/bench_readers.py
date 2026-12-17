"""How fast and how reliably each free reader answers, run on the host PC through ONE pinned exit (a VPS), never the office
line or the Mac's.

    HUNT_BENCH_PROXY=vps1=socks5h://127.0.0.1:1083 python scripts/bench_readers.py [--runs 3] [--only instagram,tiktok]

Per reader: p50 / p95 seconds, success rate, items per second, blocks met. Targets are big public accounts (NASA and
the like) plus the owner's own. A throwaway HUNT_HOME, so no cache answers for the bench. Refuses to start without
HUNT_BENCH_PROXY: the bench must never go out the machine's own line.
"""

import argparse
import asyncio
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

PROXY = os.environ.get("HUNT_BENCH_PROXY")
if not PROXY:
    sys.exit("set HUNT_BENCH_PROXY to a VPS exit (e.g. vps1=socks5h://127.0.0.1:1083): the bench never uses this machine's own line")
NAME, _, URL = PROXY.partition("=") if "=" in PROXY.split("://")[0] else ("bench", "", PROXY)
# the exit under its real name (vps1, vps2): the bench spends from and respects that exit's shared budget and rests
os.environ["HUNT_EXITS"], os.environ["HUNT_EXIT"], os.environ["HUNT_PROXY"] = f"{NAME}={URL}", NAME, ""
os.environ["HUNT_DATACENTER"] = NAME  # a VPS
os.environ["HUNT_BUDGET"] = "test"  # its own small token bucket, never the live one (exits.TEST_BUDGET)
os.environ.setdefault("HUNT_EXITS_DB", str(Path(os.environ.get("HUNT_HOME") or Path.home() / "Hunt") / "exits.db"))
os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-bench-")  # no cache answers for the bench
os.environ.pop("HUNT_OFFLINE", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hunt import collect, exits, fbfree, igfree, public, sounds  # noqa: E402

TARGETS = {
    "instagram profile": ("nasa", "natgeo", "dorianvell_media"),
    "instagram posts": ("https://www.instagram.com/nasa/", "https://www.instagram.com/dorianvell_media/"),
    "instagram post details": ("https://www.instagram.com/p/DfyO4SBDOQk/",),
    "tiktok posts": ("https://www.tiktok.com/@nasa", "https://www.tiktok.com/@vellmedia"),
    "tiktok comments": ("https://www.tiktok.com/@vellmedia/video/7674383327272520990",),
    "tiktok sound page": ("https://www.tiktok.com/@vellmedia",),
    "youtube posts": ("https://www.youtube.com/@NASA",),
    "facebook posts": ("https://www.facebook.com/NASA",),
}


async def one(reader: str, target: str) -> int:
    """Items the reader returned for one target."""
    if reader == "instagram profile":
        return int(await igfree.profile(target) is not None)
    if reader == "instagram posts":
        return len((await igfree.posts(target, limit=60))[0])
    if reader == "tiktok posts":
        return len((await collect._ytdlp_list("tiktok", target, None))[0])
    if reader == "instagram post details":
        d = await igfree.post_details(target) or {}
        SEEN.setdefault(reader, {"tagged": len(d.get("tagged") or []), "comments": len(d.get("comments") or []),
                                 "location": bool(d.get("location")), "gated": d.get("gated", False)})  # counts only: no one's words
        return len(d.get("tagged") or []) + len(d.get("comments") or [])
    if reader == "tiktok sound page":  # the first reused sound on the account: its id from one post page, then its page
        got, _ = await collect._ytdlp_list("tiktok", target, None)
        post = next((p for p in got if (p.get("sound") or {}).get("reused")), None)
        if not post:
            SEEN.setdefault(reader, {"note": "no reused sound on this account's posts"})
            return 0
        r = await sounds._get(post["url"])
        music = ((public._page_json(r, "webapp.video-detail").get("itemInfo") or {}).get("itemStruct") or {}).get("music") or {}
        s = sounds.tt_from_item(music, collect.handle(target)) if music.get("id") else post["sound"]
        ctx = await sounds.context(s) or {}
        SEEN.setdefault(reader, {"sound": s.get("title"), "id": s.get("id"), "uses": ctx.get("uses"), "captions": len(ctx.get("top") or [])})
        return len(ctx.get("top") or [])
    if reader == "tiktok comments":
        return len(await collect.tt_comments(target, cap=100))
    if reader == "youtube posts":
        return len((await collect._ytdlp_list("youtube", target, None))[0])
    if reader == "facebook posts":
        return len((await fbfree.posts(target, None, 30))[0])
    raise ValueError(reader)


SEEN: dict = {}  # what the detail readers found, printed after the table


def p(xs, q):
    return sorted(xs)[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else float("nan")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    print(f"exit: {PROXY} (pinned; no other)")
    for reader, targets in TARGETS.items():
        if only and not any(o in reader for o in only):
            continue
        secs, items, ok, fails = [], 0, 0, []
        for _ in range(a.runs):
            for t in targets:
                t0 = time.monotonic()
                try:
                    items += await one(reader, t)
                    ok += 1
                except Exception as e:  # noqa: BLE001
                    fails.append(f"{type(e).__name__}: {str(e)[:60]}")
                secs.append(time.monotonic() - t0)
        n = len(secs)
        print(f"{reader:<18} p50 {statistics.median(secs):5.1f} s  p95 {p(secs, .95):5.1f} s  ok {ok}/{n}  "
              f"{items / max(sum(secs), 1e-9):6.1f} items/s" + (f"  first failure: {fails[0]}" if fails else ""))
    for k, v in SEEN.items():
        print(f"{k}: {v}")
    print("blocks per site:", {s: v["blocked"] for e in exits.stats() for s, v in e["sites"].items()})


asyncio.run(main())
