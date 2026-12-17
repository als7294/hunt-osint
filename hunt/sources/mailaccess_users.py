"""Username → profiles on the long tail of MailAccess's username catalogue (MIT, github.com/KatrielMoses/MailAccess, data
from release 0.19.3), only the sites that passed Hunt's own test: each found its known account and said no to two made-up
handles, live on the date in mailaccess_users.json, and no other engine in Hunt (Maigret's top sites, WhatsMyName,
Social Analyzer, Sherlock) asks its host. The list was built by `python -m hunt.sources.mailaccess_users measure <file>`
from MailAccess's data/mailaccess_sites.json; MailAccess itself is not installed (sources/mailaccess.py says why).

Pages are judged as Maigret judges them (MailAccess's entries are in Maigret's form): the status code, strings that must
be on a profile page (presenseStrs) or must not be (absenceStrs), a redirect away from the profile, or the entry's own
codes and markers. A site that also "finds" a made-up handle in this search is dropped (maigret.ghost).

Run on its own: python -m hunt.sources.mailaccess_users selftest
"""

import asyncio
import json
import re
import sys
from pathlib import Path

import httpx

from ..seed import Finding
from . import _api
from .maigret import ghost, says_anything, tidy_hits
from .sherlock import WALLS, _Ways

NAME = "mailaccess_users"
PLUG = True  # joins search through sources._plugged() 
KINDS = {"username"}
HEALTH_NOTE = "checks its own sites; nothing single to probe"
DATA = Path(__file__).with_name("mailaccess_users.json")
AT_ONCE, TIMEOUT = 300, 6  # 2,110 sites inside the 25 s a source gets: at 50 and 10 s only ~100 answered (2026-12-05)
KEEP = ("id", "domain", "url", "uri_check", "checkType", "presenseStrs", "absenceStrs", "e_code", "m_code", "e_string",
        "m_string", "regexCheck", "requestMethod", "requestPayload", "headers", "errors", "usernameClaimed")


def sites() -> list[dict]:
    return [s for s in json.loads(DATA.read_text())["sites"] if not _api.off(s["url"])] if DATA.exists() else []


def judge(site: dict, r: httpx.Response) -> str:
    """'found' | 'not found' | 'unknown'."""
    text = r.text
    if r.status_code in WALLS or r.status_code >= 500 or any(e in text for e in (site.get("errors") or {})):
        return "unknown"
    kind = site.get("checkType")
    if kind is None or "e_code" in site:  # the entry's own codes and markers
        if r.status_code == site.get("e_code") and (site.get("e_string") or "") in text:
            return "found"
        if r.status_code == site.get("m_code") and (site.get("m_string") or "") in text:
            return "not found"
        return "unknown" if kind is None else "not found"
    ok = 200 <= r.status_code < 300
    if kind == "status_code" or kind == "response_url":
        return "found" if ok else "not found"
    if kind == "message":
        if any(s in text for s in site.get("absenceStrs") or []):
            return "not found"
        present = site.get("presenseStrs")
        return "found" if ok and (not present or any(s in text for s in present)) else "not found"
    return "unknown"  # a kind Hunt doesn't judge (json)


async def probe(ways, site: dict, handle: str) -> tuple[str, httpx.Response | None]:
    from ..exits import Blocked
    if (rx := site.get("regexCheck")) and not re.search(rx, handle):
        return "illegal", None
    url = site.get("uri_check") or site["url"]
    payload = site.get("requestPayload")
    body = {"content": json.dumps(payload).replace("{username}", handle)} if payload else {}

    async def get(client):
        r = await client.request(site.get("requestMethod") or "GET", url.replace("{username}", handle),
                                 headers=site.get("headers") or {}, follow_redirects=site.get("checkType") != "response_url",
                                 **body)
        if r.status_code == 429:
            raise Blocked(f"{site['domain']}: 429")  # rests this exit for the site
        return r
    try:
        r = await ways(site["domain"], get)
    except Blocked:
        return "unknown", None
    except (httpx.HTTPError, ValueError):
        return "error", None
    return judge(site, r), r


def _client(transport=None, proxy=None):
    return httpx.AsyncClient(timeout=TIMEOUT, transport=transport, proxy=proxy, limits=httpx.Limits(max_connections=AT_ONCE),
                             headers={"User-Agent": _api.UA, "Accept-Language": "en-US,en;q=0.9"})


async def search(seed, transport=None, chosen=None):  # the last two for the selftest
    chosen = chosen if chosen is not None else sites()
    ways, sem = _Ways(transport, _client), asyncio.Semaphore(AT_ONCE)
    try:
        async def check(site):
            async with sem:
                status, r = await probe(ways, site, seed.value)
            if status != "found":
                return status, None
            return status, Finding(NAME, seed, site["domain"], site["url"].replace("{username}", seed.value), {}, body=r.text)

        results = await _api.boxed(map(check, chosen), _api.CHECK_S, ("unknown", None))
        nobody = ghost()

        async def anything(site, result):
            if result[0] != "found":
                return False
            async with sem:
                return (await probe(ways, site, nobody))[0] == "found"

        loose = await _api.boxed(map(anything, chosen, results), _api.GHOST_S, False)
    finally:
        await ways.aclose()
    results = [r for r, yes in zip(results, loose) if not yes]
    counts = {s: sum(1 for st, _ in results if st == s) for s in ("found", "not found", "unknown", "illegal", "error")}
    findings, dropped = tidy_hits([f for _, f in results if f], seed.value)
    return (findings, counts["found"] + counts["not found"],
            f"checked {len(chosen)} long-tail sites from MailAccess (each passed a known-account and made-up-name test): "
            + ", ".join(f"{n} {s}" for s, n in counts.items()) + says_anything(sum(loose)) + dropped)


async def measure(path: str) -> dict:
    """From MailAccess's data/mailaccess_sites.json: the username sites on hosts no other engine asks, each asked for its
    known account and two made-up handles; the ones that pass all three are written to DATA. Returns the counts."""
    import datetime
    from . import sherlock
    data = json.loads(Path(path).read_text())["sites"]
    data = list(data.values()) if isinstance(data, dict) else data
    async with sherlock._client() as c:
        taken = await sherlock._taken(c)
        taken |= {sherlock.host(s["url"]) for s in (await sherlock._data(c)).values()}
    host = lambda s: sherlock.host(s["url"].replace("{username}", "{}"))  # noqa: E731
    pool = [{k: s[k] for k in KEEP if k in s} for s in data if s.get("check_type") == "username-url" and not s.get("disabled")
            and s.get("usernameClaimed") and not s.get("alwaysHit") and not s.get("protection") and host(s) not in taken
            and s.get("checkType") != "json"]
    ways, sem = _Ways(), asyncio.Semaphore(50)

    async def test(site):
        async with sem:
            got = [(await probe(ways, site, h))[0] for h in (site["usernameClaimed"], ghost(), ghost())]
        return got == ["found", "not found", "not found"], got

    try:
        res = await asyncio.gather(*map(test, pool))
    finally:
        await ways.aclose()
    keep = [s for s, (ok, _) in zip(pool, res) if ok]
    why = {"passed": len(keep), "own account not found": sum(g[0] != "found" for _, g in res),
           "says yes to made-up names": sum(g[0] == "found" and "found" in g[1:] for _, g in res),
           "unclear": sum(g[0] == "found" and "found" not in g[1:] and g[1:] != ["not found"] * 2 for _, g in res)}
    DATA.write_text(json.dumps({"from": "MailAccess 0.19.3 data/mailaccess_sites.json (MIT)", "tested": str(datetime.date.today()),
                                "asked": len(pool), "counts": why, "sites": keep}, separators=(",", ":"), ensure_ascii=False))
    return {"asked": len(pool), **why}


def _selftest():
    from ..seed import Seed
    chosen = [
        {"id": "a", "domain": "code.test", "url": "https://code.test/{username}", "checkType": "status_code"},
        {"id": "b", "domain": "msg.test", "url": "https://msg.test/u/{username}", "checkType": "message",
         "presenseStrs": ["Profile of"], "absenceStrs": ["No such user"]},
        {"id": "c", "domain": "own.test", "url": "https://own.test/{username}", "e_code": 200, "e_string": '"taken":true',
         "m_code": 200, "m_string": '"taken":false'},
        {"id": "d", "domain": "yes.test", "url": "https://yes.test/{username}", "checkType": "status_code"},
        {"id": "e", "domain": "gone.test", "url": "https://gone.test/{username}", "checkType": "status_code"},
    ]

    def answer(req):
        real = req.url.path.rsplit("/", 1)[-1] == "dquell"
        h = req.url.host
        if h == "code.test":
            return httpx.Response(200 if real else 404)
        if h == "msg.test":
            return httpx.Response(200, text="Profile of dquell" if real else "No such user")
        if h == "own.test":
            return httpx.Response(200, text='{"taken":%s}' % ("true" if real else "false"))
        if h == "yes.test":
            return httpx.Response(200)  # says yes to anything: the ghost check drops it
        raise httpx.ConnectError("host gone")

    found, checked, note = asyncio.run(search(Seed("username", "dquell"), httpx.MockTransport(answer), chosen))
    assert sorted(f.site for f in found) == ["code.test", "msg.test", "own.test"], (found, note)
    assert checked == 3 and "1 error" in note and "made-up handle" in note, (checked, note)
    print("ok", note)


if __name__ == "__main__":
    if sys.argv[1:2] == ["measure"]:
        print(asyncio.run(measure(sys.argv[2])))
    else:
        _selftest()
