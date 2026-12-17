"""Username → mail addresses with that name at the big US providers: AOL, Yahoo, Outlook/Hotmail/Live/MSN and Proton.
The checks are mailcat's (Apache-2.0, github.com/sharsil/mailcat, commit 7f61a59, 2026-09-05), rewritten for httpx and
Hunt's exits. Each address is a lead, not a finding about the person: someone has a mailbox with that name. The address
goes in attrs["email"], so pivot.py offers it as an email to search.

Each check only asks whether a name is taken, and nothing is sent to the mailbox: AOL's and Yahoo's sign-up name validator
(fresh tokens from their sign-up page; no account is made, the form is never submitted), Microsoft's GetCredentialType
(what its sign-in page asks before a password), and Proton's "is this name free" with an anonymous session. Not used from
mailcat: iCloud (Apple's password-recovery page), Gmail and the others that talk to the mail server directly (SMTP RCPT;
home lines block port 25 and Hunt already guesses Gmail addresses), and the Tor-only providers.

Run on its own: python -m hunt.sources.mailcat selftest
"""

import asyncio
import json
import re

import httpx

from ..seed import Finding
from . import _api
from .sherlock import _Ways

NAME = "mailcat"
PLUG = True  # joins search through sources._plugged() 
KINDS = {"username"}
HEALTH_NOTE = "checks its own providers; nothing single to probe"
MSA = ("outlook.com", "hotmail.com", "live.com", "msn.com")
MSA_EXISTS = {0, 5, 6}  # GetCredentialType's IfExistsResult for a registered address (1 is free, 4 invalid)
_INPUT, _ATTR = re.compile(r"<input\b[^>]*>"), re.compile(r'\b(name|value)="([^"]*)"')


async def oath(c, handle: str, host: str, domain: str) -> list[str]:
    """AOL and Yahoo share one sign-up form: its userId validator says IDENTIFIER_EXISTS when the name is held."""
    page = await c.get(f"https://{host}/account/create", follow_redirects=True)
    tokens = {a.get("name"): a.get("value") for t in _INPUT.findall(page.text) if (a := dict(_ATTR.findall(t)))}
    if not all(tokens.get(k) for k in ("crumb", "acrumb", "sessionIndex")):
        raise ValueError(f"{host}: no sign-up tokens on the page")  # no answer, never "not taken"
    r = await c.post(f"https://{host}/account/create/validate?validateField=userId",
                     headers={"Origin": f"https://{host}", "Referer": f"https://{host}/account/create",
                              "X-Requested-With": "XMLHttpRequest"},
                     data={"sessionIndex": tokens["sessionIndex"], "acrumb": tokens["acrumb"], "crumb": tokens["crumb"],
                           "specId": "yidregsimplified", "context": "REGISTRATION", "attrSetIndex": "0",
                           "tos0": "oath_freereg|en|en-US", "lastName": "r", "yidDomain": domain, "userId": handle})
    if r.status_code != 200:
        raise ValueError(f"{host}: {r.status_code}")
    err = r.json().get("fields", {}).get("userId", {}).get("error") or {}
    return [f"{handle}@{domain}"] if err.get("id") in ("IDENTIFIER_EXISTS", "IDENTIFIER_NOT_AVAILABLE") else []


async def microsoft(c, handle: str) -> list[str]:
    out = []
    for domain in MSA:
        r = await c.post("https://login.microsoftonline.com/common/GetCredentialType",
                         headers={"Content-Type": "application/json", "Origin": "https://login.microsoftonline.com"},
                         content=json.dumps({"Username": f"{handle}@{domain}", "isOtherIdpSupported": "true"}))
        body = r.json() if r.status_code == 200 else {}
        if body.get("ThrottleStatus", 0) == 0 and body.get("IfExistsResult") in MSA_EXISTS:
            out.append(f"{handle}@{domain}")
    return out


async def proton(c, handle: str) -> list[str]:
    v = (await c.get("https://account.proton.me/assets/version.json")).json()["version"]  # an old one is refused (5003)
    head = {"Accept": "application/vnd.protonmail.v1+json", "x-pm-appversion": f"web-account@{v}"}
    s = await c.post("https://account.proton.me/api/auth/v4/sessions", headers=head, json={}, timeout=20)
    if s.status_code != 200:
        return []
    tok = s.json()
    r = await c.get(f"https://account.proton.me/api/users/available?Name={handle}", timeout=20,
                    headers={**head, "Authorization": f"Bearer {tok['AccessToken']}", "x-pm-uid": tok["UID"]})
    return [f"{handle}@proton.me"] if r.status_code == 409 and r.json().get("Error") == "Username already used" else []


CHECKS = {"aol.com": lambda c, h: oath(c, h, "login.aol.com", "aol.com"),
          "yahoo.com": lambda c, h: oath(c, h, "login.yahoo.com", "yahoo.com"),
          "outlook.com": microsoft, "proton.me": proton}


async def search(seed, transport=None):
    from ..exits import Blocked
    handle = seed.value.lstrip("@").lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,30}", handle):
        return [], 0, "not a name a mail provider allows"
    ways = _Ways(transport)

    async def one(site, check):
        try:
            return await ways(site, lambda c: check(c, handle))
        except (Blocked, httpx.HTTPError, ValueError, KeyError):
            return None
    try:
        got = await _api.boxed([one(s, f) for s, f in CHECKS.items() if not _api.off(s)], _api.CHECK_S, None)
    finally:
        await ways.aclose()
    found = [Finding(NAME, seed, addr.split("@")[1], f"https://{site}/", {"kind": "registration", "email": addr})
             for site, addrs in zip(CHECKS, got) if addrs for addr in addrs]
    answered = sum(g is not None for g in got)
    return found, answered, (f"asked {len(got)} mail providers whether '{handle}' is taken (AOL, Yahoo, Microsoft, Proton): "
                             f"{len(found)} addresses exist, {len(got) - answered} providers didn't answer")


def _selftest():
    from ..seed import Seed

    def answer(req):
        h, p = req.url.host, req.url.path
        if p == "/account/create" and req.method == "GET":
            return httpx.Response(200, text='<input name="crumb" value="c"><input name="acrumb" value="a">'
                                            '<input type="hidden" name="sessionIndex" value="s">')
        if h == "login.aol.com":
            assert b"userId=dquell" in req.content and b"crumb=c" in req.content, req.content
            return httpx.Response(200, json={"fields": {"userId": {"error": {"id": "IDENTIFIER_EXISTS"}}}})
        if h == "login.yahoo.com":
            return httpx.Response(200, json={"fields": {"userId": {"error": {"id": "RESERVED_WORD_PRESENT"}}}})
        if h == "login.microsoftonline.com":
            hot = json.loads(req.content)["Username"] == "dquell@hotmail.com"
            return httpx.Response(200, json={"IfExistsResult": 0 if hot else 1, "ThrottleStatus": 0})
        if p == "/assets/version.json":
            return httpx.Response(200, json={"version": "5.0.450.1"})
        if p == "/api/auth/v4/sessions":
            assert req.headers["x-pm-appversion"] == "web-account@5.0.450.1"
            return httpx.Response(200, json={"AccessToken": "t", "UID": "u"})
        return httpx.Response(409, json={"Error": "Username already used"})

    found, answered, note = asyncio.run(search(Seed("username", "dquell"), httpx.MockTransport(answer)))
    assert sorted(f.attrs["email"] for f in found) == ["dquell@aol.com", "dquell@hotmail.com", "dquell@proton.me"], found
    assert answered == 4 and "3 addresses exist" in note, (answered, note)
    assert asyncio.run(search(Seed("username", "a b")))[1] == 0  # never asked
    print("ok", note)


if __name__ == "__main__":
    _selftest()
