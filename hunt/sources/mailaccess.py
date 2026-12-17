"""Email → sites it's registered on, from MailAccess's email-existence catalogue (MIT, github.com/KatrielMoses/MailAccess),
for the sites neither user-scanner nor holehe checks: Bodybuilding.com, X, archive.org and others .

Not installed: MailAccess is a whole server (Postgres, FastAPI) and pulls in curl_cffi, which makes public.impersonation()
refuse yt-dlp. Instead the entries below are copied from its data/mailaccess_sites.json at release AUDITED, and each was
read and judged silent: an availability lookup, or a sign-up validator that cannot create an account (blank password).
Never run, and never copied: its login-differential checks (failed-login alerts), every reset or recovery flow, sign-ups
that send a working password (Discord, Flickr, Letterboxd, HackerOne...), "start sign-up" or "verify" steps that may mail
the address, XDA's (it adds subscribe=true), and the sites user-scanner or holehe already ask. Dead when tried on
2026-12-05 and left out: Strava and RocketReach (the endpoint answers 404), Docker (404), Nike (its host is gone), Nimble
(a Cloudflare check), Domino's France (timed out).
A hit names only the site (its homepage): attrs["kind"] = "registration", as user_scanner.py.

Run on its own: python -m hunt.sources.mailaccess selftest
"""

import asyncio
import json
import re
import time

import httpx

from ..seed import Finding
from . import _api

NAME = "mailaccess"
PLUG = True  # joins search through sources._plugged() 
KINDS = {"email"}
HEALTH_NOTE = "checks its own sites; nothing single to probe"
AUDITED = "0.19.3"  # the MailAccess release these entries were copied from and read at

_CSRF = {"extract_csrf": "meta[name='csrf-token']"}
# domain: (method, url, payload, form?, headers, pre-check, (exists code, exists text), (absent code, absent text))
SITES = {
    "bodybuilding.com": ("HEAD", "https://api.bodybuilding.com/profile/email/{email}", None, False, {}, None,
                         (200, ""), (404, "")),  # profile lookup
    "x.com": ("GET", "https://api.x.com/i/users/email_available.json?email={email}", None, False,
              {"x-twitter-active-user": "yes", "x-twitter-client-language": "en", "origin": "https://x.com"}, None,
              (200, '"taken":true'), (200, '"taken":false')),  # availability lookup
    "rambler.ru": ("POST", "https://id.rambler.ru/jsonrpc",
                   {"method": "Rambler::Id::get_email_account_info", "params": [{"email": "{email}"}], "rpc": "2.0"}, False,
                   {"Content-Type": "application/json"}, None, (200, '"exists":1'), (200, '"exists":0')),  # account info
    "lovenudgeapp.com": ("GET", "https://api.lovenudgeapp.com/api/register/check?email={email}&time_zone=UTC&app_version=5.2.10",
                         None, False, {}, None, (200, '"data":true'), (200, '"data":false')),  # register/check lookup
    "meetyouintl.com": ("GET", "https://ad.meetyouintl.com/v2/email_check?email={email}&v=5.0.1&platform=android", None, False,
                        {"Host": "users.meetyouintl.com", "country": "US", "platform": "android", "version": "5.0.1",
                         "lang": "en-US"}, None, (200, "11001130"), (200, '"code":0')),  # email_check lookup
    "period-tracker.com": ("POST", "https://data.period-tracker.com/databackup/data.php?action=checkAccount",
                           {"email": "{email}", "app_type": "calendar", "app_platform": "android", "data_version": "33",
                            "app_version": "12.7.6"}, True, {}, None,
                           (200, '"status":"Success"'), (200, '"status":"NoAccount"')),  # checkAccount lookup
    "archive.org": ("POST", "https://archive.org/account/signup",
                    {"input_name": "username", "input_value": "{email}", "input_validator": "true"}, True,
                    {"Origin": "https://archive.org"}, None, (200, "is already taken"), (200, "")),  # field validator only
    "teamtreehouse.com": ("POST", "https://teamtreehouse.com/account/email_address", {"email": "{email}"}, True,
                          {"X-Requested-With": "XMLHttpRequest", "X-CSRF-Token": "{csrf_token}"},
                          {"url": "https://teamtreehouse.com/subscribe/new?trial=yes", **_CSRF},
                          (200, "that email address is taken"), (200, '"success":true')),  # field validator
    "buyhautesauce.com": ("POST", "https://www.buyhautesauce.com/api/2024-04/graphql.json",
                          {"operationName": "customerCreate",
                           "query": "mutation customerCreate($input: CustomerCreateInput!) { customerCreate(input: $input) "
                                    "{ customer { id email } customerUserErrors { field message code } } }",
                           "variables": {"input": {"acceptsMarketing": False, "email": "{email}", "password": "",
                                                   "firstName": "Lost", "lastName": "Knight"}}}, False,
                          {"Content-Type": "application/json",
                           "x-shopify-storefront-access-token": "0000000000000000000000000000dead"}, None,
                          (200, "already been taken"), (200, '"code":"BLANK"')),  # sign-up with blank password
    "autobizline.com": ("POST", "https://autobizline.com/secondline/user/has_user/",
                        {"api_token": "S(FNMSLDFKSD)FLKSlsdflkladf09asdfsafdasdf90123iksf=!@*#", "from_channel": "android",
                         "device_id": "0" * 32, "user_number": "{email}"}, True, {"User-Agent": "okhttp/4.10.0"}, None,
                        (200, '"has_user":"yes"'), (200, '"has_user":"no"')),  # has_user lookup
}


def _fill(value, subs: dict):
    if isinstance(value, str):
        for k, v in subs.items():
            value = value.replace("{" + k + "}", v)
        return value
    if isinstance(value, dict):
        return {k: _fill(v, subs) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, subs) for v in value]
    return value


def verdict(code: int, text: str, yes: tuple, no: tuple) -> str:
    """'found' | 'not found' | 'unknown', as MailAccess judges: the status code (when given) and the marker text both match."""
    flat = re.sub(r"\s", "", text)  # '"has_user": "yes"' still matches '"has_user":"yes"'
    if code == yes[0] and re.sub(r"\s", "", yes[1]) in flat:
        return "found"
    if code == no[0] and re.sub(r"\s", "", no[1]) in flat:
        return "not found"
    return "unknown"


async def check(client, email: str, site: tuple) -> str:
    method, url, payload, form, headers, pre, yes, no = site
    subs = {"email": email, "csrf_token": ""}
    if pre:  # a page that sets the cookies and token the check needs
        page = await client.get(pre["url"])
        rx = pre.get("extract_regex") or (r'<meta[^>]+name="csrf-token"[^>]+content="([^"]+)"' if pre.get("extract_csrf") else None)
        if rx and (m := re.search(rx, page.text)):
            subs["csrf_token"] = m.group(1)
    body = _fill(payload, subs)
    kw = {"data": body} if form else {"content": json.dumps(body)} if body is not None else {}
    r = await client.request(method, _fill(url, subs), headers=_fill(headers, subs), **kw)
    if r.status_code == 429:
        from ..exits import Blocked
        raise Blocked(f"{r.url.host}: 429")  # rests this exit for the site
    return verdict(r.status_code, r.text, yes, no)


def _client(transport=None, proxy=None):
    return httpx.AsyncClient(timeout=10, follow_redirects=True, transport=transport, proxy=None if transport else proxy,
                             headers={"User-Agent": _api.UA, "Accept-Language": "en-US,en;q=0.9"})


class _Ways:
    """Every request through exits.arun, the shared per-site, per-exit budget, with one client per way out."""

    def __init__(self, transport=None):
        self.transport, self.clients = transport, {}

    async def __call__(self, site: str, fn):
        from .. import exits

        async def go(e):
            if e.proxy not in self.clients:
                self.clients[e.proxy] = _client(self.transport, e.proxy)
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


async def search(seed, transport=None):
    sites = {d: s for d, s in SITES.items() if not _api.off(d)}  # HUNT_SKIP switches a site off
    from ..exits import Blocked
    ways = _Ways(transport)

    async def one(domain, site):
        try:
            return await ways(domain, lambda c: check(c, seed.value, site))
        except Blocked:
            return "unknown"
        except (httpx.HTTPError, ValueError):  # caught here: exits would take a dead site for a dead way out
            return "error"
    try:
        results = await _api.boxed(map(one, sites, sites.values()), _api.CHECK_S, "unknown")
    finally:
        await ways.aclose()
    found = [Finding(NAME, seed, d, f"https://{d}/", {"kind": "registration"})
             for d, r in zip(sites, results) if r == "found"]
    counts = {k: results.count(k) for k in ("found", "not found", "unknown", "error")}
    return found, counts["found"] + counts["not found"], (
        f"checked {len(sites)} sites from MailAccess {AUDITED} (only lookups read and judged silent): "
        + ", ".join(f"{n} {k}" for k, n in counts.items()))


def _selftest():
    from ..seed import Seed
    def answer(req):
        host = req.url.host
        if req.url.path == "/subscribe/new":  # the pre-check page that carries the token
            return httpx.Response(200, text='<meta name="csrf-token" content="tok1">')
        if host == "teamtreehouse.com":  # a form body, and the token from the pre-check
            assert req.headers["X-CSRF-Token"] == "tok1" and req.content == b"email=a%40example.test", req.content
            return httpx.Response(200, text="Sorry, that email address is taken")
        if host == "id.rambler.ru":  # a JSON body: absent
            assert json.loads(req.content)["params"] == [{"email": "a@example.test"}]
            return httpx.Response(200, text='{"result": {"exists": 0}}')
        if host == "api.x.com":  # spaces in the answer still match the marker
            return httpx.Response(200, text='{"valid": false, "taken": true}')
        if host == "api.bodybuilding.com":
            return httpx.Response(200)
        if host == "archive.org":  # a rate limit: no verdict, and that way out rests for the site
            return httpx.Response(429)
        return httpx.Response(500)

    found, checked, note = asyncio.run(search(Seed("email", "a@example.test"), httpx.MockTransport(answer)))
    assert sorted(f.site for f in found) == ["bodybuilding.com", "teamtreehouse.com", "x.com"], found
    assert all(f.attrs["kind"] == "registration" and f.url == f"https://{f.site}/" for f in found) and checked == 4, (checked, note)
    assert verdict(200, "true", (200, "false"), (200, "true")) == "not found" and verdict(403, "", (200, ""), (404, "")) == "unknown"
    from .. import exits
    assert all(e.rest_until.get("archive.org", 0) > time.monotonic() for e in exits.exits()), "a 429 rests the way out"
    print("ok", note)


if __name__ == "__main__":
    _selftest()
