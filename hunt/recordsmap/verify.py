"""Check records-map entries in a real browser and write what was seen back into data/*.json.

    python -m hunt.recordsmap verify            all Florida entries + the ten biggest states' statewide court, business,
                                                licence, inmate and unclaimed-property entries
    python -m hunt.recordsmap verify FL Marion  one state (and county)

Per entry: http_status, human_check (a CAPTCHA or bot wall: marked, never passed), platform_seen, final_url and
verified. A dead deep link is retried at the site's home page; when that works the url is fixed to it, and a
redirect to another host is followed and saved. Headless, muted, one page per entry, a few at a time.
"""

import asyncio
import json
import sys
from datetime import date
from urllib.parse import urlparse

from . import BIG_TEN, DATA, STATEWIDE_TYPES, human_check, normalise, platform

CONCURRENCY = 6
TIMEOUT_MS = 25000
NOT_FOUND = ("page not found", "404", "not found", "cannot be found", "does not exist", "no longer available")


def wanted(e: dict, state: str | None = None, county: str | None = None) -> bool:
    e = normalise(e)
    if state:
        return e["state"] == state.upper() and (not county or e["county"].lower() == county.lower())
    return e["state"] == "FL" or (e["state"] in BIG_TEN and not e["county"] and e["type"] in STATEWIDE_TYPES)


async def probe(ctx, url: str) -> dict:
    page = await ctx.new_page()
    try:
        r = await page.goto(url, timeout=TIMEOUT_MS, wait_until="domcontentloaded")
        await page.wait_for_timeout(2500)  # challenge pages and SPAs settle
        html, title = await page.content(), await page.title()
        status = r.status if r else None
        return {"status": status, "final": page.url, "html": html, "title": title}
    except Exception as e:  # DNS, TLS, timeout: the url is wrong or the site is down
        return {"status": None, "final": url, "html": "", "title": "", "error": f"{type(e).__name__}: {str(e)[:120]}"}
    finally:
        await page.close()


def _ok(p: dict) -> bool:
    gone = any(w in p["title"].lower() for w in NOT_FOUND)
    return p["status"] is not None and p["status"] < 400 and not gone


async def check(ctx, e: dict) -> tuple[dict, str]:
    """(fields to write, outcome: ok | human | fixed | wrong)."""
    url = e["url"]
    p = await probe(ctx, url)
    human = human_check(p["html"], p["title"]) or (p["status"] in (403, 429, 503) and "cloudflare" in p["html"].lower())
    out = {"http_status": p["status"], "human_check": human, "platform_seen": platform(p["html"], p["final"]),
           "final_url": p["final"], "checked": date.today().isoformat()}
    if human:
        return out | {"verified": True, "verify_note": "a human check appears: the investigator opens it herself"}, "human"
    if _ok(p):
        moved = urlparse(p["final"]).hostname != urlparse(url).hostname
        return out | {"verified": True, "url": p["final"] if moved else url,
                      "verify_note": f"redirected from {url}" if moved else "page opened"}, "fixed" if moved else "ok"
    if p["status"] == 403:
        return out | {"verified": False, "verify_note": "the site refused an automated browser (403)"}, "refused"
    root = f"{urlparse(url).scheme or 'https'}://{urlparse(url).hostname}/"
    if root.rstrip("/") != url.rstrip("/") and urlparse(url).hostname:
        q = await probe(ctx, root)
        if _ok(q) and not human_check(q["html"], q["title"]):
            return out | {"verified": True, "url": q["final"], "http_status": q["status"], "final_url": q["final"],
                          "platform_seen": platform(q["html"], q["final"]),
                          "verify_note": f"the deep link {url} failed ({p.get('error') or p['status']}); the site's home page works"}, "fixed"
    return out | {"verified": False, "verify_note": f"failed: {p.get('error') or p['status'] or p['title']}"}, "wrong"


async def run(state: str | None = None, county: str | None = None) -> dict:
    from playwright.async_api import async_playwright
    files = {f: json.loads(f.read_text()) for f in sorted(DATA.glob("*.json"))}
    todo = [(f, i) for f, es in files.items() for i, e in enumerate(es) if wanted(e, state, county) and e.get("url")]
    counts, sem, done = {}, asyncio.Semaphore(CONCURRENCY), 0
    async with async_playwright() as pw:
        from ..browser import NO_OS_AUTH, guard
        guard()
        browser = await pw.chromium.launch(headless=True, args=["--mute-audio", *NO_OS_AUTH])
        ctx = await browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36", ignore_https_errors=True)

        async def one(f, i):
            nonlocal done
            async with sem:
                fields, outcome = await check(ctx, files[f][i])
            files[f][i].update(fields)
            counts[outcome] = counts.get(outcome, 0) + 1
            done += 1
            if done % 25 == 0:
                for g, es in files.items():
                    g.write_text(json.dumps(es, indent=1, ensure_ascii=False) + "\n")
                print(f"{done}/{len(todo)} {counts}", flush=True)

        await asyncio.gather(*(one(f, i) for f, i in todo))
        await browser.close()
    for g, es in files.items():
        g.write_text(json.dumps(es, indent=1, ensure_ascii=False) + "\n")
    return {"checked": len(todo), **counts}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run(*sys.argv[1:3]))))
