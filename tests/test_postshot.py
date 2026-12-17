"""Offline check for hunt/postshot.py's way out: logged-out screenshots go through the VPS exits first, a login wall or
a bounce moves the same post to the next exit, and this computer's own line is the last resort, used once per post."""
import asyncio
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
tempfile.tempdir = os.environ["HUNT_HOME"]
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)

import playwright.async_api as pa  # noqa: E402

from hunt import exits, postshot  # noqa: E402

used, walls, launched = [], set(), []


class FakeBrowser:  # one per exit, kept open between shots (postshot._browser): `used` records each shot's exit
    def __init__(self, proxy="direct"):
        self.proxy = proxy

    def is_connected(self):
        return True

    async def new_context(self, **kw):
        assert kw["timezone_id"] == "America/New_York"  # a platform's own times are shown in ET, wherever it runs
        used.append(self.proxy)
        return self

    async def route(self, *a):
        pass

    async def new_page(self):
        return self

    async def close(self):
        pass


class FakePW:
    def __init__(self):
        self.chromium = self

    async def launch(self, **kw):
        launched.append(kw["proxy"]["server"] if "proxy" in kw else "direct")
        return FakeBrowser(launched[-1])

    async def start(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass


async def capture(page, url, platform, emit, t, signed):
    return {"why": "facebook sent the browser to its home page"} if used[-1] in walls else {"png": b"x", "how": "logged out"}

REAL_PW = pa.async_playwright
pa.async_playwright, postshot._capture = FakePW, capture
shoot = lambda: asyncio.run(postshot.shoot("https://www.facebook.com/x/posts/1", "facebook", signed=False))  # noqa: E731

exits._exits[:] = [exits.Exit(0, None)]  # no VPS set up: one ordinary visit from this computer's own line
got = shoot()
assert used == ["direct"] and got["how"] == f"logged out, via {postshot.DIRECT}" and got["tz"] == "America/New_York", (used, got)

used.clear()
walls.add("socks5://127.0.0.1:1")  # the first VPS bounces to the home page: the same post goes out the second
exits._exits[:] = [exits.Exit(0, None), exits.Exit(1, "socks5h://127.0.0.1:1"), exits.Exit(2, "socks5h://127.0.0.1:2")]
got = shoot()
assert used == ["socks5://127.0.0.1:1", "socks5://127.0.0.1:2"] and got["how"] == "logged out, via exit 2", (used, got)

used.clear()
walls.add("socks5://127.0.0.1:2")  # every VPS refused: the direct line, once
exits._exits[:] = [exits.Exit(0, None), exits.Exit(1, "socks5h://127.0.0.1:1"), exits.Exit(2, "socks5h://127.0.0.1:2")]
got = shoot()
assert used == ["socks5://127.0.0.1:1", "socks5://127.0.0.1:2", "direct"] and got["how"].endswith(postshot.DIRECT), (used, got)
assert sorted(launched) == ["direct", "socks5://127.0.0.1:1", "socks5://127.0.0.1:2"], launched  # each exit's browser launched once, then reused
print("ok")

import re  # noqa: E402  a birthday post's greetings end the crop above them; a comment that says something keeps it
greet = re.compile(postshot.GREETING, re.I)
assert greet.search("Happy birthday Dorian!! 🎉 1w Reply") and greet.search("Feliz cumpleaños prima ❤️ 2d") and greet.search("HBD bro")
assert not greet.search("how is your back after the move? 1w Reply") and not greet.search("happy birthday! did you go to the gym after the surgery yesterday?")
print("ok")

# a selector loop on Windows can't start the browser: the capture runs on its own thread and loop instead
import threading  # noqa: E402
where = []


async def capture_where(page, url, platform, emit, t, signed):
    where.append(threading.current_thread() is threading.main_thread())
    return {"png": b"x", "how": "logged out"}
postshot._capture, real_can = capture_where, postshot.can_spawn
postshot.can_spawn = lambda: False
exits._exits[:] = [exits.Exit(0, None), exits.Exit(1, "socks5h://127.0.0.1:9")]
used.clear()
got = shoot()
assert where == [False] and got["how"] == "logged out, via exit 1", (where, got)
postshot.can_spawn = real_can
assert asyncio.run(asyncio.sleep(0, postshot.can_spawn())) is True  # macOS and Linux loops always can
print("ok")


# On a real headless page (no network): Instagram's date is the post's own, never a comment's "48w"; a late cookie banner and
# TikTok's "browse your feed" tip are closed by their own words (PC proof, 2026-12-04: both covered exhibits)
async def _real_page():
    async with REAL_PW() as pw:
        b = await pw.chromium.launch(headless=True, args=["--mute-audio"])
        p = await b.new_page()
        await p.set_content("""<article><div>dorianvell_media Edited · <time datetime="2025-09-29T06:20:00Z">61w</time></div>
            <ul><li><a href="/p/ABC/c/1/"><time datetime="2026-01-08T00:00:00Z">48w</time></a></li></ul>
            <a href="/p/ABC/"><time datetime="2025-09-29T06:20:00Z">September 28, 2025</time></a></article>
            <div id=tip>Scroll to browse your feed <button onclick="this.parentNode.remove()">Got it</button></div>
            <div id=ck>Cookies <button onclick="this.parentNode.remove()">Decline optional cookies</button></div>""")
        shown = (await p.locator(postshot.DATE["instagram"]).first.inner_text()).strip()
        closed = 0
        while await postshot._dismiss(p) and closed < 4:
            closed += 1
        left = await p.evaluate("() => [!!document.getElementById('tip'), !!document.getElementById('ck')]")
        await b.close()
        return shown, left


shown, left = asyncio.run(_real_page())
assert shown == "September 28, 2025", shown
assert left == [False, False], left
print("ok: real page date and boxes")


# The shot waits for the post's own date to be drawn (TikTok draws it last; a shot before that has no username, caption or date)
async def _late_date():
    async with REAL_PW() as pw:
        b = await pw.chromium.launch(headless=True, args=["--mute-audio"])
        p = await b.new_page()
        await p.set_content("<div id=post>video</div><script>setTimeout(() => document.body.insertAdjacentHTML('beforeend', "
                            "'<div data-e2e=browser-nickname><span>VellMedia</span><span>2025-9-27</span></div>'), 1500)</script>")
        try:
            await p.locator(postshot.DATE["tiktok"]).first.wait_for(state="visible", timeout=8000)
            return (await p.locator(postshot.DATE["tiktok"]).first.inner_text()).strip()
        finally:
            await b.close()

assert asyncio.run(_late_date()) == "2025-9-27"
print("ok: waits for a late date")


# A photo that loads late (Instagram, 2026-12-05: the exhibit's picture half was solid black): the shot waits until it is
# decoded, and blank() tells a shot with nothing where the media sits from one that shows the picture
import base64  # noqa: E402
import io  # noqa: E402
import random  # noqa: E402
from PIL import Image  # noqa: E402

rnd = random.Random(7)
photo = Image.new("RGB", (400, 400))
photo.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(400 * 400)])
buf = io.BytesIO()
photo.save(buf, "PNG")
SRC = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


async def _late_photo(delay_ms: int | None):
    async with REAL_PW() as pw:
        b = await pw.chromium.launch(headless=True, args=["--mute-audio"])
        p = await b.new_page(viewport={"width": 1000, "height": 700})
        later = f"setTimeout(() => document.getElementById('pic').src = '{SRC}', {delay_ms});" if delay_ms is not None else ""
        await p.set_content(f"""<body style="margin:0;background:#fff"><article style="display:flex;width:900px">
            <div style="width:500px;height:500px;background:#000"><img id=pic style="width:500px;height:500px;display:block"></div>
            <div style="padding:20px;font:16px sans-serif">example_user<br>a caption<br><time>January 1</time></div></article>
            <script>{later}</script></body>""")
        try:
            t0 = asyncio.get_running_loop().time()
            media = await postshot._media_loaded(p, "article")
            waited = asyncio.get_running_loop().time() - t0
            png = await p.screenshot(clip={"x": 0, "y": 0, "width": 900, "height": 500})
            return waited, media, png
        finally:
            await b.close()

postshot.MEDIA_WAIT_MS = 4000
waited, media, png = asyncio.run(_late_photo(1500))
assert 1.3 < waited < 3.5 and len(media) == 1 and media[0]["width"] == 500, (waited, media)  # waited for the photo, no longer
assert not postshot.blank(png, media), "the loaded photo is no blank"
waited, media, png = asyncio.run(_late_photo(None))  # never loads: the box stays black
assert 3.9 < waited < 6 and postshot.blank(png, media), waited
assert not postshot.blank(png, []), "no media found: not judged"
night = Image.new("L", (500, 500))  # a real night photo: dark but grainy (live, 2026-12-05: 8% of it flat), never "blank"
night.putdata([min(255, int(rnd.expovariate(1 / 14))) for _ in range(500 * 500)])
nb = io.BytesIO()
night.convert("RGB").save(nb, "PNG")
assert not postshot.blank(nb.getvalue(), [{"x": 0, "y": 0, "width": 500, "height": 500}])
print("ok: waits for a late photo; a black media box is blank")
