"""Offline check: a MediaPuller pull's TikTok listing stops once it is past the start date (newest first, after pinned
posts), and a search's listing (no start date) still reads the whole history."""

import asyncio
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()

from hunt import collect, public  # noqa: E402

day = lambda d: {"url": f"https://www.tiktok.com/@orla/video/{d.replace('-', '')}", "upload_date": d.replace("-", ""), "id": d}
# two old pinned posts first, then newest first: 3 since the start date, then 10 older ones
listing = [day("2023-01-05"), day("2022-07-01")] + [day(d) for d in ("2026-11-20", "2026-10-02", "2026-09-15")] + \
    [day(f"2026-0{m}-01") for m in range(8, 0, -1)] + [day("2025-12-01"), day("2025-11-01")]
fed = []


async def fake_run(platform, argv, stop=None):  # yt-dlp's lines, one at a time, ended when stop(line) says so
    out = []
    for e in listing:
        line = json.dumps(e)
        out.append(line)
        fed.append(e["id"])
        if stop and stop(line):
            return out, "", -15
    return out, "", 0
public._run = fake_run

items, _ = asyncio.run(collect._ytdlp_list("tiktok", "https://www.tiktok.com/@orla", None, since="2026-09-01"))
assert len(fed) == 2 + 3 + collect.PAST_STOP, fed  # the pinned ones never stop it; four older ones in a row do
assert {i["posted_at"][:10] for i in items} >= {"2026-11-20", "2026-10-02", "2026-09-15"}, items
fed.clear()
items, _ = asyncio.run(collect._ytdlp_list("tiktok", "https://www.tiktok.com/@orla", None))
assert len(fed) == len(listing) and len(items) == len(listing)  # a search: the whole history
assert collect.past_since({"timestamp": 1700000000}, "2026-01-01") and collect.past_since({}, "2026-01-01") is None
print("ok")
