"""Username or profile URL → what Facebook serves logged out for that profile or Page: the link-preview
tags (name, picture, description), the numeric ID, the follower count, and from the page's embedded JSON the Intro
lines (lives in, from, work, a Page's category and contacts) and the post it carries, with its date (2026-12-04: a
personal profile and a Page both carry one; facebook-gql-scraper 0.12.0 was tried first and failed on Facebook's
current profile query, so it isn't used).

One GET per seed, at least GAP_S apart across seeds, through HUNT_PROXY, with the shared Chrome User-Agent and a
normal browser header set (HEADERS: a bare Chrome User-Agent alone gets a 400 error page; with these, 200, checked
2026-12-03). Never a search endpoint, the account-recovery lookup, or anything that needs
a session: Hunt doesn't log in .
"""

import asyncio
import os
import time

import httpx

from .. import facebook
from ..seed import Finding
from ._api import UA

NAME = "facebook"
KINDS = {"username", "url"}
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
           "Accept-Language": "en-US,en;q=0.9", "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate",
           "Sec-Fetch-Site": "none", "Upgrade-Insecure-Requests": "1"}
GAP_S = 3.0  # between requests to Facebook, whatever the seed
WALL = "Facebook showed a login wall; nothing more is public"

_lock = asyncio.Lock()
_last = 0.0


def target(seed) -> str | None:
    """The profile URL to read for a seed, or None when it can't be a Facebook profile."""
    if seed.kind == "username":
        handle = seed.value.lstrip("@")
        return f"{facebook.FB}/{handle}" if facebook.USERNAME.fullmatch(handle) else None
    found = facebook.account(seed.value) if seed.kind == "url" else None
    return found and found[0]


async def search(seed):
    global _last
    url = target(seed)
    if not url:
        return [], 0, ("not a Facebook profile link" if seed.kind == "url" else
                       "not a possible Facebook username (5+ letters, digits or dots)")
    async with _lock:
        await asyncio.sleep(max(0.0, _last + GAP_S - time.monotonic()))
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=True, max_redirects=3,
                                         proxy=os.environ.get("HUNT_PROXY"),
                                         headers=HEADERS) as client:
                r = await client.get(url)
        except httpx.HTTPError as e:
            return [], 0, f"couldn't reach Facebook: {type(e).__name__}"
        finally:
            _last = time.monotonic()
    return result(seed, url, str(r.url), r.status_code, r.text)


def result(seed, url, final_url, status, html):
    """(findings, checked, note) for one logged-out response."""
    page = facebook.parse_public(html, final_url, status)
    if page["state"] == "refused":
        return [], 0, (f"Facebook refused the logged-out read of {url} (HTTP {status}); open it yourself and add "
                       "what you see with 'Add saved posts'")
    if page["state"] == "login wall":
        return [], 0, f"{url}: {WALL}"
    if page["state"] == "unavailable":
        return [], 0, f"{url}: no public profile (it doesn't exist, or it isn't public)"
    attrs = page["attrs"]
    got = [label for key, label in (("fullname", "name"), ("image", "picture"), ("uid", "numeric ID"),
                                    ("followers", "followers"), ("location", "lives in"), ("works_at", "work"),
                                    ("intro", "Intro"), ("recent_posts", "latest post"))
           if key in attrs]
    note = f"read {url} logged out: {', '.join(got) or 'nothing'}. {WALL}"
    # the URL asked for, as Maigret reports it (facebook.com/<username>), so search.build merges the two
    return [Finding(NAME, seed, "Facebook", url, attrs, body=html)], 1, note
