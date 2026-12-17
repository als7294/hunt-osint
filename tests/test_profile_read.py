"""insite.profile tells a page it couldn't read from an account that isn't there (scorecard, 2026-12-04: a blank TikTok
read scored @vellmedia 0.35 instead of 1.00). A blank TikTok page or an Instagram block tries the next exit, the office
line included, then answers {read: "blocked"}; never a blank profile. Offline: fake pages, fake exits."""
import asyncio
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-profile-read-")

import httpx  # noqa: E402

from hunt import exits, igfree, insite  # noqa: E402

USER = ('<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">{"__DEFAULT_SCOPE__": {"webapp.user-detail": '
        '{"statusCode": 0, "userInfo": {"user": {"uniqueId": "vellmedia", "nickname": "Dorian Vell", "signature": "Orlando"}, '
        '"stats": {"followerCount": 120}}}}}</script>')
BLANK = '<html><body><div id="app"></div></body></html>'  # what a soft-blocked exit got: no page data, no CAPTCHA words
GONE = ('<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">{"__DEFAULT_SCOPE__": '
        '{"webapp.user-detail": {"statusCode": 10221}}}</script>')
pages: dict = {}  # exit proxy (None = the office line) -> the page TikTok gives it
asked: list = []


class FakeClient:
    def __init__(self, proxy=None, **kw):
        self.proxy = proxy

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url):
        asked.append(self.proxy)
        return httpx.Response(200, text=pages[self.proxy], request=httpx.Request("GET", url))


real_client, saved = httpx.AsyncClient, exits._exits[:]
httpx.AsyncClient = FakeClient
try:
    exits._exits[:] = [exits.Exit(0, None), exits.Exit(1, "socks5h://127.0.0.1:1083", "vps1")]
    exits._exits[0].last["tiktok"] = 1e12  # the VPS is asked first

    # a blank page through the VPS: the office line is tried and its read wins
    pages.update({"socks5h://127.0.0.1:1083": BLANK, None: USER})
    got = asyncio.run(insite.profile("https://www.tiktok.com/@vellmedia"))
    assert got["fullname"] == "Dorian Vell" and "read" not in got and asked == ["socks5h://127.0.0.1:1083", None], (got, asked)
    assert exits._exits[1].free_at("tiktok") == float("inf"), "the exit that gave a blank page rests"

    # blank on every exit: an explicit "blocked", never a blank profile
    for e in exits._exits:
        e.rest_until.clear()
    pages[None] = BLANK
    got = asyncio.run(insite.profile("https://www.tiktok.com/@vellmedia"))
    assert got["read"] == "blocked" and got["handle"] == "vellmedia" and "fullname" not in got and "TikTok" in got["how"], got

    # TikTok's own "no such account": None, not unread
    for e in exits._exits:
        e.rest_until.clear()
    pages.update({None: GONE, "socks5h://127.0.0.1:1083": GONE})
    assert asyncio.run(insite.profile("https://www.tiktok.com/@nobody_here_123")) is None
    # a timeout or tunnel blip on one way out: the next one reads (case 1 scored @vellmedia blank on a passing error)
    for e in exits._exits:  # a fresh history: an exit blocked earlier in this file ranks behind the office line
        e.rest_until.clear(), e.blocked.clear(), e.ok.clear()
    pages.update({"socks5h://127.0.0.1:1083": "TIMEOUT", None: USER})
    asked.clear()
    exits._exits[0].last["tiktok"], exits._exits[1].last["tiktok"] = 1e12, 0.0  # the VPS first
    real_get = FakeClient.get

    async def flaky_get(self, url):
        asked.append(self.proxy)
        if pages[self.proxy] == "TIMEOUT":
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, text=pages[self.proxy], request=httpx.Request("GET", url))
    FakeClient.get = flaky_get
    got = asyncio.run(insite.profile("https://www.tiktok.com/@vellmedia"))
    assert got.get("fullname") == "Dorian Vell" and asked == ["socks5h://127.0.0.1:1083", None], (got, asked)
    for e in exits._exits:  # every way out timing out: "failed" (a network error), never a blank profile
        e.rest_until.clear()
    pages[None] = "TIMEOUT"
    got = asyncio.run(insite.profile("https://www.tiktok.com/@vellmedia"))
    assert got["read"] == "failed" and "ReadTimeout" in got["how"] and "fullname" not in got, got
    FakeClient.get = real_get
finally:
    httpx.AsyncClient, exits._exits[:] = real_client, saved

# Instagram blocked on every exit, and the cookie-free browser gets nothing: read "blocked"
real_page, real_call = igfree.page_user, insite.browser.call


async def refused(u):
    raise igfree.Blocked("Instagram answered 429 (too many requests from this connection)")


async def empty_browser(fn, *a):
    return None
try:
    igfree.page_user, insite.browser.call = refused, empty_browser
    exits._exits[:] = [exits.Exit(0, None)]
    os.environ["HUNT_GAP_INSTAGRAM"] = "0"
    got = asyncio.run(insite.profile("https://www.instagram.com/vellmedia/"))
    assert got["read"] == "blocked" and got["platform"] == "instagram" and "429" in got["how"] and "fullname" not in got, got
    # the browser's empty page rested the office line for Instagram (shared), and its read spent a token
    assert exits.resting("instagram", exits._exits[0])[1] == "the cookie-free browser got no profile"
    tried = []

    async def watched_browser(fn, *a):
        tried.append(a)
        return None
    insite.browser.call = watched_browser  # the line is resting: no browser at all, said as paused
    got = asyncio.run(insite.profile("https://www.instagram.com/vellmedia/"))
    assert tried == [] and got["read"] == "blocked" and "paused until" in got["how"], got

    async def paused(u):
        raise igfree.Blocked("Instagram paused until 18:00: every way out is resting or out of its hourly budget")
    igfree.page_user = paused  # the readers already paused: the browser isn't tried
    assert asyncio.run(insite.profile("https://www.instagram.com/vellmedia/"))["how"].startswith("Instagram: Instagram paused") and tried == []

    async def no_browser(fn, *a):
        raise LookupError("no Chromium here")
    igfree.page_user, insite.browser.call = refused, no_browser
    exits._exits[:] = [exits.Exit(0, None, "office2")]  # a line with no rest: no browser here is unread, not a rest
    assert asyncio.run(insite.profile("https://www.instagram.com/vellmedia/"))["read"] == "blocked"
    assert exits.resting("instagram", exits._exits[0]) is None
    os.environ.pop("HUNT_GAP_INSTAGRAM")

    async def missing(u):
        return None
    igfree.page_user = missing  # Instagram's own answer: no such account
    assert asyncio.run(insite.profile("https://www.instagram.com/nobody_here_123/")) is None
finally:
    igfree.page_user, insite.browser.call, exits._exits[:] = real_page, real_call, saved
print("ok")
