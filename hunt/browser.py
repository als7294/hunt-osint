"""The Hunt Browser : a browser window Hunt starts for the investigator to use the platforms in,
logged in as herself, with Hunt Capture preloaded and already paired. Observe-only: a plain process she drives.
No automation driver, no remote-debugging port (a local port would let any process take over her sessions), no
automation flags, no stealth or fingerprint tricks.

It runs the Chrome for Testing that Playwright installed for Hunt's evidence screenshots. Branded Chrome 137+
ignores --load-extension; Chrome for Testing doesn't, and it plays H.264/AAC video. It uses a profile of its own
under HUNT_HOME/browser/profile, so her logins persist. Hunt never reads that profile's cookies: the extension
reports only whether each platform's sign-in cookie exists.
"""

import base64
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from . import extension
from .case import HOME
from .seed import now

ROOT = HOME / "browser"
PROFILE = ROOT / "profile"
EXTENSION_DIR = ROOT / "extension"  # a copy of extension/, plus pairing.json for this Hunt
STATUS = ROOT / "signins.json"
STOPS = ROOT / "stops.json"  # stops from the revocation watcher; each clears on the next attempt on that platform
ACCOUNTS = ROOT / "accounts.json"  # the handle she signed in as, per platform, for "logged in as <handle>"
GUIDED = ROOT / "guided.json"  # guided mode's switch, as she set it in Hunt
LOG = ROOT / "audit.jsonl"  # this computer's own audit lines: stops, resumes, guided mode on/off, sign-ins after a stop
STOP_MESSAGE = "{platform} showed {reason}. Hunt Capture paused {platform}; it carries on with your next capture there."
AUTO_MESSAGE = "{platform} showed {reason} to Hunt's own automatic reads. Hunt paused {platform}; the next read carries on."
SOURCE = Path(__file__).resolve().parent.parent / "extension"
PLATFORMS = {  # key → (shown as, login page for onboarding's "Sign in")
    "facebook": ("Facebook", "https://www.facebook.com/login/"),
    "instagram": ("Instagram", "https://www.instagram.com/accounts/login/"),
    "tiktok": ("TikTok", "https://www.tiktok.com/login"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/login"),
    "x": ("X", "https://x.com/i/flow/login"),
}
NAMES = {k: label for k, (label, _) in PLATFORMS.items()} | {"youtube": "YouTube", "reddit": "Reddit", "threads": "Threads",
                                                             "snapchat": "Snapchat"}
STATES = ("signed_in", "signed_out", "unknown")
BINARIES = ("Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing", "Chromium.app/Contents/MacOS/Chromium",
            "chrome", "chrome.exe")
class SshBrowser(RuntimeError):
    """A browser was about to start inside an ssh session on Windows."""


def guard() -> None:
    """Refuse to start any browser from an ssh session on Windows. A key-only ssh logon holds no password, so every
    Chrome-family launch in it fails one Windows sign-in as the owner and 10 lock his account (locked 3 times, 2026-12-04;
    Security log 4625: msedge.exe and Playwright's own chrome.exe). Browsers run in the Hunt task or scripts/pc-run.ps1."""
    if sys.platform == "win32" and (os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_CLIENT")):
        raise SshBrowser("no browser from an ssh session on this PC (it locks the owner's account): use scripts/pc-run.ps1")


# Headless builds to try, in order. On Windows only Playwright's headless shell (channel None): the full chrome-win64
# build failed one Windows sign-in as the owner per launch even inside his own session (Security 4625, 2026-12-04, 16:13 and
# 16:15, from the Hunt task and pc-run), while the headless shell gave 0. Elsewhere full Chromium first (new headless).
CHANNELS = (None,) if sys.platform == "win32" else ("chromium", None)


def shell_exe() -> dict:
    """On Windows, Playwright's headless shell as executable_path: a persistent context with no channel still started the
    full chrome-win64 build (4625 at 16:22, 2026-12-04). Elsewhere nothing (Playwright picks)."""
    if sys.platform != "win32":
        return {}
    root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or "~/AppData/Local/ms-playwright").expanduser()
    exe = next(iter(sorted(root.glob("chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"),
                           reverse=True)), None)
    if exe is None:
        raise RuntimeError("Playwright's headless shell is missing: run `playwright install chromium`")
    return {"executable_path": str(exe)}

# Every Chromium Hunt starts gets these. Chrome-family browsers started from ssh on the host PC re-check the owner's Windows
# password through the OS password store; each failed check counts toward the 10-try lockout (locked 12-04, 3 times).
NO_OS_AUTH = ["--password-store=basic", "--use-mock-keychain",
              "--disable-features=PasswordManagerOnboarding,PasswordLeakDetection,PasswordManagerEnabled"]
_proc: subprocess.Popen | None = None
_active: str | None = None  # the case the browser was last opened for; the extension preselects it
# Capture on or off, and into which case: set from Hunt's screens or the extension's popup, mirrored by the other.
# In memory, so capture is off whenever Hunt starts.
_capture: dict = {"case": None, "on": False, "since": None}
_problems: list[dict] = []  # the extension's latest errors, newest last, so Hunt can say capture is failing


def chromium() -> Path | None:
    """Playwright's browser build (Chrome for Testing, or Chromium in older Playwright), newest first."""
    default = {"darwin": "~/Library/Caches/ms-playwright", "win32": "~/AppData/Local/ms-playwright"}.get(sys.platform,
                                                                                                       "~/.cache/ms-playwright")
    root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or default).expanduser()
    builds = sorted(root.glob("chromium-*"), key=lambda p: int(p.name.rsplit("-", 1)[1]) if p.name.rsplit("-", 1)[1].isdigit() else 0,
                    reverse=True)
    return next((d / name for b in builds for d in b.iterdir() if d.is_dir() for name in BINARIES if (d / name).is_file()), None)


def extension_id() -> str:
    """Hunt Capture's id, fixed by the manifest's public key: the key's SHA-256, first 32 hex digits as a–p."""
    key = json.loads((SOURCE / "manifest.json").read_text(encoding="utf-8"))["key"]
    return hashlib.sha256(base64.b64decode(key)).hexdigest()[:32].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))


def running() -> bool:
    """Is the Hunt Browser open? Ours if this Hunt started it, else the profile's SingletonLock ('host-pid')."""
    if _proc is not None and _proc.poll() is None:
        return True
    try:
        pid = int(os.readlink(PROFILE / "SingletonLock").rsplit("-", 1)[1])
        os.kill(pid, 0)
        return True
    except (OSError, ValueError, IndexError):
        return False


def prepare(port: int) -> Path:
    """The extension copy beside the profile, with pairing.json: this Hunt's port and the capture key, so it pairs
    itself. The copy is refreshed only while the browser is closed; the key is kept while it still matches."""
    ROOT.mkdir(parents=True, exist_ok=True)
    if not running():
        shutil.rmtree(EXTENSION_DIR, ignore_errors=True)
        shutil.copytree(SOURCE, EXTENSION_DIR)
        _stamp(EXTENSION_DIR)
    pairing, origin = EXTENSION_DIR / "pairing.json", f"chrome-extension://{extension_id()}"
    try:
        key = json.loads(pairing.read_text(encoding="utf-8"))["key"]
    except (OSError, ValueError, KeyError):
        key = None
    if not (key and extension.holds(origin, key)):
        key = extension.grant(origin, "Hunt Browser")
    fd = os.open(pairing, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"port": port, "key": key, "hunt_browser": True}, f)
    return EXTENSION_DIR


def _stamp(folder: Path) -> None:
    """Name the copy's service worker after its code, and give it a matching version. For an extension loaded
    with --load-extension, Chrome keeps running the worker script it cached on that profile, even after a version
    bump; only a new script name makes it load the new code (tested on Chrome for Testing 156, 2026-10-29)."""
    digest = hashlib.sha256()
    for f in sorted(SOURCE.rglob("*")):
        if f.is_file():
            digest.update(f.relative_to(SOURCE).as_posix().encode() + b"\0" + f.read_bytes())
    code = digest.hexdigest()
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    worker = f"background-{code[:12]}.js"
    (folder / manifest["background"]["service_worker"]).rename(folder / worker)
    manifest["background"]["service_worker"] = worker
    base = ".".join(manifest["version"].split(".")[:3])
    manifest["version"] = f"{base}.{int(code, 16) % 65535 + 1}"  # Chrome: up to 4 parts, each ≤ 65535
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


def repoint(port: int) -> None:
    """Point an existing pairing.json at this Hunt's port (Hunt binds a new one each start), keeping its key, so an
    open Hunt Browser finds Hunt again. No case or user state changes."""
    pairing = EXTENSION_DIR / "pairing.json"
    try:
        saved = json.loads(pairing.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if saved.get("port") != port:
        tmp = pairing.with_suffix(".part")
        tmp.write_text(json.dumps(saved | {"port": port}), encoding="utf-8")
        tmp.chmod(0o600)
        os.replace(tmp, pairing)


def open_url(url: str, port: int, case: str | None = None, size: tuple[int, int] | None = None) -> dict:
    """Open a page in the Hunt Browser, starting it if it isn't open (a second launch hands the page to the
    running one). `size` (width, height) sets the window when it starts, to sit beside Hunt's. Raises ValueError for
    anything but http(s), LookupError when no browser is installed."""
    global _proc, _active
    if not re.match(r"https?://[^\s]+$", url or ""):
        raise ValueError("only http and https pages open in the Hunt Browser")
    exe = chromium()
    if not exe:
        raise LookupError("the Hunt Browser needs Playwright's browser: run `uv run playwright install chromium`")
    started = not running()
    prepare(port)
    _active = case or _active
    window = [f"--window-size={size[0]},{size[1]}"] if size and started else []
    guard()
    proc = subprocess.Popen([str(exe), f"--user-data-dir={PROFILE}", f"--load-extension={EXTENSION_DIR}",
                             "--no-first-run", "--no-default-browser-check", *NO_OS_AUTH, *window, url],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    if started:
        _proc = proc
    return {"opened": url, "started": started}


def active_case() -> str | None:
    return _active


def capture() -> dict:
    return dict(_capture)


def set_capture(case: str | None, on: bool) -> dict:
    """Turn capture on (into `case`) or off. Off without a case."""
    global _active
    on = bool(on) and bool(case)
    _capture.update(case=case or _capture["case"], on=on, since=now())
    _active = _capture["case"] or _active
    return capture()


def accounts() -> dict:
    """platform key ("facebook") → the handle she said she signs in with there."""
    return _read(ACCOUNTS)


def set_accounts(handles: dict) -> dict:
    """Her handles per platform."""
    clean = {p: str(h).strip().lstrip("@")[:100] for p, h in handles.items()
             if p in NAMES and isinstance(h, str) and h.strip()}
    _write(ACCOUNTS, clean)
    return clean


def stops() -> dict:
    """platform ("Facebook") → {ts, reason, url, message}: where capture, and Hunt's automatic reads, are stopped."""
    return _read(STOPS)


def stopped(url: str | None) -> dict | None:
    """None: the check every reader and recorder makes. A stop on this address's platform lasts until the next attempt,
    which is this one: it's cleared (and logged) here, and the attempt goes ahead."""
    platform = extension.platform(re.sub(r"^http://", "https://", str(url or ""))) or ""
    if platform in stops():
        resume(platform, _capture_case())
    return None


def stop(platform: str, reason: str, url: str | None = None, case=None, automatic: bool = False) -> dict:
    """Stop: capture and automatic reads on that platform pause until the next attempt there (stopped()). Always written
    to this computer's log, and audited in `case` and in every open case with a confirmed account on that platform.
    `automatic`: found by Hunt's own reads, not in her browser."""
    entry = {"ts": now(), "reason": reason, "url": url,
             "message": (AUTO_MESSAGE if automatic else STOP_MESSAGE).format(platform=platform, reason=reason)}
    _write(STOPS, stops() | {platform: entry})
    _log("capture hard stop", {"platform": platform} | entry)
    for c in _cases(platform, case):
        c.audit("capture hard stop", {"platform": platform} | entry)
    problem(entry["message"])
    return entry


def resume(platform: str, case=None) -> dict:
    left = {k: v for k, v in stops().items() if k != platform}
    _write(STOPS, left)
    _log("capture resumed", {"platform": platform})
    if case is not None:
        case.audit("capture resumed", {"platform": platform})
    return left


def guided() -> dict:
    """Guided mode's switch: {on, acknowledged, note, ts}, as she set it in Hunt (off until then)."""
    return {"on": False, "acknowledged": False, "note": None, "ts": None} | _read(GUIDED)


def set_guided(on: bool, acknowledged: bool = False, note: str | None = None, case=None) -> dict:
    entry = {"on": bool(on), "acknowledged": bool(on), "note": str(note or "").strip()[:300] or None,
             "ts": now()}
    _write(GUIDED, entry)
    _log(f"guided mode {'on' if on else 'off'}", entry)
    if case is not None:
        case.audit(f"guided mode {'on' if on else 'off'}", entry)
    return entry


def her_click(what: str, url: str) -> None:
    """She confirmed one of her own contact clicks (follow, like, message...) that Hunt Capture asked about."""
    detail = {"what": str(what)[:80], "url": str(url)[:500], "platform": extension.platform(url)}
    _log("contact click allowed", detail)
    if c := _capture_case():
        c.audit("contact click allowed", detail)


def _log(action: str, detail: dict) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": now(), "action": action} | detail, ensure_ascii=False) + "\n")


def _cases(platform: str, case=None) -> list:
    """`case`, and every open case with a confirmed account on `platform`, each once."""
    from .case import Case, all_cases
    found = {case.name: case} if case is not None else {}
    for slug in all_cases():
        try:
            c = found.get(slug) or Case.open(slug)
        except LookupError:
            continue
        if slug not in found and not c.status()["closed"] and any(extension.platform(a) == platform
                                                                 for a in extension.confirmed(c)):
            found[slug] = c
    return list(found.values())


def _capture_case():
    from .case import Case
    try:
        return Case.open(_capture["case"]) if _capture["case"] else None
    except LookupError:
        return None


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def problem(message: str) -> None:
    _problems.append({"ts": now(), "message": str(message)[:300]})
    del _problems[:-20]


def record(signins: dict) -> dict:
    """The extension's report: for each platform, does its sign-in cookie exist. States only, never cookie values."""
    clean = {p: signins[p] for p in PLATFORMS if signins.get(p) in STATES}
    if not clean:
        raise ValueError(f"expected {{platform: {'|'.join(STATES)}}} for {', '.join(PLATFORMS)}")
    if isinstance(signins.get("pinned"), bool):  # is Hunt Capture on the toolbar, where its REC badge shows
        clean["pinned"] = signins["pinned"]
    before = _read(STATUS)
    for p in PLATFORMS:  # signed in again on a stopped platform: the same account, or another one; either way, say so
        if NAMES[p] in stops() and before.get(p) == "signed_out" and clean.get(p) == "signed_in":
            message = f"You signed in to {NAMES[p]} again after a hard stop. Use no other account, and tell Example."
            problem(message)
            _log("sign-in after hard stop", {"platform": NAMES[p]})
            if c := _capture_case():
                c.audit("sign-in after hard stop", {"platform": NAMES[p], "message": message})
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = STATUS.with_suffix(".part")
    tmp.write_text(json.dumps(clean | {"checked_at": now()}), encoding="utf-8")
    os.replace(tmp, STATUS)
    return status()


def status() -> dict:
    """{facebook…x: signed_in|signed_out|unknown, checked_at, browser: {available, running, version, profile, pinned},
    capture: {case, on, since}, problems: [{ts, message}], stopped: {platform: {ts, reason, url, message}},
    accounts: {platform: handle}, guided: {on, note, ts}, logins: [{platform, label, url}]} for the onboarding and
    startup screens."""
    try:
        saved = json.loads(STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    exe = chromium()
    return ({p: saved.get(p, "unknown") for p in PLATFORMS} | {"checked_at": saved.get("checked_at")}
            | {"browser": {"available": bool(exe), "running": running(), "version": _version(exe), "profile": PROFILE.exists(),
                           "pinned": saved.get("pinned")},
               "capture": capture(), "problems": list(_problems), "stopped": stops(), "accounts": accounts(),
               "guided": guided(),
               "logins": [{"platform": p, "label": label, "url": url} for p, (label, url) in PLATFORMS.items()]})


def sign_out() -> str | None:
    """Move the profile (every login, cookie and history entry in it) to the Trash. Never deletes; refuses while
    the browser is open. Returns where it went, or None if there was no profile."""
    if running():
        raise RuntimeError("close the Hunt Browser first")
    if not PROFILE.exists():
        return None
    from .inbox import _trash  # Finder's Put Back works on it
    _trash(PROFILE)
    STATUS.unlink(missing_ok=True)
    return "Trash"


def _version(exe: Path | None) -> str | None:
    """The browser's version, read from its Info.plist (macOS) without running it."""
    if exe and exe.parent.name == "MacOS":
        try:
            return plistlib.loads((exe.parent.parent / "Info.plist").read_bytes()).get("CFBundleShortVersionString")
        except (OSError, plistlib.InvalidFileException):
            return None
    return None


# The engine: Hunt's own headless, signed-in browser 
#
# One long-lived persistent Chromium context in new headless mode, profile under HUNT_HOME/browser/engine, started
# lazily on the first call and shared by every collector and the live panel. Playwright objects belong to the event
# loop that started them: call() runs work on that loop from anywhere, and a dead browser or loop is relaunched.
# Signed-in use is read-only by construction: _guard aborts every like, follow, comment, message, friend request and
# Story-seen request in every tab, the human's included.

import asyncio  # noqa: E402
import random  # noqa: E402
import secrets  # noqa: E402

ENGINE = ROOT / "engine"
VIEWPORT = {"width": 1280, "height": 860}
WRITES = re.compile(  # requests that would act on, or show the viewer to, the subject; never sent
    r"friendships/(?:create|destroy|approve)|/web/(?:likes|comments|friendships)/|/media/\d+/(?:like|unlike|comment|save)/|"
    r"/stories/|reel/seen|/seen/|/direct_v2/|/(?:FavoriteTweet|CreateTweet|CreateRetweet|CreateBookmark|DeleteTweet)\b|"
    r"/1\.1/(?:friendships/create|dm/|favorites/create|blocks/create)|/api/commit/|/api/comment/publish|"
    r"/voyager/api/.*(?:follow|reactions|socialActions|invitation)|/ajax/add_friend|/messaging/send", re.I)
LOGIN_PAGE = re.compile(r"/(?:accounts/)?log ?in|/signin|/i/flow/login|/checkpoint|/challenge|/authwall|login\.php", re.I)
MUTATION = re.compile(r"Mutation\b|friendly_name=\w*Mutation", re.I)  # a GraphQL write (Meta, X, Threads name theirs so)
_engine: dict = {"pw": None, "ctx": None, "loop": None}
_tabs: dict = {}  # tab id → Tab
_paused: dict = {}  # platform → {reason, tab, since}: a human check is waiting on that platform


class Tab:
    def __init__(self, page, platform: str | None):
        self.id, self.page, self.platform = secrets.token_hex(6), page, platform
        self.cdp, self.queues, self.last = None, set(), None  # last: the newest frame, for a viewer that joins late


def can_spawn() -> bool:
    """Whether the running loop can start the browser: on Windows a selector loop (a process that imported curl_cffi or
    maigret, the host PC 2026-12-04) can't start subprocesses, so Playwright dies with NotImplementedError."""
    return os.name != "nt" or not isinstance(asyncio.get_running_loop(), asyncio.SelectorEventLoop)


def _own_loop() -> asyncio.AbstractEventLoop:
    """The browser's own loop on its own thread (Proactor on Windows), started once and kept for the engine's life."""
    loop = _engine.get("own")
    if loop is None or loop.is_closed():
        loop = getattr(asyncio, "ProactorEventLoop", asyncio.new_event_loop)()
        threading.Thread(target=loop.run_forever, name="hunt-browser", daemon=True).start()
        _engine["own"] = loop
    return loop


async def call(fn, *args, **kw):
    """Run `fn(*args)` on the engine's loop (from any loop or thread) and return its result. A loop that can't start
    the browser hands the work to the browser's own thread."""
    loop, here = _engine["loop"], asyncio.get_running_loop()
    if (loop is None or not loop.is_running()) and not can_spawn():
        loop = _own_loop()
    if loop is not None and loop is not here and (loop.is_running() or loop is _engine.get("own")):
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(fn(*args, **kw), loop))
    return await fn(*args, **kw)


async def engine():
    """The shared context, launched on first use and again after it died."""
    ctx, loop = _engine["ctx"], asyncio.get_running_loop()
    if ctx is not None and _engine["loop"] is loop and _alive(ctx):
        return ctx
    await _reset()
    from playwright.async_api import async_playwright
    guard()
    pw = await async_playwright().start()
    ENGINE.mkdir(parents=True, exist_ok=True)
    common = dict(headless=True, viewport=VIEWPORT, user_agent=_ua(), locale="en-US", accept_downloads=False,
                  args=["--mute-audio", "--no-first-run", "--no-default-browser-check", "--autoplay-policy=user-gesture-required", *NO_OS_AUTH])
    # never channel "chrome"/"msedge": the installed browser, started from ssh on the host PC, fails a Windows sign-in
    # per launch and ~10 lock the owner's account (12-04, twice). Only Playwright's own builds.
    for channel in CHANNELS:  # new headless needs full Chromium; on Windows only the shell (see CHANNELS)
        try:
            ctx = await pw.chromium.launch_persistent_context(str(ENGINE), **common, **shell_exe(), **({"channel": channel} if channel else {}))
            break
        except Exception as e:  # noqa: BLE001  that build isn't installed: try the next
            err = e
    else:
        await pw.stop()
        raise LookupError(f"no Chromium for the Hunt Browser ({err}); run `playwright install chromium`")
    await ctx.route(lambda url: bool(WRITES.search(url)) or "graphql" in url, _guard)
    ctx.on("close", lambda _: _engine.update(ctx=None))
    _engine.update(pw=pw, ctx=ctx, loop=loop)
    _log("engine started", {"channel": ctx.browser.version if ctx.browser else None})
    return ctx


def _alive(ctx) -> bool:
    try:
        return bool(ctx.pages is not None) and not _engine["loop"].is_closed()
    except Exception:  # noqa: BLE001
        return False


async def _reset():
    for tab in list(_tabs.values()):
        for q in tab.queues:
            q.put_nowait(None)
    _tabs.clear()
    ctx, pw, cl = _engine["ctx"], _engine["pw"], _engine.get("clean")
    _engine.update(ctx=None, pw=None, loop=None, clean=None)
    for closer in (getattr(cl, "close", None), getattr(getattr(cl, "browser", None), "close", None), getattr(ctx, "close", None),
                   getattr(pw, "stop", None)):
        try:
            closer and await closer()
        except Exception:  # noqa: BLE001  already gone, or its loop is
            pass


async def clean():
    """A second, cookie-free browser for logged-out reads: whatever she signed in to, a page opened here is a stranger's
    visit. Started on first use beside the engine, closed with it."""
    if _engine.get("clean") is not None and _engine["loop"] is asyncio.get_running_loop():
        return _engine["clean"]
    await engine()
    pw = _engine["pw"]
    guard()
    for channel in CHANNELS:  # never the installed Chrome, never full Chromium on Windows: see CHANNELS
        try:
            b = await pw.chromium.launch(headless=True, args=["--mute-audio", *NO_OS_AUTH], **shell_exe(), **({"channel": channel} if channel else {}))
            break
        except Exception as e:  # noqa: BLE001
            err = e
    else:
        raise LookupError(f"no Chromium for logged-out reads ({err})")
    ctx = await b.new_context(viewport=VIEWPORT, user_agent=_ua(), locale="en-US")
    await ctx.route(lambda url: bool(WRITES.search(url)) or "graphql" in url, _guard)
    _engine["clean"] = ctx
    return ctx


async def shutdown():
    """Close the engine (server stop, or a restart)."""
    if _engine["loop"] is asyncio.get_running_loop():
        await _reset()


def _ua() -> str:
    from .sources._api import UA
    return UA


async def _guard(route):
    req = route.request
    if WRITES.search(req.url) or (req.method == "POST" and MUTATION.search(req.post_data or "")):
        _log("write blocked", {"url": req.url.split("?")[0][:200], "method": req.method})
        return await route.abort("blockedbyclient")
    await route.continue_()


def blocked(url: str, post_data: str = "", method: str = "GET") -> bool:
    """Would _guard block this request? (for tests and the panel)."""
    return bool(WRITES.search(url) or (method == "POST" and MUTATION.search(post_data)))


async def tab(platform: str | None = None, url: str | None = None) -> Tab:
    """The platform's one tab (made on first use), or a new tab for `url`'s platform. Navigates to `url` if given."""
    from . import public
    if os.environ.get("HUNT_OFFLINE") == "1":  # offline checks never launch a browser: a walled site's wait outlived the test client
        raise RuntimeError("Hunt is offline: no live pages")
    platform = platform or (public.site(url) if url else None)
    ctx = await engine()
    t = next((t for t in _tabs.values() if platform and t.platform == platform and not t.page.is_closed()), None)
    if t is None:
        t = Tab(await ctx.new_page(), platform)
        _tabs[t.id] = t
        t.page.on("close", lambda _: _tabs.pop(t.id, None))
    if url:
        await t.page.goto(url, wait_until="domcontentloaded", timeout=45_000)
    return t


def get_tab(tab_id: str) -> Tab:
    t = _tabs.get(tab_id)
    if t is None or t.page.is_closed():
        raise LookupError("no such tab")
    return t


def tabs() -> list[dict]:
    return [{"tab": t.id, "platform": t.platform, "url": t.page.url} for t in _tabs.values() if not t.page.is_closed()]


async def close_tab(tab_id: str) -> None:
    t = _tabs.pop(tab_id, None)
    if t:
        await _unwatch(t)
        await t.page.close()


# The live panel: screencast frames out, input in

async def watch(t: Tab) -> asyncio.Queue:
    """A queue of frames {jpeg (base64), width, height, url} for one viewer; None ends it. Starts the screencast for the first."""
    q = asyncio.Queue(maxsize=3)
    t.queues.add(q)
    if t.cdp is None:
        t.cdp = await t.page.context.new_cdp_session(t.page)
        t.cdp.on("Page.screencastFrame", lambda f: _frame(t, f))
        await _cast(t)
    if t.last:
        q.put_nowait(t.last)
    return q


QUALITY = 60  # JPEG quality of the panel's picture: text stays sharp, a frame is a third smaller than at 80


async def _cast(t: Tab) -> None:
    size = t.page.viewport_size or VIEWPORT
    await t.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": QUALITY, "maxWidth": size["width"],
                                              "maxHeight": size["height"], "everyNthFrame": 1})


async def resize(t: Tab, width: int, height: int) -> None:
    """Size the tab's page to the panel showing it, so every frame is exactly as big as it's drawn."""
    w, h = max(360, min(int(width), 1600)), max(400, min(int(height), 1200))
    if t.page.viewport_size != {"width": w, "height": h}:
        await t.page.set_viewport_size({"width": w, "height": h})
        if t.cdp is not None:
            await t.cdp.send("Page.stopScreencast")
            await _cast(t)


async def unwatch(t: Tab, q: asyncio.Queue) -> None:
    t.queues.discard(q)
    if not t.queues:
        await _unwatch(t)


async def _unwatch(t: Tab) -> None:
    for q in t.queues:
        q.put_nowait(None)
    t.queues.clear()
    if t.cdp is not None:
        try:
            await t.cdp.send("Page.stopScreencast")
            await t.cdp.detach()
        except Exception:  # noqa: BLE001  the page already closed
            pass
        t.cdp = None


def _frame(t: Tab, f: dict) -> None:
    asyncio.ensure_future(t.cdp.send("Page.screencastFrameAck", {"sessionId": f["sessionId"]}))
    meta = f.get("metadata") or {}
    w, h = round(meta.get("deviceWidth") or VIEWPORT["width"]), round(meta.get("deviceHeight") or VIEWPORT["height"])
    t.last = {"jpeg": f["data"], "width": w, "height": h, "url": t.page.url}  # the app's live panel reads these names
    for q in t.queues:
        if q.full():  # a slow viewer gets the newest frame, not a backlog
            q.get_nowait()
        q.put_nowait(t.last)


KEYS = re.compile(r"^(?:(?:Control|Shift|Alt|Meta)\+)*(?:[\x20-\x7e]|F\d{1,2}|Enter|Tab|Backspace|Delete|Escape|Arrow(?:Up|Down|Left|Right)|"
                  r"Home|End|PageUp|PageDown|Space)$")


async def send_input(t: Tab, ev: dict) -> None:
    """One input event from the panel, in page CSS pixels: click|move|down|up|wheel|key|text|back|forward|reload|goto.
    Typed text is never logged or stored."""
    kind, page = ev.get("type"), t.page
    x, y = float(ev.get("x") or 0), float(ev.get("y") or 0)
    button = ev.get("button") if ev.get("button") in ("left", "right", "middle") else "left"
    if kind == "click":
        await page.mouse.click(x, y, button=button, click_count=int(ev.get("count") or 1))
    elif kind == "move":
        await page.mouse.move(x, y)
    elif kind in ("down", "up"):
        await page.mouse.move(x, y)
        await (page.mouse.down if kind == "down" else page.mouse.up)(button=button)
    elif kind == "wheel":
        await page.mouse.move(x, y)
        await page.mouse.wheel(float(ev.get("deltaX") or 0), float(ev.get("deltaY") or 0))
    elif kind == "key":
        key = str(ev.get("key") or "")
        if not KEYS.match(key):
            raise ValueError("unknown key")
        await page.keyboard.press(key)
    elif kind == "text":  # typing and paste alike
        await page.keyboard.insert_text(str(ev.get("text") or "")[:5000])
    elif kind in ("back", "forward", "reload"):
        await getattr(page, {"back": "go_back", "forward": "go_forward", "reload": "reload"}[kind])()
    elif kind == "goto":
        url = str(ev.get("url") or "")
        if not re.match(r"https?://\S+$", url):
            raise ValueError("only http and https pages")
        await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
    else:
        raise ValueError(f"unknown input type {kind!r}")


# Collectors' manners: human pace, and human checks handed to a person

async def pause(lo: float = 0.8, hi: float = 2.2) -> None:
    await asyncio.sleep(random.uniform(lo, hi))


async def scroll(page, step: int = 1100) -> None:
    """One human-paced scroll: a jittered wheel turn, then a jittered wait."""
    await page.mouse.move(random.randint(300, 900), random.randint(300, 700))
    await page.mouse.wheel(0, step + random.randint(-250, 250))
    await pause()


GAP_S = 20  # seconds at least between two signed-in visits on one platform
_visits: dict = {}  # platform → when the last signed-in visit ended


PAGES_PER_DAY = 6  # signed-in page loads of one profile in a day


class VisitCap(ValueError):
    """This profile has had its signed-in visits for today."""


def _profile_key(platform: str, url: str) -> str:
    """platform:owner for a profile or one of its pages (posts, About tabs, a search inside it)."""
    from urllib.parse import parse_qs, urlparse
    u = urlparse(url)
    if pid := parse_qs(u.query).get("id"):
        return f"{platform}:{pid[0]}"
    first = next((x for x in u.path.split("/") if x), "")
    return f"{platform}:{first.lstrip('@').lower()}"


def _day_visits() -> dict:
    try:
        d = json.loads((ROOT / "visits.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return d if d.get("day") == now()[:10] else {"day": now()[:10], "pages": {}}


async def spaced(platform: str, url: str | None = None) -> None:
    """Wait until the last signed-in visit on this platform is GAP_S (plus a jitter) behind: short, spaced visits. With
    `url`, the page counts toward that profile's PAGES_PER_DAY; past it, VisitCap (the read waits for tomorrow)."""
    if url:
        d, key = _day_visits(), _profile_key(platform, url)
        if d["pages"].get(key, 0) >= PAGES_PER_DAY:
            raise VisitCap(f"{key.split(':', 1)[1]} has had {PAGES_PER_DAY} signed-in page loads today; the next read waits for tomorrow")
    wait = _visits.get(platform, 0) + GAP_S + random.uniform(0, 8) - asyncio.get_running_loop().time()
    if wait > 0:
        await asyncio.sleep(wait)
    if url:
        d = _day_visits()
        d["pages"][key] = d["pages"].get(key, 0) + 1
        ROOT.mkdir(parents=True, exist_ok=True)
        (ROOT / "visits.json").write_text(json.dumps(d), encoding="utf-8")
    _visits[platform] = asyncio.get_running_loop().time()  # spacing runs from each page load, not only from leave()


async def leave(t: Tab) -> None:
    """Step off the profile at once after a signed-in visit, and note when."""
    _visits[t.platform] = asyncio.get_running_loop().time()
    try:
        await t.page.goto("about:blank")
    except Exception:  # noqa: BLE001  the tab already closed
        pass


def paused() -> dict:
    return dict(_paused)


async def human_check(t: Tab, emit, timeout: float = 900) -> bool:
    """If the tab shows a login wall or an "are you human" page: pause its platform, emit needs_human (the panel opens
    this tab), and wait for a person to clear it. True when the page is clear (at once or later); False on timeout,
    when the platform is marked reconnect. Never tries to solve anything."""
    from . import vault
    hit = await _wall(t)
    if not hit:
        return True
    reason, label = hit[1], NAMES.get(t.platform, t.platform)
    login = bool(LOGIN_PAGE.search(t.page.url)) or "login" in reason
    if login and t.platform in vault.SITES and await vault.had_session(t.platform):  # her saved sign-in stopped working
        vault.mark(t.platform, "reconnect")
        reason = f"{label} signed Hunt out. Sign in again: Settings → Accounts → {label}"
    elif login:
        reason = f"{label} needs a sign-in for this. Sign in once: Settings → Accounts → {label}"
    else:
        reason = f"{label} wants a person to confirm it's not a robot. Open it in the live panel and clear it"
    _paused[t.platform] = {"reason": reason, "tab": t.id, "since": now()}
    emit({"type": "needs_human", "platform": t.platform, "reason": reason, "tab": t.id})
    _log("needs human", {"platform": t.platform, "reason": reason})
    end = asyncio.get_running_loop().time() + timeout
    try:
        while asyncio.get_running_loop().time() < end:
            await asyncio.sleep(3)
            if not await _wall(t):
                emit({"type": "log", "message": f"{label}: cleared, carrying on"})
                vault.mark(t.platform, None)
                return True
        vault.mark(t.platform, "reconnect")
        return False
    finally:
        _paused.pop(t.platform, None)


async def _wall(t: Tab):
    from . import capture
    try:
        text = await t.page.inner_text("body", timeout=5000)
    except Exception:  # noqa: BLE001  still loading
        text = ""
    return capture.wall(None, t.page.url, text)
