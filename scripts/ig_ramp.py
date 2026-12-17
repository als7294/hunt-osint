"""Find the Instagram rate one exit holds for good: a slow ramp on ONE named exit, on the host PC (through pc-run.ps1).

  python scripts/ig_ramp.py --exit vps2 --log C:\\Hunt\\runs\\ig_ramp.jsonl [--start 6] [--hour 60] [--max 768]

Starts at --start reads an hour (6 = one every 10 minutes), doubles after each clean --hour minutes, and stops at the
first wall (401/429, a login redirect, a page without the account). Each tick is ONE request, rotating through the
routes the investigator's searches use (profile page, post list, post page, profile embed, post embed) on big public accounts.
Every read goes through hunt/exits.py: a wall rests the exit in the shared record (the service sees it), and each read
is also charged to the exit's live hourly bucket, so the service steps aside on this exit instead of adding to it.
Never the office line ('direct') and never homebox. One JSON line per read in --log (time, exit, rate, route, ok, ms, note).
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

os.environ["HUNT_BUDGET"] = "test"  # the ramp's own bucket (sized to the step below); the rests stay shared
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
BRANDS = ["nasa", "natgeo", "nike", "spacex", "nba", "lego", "disney", "starbucks", "nasahubble", "dorianvell_media"]
ROUTES = ["page", "list", "post", "embed", "post_embed", "list", "post", "page"]


def env_from_service(path=r"C:\Hunt\live\env.ps1"):
    """HUNT_EXITS / HUNT_DATACENTER as the service sets them (pc-run starts jobs without the service's env)."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for k in ("HUNT_EXITS", "HUNT_DATACENTER"):
        if k not in os.environ and (m := re.search(rf"\$env:{k}\s*=\s*'([^']*)'", text)):
            os.environ[k] = m[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exit", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--start", type=float, default=6)
    ap.add_argument("--hour", type=float, default=60, help="minutes a step must stay clean before the rate doubles")
    ap.add_argument("--max", type=float, default=768)
    a = ap.parse_args()
    if a.exit in ("direct", "homebox"):
        sys.exit(f"refused: {a.exit} is never a test line (AGENTS.md)")
    env_from_service()
    os.environ["HUNT_EXIT"] = a.exit
    import httpx
    from hunt import exits, igfree
    e = exits.exits()[0]
    log = open(a.log, "a", encoding="utf-8")
    users, codes, i, rate = {}, [], 0, a.start

    def read(route, h, ex):
        if route == "page":
            got = igfree._page_on(ex, h)
            if not got:
                raise igfree.Blocked("page without the account (soft block)")
            users[h] = got[1]
            return f"{len((got[1].get('polaris_ordered_timeline_connection') or {}).get('edges') or [])} posts on the page"
        if route == "embed":
            ctx = igfree._embed_on(ex, h)
            if not ctx:
                raise igfree.Blocked("embed: no such account (soft block)")
            users.setdefault(h, {"id": str(ctx.get("owner_id"))})  # no first page: the list asks for it
            codes.extend(m["shortcode_media"]["shortcode"] for m in ctx.get("graphql_media") or [] if m.get("shortcode_media"))
            return f"{len(ctx.get('graphql_media') or [])} posts in the embed"
        if route == "list":
            # the page's first 12 are already held: 24 means exactly one "more posts" query (the after-cursor page),
            # the request a search makes after the profile page
            got, complete, _ = igfree._list_on(ex, h, users[h], None, 24, set())
            if len(got) <= 12 and not complete:  # the page's 12 came back but the query itself was refused
                raise igfree.Blocked(f"the post-list query was refused after the page's {len(got)}")
            codes.extend(p["url"].rstrip("/").split("/")[-1] for p in got)
            return f"{len(got)} posts listed"
        code = codes.pop(0)
        if route == "post":
            d = igfree._details_on(ex, code)
            return "gone" if d is None else "gated" if d.get("gated") else f"{len(d['comments'])} comments, {len(d['tagged'])} tagged"
        ex.wait("instagram_embed")
        with httpx.Client(proxy=ex.proxy, timeout=20, follow_redirects=True, headers=igfree.EMBED_HEADERS) as c:
            r = c.get(f"https://www.instagram.com/p/{code}/embed/captioned/")
        if r.status_code in (401, 429) or "/accounts/login" in str(r.url):
            raise igfree.Blocked(f"post embed answered {r.status_code}")
        sample = Path(a.log).with_name("ig_post_embed_sample.html")
        if not sample.exists():
            sample.write_text(r.text, encoding="utf-8")
        return f"post embed {r.status_code}, {len(r.text)} bytes"

    print(f"ramp on {e.name} ({'datacenter' if not e.residential else 'residential'}) from {rate:g}/h", flush=True)
    step_start, nxt = time.time(), time.time()
    while rate <= a.max:
        exits.TEST_BUDGET = (rate * 1.5, 2)  # never the limiter: the ramp paces itself
        route, h = ROUTES[i % len(ROUTES)], BRANDS[(i // len(ROUTES)) % len(BRANDS)]
        if route in ("post", "post_embed") and not codes:
            route = "embed"
        if route == "list" and h not in users:
            route = "page"
        i += 1
        t0, ok, note, why = time.time(), True, "", []

        def once(ex):
            try:
                return read(route, h, ex)
            except igfree.Blocked as b:
                why.append(str(b))
                raise
        try:
            note = exits.run("instagram_embed" if "embed" in route else "instagram", once, blocked=(igfree.Blocked,),
                             reserve=False, tries=1)
            os.environ.pop("HUNT_BUDGET")  # also charged to the exit's live bucket: the service steps aside here
            exits._tokens("instagram", e, True)
            os.environ["HUNT_BUDGET"] = "test"
        except exits.Blocked as b:  # a wall (the exit now rests in the shared record) or already resting
            ok, note = False, (why[-1] if why else str(b))[:200]
        except Exception as err:  # noqa: BLE001  not Instagram's answer (a dead tunnel, a parse): logged, ramp goes on
            ok, note = None, f"{type(err).__name__}: {str(err)[:160]}"
        rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "exit": e.name, "rate": rate, "route": route,
               "target": h if h == "dorianvell_media" else "brand", "ok": ok, "ms": round((time.time() - t0) * 1000), "note": note}
        log.write(json.dumps(rec) + "\n")
        log.flush()
        print(json.dumps(rec), flush=True)
        if ok is False:
            print(f"WALL at {rate:g}/h after {(time.time() - step_start) / 60:.0f} min of this step; stopping", flush=True)
            return
        if time.time() - step_start >= a.hour * 60:
            rate, step_start = rate * 2, time.time()
            print(f"clean {a.hour:g} min: now {rate:g}/h", flush=True)
        nxt += 3600 / rate
        time.sleep(max(0.0, nxt - time.time()))
    print(f"reached --max {a.max:g}/h clean", flush=True)


if __name__ == "__main__":
    main()
