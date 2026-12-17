"""Threads: a username → its public profile page (threads.com/@<name>), read logged out, free
Apify only within the caps; majors.py keeps its Apify look as the fallback).

The page a logged-out visitor gets carries the profile in its link-preview tags (og:title "Name (@name) • Threads",
og:description "12.8M Followers • 171 Threads • <bio>", og:image) and its latest posts in the page's own embedded
JSON (<script type="application/json"> blocks with thread_items: each post's code, caption text and taken_at). Only that
page: no internal API, no app headers. A name nobody has gets a bare shell with no tags; threads.net sends a logged-out
visitor to a login page, so threads.com is asked.
"""

import datetime
import html
import json
import re

from ..seed import Finding
from ._api import client, tidy
from ._page import RECENT, _pace, handle

NAME = "threads"
KINDS = {"username"}
HEALTH = "https://www.threads.com/"
ROBOTS = "the public profile page, logged out"
# a page request, as a browser makes it (the client's default Accept: application/json gets an empty shell)
PAGE = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9",
        "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none", "Upgrade-Insecure-Requests": "1"}
COUNT = re.compile(r"([\d.,]+)\s*([KMB]?)\s+(Followers?|Threads?)", re.I)


def meta(page: str, prop: str) -> str | None:
    m = re.search(rf'<meta[^>]+property="{prop}"[^>]+content="([^"]*)"', page) or \
        re.search(rf'<meta[^>]+content="([^"]*)"[^>]+property="{prop}"', page)
    return html.unescape(m[1]) if m else None


def number(text: str, suffix: str) -> int:
    n = float(text.replace(",", ""))
    return int(n * {"K": 1e3, "M": 1e6, "B": 1e9}.get(suffix.upper(), 1))


def posts(page: str, h: str) -> list[dict]:
    """The latest posts in the page's embedded JSON, newest first: {url, posted_at, text}."""
    out, seen = [], set()

    def walk(x):
        if isinstance(x, dict):
            p = x.get("post") if isinstance(x.get("post"), dict) else x
            user = (p.get("user") or {}).get("username") if isinstance(p.get("user"), dict) else None
            if p.get("code") and p.get("taken_at") and (user or "").lower() == h.lower() and p["code"] not in seen:
                seen.add(p["code"])
                cap = p.get("caption") if isinstance(p.get("caption"), dict) else {}
                out.append({"url": f"https://www.threads.com/@{h}/post/{p['code']}",
                            "posted_at": datetime.datetime.fromtimestamp(int(p["taken_at"]), datetime.UTC).isoformat(timespec="seconds"),
                            "text": cap.get("text") or ""})
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for block in re.findall(r'<script type="application/json"[^>]*>(.*?)</script>', page, re.S):
        if "thread_items" in block:
            try:
                walk(json.loads(block))
            except ValueError:
                continue
    return sorted(out, key=lambda p: p["posted_at"], reverse=True)


def profile(page: str, h: str) -> dict | None:
    """The profile from a logged-out page, or None when the page names no such account."""
    title = meta(page, "og:title") or ""
    m = re.match(r"\s*(.*?)\s*\(@([\w.]+)\)", title)
    if not m or m[2].lower() != h.lower():
        return None
    desc = meta(page, "og:description") or ""
    counts = {w.lower().rstrip("s"): number(n, s) for n, s, w in COUNT.findall(desc)}
    bio = re.sub(r"^(?:[\d.,]+\s*[KMB]?\s+(?:Followers?|Threads?)\s*•\s*)+", "", desc)
    bio = re.sub(r"\.?\s*See the latest conversations with @[\w.]+\.?$", "", bio).strip(" .•")
    recent = posts(page, h)[:RECENT]
    return {"fullname": m[1] or None, "username": m[2], "bio": bio or None, "image": meta(page, "og:image"),
            "followers": counts.get("follower"), "posts_count": counts.get("thread"),
            "private": bool(re.search(r"\bprivate\b", desc, re.I) and not recent) or None,
            "last_post": recent[0]["posted_at"][:10] if recent else None,
            "recent_posts": [{"url": p["url"], "posted_at": p["posted_at"], "text": p["text"][:280]} for p in recent] or None}


async def search(seed):
    h = handle(seed.value)
    if not h or len(h) > 30:
        return [], 0, f"'{seed.value}' can't be a Threads username"
    async with client(**PAGE) as c:  # every public page links to a login: the page is judged by whether it names the account
        await _pace("www.threads.com")
        r = await c.get(f"https://www.threads.com/@{h}")
    if r.status_code == 429:
        return [], 1, "Threads asked to slow down; that profile was skipped"
    attrs = profile(r.text, h) if r.status_code == 200 else None
    if not attrs:
        return [], 1, f"no public Threads profile for {h} ({ROBOTS})"
    name = attrs.pop("username")
    return [Finding(NAME, seed, "Threads", f"https://www.threads.com/@{name}", tidy(attrs))], 1, f"read threads.com/@{name} ({ROBOTS})"
