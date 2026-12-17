"""Offline self-check for igfree when the profile page doesn't answer: the post list still comes from the post-list
query, started from the embed's account id. Nothing is asked of Instagram."""
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-igfree-")
from hunt import igfree  # noqa: E402

seen = {}


def no_page(h):
    raise igfree.Blocked("Instagram refused the logged-out page (Redirected to login page.)")


def via(site, fn):
    seen["site"] = site
    return fn(None)


def listed(exit, handle, user, since, limit, known):
    seen["user"] = user
    return [{"url": "https://www.instagram.com/p/A1/", "posted_at": "2026-12-01T10:00:00+00:00"}], True, False


igfree._page, igfree._embed, igfree._via_exits, igfree._list_on = no_page, lambda h: {"owner_id": 42, "username": h}, via, listed
got, complete = igfree._posts("someone", None, 50)
assert [p["url"] for p in got] == ["https://www.instagram.com/p/A1/"] and complete, got
assert seen == {"site": "instagram", "user": {"id": "42"}}, seen
igfree._embed = lambda h: None  # the embed says no such account
try:
    igfree._posts("nobody", None, 50)
    raise AssertionError("expected no account")
except ValueError:
    pass
print("ok")

# a private account's embed shows no profile: that says nothing about the line, which is never rested for it (2026-12-05:
# one private account rested the embed on every line for hours); a refusal still raises Blocked
import httpx  # noqa: E402
from hunt import exits as _ex  # noqa: E402


class _Line:
    proxy, name = None, "direct"

    def wait(self, site):
        pass


def _answer(status, text, url="https://www.instagram.com/x/embed/"):
    real = httpx.Client

    class Fake(real):
        def __init__(self, **kw):
            kw.pop("proxy", None)
            super().__init__(transport=httpx.MockTransport(lambda req: httpx.Response(status, text=text)), **kw)
    httpx.Client = Fake
    return real


_real = _answer(200, "<html>This account is private</html>")
got = igfree._embed_on(_Line(), "private.one")
httpx.Client = _real
assert set(got) == {"empty"} and "privacy settings" in got["empty"], got
_real = _answer(429, "")
try:
    igfree._embed_on(_Line(), "x")
    raise AssertionError("a 429 is a refusal")
except igfree.Blocked:
    pass
finally:
    httpx.Client = _real
igfree._embed = lambda h: {"empty": "private"}
igfree._page = lambda h: (_ for _ in ()).throw(igfree.Blocked("walled"))
igfree._graph = lambda *a, **k: None
igfree._wayback = lambda h: None
import asyncio  # noqa: E402
try:
    asyncio.run(igfree.profile("private.two"))
    raise AssertionError("a private embed is not 'no such account', and the walled read still says so")
except igfree.Blocked:
    pass
print("ok: private account never rests a line")
