"""Google and X lookups through two outside tools, used only when she or the owner has signed them in (Settings → Accounts).

GHunt (github.com/mxrch/GHunt, AGPL-3.0) runs as its own program, never imported: email → the Google account behind it
(its ID, name and profile picture, how many public Maps reviews and photos it has, a public calendar, the Google services
it uses). Its sign-in is the text GHunt's companion browser extension exports (base64 of a token), pasted once; GHunt's
session file lives in Hunt's vault folder (vault/ghunt), not the PC user's home. Hunt never makes the Google account and
never sees its password.

twscrape (github.com/vladkens/twscrape, MIT) reads X: a profile and its posts with exact dates. It uses the X sessions
Hunt already has (the Hunt Browser's X sign-in) plus any X accounts whose cookies were pasted in Settings (auth_token and
ct0). Read only: it looks, never follows, likes, replies or messages, and nothing it does tells the person.
Gentle on the accounts (X suspends burners): at most X_POSTS posts per account read, one profile at a time.

Secrets stay in vault/ (owner-only files) and never reach logs, answers or the audit trail.
"""

import asyncio
import base64
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import vault

GHUNT_HOME = vault.DIR / "ghunt"  # GHunt's HOME: its session file is GHUNT_HOME/.malfrats/ghunt/creds.m
GHUNT_ACCOUNT = GHUNT_HOME / "account.txt"  # the signed-in account's display name only, for Settings
X_FILE = vault.DIR / "x_accounts.json"  # [{name, cookies}] pasted in Settings; never a password
X_DB = vault.DIR / "twscrape.db"
X_POSTS = 200  # posts read per account per collect: gentle on the signed-in accounts
GHUNT_S = 120
NEED_GOOGLE = "Google lookups need a sign-in in Settings → Accounts"
NEED_X = "X lookups need an X sign-in in Settings → Accounts"


def _private_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


# --- Google (GHunt) ---------------------------------------------------------------------------------------------------

def ghunt_cmd() -> list[str] | None:
    """How to run GHunt here: HUNT_GHUNT (a path, or 'python -m ghunt'), else `ghunt` on PATH; None when not installed."""
    if v := os.environ.get("HUNT_GHUNT"):
        return v.split()
    if w := shutil.which("ghunt"):
        return [w]
    # its own venv beside the app (scripts/pc-deps.py builds it from pyproject's [tool.hunt.tools]): GHunt's httpx pin
    # clashes with Hunt's, so it never shares Hunt's venv
    import sys
    root = Path(os.environ.get("HUNT_TOOLS") or Path(sys.executable).parents[3] / "tools")
    exe = root / "ghunt" / ".venv" / ("Scripts/ghunt.exe" if sys.platform == "win32" else "bin/ghunt")
    return [str(exe)] if exe.exists() else None


def _ghunt_env() -> dict:
    env = os.environ.copy()
    env["HOME"] = env["USERPROFILE"] = str(GHUNT_HOME)  # Path.home() reads USERPROFILE on Windows
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def google_status() -> dict:
    installed = ghunt_cmd() is not None
    signed = (GHUNT_HOME / ".malfrats" / "ghunt" / "creds.m").exists()
    who = GHUNT_ACCOUNT.read_text(encoding="utf-8").strip() if signed and GHUNT_ACCOUNT.exists() else None
    return {"installed": installed, "connected": installed and signed, "account": who,
            "message": None if installed and signed else NEED_GOOGLE if installed else "GHunt isn't installed on this computer"}


async def _run(cmd: list[str], stdin: str | None = None, timeout: float = GHUNT_S) -> tuple[int, str]:
    p = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.STDOUT, env=_ghunt_env())
    try:
        out, _ = await asyncio.wait_for(p.communicate(stdin.encode() if stdin else None), timeout)
    except TimeoutError:
        p.kill()
        return -1, "timed out"
    return p.returncode or 0, out.decode("utf-8", "replace")


async def google_connect(encoded: str) -> dict:
    """Sign GHunt in with the companion extension's export (base64 of JSON with oauth_token): menu choice 2 of
    `ghunt login`, fed on its input. {connected, message}; the token is never logged or returned."""
    cmd = ghunt_cmd()
    if not cmd:
        return {"connected": False, "message": "GHunt isn't installed on this computer"}
    encoded = (encoded or "").strip().strip('"')
    try:
        if not json.loads(base64.b64decode(encoded)).get("oauth_token"):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        return {"connected": False, "message": "That isn't what GHunt's extension exports (base64 text with an oauth token)"}
    GHUNT_HOME.mkdir(parents=True, exist_ok=True)
    os.chmod(GHUNT_HOME, 0o700)
    await _run(cmd + ["login", "--clean"], timeout=30)
    GHUNT_ACCOUNT.unlink(missing_ok=True)
    # GHunt's own output prints the token: it is read here for the account's name only and never kept or returned
    code, out = await _run(cmd + ["login"], stdin=f"2\n{encoded}\n", timeout=90)
    ok = google_status()["connected"]
    if ok and (m := re.search(r"^Name : (.+)$", out, re.M)):
        _private_write(GHUNT_ACCOUNT, m.group(1).strip()[:100])
    return {"connected": ok, "message": None if ok else "Google didn't accept that sign-in; export it again from the extension"}


async def google_disconnect() -> None:
    if cmd := ghunt_cmd():
        await _run(cmd + ["login", "--clean"], timeout=30)
    GHUNT_ACCOUNT.unlink(missing_ok=True)
    shutil.rmtree(GHUNT_HOME / ".malfrats", ignore_errors=True)


def _find(obj, key: str):
    """The first value under `key` anywhere in GHunt's JSON (its nesting follows its own classes)."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            if (got := _find(v, key)) is not None:
                return got
    return None


def google_facts(data: dict, email: str) -> dict | None:
    """GHunt's JSON → attrs for a Google account candidate, every fact as a plain sentence. None when not found."""
    box = (data or {}).get("PROFILE_CONTAINER") or {}
    gaia = _find(box.get("profile"), "personId")
    if not gaia:
        return None
    name = _find(box.get("profile"), "fullname")
    photo = _find(_find(box.get("profile"), "profilePhotos"), "url")
    default = _find(_find(box.get("profile"), "profilePhotos"), "isDefault")
    stats = ((box.get("maps") or {}).get("stats") or {})
    facts = [] if name else ["The account shows no name (a Google Workspace admin can hide it)."]
    if stats:
        said = ", ".join(f"{v} {k.lower()}" for k, v in stats.items() if v not in (None, "", 0, "0"))
        if said:
            facts.append(f"The Google Maps profile shows {said}.")
    cal = box.get("calendar")
    events = (cal or {}).get("events") if isinstance(cal, dict) else None
    if cal:
        facts.append("A public Google Calendar is linked to the account" + (f", with {len(events)} events listed." if isinstance(events, list) else "."))
    apps = _find(box.get("profile"), "apps")
    if isinstance(apps, list) and apps:
        facts.append(f"Google services shown as in use: {', '.join(str(a) for a in apps[:8])}.")
    if box.get("play_games"):
        facts.append("A Google Play Games profile is linked to the account.")
    return {"gaia_id": str(gaia), "fullname": name, "image": None if default else photo, "email": email, "facts": facts,
            "maps_reviews": f"https://www.google.com/maps/contrib/{gaia}/reviews"}


async def google_email(email: str) -> dict | None:
    """The Google account behind an email (google_facts), or None: not found, not signed in, or GHunt not installed."""
    cmd = ghunt_cmd()
    if not cmd or not google_status()["connected"]:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "ghunt.json"
        code, text = await _run(cmd + ["email", email, "--json", str(out)])
        if "blocked by Google" in text:
            raise RuntimeError("Google has paused lookups from this computer for a while")
        if not out.exists() and "KeyError: 'container'" in text:  # GHunt 2.3.4 found the account but can't read a
            # Workspace profile (it has no 'container'); a missing address says "wasn't found" instead
            return {"gaia_id": None, "fullname": None, "image": None, "email": email, "exists_only": True, "maps_reviews": None,
                    "facts": ["Google has an account for this email; GHunt couldn't read its profile (a Workspace account)."]}
        if not out.exists():  # GHunt exits without writing when the address has no public Google account
            if code and "wasn't found" not in text:  # anything else is GHunt failing (a lapsed sign-in), not "no account"
                raise RuntimeError("GHunt didn't finish the lookup; the Google sign-in in Settings may need renewing")
            return None
        return google_facts(json.loads(out.read_text(encoding="utf-8")), email)


# --- X (twscrape) -----------------------------------------------------------------------------------------------------

def x_accounts() -> list[dict]:
    try:
        return json.loads(X_FILE.read_text())
    except (OSError, ValueError):
        return []


def _jar(cookies: str) -> dict[str, str]:
    return dict(p.strip().split("=", 1) for p in re.split(r";\s*", cookies or "") if "=" in p)


def x_add(name: str, cookies: str) -> dict:
    """An X account pasted in Settings: its cookies as the browser shows them ('auth_token=…; ct0=…'). Kept owner-only."""
    jar = _jar(cookies)
    if not (jar.get("auth_token") and jar.get("ct0")):
        return {"ok": False, "message": "The cookies need auth_token and ct0 (copy them from x.com while signed in)"}
    name = re.sub(r"[^\w.-]", "", (name or "").lstrip("@"))[:40] or f"x{len(x_accounts()) + 1}"
    keep = [a for a in x_accounts() if a["name"] != name] + [{"name": name, "cookies": f"auth_token={jar['auth_token']}; ct0={jar['ct0']}"}]
    _private_write(X_FILE, json.dumps(keep))
    return {"ok": True, "name": name}


def x_remove(name: str) -> None:
    _private_write(X_FILE, json.dumps([a for a in x_accounts() if a["name"] != name]))
    X_DB.unlink(missing_ok=True)  # rebuilt from what is left on the next lookup


async def _browser_x() -> str | None:
    """The Hunt Browser's own X session as a twscrape cookie string: from the browser when it is already running, else
    from the cookies file the vault exports for yt-dlp (vault/x.cookies.txt). Never starts a browser just to look."""
    jar = {}
    try:
        from . import browser
        if browser._engine.get("ctx") is not None:
            jar = {c["name"]: c["value"] for c in await browser.call(vault._cookies) if vault._mine(c, "x")}
    except Exception:  # no browser here
        jar = {}
    if not jar and (f := vault.DIR / "x.cookies.txt").exists():
        for line in f.read_text().splitlines():
            parts = line.split("\t")
            if len(parts) == 7 and not line.startswith("#"):
                jar[parts[5]] = parts[6]
    return f"auth_token={jar['auth_token']}; ct0={jar['ct0']}" if jar.get("auth_token") and jar.get("ct0") else None


def x_status() -> dict:
    try:
        import twscrape  # noqa: F401
        installed = True
    except ImportError:
        installed = False
    return {"installed": installed, "accounts": [a["name"] for a in x_accounts()],
            "message": None if installed else "twscrape isn't installed on this computer"}


async def _x_api():
    """twscrape's API over every X session Hunt has; None when none or not installed."""
    try:
        from twscrape import API, AccountsPool
    except ImportError:
        return None
    sessions = [(a["name"], a["cookies"]) for a in x_accounts()]
    if (own := await _browser_x()):
        sessions.append(("hunt_browser", own))
    if not sessions:
        return None
    X_DB.parent.mkdir(parents=True, exist_ok=True)
    pool = AccountsPool(str(X_DB))
    for name, cookies in sessions:
        await pool.add_account_cookies(name, cookies)
    if os.path.exists(X_DB):
        os.chmod(X_DB, 0o600)
    try:
        return API(pool, raise_when_no_account=True, wait_timeout=60)
    except TypeError:  # an older twscrape without wait_timeout
        return API(pool, raise_when_no_account=True)


def _user_attrs(u) -> dict:
    links = [getattr(l, "url", None) for l in getattr(u, "descriptionLinks", None) or []]
    return {k: v for k, v in {
        "username": u.username, "fullname": u.displayname, "bio": u.rawDescription, "location": u.location,
        "followers": u.followersCount, "following": u.friendsCount, "posts": u.statusesCount,
        "created": u.created.isoformat() if getattr(u, "created", None) else None, "image": u.profileImageUrl,
        "links": [l for l in links if l], "private": bool(getattr(u, "protected", False)), "x_id": u.id}.items() if v not in (None, "", [])}


async def x_profile(handle: str) -> dict | None:
    """An X profile's public details (attrs), or None: not found, no X session, or twscrape not installed."""
    api = await _x_api()
    if api is None:
        return None
    u = await api.user_by_login(handle.lstrip("@"))
    return _user_attrs(u) if u else {}  # {}: not found; None above: no way to look


def _post(t) -> dict:
    media = [("image", p.url) for p in getattr(t.media, "photos", []) or []]
    for v in getattr(t.media, "videos", []) or []:
        best = max(v.variants or [], key=lambda x: x.bitrate or 0, default=None)
        media.append(("video", best.url if best else v.thumbnailUrl))
    media += [("video", a.videoUrl) for a in getattr(t.media, "animated", []) or []]
    return {"url": t.url, "posted_at": t.date.isoformat(), "text": t.rawContent or "", "media": media,
            "extra": {"platform_id": t.id_str, "date_confidence": "exact", "handle": t.user.username, "collector": "twscrape",
                      "counts": {"likes": t.likeCount, "replies": t.replyCount, "reposts": t.retweetCount, "views": t.viewCount},
                      "repost": bool(t.retweetedTweetId)}}


async def x_posts(handle: str, limit: int = X_POSTS) -> list[dict] | None:
    """Up to `limit` of the account's posts, newest first, as Posts (posts.py's shape; extra goes to post_extra), with
    the exact date X stores. None when there is no X session or twscrape isn't installed."""
    from contextlib import aclosing
    api = await _x_api()
    if api is None:
        return None
    u = await api.user_by_login(handle.lstrip("@"))
    if not u:
        return []
    out = []
    async with aclosing(api.user_tweets(u.id, limit=min(limit, X_POSTS))) as gen:
        async for t in gen:
            out.append(_post(t))
            if len(out) >= limit:
                break
    return out
