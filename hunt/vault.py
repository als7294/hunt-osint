"""The accounts vault: which platforms the Hunt Browser is signed in to, read from its own cookies.

She signs in once through the live panel ; every collector then uses that session in the
background. Status per platform: connected (the sign-in cookie is there and unexpired), reconnect (a collector met a
login challenge since, or the cookie expired), not_connected. Cookie values never leave this module except into a
Netscape cookies file under HUNT_HOME/vault/ (owner-only), which yt-dlp and gallery-dl read with --cookies.
"""

import asyncio
import hashlib
import json
import os
import time
from datetime import UTC, datetime

from . import browser
from .case import HOME
from .seed import now

DIR = HOME / "vault"
STATE = DIR / "state.json"  # platform → {mark, last_used}; never a cookie
# platform → (label, cookie domains, the cookie that exists only when signed in, home page for the live check)
SITES = {
    "instagram": ("Instagram", ("instagram.com",), "sessionid", "https://www.instagram.com/"),
    "facebook": ("Facebook", ("facebook.com",), "c_user", "https://www.facebook.com/"),
    "x": ("X", ("x.com", "twitter.com"), "auth_token", "https://x.com/home"),
    "tiktok": ("TikTok", ("tiktok.com",), "sessionid", "https://www.tiktok.com/"),
    "threads": ("Threads", ("threads.com", "threads.net"), "sessionid", "https://www.threads.com/"),
    "linkedin": ("LinkedIn", ("linkedin.com",), "li_at", "https://www.linkedin.com/feed/"),
    "snapchat": ("Snapchat", ("snapchat.com",), "__Host-sc-a-auth-session", "https://web.snapchat.com/"),
    "youtube": ("YouTube", ("youtube.com", "google.com"), "SAPISID", "https://www.youtube.com/"),
    # Google, for email lookups (GHunt): signed in on Google's own EmbeddedSetup page, as GHunt's extension does
    "google": ("Google", ("google.com",), "SID", "https://myaccount.google.com/"),
}
LOGIN = {"instagram": "https://www.instagram.com/accounts/login/", "facebook": "https://www.facebook.com/login/",
         "x": "https://x.com/i/flow/login", "tiktok": "https://www.tiktok.com/login", "threads": "https://www.threads.com/login",
         "linkedin": "https://www.linkedin.com/login", "snapchat": "https://accounts.snapchat.com/accounts/v2/login",
         "youtube": "https://accounts.google.com/ServiceLogin?service=youtube&continue=https://www.youtube.com/",
         "google": "https://accounts.google.com/EmbeddedSetup"}


def _mine(cookie: dict, platform: str) -> bool:
    d = cookie.get("domain", "").lstrip(".")
    return any(d == s or d.endswith("." + s) for s in SITES[platform][1])


def signed_in(cookies: list[dict], platform: str) -> bool:
    """Is the platform's sign-in cookie there and unexpired? (-1: a session cookie.)"""
    name, t = SITES[platform][2], time.time()
    return any(c["name"] == name and _mine(c, platform) and c.get("value") and (c.get("expires", -1) in (-1, None) or c["expires"] > t)
               for c in cookies)


def _state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _save(state: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".part")
    tmp.write_text(json.dumps(state))
    os.replace(tmp, STATE)


def _sid(cookies: list[dict], platform: str) -> str | None:
    """A short fingerprint of the current sign-in (never the cookie itself): tells a new sign-in from the lapsed one."""
    c = next((c for c in cookies if c["name"] == SITES[platform][2] and _mine(c, platform) and c.get("value")), None)
    return hashlib.sha256(c["value"].encode()).hexdigest()[:12] if c else None


def _remember(platform: str, sid: str | None) -> dict:
    s = _state()
    p = s.setdefault(platform, {})
    if p.get("mark") == "reconnect" and sid and p.get("lapsed") != sid:  # she signed in again: a new session
        p["mark"] = None
    p.update(seen=True, sid=sid)
    _save(s)
    return p


def mark(platform: str, what: str | None) -> None:
    """'reconnect' after a login challenge (for the session in use now); None once it cleared."""
    s = _state()
    p = s.setdefault(platform, {})
    p["mark"] = what
    p["lapsed"] = p.get("sid") if what else None
    _save(s)


def used(platform: str) -> None:
    s = _state()
    s.setdefault(platform, {})["last_used"] = now()
    _save(s)


RECHECK = 6 * 3600  # seconds: a connected session is quietly re-checked this often, so a lapsed one shows by itself
_checking: set = set()
MESSAGES = {
    "connected": "Signed in. Hunt uses it in the background; nothing to do.",
    "reconnect": "{label} signed Hunt out (or wants a check). Click Sign in and do it once in the panel; Hunt carries on by itself.",
    "not_connected": "Not signed in. Hunt still finds and saves public posts; signing in reads more.",
}


async def status(check: bool = False) -> list[dict]:
    """[{platform, label, status: connected|not_connected|reconnect, message, last_used, checked_at, login, paused}]
    for every platform. `check`: load each connected platform's home page now and look for a login wall. Without it,
    a session not checked for RECHECK seconds is checked in the background (the next call shows the answer)."""
    cookies = await browser.call(_cookies)
    state, out = _state(), []
    for p, (label, *_rest) in SITES.items():
        mine, st = signed_in(cookies, p), state.get(p, {})
        had = any(_mine(c, p) and c["name"] == SITES[p][2] for c in cookies)  # there, but expired
        sid = _sid(cookies, p)
        if mine and (not st.get("seen") or st.get("sid") != sid):  # remembered until she disconnects: a site that
            st = _remember(p, sid)  # deletes a dead session's cookie still shows "signed Hunt out", never "not signed in"
        status = "connected" if mine else "reconnect" if had or st.get("seen") else "not_connected"
        if mine and st.get("mark") == "reconnect":
            status = "reconnect"
        if mine and status == "connected":
            if check:
                status = await _recheck(p)
            elif _stale(st.get("checked_at")) and p not in _checking:
                asyncio.ensure_future(_recheck(p))
        pause = browser.paused().get(p)
        out.append({"platform": p, "label": label, "status": status, "message": MESSAGES[status].format(label=label),
                    "handle": st.get("handle") if status != "not_connected" else None, "connect": p in CONNECT,
                    "last_used": st.get("last_used"), "checked_at": st.get("checked_at"), "login": LOGIN[p],
                    "paused": pause and {"reason": pause["reason"], "tab": pause["tab"]}})
    return out


def _stale(ts: str | None) -> bool:
    try:
        return (datetime.now(UTC) - datetime.fromisoformat(ts)).total_seconds() > RECHECK
    except (TypeError, ValueError):
        return True


async def _recheck(platform: str) -> str:
    """Load the platform's home page; a login wall means the session lapsed."""
    _checking.add(platform)
    try:
        lapsed = await browser.call(_live, platform)
    except Exception:  # noqa: BLE001  no answer is no verdict
        return "connected"
    finally:
        _checking.discard(platform)
    s = _state()
    s.setdefault(platform, {}).update(checked_at=now(), mark="reconnect" if lapsed else None)
    _save(s)
    browser._log("session check", {"platform": platform, "lapsed": lapsed})
    return "reconnect" if lapsed else "connected"


async def had_session(platform: str) -> bool:
    """Was it ever signed in (a sign-in cookie now, even expired, or seen before)? Tells "signed out" from "never"."""
    return bool(_state().get(platform, {}).get("seen")) or \
        any(_mine(c, platform) and c["name"] == SITES[platform][2] for c in await browser.call(_cookies))


async def connected(platform: str) -> bool:
    return signed_in(await browser.call(_cookies), platform) and _state().get(platform, {}).get("mark") != "reconnect"


async def _cookies() -> list[dict]:
    return await (await browser.engine()).cookies()


def ghunt_export(cookies: list[dict]) -> str | None:
    """GHunt's sign-in, built from the Hunt browser's own Google session the way GHunt's companion extension exports it:
    base64 of {"oauth_token", "cookies"}. The oauth_token cookie is what Google's EmbeddedSetup page sets once she is
    signed in. None when it isn't there yet. The value goes only to lookups.google_connect, never to a log or answer."""
    import base64
    tok = next((c["value"] for c in cookies if c["name"] == "oauth_token" and c.get("value")
                and c.get("domain", "").lstrip(".").endswith("google.com")), None)
    if not tok:
        return None
    jar = {c["name"]: c["value"] for c in cookies if c.get("domain", "").lstrip(".") == "google.com" and c.get("value")}
    return base64.b64encode(json.dumps({"oauth_token": tok, "cookies": jar}).encode()).decode()


async def google_ghunt() -> dict:
    """After she signed in to Google in the live panel: GHunt signed in from that session. {connected, message}."""
    from . import lookups
    encoded = ghunt_export(await browser.call(_cookies))
    if not encoded:
        return {"connected": False, "message": "Google didn’t finish signing in. Click Sign in with Google and sign in on the page that opens."}
    return await lookups.google_connect(encoded)


async def _live(platform: str) -> bool:
    """True when the home page asks for a password, or lands on a login page: the session is gone. Its own short-lived
    page, so a collector busy in the platform's tab isn't disturbed."""
    page = await (await browser.engine()).new_page()
    try:
        await page.goto(SITES[platform][3], wait_until="domcontentloaded", timeout=45_000)
        await page.wait_for_timeout(3000)
        return bool(browser.LOGIN_PAGE.search(page.url)) or await page.locator("input[type=password]").count() > 0
    finally:
        await page.close()


async def disconnect(platform: str) -> None:
    """Clear that platform's cookies from the Hunt Browser, and its exported cookies file."""
    async def clear():
        ctx = await browser.engine()
        for d in SITES[platform][1]:
            await ctx.clear_cookies(domain=d)
            await ctx.clear_cookies(domain="." + d)
    await browser.call(clear)
    (DIR / f"{platform}.cookies.txt").unlink(missing_ok=True)
    s = _state()
    s.pop(platform, None)
    _save(s)
    browser._log("vault disconnect", {"platform": platform})


async def export(platform: str) -> str | None:
    """Write the platform's cookies as a Netscape cookies file (yt-dlp / gallery-dl --cookies), owner-only. Its path,
    or None when not signed in there."""
    cookies = [c for c in await browser.call(_cookies) if _mine(c, platform)]
    if not signed_in(cookies, platform):
        return None
    DIR.mkdir(parents=True, exist_ok=True)
    path = DIR / f"{platform}.cookies.txt"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(netscape(cookies))
    os.chmod(path, 0o600)  # also when it already existed
    return str(path)


def netscape(cookies: list[dict]) -> str:
    lines = ["# Netscape HTTP Cookie File"]
    for c in cookies:
        d = c["domain"]
        lines.append("\t".join((d, "TRUE" if d.startswith(".") else "FALSE", c.get("path") or "/",
                                "TRUE" if c.get("secure") else "FALSE", str(int(c["expires"]) if (c.get("expires") or -1) > 0 else 0),
                                c["name"], c["value"])))
    return "\n".join(lines) + "\n"


# Connect without the live panel: Hunt's own browser fills the site's sign-in form with what she typed in Settings.
# The password is used once, in memory: never written to disk, a log, the audit trail or an answer, and scrubbed from
# any error. The panel opens only for a puzzle or a "was this you" step ("human"), which Hunt never tries to solve.

import re  # noqa: E402

CONNECT = {"instagram", "facebook", "tiktok"}
FORM = {"tiktok": "https://www.tiktok.com/login/phone-or-email/email"}  # else LOGIN[platform]
USER_FIELD = ("input[name=username]:visible, input[name=email]:visible, input[type=email]:visible, "
              "input[autocomplete*=username]:visible, input[type=text]:visible, input[type=tel]:visible")
CODE_FIELD = ("input[autocomplete=one-time-code]:visible, input[name*=code i]:visible, input[name=approvals_code]:visible, "
              "input[inputmode=numeric]:visible, input[maxlength='6']:visible, input[maxlength='8']:visible")
WRONG = re.compile(r"password (?:you entered |that you've entered |you've entered )?(?:was |is )?(?:incorrect|wrong)|wrong password|"
                   r"incorrect (?:password|account or password|username)|doesn.t match|couldn.t find (?:your|an) account|"
                   r"isn.t connected to an account|(?:account|user) doesn.t exist|no account (?:found|with)|check your username|"
                   r"invalid (?:username|password|credentials)|wrong credentials", re.I)
CODE_TEXT = re.compile(r"(?:6|six|8)-digit|security code|verification code|login code|confirmation code|enter the code|"
                       r"two-factor|2-step|authentication app|authenticator", re.I)
HUMAN = re.compile(r"captcha|puzzle|slider|drag the|verify (?:it's you|you(?:'re| are) human|to continue)|was this you|"
                   r"confirm (?:it's|that it's) you|suspicious|unusual (?:activity|login)|we noticed|help us confirm|"
                   r"select all|robot", re.I)
WHERE = re.compile(r"[^.\n]*(?:sent|texted|emailed|send|ending in|ending)[^.\n]{0,90}|[^.\n]*authenticat(?:or|ion) app[^.\n]{0,60}", re.I)
_pending: dict = {}  # platform → tab id waiting for a code


async def connect(platform: str, username: str, password: str, wait: float = 30) -> dict:
    """Sign Hunt's browser in to `platform` with her username and password: {status: connected|code|human|wrong,
    message, handle?, how?, tab?}."""
    label = SITES[platform][0]
    try:
        return await browser.call(_connect, platform, username, password, wait)
    except Exception as e:  # noqa: BLE001  never let a password reach an error message
        return {"status": "human", "message": f"{label}'s sign-in page didn't behave as expected; finish it in the panel. "
                f"({type(e).__name__}: {_scrub(str(e), password)[:120]})", "tab": _pending.get(platform)}


async def submit_code(platform: str, code: str, wait: float = 30) -> dict:
    if platform not in _pending:
        raise LookupError("no sign-in waiting for a code")
    try:
        return await browser.call(_code, platform, code, wait)
    except Exception as e:  # noqa: BLE001
        return {"status": "human", "message": f"{SITES[platform][0]} didn't take the code here; finish it in the panel. "
                f"({type(e).__name__})", "tab": _pending.get(platform)}


def _scrub(text: str, secret: str) -> str:
    return text.replace(secret, "•••") if secret else text


async def _connect(platform, username, password, wait):
    t = await browser.tab(platform, FORM.get(platform) or LOGIN[platform])
    page = t.page
    user = page.locator(USER_FIELD).first
    await user.wait_for(timeout=15_000)
    await user.fill(username)
    pw = page.locator("input[type=password]:visible").first
    await pw.fill(password)
    del password  # used once: nothing below holds it
    button = page.locator("[data-e2e=login-button]:visible, button[type=submit]:visible").first
    if await button.count() and await button.is_enabled():
        await button.click()
    else:
        await pw.press("Enter")
    return await _outcome(t, platform, username, wait)


async def _code(platform, code, wait):
    t = browser.get_tab(_pending[platform])
    field = t.page.locator(CODE_FIELD).first
    await field.fill(re.sub(r"\s", "", str(code))[:12])
    await field.press("Enter")
    return await _outcome(t, platform, _state().get(platform, {}).get("connecting"), wait)


async def _outcome(t, platform, username, wait) -> dict:
    """Watch the page after a submit until it says what happened."""
    label, page = SITES[platform][0], t.page
    s = _state()
    s.setdefault(platform, {})["connecting"] = username
    _save(s)
    end = asyncio.get_running_loop().time() + wait
    while asyncio.get_running_loop().time() < end:
        await asyncio.sleep(1)
        cookies = await (await browser.engine()).cookies()
        if signed_in(cookies, platform):
            _pending.pop(platform, None)
            handle = username.lstrip("@") if username and re.fullmatch(r"@?[\w.]{2,40}", username) else None
            st = _remember(platform, _sid(cookies, platform))
            s = _state()
            s[platform] |= {"mark": None, "handle": handle or st.get("handle"), "checked_at": now()}
            s[platform].pop("connecting", None)
            _save(s)
            browser._log("vault connect", {"platform": platform, "status": "connected"})
            return {"status": "connected", "handle": s[platform]["handle"], "message": f"Connected to {label}."}
        try:
            text = await page.inner_text("body", timeout=3000)
        except Exception:  # noqa: BLE001  mid-navigation
            continue
        if WRONG.search(text):
            browser._log("vault connect", {"platform": platform, "status": "wrong"})
            return {"status": "wrong", "message": f"{label} says the username or password is wrong."}
        if await page.locator(CODE_FIELD).count() and (CODE_TEXT.search(text) or "two_factor" in page.url or "checkpoint" in page.url):
            _pending[platform] = t.id
            where = WHERE.search(text)
            how = " ".join(where[0].split()) if where else f"the code {label} sent you, or the one in your authenticator app"
            browser._log("vault connect", {"platform": platform, "status": "code"})
            return {"status": "code", "how": how, "message": f"{label} wants a code: {how}"}
        if HUMAN.search(text) or "challenge" in page.url:
            _pending[platform] = t.id
            browser._log("vault connect", {"platform": platform, "status": "human"})
            return {"status": "human", "tab": t.id, "message": f"{label} wants a person to confirm. Finish it in the panel."}
    _pending[platform] = t.id
    return {"status": "human", "tab": t.id, "message": f"{label} hasn't finished signing in. Have a look in the panel."}
