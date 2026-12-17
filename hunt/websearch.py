"""Free web search: one helper every part of Hunt uses for `site:` and plain queries, in place of Apify's Google actor.

    hits = await websearch.search(['"Jane Doe" "Tampa" site:instagram.com', ...])
    # {query: [{"title", "url", "snippet"}]}

Built on ddgs (MIT, github.com/deedy5/ddgs), which asks several engines (Bing, Brave, DuckDuckGo, Google, Mojeek, Yahoo)
and falls back between them on its own. Every query of a search runs at once (PARALLEL at a time), each answer is cached
on disk for CACHE_DAYS so a repeat costs nothing, and an engine that blocks or finds nothing gives an empty list, never an
error. No key, no account, nothing logged in.
"""

import asyncio
import hashlib
import json
import os
import re
import threading
import time

from .case import HOME

CACHE = HOME / "cache" / "websearch"
CACHE_DAYS = 3
PARALLEL = 8  # queries in flight at once
RESULTS = 10  # results asked per query


def _cached(q: str) -> list | None:
    f = CACHE / f"{hashlib.sha256(q.encode()).hexdigest()}.json"
    try:
        hits = json.loads(f.read_text()) if f.exists() else None
    except ValueError:
        return None
    # an empty answer may only have been a block: it counts for an hour, real answers for CACHE_DAYS
    return hits if hits is not None and time.time() - f.stat().st_mtime < (CACHE_DAYS * 86400 if hits else 3600) else None


def _store(q: str, hits: list):
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / f"{hashlib.sha256(q.encode()).hexdigest()}.json").write_text(json.dumps(hits))


SEARXNG = os.environ.get("HUNT_SEARXNG", "http://127.0.0.1:8888")  # Hunt's own SearXNG on the PC (scripts/searxng_hunt.py)
SITE_ENGINES = "google cse,yahoo,yandex"  # the engines that honour site: (Bing ignores it); research 8766ef7: 533 results, 4 of 8


def _searxng(q: str, results: int) -> list[dict]:
    """One query through Hunt's own SearXNG (research, 2026-12-05: 341 results and his own pages in 3 of 8 name + town
    queries, against ddgs' 21 and 0); [] when it isn't running (the Mac) or finds nothing. No exits budget: localhost,
    and SearXNG suspends a rate-limited engine itself. Its first page is the ranked merge of 6 engines (Google CSE alone gives 20): 6 pages' worth kept."""
    import httpx
    site = re.search(r"site:(\S+)", q)
    params = {"q": q, "format": "json", "language": "en-US"} | ({"engines": SITE_ENGINES} if site else {})
    try:
        r = httpx.get(f"{SEARXNG}/search", params=params, timeout=20)
        rows = r.json().get("results", []) if r.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return []
    rows = [x for x in rows if x.get("url") and (not site or site.group(1) in x["url"])]  # only that site's, as asked
    return [{"title": x.get("title") or "", "url": x["url"], "snippet": x.get("content") or ""} for x in rows][:results * 6]


ENGINES = ("yahoo", "brave", "duckduckgo", "mojeek", "startpage")  # ddgs 9.16 backends; no Bing or Google any more
QUIET_S = 600  # an engine that gave nothing on an exit isn't asked there again for this long
_wins: dict[tuple[str, str], int] = {}  # (exit, engine) -> answers given: the winners are asked first on that exit
_quiet: dict[tuple[str, str], float] = {}  # (exit, engine) -> when it last gave nothing
_lock = threading.Lock()


def _ask(q: str, results: int, ddgs=None) -> list[dict]:
    """One query through ddgs, as [{title, url, snippet}]; [] only when no engine on any exit answers. Live 12-05 (research,
    the PC's three exits): every engine said "No results found" on direct and vps1, yahoo on vps2 answered; backend
    "auto" on one exit had returned [] for most queries. So each engine is asked by name, the ones that answered first,
    exit after exit (each paced by hunt/exits.py); a rate limit rests that exit for web search; an engine that gave
    nothing on an exit is left alone there for QUIET_S, so a query nobody answers costs one pass, not one every time."""
    from . import exits
    if ddgs is None and os.environ.get("HUNT_OFFLINE") == "1":  # the offline checks (scripts/check.sh): no network at all
        return []
    if ddgs is None and (hits := _searxng(q, results)):  # Hunt's own SearXNG first; ddgs when it is down or empty
        return hits
    if ddgs is None:
        from ddgs import DDGS as ddgs
    from ddgs.exceptions import RatelimitException
    tried = []
    while True:
        try:
            e = exits.pick("websearch", skip=tried)
        except Exception:  # every exit tried or resting: an empty answer here
            return []
        tried.append(e)
        now = time.time()
        with _lock:
            order = sorted((g for g in ENGINES if now - _quiet.get((e.name, g), 0) > QUIET_S),
                           key=lambda g: -_wins.get((e.name, g), 0))
        for g in order:
            try:
                rows = ddgs(proxy=e.proxy, timeout=10).text(q, max_results=results, backend=g)
            except RatelimitException:
                e.rest("websearch", why=f"{g}: rate limit")
                break
            except Exception:  # "No results found" (often a block), a timeout or a broken engine: the next engine
                rows = []
            if rows := [{"title": r.get("title") or "", "url": r.get("href") or "", "snippet": r.get("body") or ""}
                        for r in rows or [] if r.get("href")]:
                with _lock:
                    _wins[(e.name, g)] = _wins.get((e.name, g), 0) + 1
                return rows
            with _lock:
                _quiet[(e.name, g)] = time.time()


async def search(queries: list[str], results: int = RESULTS) -> dict[str, list[dict]]:
    """{query: [{title, url, snippet}]} for every query, all at once; cached answers first."""
    out, todo = {}, []
    for q in dict.fromkeys(queries):
        if (hit := _cached(q)) is not None:
            out[q] = hit
        else:
            todo.append(q)
    sem = asyncio.Semaphore(PARALLEL)

    async def one(q):
        async with sem:
            hits = await asyncio.to_thread(_ask, q, results)
        _store(q, hits)  # an empty answer is cached too: asking again within the window gives the same
        out[q] = hits
    await asyncio.gather(*map(one, todo))
    return out


def as_google(answers: dict[str, list[dict]]) -> list[dict]:
    """The answers in the shape Apify's Google actor gave (sidedoor.google_findings reads it):
    [{searchQuery: {term}, organicResults: [{title, url, description}]}]."""
    return [{"searchQuery": {"term": q}, "organicResults": [{"title": h["title"], "url": h["url"], "description": h["snippet"]}
                                                          for h in hits]} for q, hits in answers.items()]
