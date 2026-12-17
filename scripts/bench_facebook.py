"""Time hunt/fbfree.py live, logged out: p50/p95 seconds, success rate and fields per step, on public test accounts only
(NASA's Page and the owner's own profile by default). A handful of requests per round, every exit paced (HUNT_FB_GAP).

  python scripts/bench_facebook.py [--rounds 5] [url ...]

Round 0 runs in a fresh HUNT_HOME and is reported apart ("cold": the first call finds Facebook's query ids, ~200 GETs of
its static JS); rounds 1..N reuse them. Each round reads every account at once (many profiles in parallel): the page read,
6 posts from the timeline, 10 comments on the newest post.
"""

import argparse
import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TARGETS = ["https://www.facebook.com/NASA", "https://www.facebook.com/dorianvell5"]


def pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))], 2) if xs else None


async def one(fb, url, rows):
    async def step(name, coro):
        t0 = time.perf_counter()
        try:
            got = await coro
            ok = True  # it answered; an account with no comments answers an empty list
        except Exception as e:  # noqa: BLE001  a failure is a result here
            got, ok = None, False
            print(f"  {name} {url}: {type(e).__name__}: {str(e)[:100]}")
        rows.append({"step": name, "url": url, "s": time.perf_counter() - t0, "ok": ok,
                     "fields": sorted({k for x in (got if isinstance(got, list) else [got] if isinstance(got, dict) else []) for k, v in x.items() if v})})
        return got
    attrs = await step("page read", fb.read(url)) or {}
    got = await step("6 posts", fb.posts(url, limit=6, uid=attrs.get("uid"))) if attrs.get("uid") else None
    items = got[0] if got else []
    if items:
        rows[-1]["fields"] = sorted({k for i in items for k, v in i.items() if v})
        rows[-1]["dated"] = sum(bool(i["posted_at"]) for i in items)
        got = await step("10 comments", fb.comments(items[0]["id"], cap=10))
        rows[-1]["count"] = len(got or [])


def report(rows, label):
    out = {}
    for name in dict.fromkeys(r["step"] for r in rows):
        rs = [r for r in rows if r["step"] == name]
        out[name] = {"p50_s": pct([r["s"] for r in rs], .5), "p95_s": pct([r["s"] for r in rs], .95),
                     "success": f"{sum(r['ok'] for r in rs)}/{len(rs)}",
                     **({"returned": sum(r["count"] for r in rs)} if any("count" in r for r in rs) else {}), "fields": sorted({f for r in rs for f in r["fields"]})}
    print(label, json.dumps(out, indent=1))
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("urls", nargs="*", default=TARGETS)
    a = ap.parse_args()
    home = tempfile.mkdtemp(prefix="hunt-fbbench-")
    os.environ["HUNT_HOME"] = home
    from hunt import exits, fbfree as fb
    try:
        rows = []
        t0 = time.perf_counter()
        await asyncio.gather(*(one(fb, u, rows) for u in a.urls))
        report(rows, f"cold (fresh HUNT_HOME, {time.perf_counter() - t0:.1f} s for all accounts):")
        rows, t0 = [], time.perf_counter()
        for _ in range(a.rounds):
            await asyncio.gather(*(one(fb, u, rows) for u in a.urls))
        warm = report(rows, f"warm ({a.rounds} rounds x {len(a.urls)} accounts in parallel, {time.perf_counter() - t0:.1f} s, "
                            f"{len(exits.exits())} exit(s), {exits.gap('facebook')} s apart):")
        return warm
    finally:
        import shutil
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
