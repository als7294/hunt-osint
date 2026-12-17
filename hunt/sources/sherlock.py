"""Username → profiles on the sites in Sherlock's list (MIT, github.com/sherlock-project/sherlock) that no other engine
in Hunt checks: Blogger, LiveJournal, Grailed, Carrd, Itch.io, Newgrounds, GitBook and others (121 hosts on 2026-12-05,
the project notes).

Not installed (it brings pandas and stem): its data.json is pinned to a commit (PIN), read once and checked against SHA256.
Hunt takes only the entries whose host Maigret's top sites, WhatsMyName and Social Analyzer don't already ask, so each site
is asked once per search, and judges each page by Sherlock's own three rules: the status code ("status_code"), an error
message on the page ("message"), or a redirect away from the profile ("response_url"). A site that says it has a made-up
handle too is dropped (maigret.ghost), and hits are tidied as Maigret's are. One logged-out GET (or the site's own
method) per site.

Run on its own: python -m hunt.sources.sherlock selftest
"""

import asyncio
import hashlib
import json
import os
import re
from urllib.parse import urlsplit

import httpx

from ..case import HOME
from ..seed import Finding
from . import _api, social_analyzer
from .maigret import ghost, says_anything, tidy_hits

NAME = "sherlock"
PLUG = True  # joins search through sources._plugged() 
KINDS = {"username"}
PIN = "8d04b636979db6f0895c16e2526e7e21f0184526"  # master on 2026-12-05
DATA_URL = f"https://raw.githubusercontent.com/sherlock-project/sherlock/{PIN}/sherlock_project/resources/data.json"
SHA256 = "3fdfc6694c5cd99798881215554b09e617c6d5284a6219fae309882566a9fb30"
CACHE = HOME / "cache" / f"sherlock-sites-{PIN[:12]}.json"
HEALTH = DATA_URL
WALLS = (403, 429, 503)  # a block or a check page says nothing about the handle


async def _data(client) -> dict:
    if not CACHE.exists():
        r = await client.get(DATA_URL)
        r.raise_for_status()
        if hashlib.sha256(r.content).hexdigest() != SHA256:
            raise ValueError("Sherlock's site list doesn't match the pinned checksum; not using it")
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_bytes(r.content)
    data = json.loads(CACHE.read_text())
    data.pop("$schema", None)
    return data


def host(url: str) -> str:
    return social_analyzer.key(url.replace("{}", "x")).split("/")[0]


def sites(data: dict, taken_hosts: set[str]) -> dict:
    """{name: entry} for the sites Hunt asks: not on another engine's host, not switched off (HUNT_SKIP)."""
    return {n: s for n, s in data.items() if host(s["url"]) not in taken_hosts and not _api.off(s["url"])}


def judge(site: dict, r: httpx.Response) -> str:
    """'found' | 'not found' | 'unknown', by the entry's errorType, as Sherlock decides it."""
    if r.status_code in WALLS or r.status_code >= 500:
        return "unknown"
    kind = site["errorType"]
    kinds = [kind] if isinstance(kind, str) else kind
    ok = 200 <= r.status_code < 300
    if "status_code" in kinds:
        codes = site.get("errorCode")
        codes = [codes] if isinstance(codes, int) else codes or []
        if r.status_code in codes or not ok:
            return "not found"
    if "message" in kinds:
        msgs = site.get("errorMsg")
        msgs = [msgs] if isinstance(msgs, str) else msgs or []
        if any(m in r.text for m in msgs):
            return "not found"
    if "response_url" in kinds and not ok:  # asked without following redirects: a redirect means no profile
        return "not found"
    return "found"


async def probe(ways, site: dict, handle: str) -> tuple[str, httpx.Response | None]:
    if (rx := site.get("regexCheck")) and not re.search(rx, handle):
        return "illegal", None  # a handle this site can't have
    url = (site.get("urlProbe") or site["url"]).replace("{}", handle)
    payload = site.get("request_payload")
    body = {"content": json.dumps(payload).replace("{}", handle)} if payload else {}
    from ..exits import Blocked

    async def get(client):
        r = await client.request(site.get("request_method", "GET"), url, headers=site.get("headers") or {},
                                 follow_redirects="response_url" not in site["errorType"], **body)
        if r.status_code == 429:
            raise Blocked(f"{host(url)}: 429")  # rests this exit for the site
        return r
    try:
        r = await ways(host(site["url"]), get)
    except Blocked:
        return "unknown", None
    except (httpx.HTTPError, ValueError):  # caught here: exits would take a dead site for a dead way out
        return "error", None
    return judge(site, r), r


def _client(transport=None, proxy=None):
    return httpx.AsyncClient(timeout=10, transport=transport, proxy=None if transport else proxy,
                             headers={"User-Agent": _api.UA, "Accept-Language": "en-US,en;q=0.9"})


class _Ways:
    """Every request through exits.arun, the shared per-site, per-exit budget, with one client per way out."""

    def __init__(self, transport=None, make=None):
        self.transport, self.clients, self.make = transport, {}, make or _client  # make(transport, proxy): a source's own client

    async def __call__(self, site: str, fn):
        from .. import exits

        async def go(e):
            if e.proxy not in self.clients:
                self.clients[e.proxy] = self.make(self.transport, e.proxy)
            try:
                return await fn(self.clients[e.proxy])
            except httpx.HTTPError as err:
                if e.proxy and exits.is_dead(err):
                    raise  # the proxy itself: that way out rests and the next one is tried
                return err  # the site's own failure (its host gone, a timeout): never taken for the line being dead
        got = await exits.arun(site, go)
        if isinstance(got, Exception):
            raise got
        return got

    async def aclose(self):
        for c in self.clients.values():
            await c.aclose()


async def _taken(client) -> set[str]:
    """The hosts Maigret's top sites, WhatsMyName and Social Analyzer already ask (social_analyzer.search's own rule)."""
    from . import maigret, wmn
    taken = {social_analyzer.key(maigret._url(s, s.url)) for s in maigret.sites().values() if s.url}
    taken |= {social_analyzer.key(u) for s in await wmn._sites(client)
              for u in (s["uri_check"], s.get("uri_pretty") or s["uri_check"])}
    sa = await social_analyzer._data(client)
    taken |= {social_analyzer.key(s["url"]) for s in social_analyzer.sites(sa, taken)[0]}
    return {k.split("/")[0] for k in taken}


async def search(seed, transport=None, taken=None, data=None):  # the last three for the selftest
    async with _client(transport, os.environ.get("HUNT_PROXY")) as client:  # GitHub and the engines' lists only
        data = data or await _data(client)
        chosen = sites(data, taken if taken is not None else await _taken(client))
    ways = _Ways(transport)
    try:
        sem = asyncio.Semaphore(50)

        async def check(site):
            async with sem:
                status, r = await probe(ways, site, seed.value)
            if status != "found":
                return status, None
            url = site["url"].replace("{}", seed.value)
            return status, Finding(NAME, seed, host(site["url"]), url, _api.tidy({"nsfw": site.get("isNSFW")}), body=r.text)

        results = await _api.boxed(map(check, chosen.values()), _api.CHECK_S, ("unknown", None))
        nobody = ghost()

        async def anything(site, result):
            if result[0] != "found":
                return False
            async with sem:
                return (await probe(ways, site, nobody))[0] == "found"

        loose = await _api.boxed(map(anything, chosen.values(), results), _api.GHOST_S, False)  # unanswered: the hit stays
    finally:
        await ways.aclose()
    results = [r for r, yes in zip(results, loose) if not yes]
    counts = {s: sum(1 for st, _ in results if st == s) for s in ("found", "not found", "unknown", "illegal", "error")}
    findings, dropped = tidy_hits([f for _, f in results if f], seed.value)
    return (findings, counts["found"] + counts["not found"],
            f"checked {len(chosen)} of Sherlock's {len(data)} sites (the rest are checked by Maigret, WhatsMyName or "
            f"Social Analyzer): " + ", ".join(f"{n} {s}" for s, n in counts.items()) + says_anything(sum(loose)) + dropped)


def _selftest():
    from ..seed import Seed
    data = {
        "Gone": {"url": "https://gone.test/{}", "urlMain": "https://gone.test/", "errorType": "status_code", "username_claimed": "a"},
        "ByCode": {"url": "https://code.test/{}", "urlMain": "https://code.test/", "errorType": "status_code", "username_claimed": "a"},
        "ByMsg": {"url": "https://msg.test/u/{}", "urlMain": "https://msg.test/", "errorType": "message",
                  "errorMsg": ["No such user"], "username_claimed": "a"},
        "ByRedirect": {"url": "https://redir.test/{}", "urlMain": "https://redir.test/", "errorType": "response_url",
                       "username_claimed": "a"},
        "Yes": {"url": "https://yes.test/{}", "urlMain": "https://yes.test/", "errorType": "status_code", "username_claimed": "a"},
        "Picky": {"url": "https://picky.test/{}", "urlMain": "https://picky.test/", "errorType": "status_code",
                  "regexCheck": "^[0-9]+$", "username_claimed": "1"},
        "Limited": {"url": "https://limit.test/{}", "urlMain": "https://limit.test/", "errorType": "status_code", "username_claimed": "a"},
        "Taken": {"url": "https://maigret.test/{}", "urlMain": "https://maigret.test/", "errorType": "status_code", "username_claimed": "a"},
    }

    def answer(req):
        who = req.url.path.rsplit("/", 1)[-1]
        real = who == "dquell"
        if req.url.host == "code.test":
            return httpx.Response(200 if real else 404)
        if req.url.host == "msg.test":
            return httpx.Response(200, text="Profile of dquell" if real else "No such user")
        if req.url.host == "redir.test":
            return httpx.Response(200) if real else httpx.Response(302, headers={"location": "https://redir.test/"})
        if req.url.host == "gone.test":  # its host is gone: that site errors, the line stays up for the rest
            raise httpx.ConnectError("nodename nor servname provided")
        if req.url.host == "limit.test":
            return httpx.Response(429)  # a rate limit: no verdict
        if req.url.host == "yes.test":
            return httpx.Response(200)  # says yes to anything: the ghost check drops it
        raise AssertionError(f"asked {req.url}")  # Picky (illegal handle) and Taken (another engine's host) are never asked

    found, checked, note = asyncio.run(search(Seed("username", "dquell"), httpx.MockTransport(answer), {"maigret.test"}, data))
    assert sorted(f.site for f in found) == ["code.test", "msg.test", "redir.test"], (found, note)
    assert checked == 3 and "1 illegal" in note and "1 unknown" in note and "1 error" in note and "made-up handle" in note, (checked, note)
    print("ok", note)


if __name__ == "__main__":
    _selftest()
