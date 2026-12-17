"""A real screenshot of one post in the platform's own desktop page, cropped the way a person crops one
2026-12-04: exhibits must look like actual, human-cropped screenshots of the platform's UI on desktop).

It opens the post in a real browser: the Hunt browser signed in (browser.engine(), her account or a burner) when that
platform is connected, keeping collect's manners (browser.spaced: short visits, never back to back; browser.leave at
once after), else the cookie-free browser (browser.clean()). Every write the subject could see (like, follow, comment,
Story seen) is already blocked by browser._guard in both. Then, like a person would:
- close a sign-up box that covers the post (its own Close button or Escape; never a sign-in);
- hover the post's date, so a platform that shows the full date in its own tooltip (Facebook) shows it in the shot;
- crop to the post: the whole picture or video, the username, the caption, the comments on screen and the date.
Where the page still hides the year (Instagram's "November 15", TikTok's "1d ago"), the exhibit line under the shot
carries the exact date Hunt derived (from the page's own time stamp or the post ID).

Never a lookalike: when no real capture is possible (a login wall, a removed post), shoot() returns None and the
exhibit falls back to the labelled card in hunt/exhibit.py, which says it was composed by Hunt.
"""

import asyncio
import os
import re
import sys

PAD = 12  # px of the page kept around the post, as a person's crop does
MAX_H = 1500  # px: a person's crop stops a few comments down, not at the end of a long thread
MAX_COMMENTS = 3  # the crop ends after this many whole comments
WEB_H = 1100  # px of a web page's top kept for an Internet Mining entry
# a comment that is only a greeting (its text after the commenter's name line); shortcut: English and Spanish only
GREETING = (r"^\W*(happy\s*(birth\s*day|b-?day)|hbd|feliz\s*(cumplea[ñn]os|cumple)|congrat\w*|many happy returns)"
            r"[\s\S]{0,40}$")
TALL = {"facebook": 2200}  # a window this tall leaves Facebook's fixed sign-up bar below the post (window size only)
POST = {  # platform → the post's own container, most specific first
    "instagram": ["article", "main [role=presentation]", "main"],
    "facebook": ["[role=dialog] [role=article]", "div[role=article]", "[role=main]"],
    "tiktok": ["[data-e2e=recommend-list-item-container]", "[data-e2e=browse-video]", "[class*=DivVideoDetailContainer]", "[class*=DivBrowserModeContainer]", "main"],
    "x": ["article[data-testid=tweet]", "main"],
    "threads": ["[data-pressable-container]", "main"],
}
EXTRA = {  # what belongs to the post but sits beside its container on that platform's desktop page
    "tiktok": ["[data-e2e=browse-username]", "[data-e2e=browse-video-desc]", "[data-e2e=browser-nickname]",
               "[class*=DivCommentListContainer]"],
}
DATE = {"facebook": "a[href*='/posts/'] span, a[href*='story_fbid'] span, a[href*='/videos/'] span, a[href*='/photo'] span",
        "instagram": "a[href*='/p/']:not([href*='/c/']) time, a[href*='/reel/']:not([href*='/c/']) time", "tiktok": "[data-e2e=browser-nickname] span:last-child", "x": "time", "threads": "time"}
# TikTok's logged-out age check (an age gate, not bot detection), answered once; the clean profile keeps its cookie.
# the owner, 2026-12-04: "not that deep and doesnt need to be mine just do like feb 12th 2001"
AGE_GATE = ("February", "12", "2001")
WORDS = ("Skip", "Continue as guest", "Got it", "Not now", "Decline optional cookies")  # a box's own way out, by its words
# (a cookie banner: only the necessary ones, the privacy-preserving answer)
CLOSE = ["div:text-is('Skip')", "button:text-is('Skip')", "div:text-is('Continue as guest')", "button:text-is('Continue as guest')",
         "button:text-is('Got it')", "div[role=button]:text-is('Got it')", "[role=dialog] [aria-label=Close]", "[role=dialog] svg[aria-label=Close]", "[aria-label='Close']",
         "div[role=button]:has-text('Not now')", "button:has-text('Not now')"]


def can_spawn() -> bool:
    """Whether this event loop can start a browser: on Windows, importing curl_cffi or maigret switches the process to
    the selector loop, which can't start subprocesses (the host PC, 2026-12-04: every capture failed that way)."""
    return os.name != "nt" or not isinstance(asyncio.get_running_loop(), asyncio.SelectorEventLoop)


async def own_loop(fn, *a, **kw):
    """await fn(*a, **kw) in a thread of its own on a loop that can start subprocesses (Proactor on Windows)."""
    def run():
        with asyncio.Runner(loop_factory=getattr(asyncio, "ProactorEventLoop", None)) as r:
            return r.run(fn(*a, **kw))
    return await asyncio.to_thread(run)


_ONE_TAB: dict[str, asyncio.Lock] = {}  # platform -> the signed-in browser's one tab, one shot at a time


async def shoot(url: str, platform: str, emit=lambda e: None, signed: bool | None = None, last_resort: bool = True,
                top: bool = False) -> dict:
    """{png, tip_png, how, date_shown, date_stamp} for the post at `url`, or {why} (one line) when no real capture was
    possible. last_resort=False: never this computer's own line (background pre-shots). top=True: `url` is a profile,
    not a post: the page as it opens, from the top (name, counts, bio, the grid under them, whatever fits), inside that
    platform's own budget."""
    from . import browser, vault
    T = (top,) if top else ()  # passed on only when asked for: the tests' stand-ins for these helpers take the old arguments
    if signed is None and not can_spawn():
        signed = False  # the signed-in browser runs on this loop, which can't start it: logged out on a thread of its own
    if signed is None:
        try:
            signed = platform in vault.SITES and await vault.connected(platform)
        except Exception:  # noqa: BLE001  no vault on this machine
            signed = False
    if not signed:  # logged out: the VPS exits first, this machine's own line once as the last resort
        return await _on_shooter(_via_exit(url, platform, emit, last_resort, *T))
    async with _ONE_TAB.setdefault(platform, asyncio.Lock()):  # export lanes run 2 at once; the signed tab is one page
        await browser.spaced(platform)
        t = await browser.tab(platform)
        return await _capture(t.page, url, platform, emit, t, signed, *T)


# a profile's front page is drawn once these show, in order (measured on TikTok logged out, 2026-12-05: the counts and
# bio in the page at +0.8 s after load but often painted blank for a while, the buttons and tabs at +2.6 s); the first one's
# pixels are checked, in the page and in the shot itself. Only verified platforms: the rest keep the fixed wait.
TOP_READY = {"tiktok": ("[data-e2e=followers-count]", "[data-e2e=follow-button]", "[data-e2e=videos-tab]")}
WALLED = re.compile(r"login page|kept a box|didn't load|sent the browser")  # a refusal of that address: the next exit gets the same post


async def _via_exit(url: str, platform: str, emit, last_resort: bool = True, top: bool = False) -> dict:
    """The logged-out capture through the exits (hunt/exits.py, HUNT_EXITS): the VPS exits first, the one free soonest
    for this site, paced by exits' own per-site gaps; a login wall, a bounce to the home page or a box that won't close
    rests that exit for the site and the same post goes out the next one. This computer's own line (the office line on
    the PC) only as the last resort, once per post, so a dead tunnel never leaves her without a screenshot."""
    from . import exits
    every = exits.exits()
    tried, last = {e.n for e in every if not e.proxy}, None
    while True:
        try:
            e = exits.take(platform, tried)
        except exits.Blocked:
            break
        got = await _through(e.proxy, url, platform, emit, *((top,) if top else ()))
        if got is None:  # the tunnel itself failed
            e.dead()
            tried.add(e.n)
            continue
        if got.get("png"):
            e.answered(platform)
            return {**got, "how": f"logged out, via exit {e.n}"}
        last = got
        if not WALLED.search(got.get("why") or ""):
            return got
        e.rest(platform)
        tried.add(e.n)
    if not last_resort:
        return last or {"why": f"{platform} refused every exit for now"}
    got = await _through(None, url, platform, emit, *((top,) if top else ()))  # the last resort: one ordinary visit from this computer's own line
    if got and got.get("png"):
        return {**got, "how": f"logged out, via {DIRECT}"}
    return got or last or {"why": f"{platform} refused every exit for now"}


DIRECT = "the office line" if os.name == "nt" else "this computer's own line"
CAPTURE_TZ = "America/New_York"  # the investigator is in Florida: a platform's own times (Facebook's tooltip) are shown in ET


async def _launch(pw, extra: dict):
    """Playwright's own Chromium (headless shell, else the full build); never the installed Edge or Chrome."""
    from playwright.async_api import Error
    # never installed Edge/Chrome, and on Windows never the full Chromium build either: on the host PC each of their launches
    # fails a Windows sign-in as the owner (Security 4625, 2026-12-04, even in an Interactive task); only the headless shell
    for channel in ((None,) if os.name == "nt" else (None, "chromium")):
        try:
            from .browser import NO_OS_AUTH, guard
            guard()
            return await pw.chromium.launch(headless=True, args=["--mute-audio", *NO_OS_AUTH], **extra, **({"channel": channel} if channel else {}))
        except Error as e:
            if "Executable doesn't exist" not in str(e) and "is not found" not in str(e):
                raise
            err = e
    raise err


# Logged-out shots share one long-lived thread and loop (Proactor on Windows), one Playwright and one Chromium per exit,
# kept open between shots: each shot used to start its own thread, Playwright driver and browser, then shut them down
# (2026-12-17). Every shot still gets
# its own fresh, cookie-free context; a browser left idle IDLE_S closes, and a dead one is launched again.
IDLE_S = 120
_SHOOTER: list = []  # [loop] once started
_PW: dict = {}  # "pw": the Playwright instance on the shooter loop
_BROWSERS: dict = {}  # proxy (None: direct) -> [browser, idle-close timer]
_LAUNCH: dict = {}  # proxy -> asyncio.Lock on the shooter loop
_START = __import__("threading").Lock()


def _shooter() -> asyncio.AbstractEventLoop:
    with _START:
        if not _SHOOTER:
            import threading
            loop = (getattr(asyncio, "ProactorEventLoop", None) or asyncio.new_event_loop)()
            threading.Thread(target=loop.run_forever, name="hunt-postshot", daemon=True).start()
            _SHOOTER.append(loop)
        return _SHOOTER[0]


async def _on_shooter(coro):
    """await `coro` on the shooter loop, from any loop."""
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, _shooter()))


async def _browser(proxy: str | None):
    """The open browser for this exit (on the shooter loop), launched when there is none or it died."""
    async with _LAUNCH.setdefault(proxy, asyncio.Lock()):  # two shots at once on one exit: one launch, not two
        got = _BROWSERS.get(proxy)
        if got and got[0].is_connected():
            got[1].cancel()
            return got[0]
        if "pw" not in _PW:
            from playwright.async_api import async_playwright
            _PW["pw"] = await async_playwright().start()
        b = await _launch(_PW["pw"], {"proxy": {"server": proxy.replace("socks5h://", "socks5://")}} if proxy else {})
        _BROWSERS[proxy] = [b, asyncio.get_running_loop().call_later(IDLE_S, lambda: None)]
        return b


def _idle(proxy: str | None, b) -> None:
    """Close this exit's browser once it has been idle IDLE_S (a new shot cancels the timer)."""
    if (got := _BROWSERS.get(proxy)) and got[0] is b:
        got[1].cancel()
        got[1] = asyncio.get_running_loop().call_later(IDLE_S, lambda: _BROWSERS.pop(proxy, None) and asyncio.ensure_future(b.close()))


async def _through(proxy: str | None, url: str, platform: str, emit, top: bool = False) -> dict | None:
    """One capture in a fresh context of the exit's open browser going out through `proxy` (None: directly); None when
    the tunnel itself failed."""
    from . import browser
    b = None
    try:
        b = await _browser(proxy)  # Chromium speaks socks5 and resolves names through it
        ctx = await b.new_context(viewport=browser.VIEWPORT, user_agent=browser._ua(), locale="en-US", timezone_id=CAPTURE_TZ)
        try:
            await ctx.route(lambda u: bool(browser.WRITES.search(u)) or "graphql" in u, browser._guard)
            got = await _capture(await ctx.new_page(), url, platform, emit, None, False, *((top,) if top else ()))
            return {**got, "tz": CAPTURE_TZ} if got.get("png") else got
        finally:
            await ctx.close()
    except Exception as err:  # noqa: BLE001
        from . import exits
        if b is not None and not b.is_connected():
            _BROWSERS.pop(proxy, None)  # crashed: the next shot launches a new one
        if proxy and (exits.is_dead(err) or "ERR_PROXY" in str(err) or "ERR_SOCKS" in str(err)):
            return None
        raise
    finally:
        if b is not None:
            _idle(proxy, b)


def _bright(png: bytes, box: dict) -> bool:
    """Does this part of a screenshot hold drawn text (bright pixels), not an empty dark box?"""
    import io
    from PIL import Image
    with Image.open(io.BytesIO(png)) as im:
        part = im.convert("RGB").crop((int(box["x"]), int(box["y"]), int(box["x"] + box["width"]), int(box["y"] + box["height"])))
        return part.size[0] > 0 and part.size[1] > 0 and max(hi for _, hi in part.getextrema()) >= 150


async def _drawn(el, most: float = 5.0) -> bool:
    """Wait until the element's text is really drawn: its own small screenshot has bright pixels (TikTok draws white
    text on black; a blank box is all dark). Checked every 0.3 s, at most `most` seconds."""
    import io
    from PIL import Image
    end = asyncio.get_running_loop().time() + most
    while True:
        try:
            with Image.open(io.BytesIO(await el.screenshot(timeout=2000))) as im:
                if max(hi for _, hi in im.convert("RGB").getextrema()) >= 150:
                    return True
        except Exception:  # noqa: BLE001  not there yet
            pass
        if asyncio.get_running_loop().time() >= end:
            return False
        await asyncio.sleep(0.3)


async def _capture(page, url: str, platform: str, emit, t, signed: bool, top: bool = False) -> dict:
    """Open the post on `page` and crop it as a person would (see the module's notes)."""
    from . import browser
    try:
        if platform in TALL:
            await page.set_viewport_size({"width": 1280, "height": TALL[platform]})
        await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        if top and platform in TOP_READY:  # a profile: on as soon as its header and grid are drawn, not a fixed wait (MediaPuller
            for i, sel in enumerate(TOP_READY[platform]):  # speed, 2026-12-05: 5.2 s of the front page's 8.7 s were fixed pauses)
                try:
                    await page.locator(sel).first.wait_for(state="visible", timeout=6000 if i == 0 else 4000)  # never shot half-drawn (grey placeholders)
                except Exception:  # noqa: BLE001  not drawn in time: shot as it is, like before
                    break
                if i == 0:  # the text is in the page before it is drawn (its font, its fade-in): a shot then has a blank
                    await _drawn(page.locator(sel).first)  # name, counts and bio (live 12-05); wait for its pixels
            await browser.pause(0.2, 0.4)
        else:
            await browser.pause(2.5, 4)
        if platform == "web":  # an Internet Mining page (a news story, a race result): its top, as a person screenshots it
            await _dismiss(page)
            return {"png": await page.screenshot(clip={"x": 0, "y": 0, "width": browser.VIEWPORT["width"], "height": WEB_H}, full_page=True),
                    "date_shown": None, "stamp": None}
        if t is not None and not await browser.human_check(t, emit, timeout=0):  # never waits during an export
            return {"why": f"{platform} showed a login or human check to the signed-in browser"}
        if top:  # a profile's front page: boxes closed, then the top of the page as it opened; a login page is no profile
            for _ in range(4):
                if not await _dismiss(page):
                    break
                await browser.pause(0.5, 0.8)  # a box closed: one short look for a second one, then the shot
            from urllib.parse import urlparse
            if re.search(r"/(?:login|accounts/login|signin|checkpoint|challenge)(?:[/?#]|$)", urlparse(page.url).path, re.I):
                return {"why": f"{platform} showed its login page instead of the profile (at {urlparse(page.url).path})"}
            shot = lambda: page.screenshot(clip={"x": 0, "y": 0, "width": browser.VIEWPORT["width"], "height": WEB_H}, full_page=True)  # noqa: E731
            png = await shot()
            if platform in TOP_READY:  # the shot itself must show the counts drawn: TikTok sometimes paints them blank (live 12-05)
                box = await page.locator(TOP_READY[platform][0]).first.bounding_box()
                for _ in range(3):
                    if not box or _bright(png, box):
                        break
                    await asyncio.sleep(0.5)
                    png = await shot()
            return {"png": png, "date_shown": None, "stamp": None}
        clear = 0
        for _ in range(10):  # sign-up boxes over the post, some arriving late: their own Skip or Close, as a person would
            clear = 0 if await _dismiss(page) else clear + 1
            if clear >= 2:  # clear twice in a row, about two seconds apart; a late box is caught by the pass just before the shot
                break
            await browser.pause(1.5, 2.2)
        try:  # the post drawn in full (its date and username are drawn last): a shot before that has neither (PC, exhibit 2)
            await page.locator(DATE.get(platform, "time")).first.wait_for(state="visible", timeout=8000)
        except Exception:  # noqa: BLE001  a page without that date element: framed as it is
            pass
        left = await page.evaluate("""() => [...document.querySelectorAll('[data-e2e=login-modal], [role=dialog]')].filter(m => {
                const r = m.getBoundingClientRect(); return r.width > 200 && r.height > 200; })
                .map(m => (m.innerText || '').trim().split('\\n')[0].slice(0, 60))""")
        if await page.locator("input[type=password]").first.is_visible() and not await page.locator(
                ", ".join(POST.get(platform, ["main"])[:-1] or ["main"])).first.is_visible():  # a login wall in place of the post
            # (Facebook's top bar always has a password box logged out: a wall is one with no post on the page)
            from urllib.parse import urlparse
            return {"why": f"{platform} showed its login page instead of the post (at {urlparse(page.url).path or '/'})"}
        if left:
            # a box that only goes away by signing in or entering a birthday (TikTok logged out): never filled in, so no
            # real capture here; the labelled card instead
            emit({"type": "log", "message": f"post screenshot: {platform} keeps a box over the post ({left[0]!r})"})
            return {"why": f"{platform} kept a box over the post ({left[0]})"}
        if browser.LOGIN_PAGE.search(page.url):
            return {"why": f"{platform} sent the browser to its login page"}
        box, post_sel = None, None
        for sel in POST.get(platform, ["main", "body"]):
            el = page.locator(sel).first
            if await el.count() and (b := await el.bounding_box()) and b["width"] > 200 and b["height"] > 150:
                box, post_sel = b, sel
                break
        if box is None:
            return {"why": f"the post wasn't found on the {platform} page (removed, private, or a changed page)"}
        # the post and its date (and so its username, caption and comments column) in one frame: their smallest common
        # container, as a person frames it, unless that's the whole page
        both = await page.evaluate("""([a, b]) => {
            const x = document.querySelector(a), y = document.querySelector(b);
            if (!x || !y) return null;
            let n = x; while (n && !n.contains(y)) n = n.parentElement;
            if (!n || n === document.body || n === document.documentElement) return null;
            const r = n.getBoundingClientRect();
            return {x: r.left + scrollX, y: r.top + scrollY, width: r.width, height: r.height};
        }""", [post_sel, DATE.get(platform, "time")])
        if both and both["width"] <= max(box["width"] * 2.6, 900) and both["height"] <= max(box["height"] * 2.2, 1400):
            box = _union(box, both)
        for sel in EXTRA.get(platform, []):
            el = page.locator(sel).first
            if await el.count() and (b := await el.bounding_box()):
                box = _union(box, b)
        stamp, shown = None, None
        d = page.locator(DATE.get(platform, "time")).first
        where = None
        if await d.count():
            shown = (await d.inner_text(timeout=2000)).strip() or None
            stamp = await d.get_attribute("datetime")
            where = await d.bounding_box()
        for attempt in range(2 if where is None else 0):  # Facebook's "21h", "3d", "November 15" under the poster's name
            if attempt:
                await browser.pause(1.5, 2.2)  # drawn a moment late sometimes
            found = await page.evaluate("""(top) => {
                const re = /^(\\d+\\s?[smhdwy]|\\d+\\s?(min|hr|hrs)|Yesterday.*|[A-Z][a-z]+ \\d{1,2}(, \\d{4})?( at .*)?)$/;
                for (const e of document.querySelectorAll('a span, a abbr, a')) {
                    const t = (e.innerText || '').trim(); const r = e.getBoundingClientRect();
                    if (re.test(t) && r.top + scrollY >= top - 5 && r.top + scrollY < top + 160 && r.width < 220)
                        return {t, x: r.left + r.width / 2, y: r.top + r.height / 2};
                }
                return null; }""", box["y"])
            if found:
                shown, where = found["t"], {"x": found["x"], "y": found["y"], "width": 0, "height": 0}
                break
        if platform in ("instagram", "tiktok"):  # the post's exact time, to the second, from the page's own data
            vid = re.search(r"/(?:video|photo)/(\d+)", url)
            html_ = await page.content()
            m = re.search(r'"taken_at(?:_timestamp)?"\s*:\s*(\d{9,11})', html_) if platform == "instagram" else \
                re.search(rf'"id"\s*:\s*"{vid[1]}".{{0,4000}}?"createTime"\s*:\s*"?(\d{{9,11}})', html_, re.S) if vid else None
            if m:
                from datetime import UTC, datetime
                stamp = datetime.fromtimestamp(int(m[1]), UTC).isoformat()
        # the post, ending after its last whole comment (at most MAX_COMMENTS), as a person crops it
        # a post whose comments are only greetings (a birthday post with 100 "happy birthday"s) ends above them
        bottom = await page.evaluate("""([sel, most, plain]) => {
            const post = document.querySelector(sel); if (!post) return null;
            const inner = [...post.querySelectorAll('[role=article], ul li ul, ul > div > li')].filter(e => e !== post);
            const greet = new RegExp(plain, 'i'), first = inner.slice(0, most);
            const said = e => (e.innerText || '').split('\\n').filter(l => l.trim().length > 1).slice(1).join(' ');
            if (first.length && first.every(e => greet.test(said(e).trim()))) return first[0].getBoundingClientRect().top + scrollY;
            if (inner.length <= most) return null;
            const r = inner[most - 1].getBoundingClientRect(); return r.bottom + scrollY; }""", [post_sel, MAX_COMMENTS, GREETING])
        if bottom and bottom > box["y"] + 150:
            box["height"] = min(box["height"], bottom - box["y"])
        clip = {"x": max(box["x"] - PAD, 0), "y": max(box["y"] - PAD, 0), "width": box["width"] + 2 * PAD,
                "height": min(box["height"] + 2 * PAD, MAX_H)}
        if await _dismiss(page):  # TikTok's "browse your feed" tip and cookie banner arrive once the video plays (PC proof)
            await browser.pause(0.6, 1.0)
        # the post's picture really drawn first: a shot before Instagram's photo loaded was half black;
        # blank where the media sits after one more wait: the labelled card from Hunt's own saved photo instead
        for attempt in range(2):
            media = await _media_loaded(page, post_sel)
            png = await page.screenshot(clip=clip, full_page=True)  # the post as it is, nothing hovered over its text
            boxes = [{"x": m["x"] - clip["x"], "y": m["y"] - clip["y"], "width": m["width"], "height": m["height"]} for m in media]
            if not blank(png, boxes):
                break
            if attempt:
                return {"why": "the post's picture hadn't loaded on the page (blank where it sits)"}
            await browser.pause(2.5, 3.5)
        tip_png, tip_text = None, None
        if where is not None:  # then the date hovered: the platform's own tooltip, in a close-up of its own
            await page.mouse.move(where["x"] + where["width"] / 2, where["y"] + where["height"] / 2)
            await browser.pause(0.9, 1.5)
            tip = page.locator("[role=tooltip]").first
            if await tip.count() and await tip.is_visible() and (b := await tip.bounding_box()):
                tip_text = (await tip.inner_text(timeout=1000)).strip() or None  # Facebook's tooltip: the full date and time
                near = _union(b, {"x": where["x"], "y": where["y"], "width": max(where["width"], 1), "height": max(where["height"], 1)})
                tip_png = await page.screenshot(clip={"x": max(near["x"] - 40, 0), "y": max(near["y"] - 12, 0),
                                                      "width": near["width"] + 80, "height": near["height"] + 24}, full_page=True)
        gone = await page.evaluate("""(sel) => { const p = document.querySelector(sel); const t = p ? p.innerText : '';
            const m = t.match(/This content isn.t available( right now)?|This (post|video|photo) (is|isn.t) (unavailable|available)|Video unavailable|This post was deleted/i);
            return m ? m[0] : null; }""", post_sel)
        return {"png": png, "tip_png": tip_png, "media": boxes, "how": "signed in" if signed else "logged out", "date_shown": shown,
                "date_tip": tip_text, "date_stamp": stamp, "unavailable": gone}
    except Exception as e:  # noqa: BLE001  a page that wouldn't load or crop: the labelled card instead
        emit({"type": "log", "message": f"post screenshot: {type(e).__name__}: {str(e).splitlines()[0][:160] if str(e) else ''}"})
        return {"why": f"the {platform} page didn't load or crop ({type(e).__name__})"}
    finally:
        if t is not None:
            await browser.leave(t)


MEDIA_WAIT_MS = 8000
# the post's own pictures and videos (not avatars or icons), as the part of each a person sees: clipped by every
# ancestor that hides its overflow (a carousel's other slides sit beside the first, hidden: live, 2026-12-05)
_MEDIA_JS = """(sel) => { const post = document.querySelector(sel) || document.body;
    const seen = e => { let r = e.getBoundingClientRect(), x0 = r.left, y0 = r.top, x1 = r.right, y1 = r.bottom;
      for (let a = e.parentElement; a && a !== document.documentElement; a = a.parentElement) {
        const s = getComputedStyle(a); if (s.overflowX === 'visible' && s.overflowY === 'visible') continue;
        const q = a.getBoundingClientRect(); x0 = Math.max(x0, q.left); y0 = Math.max(y0, q.top); x1 = Math.min(x1, q.right); y1 = Math.min(y1, q.bottom); }
      return {left: x0, top: y0, width: Math.max(0, x1 - x0), height: Math.max(0, y1 - y0)}; };
    return [...post.querySelectorAll('img, video')].map(e => [e, seen(e)])
      .filter(([e, r]) => r.width >= 150 && r.height >= 150 && r.top + r.height > 0 && r.top < innerHeight * 3); }"""


async def _media_loaded(page, post_sel: str) -> list[dict]:
    """Wait (up to MEDIA_WAIT_MS) until each picture of the post is decoded (complete, naturalWidth > 0) and each video
    has a frame (readyState >= 2); then their boxes in page coordinates, for blank()."""
    try:
        await page.wait_for_function(f"""(sel) => ({_MEDIA_JS})(sel).every(([e]) =>
            e.tagName === 'VIDEO' ? e.readyState >= 2 : e.complete && e.naturalWidth > 0)""", arg=post_sel, timeout=MEDIA_WAIT_MS)
    except Exception:  # noqa: BLE001  still loading: blank() looks at what the shot shows
        pass
    # loaded is not drawn: Instagram's photo counted as complete while the shot still showed black (live, 2026-12-05); its
    # decode() resolves only once it can be painted, then two frames so it is on screen
    try:
        await page.evaluate(f"""(sel) => Promise.race([
            Promise.all(({_MEDIA_JS})(sel).filter(([e]) => e.tagName === 'IMG').map(([e]) => e.decode().catch(() => null))),
            new Promise(ok => setTimeout(ok, {MEDIA_WAIT_MS}))])
          .then(() => new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(ok))))""", post_sel)
    except Exception:  # noqa: BLE001  the page moved on: blank() still judges the shot
        pass
    return await page.evaluate(f"""(sel) => ({_MEDIA_JS})(sel).map(([e, r]) =>
        ({{x: r.left + scrollX, y: r.top + scrollY, width: r.width, height: r.height, tag: e.tagName.toLowerCase(),
          ready: e.tagName === 'VIDEO' ? e.readyState : (e.complete && e.naturalWidth > 0 ? 4 : 0)}}))""", post_sel)


def blank(png: bytes, boxes: list[dict]) -> bool:
    """True when the shot shows nothing where the post's media sits (`boxes`, in the shot's pixels): nearly all of it one
    flat colour (black before a photo is drawn, or a grey placeholder). No media found: False. Never let a black exhibit
    into a court document."""
    import io
    import numpy as np
    from PIL import Image
    g = np.asarray(Image.open(io.BytesIO(png)).convert("L"), dtype=np.float32)
    h, w = g.shape

    def cells(a):  # 16 px squares: their mean and spread
        a = a[: a.shape[0] // 16 * 16, : a.shape[1] // 16 * 16]
        if not a.size:
            return np.zeros(0), np.zeros(0)
        c = a.reshape(a.shape[0] // 16, 16, a.shape[1] // 16, 16).swapaxes(1, 2).reshape(-1, 256)
        return c.mean(1), c.std(1)
    flat = total = 0
    for b in boxes:
        x0, y0 = max(int(b["x"]), 0), max(int(b["y"]), 0)
        x1, y1 = min(int(b["x"] + b["width"]), w), min(int(b["y"] + b["height"]), h)
        mean, sd = cells(g[y0:y1, x0:x1])
        flat, total = flat + int((sd < 2).sum()), total + mean.size
    return total > 0 and flat / total > 0.9  # live: the black shot 0.996, a real night photo 0.08


async def _age_gate(page) -> bool:
    """TikTok's "When's your birthday?" form: AGE_GATE picked from its own three lists, then its Next. True if answered."""
    from . import browser
    lists = page.locator("[data-e2e=select-container]")
    if await lists.count() != 3 or not await lists.first.is_visible():
        return False
    for i, value in enumerate(AGE_GATE):
        await lists.nth(i).click(timeout=3000)
        await browser.pause(0.3, 0.7)
        await page.locator("[role=option]").filter(has_text=re.compile(rf"^\s*{value}\s*$")).first.click(timeout=3000)
        await browser.pause(0.3, 0.7)
    await page.locator("[data-e2e=next-button]").first.click(timeout=3000)
    await browser.pause(1.5, 2.5)
    return True


async def _dismiss(page) -> bool:
    """Close whatever box covers the post: its own Skip, Continue as guest, Got it, Not now or Close; TikTok's age check
    answered (_age_gate). Only when none of those is there, a small X in the box's top-right corner. True if one was."""
    from . import browser
    hit = await _age_gate(page)
    # one question for every way out at once; only when one is there are they tried in order (16 round trips a pass,
    # up to 10 passes a shot, were half of every screenshot's time with 12 tabs open: 2026-12-17, 1,410 calls, 812 s)
    words = page.get_by_text(re.compile(rf"^\s*(?:{'|'.join(map(re.escape, WORDS))})\s*$"))
    there = await page.locator(", ".join(CLOSE)).count() or await words.count()
    for sel in (CLOSE + [page.get_by_text(w, exact=True) for w in WORDS]) if there else []:
        found = page.locator(sel) if isinstance(sel, str) else sel
        for i in range(min(await found.count(), 6)):  # the first one a person can see
            el = found.nth(i)
            if await el.is_visible():
                try:
                    await el.click(timeout=2000)
                except Exception:  # noqa: BLE001  something else on top took the click: the next way out
                    continue
                await browser.pause(0.6, 1.1)
                hit = True
                hit = await _age_gate(page) or hit  # Skip on TikTok leads straight to its age check
                break
    if not hit:
        hit = await page.evaluate("""() => {  // a box's own small close X in its top-right corner (never a back arrow)
            for (const m of document.querySelectorAll('[data-e2e=login-modal], [role=dialog]')) {
                const r = m.getBoundingClientRect();
                if (!r.width) continue;
                const x = [...m.querySelectorAll('div,button,svg')].find(e => { const b = e.getBoundingClientRect();
                    return b.width <= 32 && b.height <= 32 && b.width >= 16 && b.top - r.top < 40 && r.right - b.right < 40; });
                if (x) { x.dispatchEvent(new MouseEvent('click', {bubbles: true})); return true; }
            }
            return false; }""")
    await page.keyboard.press("Escape")
    return hit


def _union(a: dict, b: dict) -> dict:
    x0, y0 = min(a["x"], b["x"]), min(a["y"], b["y"])
    x1, y1 = max(a["x"] + a["width"], b["x"] + b["width"]), max(a["y"] + a["height"], b["y"] + b["height"])
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}


if __name__ == "__main__":  # python -m hunt.postshot <url> <platform> <out.png>: one shot, logged out
    import sys
    r = asyncio.run(shoot(sys.argv[1], sys.argv[2], signed=False))
    if r.get("png"):
        open(sys.argv[3], "wb").write(r["png"])
    print({k: v for k, v in r.items() if not k.endswith("png")})
