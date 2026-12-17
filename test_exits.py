"""hunt/exits.py offline: requests spread over exits, a block rests one site, a dead exit every site."""
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-exits-")  # the shared budget's db: never the real one
from hunt import exits  # noqa: E402

exits.selftest()

# public._run: a yt-dlp run goes out an exit (its proxy added), a rate limit moves it to the next, a signed-in run stays on
# the first exit; anything that isn't yt-dlp runs as before
import asyncio  # noqa: E402
import sys  # noqa: E402

from hunt import public  # noqa: E402

saved, sent = list(exits._exits), []
exits._exits[:] = [exits.Exit(0, None), exits.Exit(1, "socks5h://127.0.0.1:1081")]


vias = []


async def fake_exec(platform, argv, stop=None, via=None):
    sent.append(argv)
    vias.append(via)
    if "--proxy" not in argv:
        return [], "ERROR: HTTP Error 429: Too Many Requests", 1
    return ['{"id": "1"}\n'], "", 0
real, public._exec = public._exec, fake_exec
try:
    yt = public._ytdlp("-J", "https://www.tiktok.com/@x/video/1")
    lines, err, rc = asyncio.run(public._run("tiktok", yt))
    assert rc == 0 and [("--proxy" in a) for a in sent] == [False, True], sent
    assert vias == ["direct", "exit1"], vias  # each run is held to its own exit's three at a time
    assert sent[1][sent[1].index("--proxy") + 1] == "socks5h://127.0.0.1:1081"
    assert exits._exits[0].free_at("tiktok") == float("inf"), "the exit TikTok rate-limited rests for TikTok"
    sent.clear()
    asyncio.run(public._run("instagram", public._ytdlp("--cookies", "/tmp/c.txt", "-J", "https://www.instagram.com/x/")))
    assert len(sent) == 1 and "--proxy" not in sent[0], "a signed-in run stays on the first exit"
    sent.clear()
    asyncio.run(public._run("tiktok", [sys.executable, "-c", "print(1)"]))
    assert sent == [[sys.executable, "-c", "print(1)"]], "not yt-dlp: unchanged"
finally:
    public._exec, exits._exits[:] = real, saved
print("ok")

# Three at a time per (platform, exit): six TikTok runs over two exits all run at once, a seventh on one exit waits
running, most = [0], [0]


async def held(via):
    async with public._lock("tiktok", via):
        running[0] += 1
        most[0] = max(most[0], running[0])
        await asyncio.sleep(0.05)
        running[0] -= 1


async def six(extra=()):
    await asyncio.gather(*(held(v) for v in ["vps1", "vps2"] * 3 + list(extra)))
asyncio.run(six())
assert most[0] == 6, most
most[0] = 0
asyncio.run(six(["vps1"]))
assert most[0] == 6, most  # the seventh waited for vps1's three
print("ok")

# LinkedIn: one logged-out read per exit per GAPS["linkedin"]; a second read inside that time uses the search snippet
from hunt import insite  # noqa: E402

saved = list(exits._exits)
exits._exits[:] = [exits.Exit(0, None)]
exits._exits[0].last["linkedin"] = __import__("time").monotonic()  # a read just went out
try:
    got = asyncio.run(insite.linkedin("https://www.linkedin.com/in/dana-vell", "Dana Vell - Harbor Movers | LinkedIn", "Tacoma, Washington"))
    assert got["walled"] and "minutes ago" in got["note"], got
finally:
    exits._exits[:] = saved
print("ok")

# websearch: each query goes out an exit through ddgs (its proxy passed), a rate limit moves it to the next exit
from hunt import websearch  # noqa: E402
import ddgs  # noqa: E402
from ddgs.exceptions import RatelimitException  # noqa: E402

saved, real, seen = list(exits._exits), ddgs.DDGS, []


class FakeDDGS:
    def __init__(self, proxy=None, timeout=None):
        self.proxy = proxy

    def text(self, q, max_results=10, backend="auto"):
        seen.append(self.proxy)
        if self.proxy is None:
            raise RatelimitException("202 Ratelimit")
        return [{"title": "NASA", "href": "https://www.nasa.gov/", "body": "Europa Clipper"}]


exits._exits[:] = [exits.Exit(0, None), exits.Exit(1, "socks5h://127.0.0.1:1081")]
ddgs.DDGS = FakeDDGS
try:
    assert websearch._ask("NASA Europa Clipper", 5, ddgs=FakeDDGS) == [{"title": "NASA", "url": "https://www.nasa.gov/", "snippet": "Europa Clipper"}]
    assert seen == [None, "socks5h://127.0.0.1:1081"], seen
    exits._exits[:] = [exits.Exit(0, None)]
    assert websearch._ask("x", 5, ddgs=FakeDDGS) == [], "one exit, rate-limited: an empty answer, as before"
finally:
    ddgs.DDGS, exits._exits[:] = real, saved
print("ok")

# Instagram blocks both VPS exits (2026-12-04 evening): a live read falls back to the office line (direct), each blocked
# exit rests instead of being retried, and the next read goes straight to the direct line
import os  # noqa: E402
import time as _t  # noqa: E402
saved = exits._exits[:]
try:
    os.environ["HUNT_DATACENTER"] = "vps1,vps2"
    exits._exits[:] = [exits.Exit(0, None), exits.Exit(1, "socks5h://127.0.0.1:1083", "vps1"),
                       exits.Exit(2, "socks5h://127.0.0.1:1084", "vps2")]
    exits._exits[0].last["instagram"] = _t.monotonic() + 30  # the office line busy for now: the VPS exits are asked first
    asked = []

    def ig(e):
        asked.append(e.name)
        if e.proxy:
            raise exits.Blocked("instagram answered 429")
        return "read"
    os.environ["HUNT_GAP_INSTAGRAM"] = "0"  # no pacing waits in the test
    assert exits.run("instagram", ig, reserve=False) == "read" and asked[-1] == "direct", asked  # the fallback
    assert set(asked[:-1]) == {"vps1", "vps2"}, asked
    assert all(e.free_at("instagram") == float("inf") for e in exits._exits[1:]), "a blocked exit rests"
    asked.clear()
    assert exits.run("instagram", ig, reserve=False) == "read" and asked == ["direct"], ("resting exits are not retried", asked)
    # the real caller: igfree raises its own Blocked (a 429, a soft block); it rests the exit the same way
    from hunt import igfree
    for e in exits._exits:  # a fresh start: exits Instagram blocked before rank behind the office line and aren't asked
        e.rest_until.clear(), e.blocked.clear(), e.ok.clear()
    exits._exits[0].last["instagram"] = _t.monotonic() + 30
    asked.clear()

    def ig_real(e):
        asked.append(e.name)
        if e.proxy:
            raise igfree.Blocked("Instagram answered 429 (too many requests from this connection)")
        return "read"
    assert igfree._via_exits("instagram", ig_real) == "read" and asked[-1] == "direct", asked
    assert all(e.free_at("instagram") == float("inf") for e in exits._exits[1:]), "igfree's block rests the exit too"
    exits._exits[0].rest("instagram")
    try:
        exits.run("instagram", ig, reserve=False)
        raise AssertionError("every exit resting must say so, not spin")
    except exits.Blocked as b:
        assert isinstance(b, exits.Paused) and "Instagram paused until" in str(b), b
finally:
    exits._exits[:] = saved
    os.environ.pop("HUNT_DATACENTER", None)
    os.environ.pop("HUNT_GAP_INSTAGRAM", None)
# a site's own host gone on the direct line is that site's error; through a proxy it is the exit's (2026-12-05)
ConnectError = type("ConnectError", (Exception,), {})
assert not exits.is_dead(ConnectError(), exits.Exit(0, None)) and exits.is_dead(ConnectError(), exits.Exit(1, "socks5://x:1"))
assert exits.is_dead(exits.Dead("x"), exits.Exit(0, None)) and exits.is_dead(ConnectError())
ReqError = type("ConnectionError", (Exception,), {})  # requests' own: the dead SOCKS exit only shows in its message (fbfree, 2026-12-17)
assert exits.is_dead(ReqError("SOCKSHTTPSConnectionPool(host='www.facebook.com', port=443): Max retries exceeded (Caused by NewConnectionError('<SOCKSHTTPSConnection>: Failed to establish a new connection: [WinError 10061] refused'))"), exits.Exit(1, "socks5h://127.0.0.1:1083"))
assert not exits.is_dead(ReqError("SOCKSHTTPSConnectionPool(host='x'): Read timed out"), exits.Exit(1, "socks5h://127.0.0.1:1083"))
print("ok")
