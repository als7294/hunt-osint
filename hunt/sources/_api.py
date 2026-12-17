"""Shared plumbing for the API sources: one client shape, one throttle signal."""

import asyncio
import os
import re
import time

import httpx

from ..seed import detect

# The one User-Agent every request sends (engines, page readers, holehe, yt-dlp): a current desktop Chrome on Windows.
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
BACKOFF = 3.0  # seconds before the one retry after a 403, a 429 or a wall


async def again(c: httpx.AsyncClient, method: str, url: str, **kw) -> httpx.Response:
    """The one retry after a refusal: a short back-off, then the same request through HUNT_PROXY when it's set (the first
    try may have gone direct), else on the same client. The caller skips the URL if this is refused too."""
    await asyncio.sleep(BACKOFF)
    if proxy := os.environ.get("HUNT_PROXY"):
        async with httpx.AsyncClient(proxy=proxy, headers=c.headers, timeout=c.timeout, follow_redirects=True) as p:
            return await p.request(method, url, **kw)
    return await c.request(method, url, **kw)


def off(where: str) -> bool:
    """Is this platform (or a URL on it) switched off? HUNT_SKIP="instagram,…" stops every Hunt read of it, e.g. while
    Instagram soft-blocks the exits and the office line needs to recover for real cases."""
    skip = [p.strip().lower() for p in os.environ.get("HUNT_SKIP", "").split(",") if p.strip()]
    w = where.lower()
    return any(w == p or re.search(rf"(^|[/.]){re.escape(p)}\.com\b", w) for p in skip)


CHECK_S, GHOST_S = 25, 12  # a site-by-site checker's two rounds, inside search's 45 s per source: what answered is kept


async def boxed(awaitables, seconds: float, late):
    """Run them together for at most `seconds`: each one's answer in order, `late` for any still running (stopped) or
    broken. One slow site no longer costs a whole checker its answers at the source deadline."""
    tasks = [asyncio.ensure_future(a) for a in awaitables]
    if not tasks:
        return []
    done, pending = await asyncio.wait(tasks, timeout=seconds)
    for t in pending:
        t.cancel()
    return [t.result() if t in done and not t.cancelled() and t.exception() is None else late for t in tasks]


class Limited(Exception):
    """The service said slow down (429, or its own quota signal)."""


def client(timeout: float = 20, **headers) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, follow_redirects=True, proxy=os.environ.get("HUNT_PROXY"),
                             mounts=LOCAL,  # Hunt's own services on this machine (SearXNG) never go through the proxy
                             headers={"User-Agent": UA, "Accept": "application/json", **headers})


LOCAL = {"all://127.0.0.1": None, "all://localhost": None}


async def fetch(c: httpx.AsyncClient, url: str, params=None, missing=(404, 410),
                timeout=httpx.USE_CLIENT_DEFAULT) -> httpx.Response | None:
    """GET url: the response, None if the thing isn't there, Limited if we're still throttled after the one retry."""
    # GitHub signals both its hourly quota and its secondary (burst) limit with a 403
    throttled = lambda r: r.status_code == 429 or (r.status_code == 403 and (r.headers.get("x-ratelimit-remaining") == "0"
                                                                             or r.headers.get("retry-after")))
    r = await c.get(url, params=params, timeout=timeout)
    if throttled(r):
        r = await again(c, "GET", url, params=params, timeout=timeout)
    wait = r.headers.get("retry-after")
    if throttled(r):
        raise Limited(f"{r.url.host} rate limit reached" + (f"; retry after {wait}s" if wait else ""))
    if r.status_code in missing:
        return None
    r.raise_for_status()
    return r


def carries_surname(name: str, *texts) -> bool:
    """Does any of `texts` (a display name, handle, bio) carry the searched name's last word? A loose account search
    matches on any one word, so "Dorian Vellmarch" returns every Dorian: people Hunt has no reason to hold. A one-word
    name, or a surname too short to mean anything, keeps everything."""
    fold = lambda s: re.sub(r"[\W_]+", "", str(s or "").casefold())
    words = [w for w in re.split(r"[\W_]+", name.casefold()) if w]
    return len(words) < 2 or len(words[-1]) < 3 or any(words[-1] in fold(t) for t in texts)


def tidy(attrs: dict) -> dict:
    """Drop empty fields, so the case only records what a source actually said."""
    return {k: v for k, v in attrs.items() if v not in (None, "", [], {})}


def handles(urls) -> list[str]:
    """Usernames in profile URLs ('https://x.com/jane' → 'jane'), for pivots and scoring."""
    return sorted({s.value for u in urls if u.startswith(("http://", "https://"))
                   for s in detect(u) if s.kind == "username"})


async def probe(c: httpx.AsyncClient, url: str) -> dict:
    """Is the service answering us right now? A HEAD, then a GET if HEAD isn't served. Never raises."""
    start = time.monotonic()
    try:
        r = await c.head(url)
        if r.status_code in (403, 404, 405):  # some routes and firewalls answer only GET
            r = await c.get(url)
    except httpx.HTTPError as e:
        return {"ok": False, "status": None, "detail": f"unreachable ({type(e).__name__})", "url": url}
    ms = round((time.monotonic() - start) * 1000)
    s = r.status_code
    detail = ("rate-limited right now" if s == 429 else "refused (403)" if s == 403 else "not found (404)" if s == 404
              else f"server error {s}" if s >= 500 else "ok")
    return {"ok": detail == "ok", "status": s, "detail": detail, "ms": ms, "url": url}
