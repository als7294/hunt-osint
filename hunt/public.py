"""Public posts read logged out from server-rendered pages and official APIs: TikTok and YouTube.

tiktok   Profile and video pages carry their data in a <script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"> JSON block.
         The profile page gives the bio, counts, privacy and download settings but an empty item list to a
         logged-out visitor (checked 2026-10-29), so videos are read from their own pages: links the investigator
         pastes, the Downloads inbox (inbox.from_url), or the Hunt Browser. A video page gives caption, time,
         duration and the uploader's download setting; yt-dlp (with browser impersonation when curl_cffi is
         installed) then fetches the file, up to MAX_VIDEO_BYTES a video and MAX_ACCOUNT_BYTES an account per read.
         When the uploader turned downloads off, the cover image the page shows is kept. Photo posts' images are
         read from the page.
youtube  The Data API v3 on the investigator's own key, HUNT_YOUTUBE_KEY: the channel's uploads playlist, full
         descriptions, thumbnails kept as evidence copies; videos aren't downloaded. Without a key there is no
         collector for it yet.
others   Instagram, Facebook, Threads, X, LinkedIn, Reddit, Strava, Snapchat and Telegram are recognised (site()), so a
         threads.net/@user address is never mistaken for a Mastodon handle, but have no post collector here yet: their
         posts come through the Hunt Browser and collect's free readers.

Walls: a 429, CAPTCHA, IP block or login wall gets one retry after a short back-off (sources._api.again, through
HUNT_PROXY when set); met again, that one account or video fails with a Wall and the run carries on with the rest.

posts.py registers FETCHERS here (see the bottom) and hands TikTok video pages to download() from posts._download.
preview(case, url) is the app's "Read public preview".
"""

import asyncio
import json
import os
import re
import sys
import tempfile
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlparse

from . import posts
from .sources import _api

NAMES = {"tiktok": "TikTok", "instagram": "Instagram", "facebook": "Facebook", "threads": "Threads", "x": "X",
         "linkedin": "LinkedIn", "reddit": "Reddit", "strava": "Strava", "snapchat": "Snapchat", "telegram": "Telegram"}
HOSTS = {"tiktok.com": "tiktok", "facebook.com": "facebook", "fb.com": "facebook", "instagram.com": "instagram",
         "threads.net": "threads", "threads.com": "threads", "x.com": "x", "twitter.com": "x", "linkedin.com": "linkedin",
         "reddit.com": "reddit", "strava.com": "strava", "snapchat.com": "snapchat", "t.me": "telegram", "telegram.me": "telegram"}
ALIASES = {"x": ("twitter",)}  # other names a site list may use
MAX_VIDEO_BYTES = 500 << 20  # one video
MAX_ACCOUNT_BYTES = 5 << 30  # videos from one account, per read (reset when its profile is read)
SLEEP = 1  # seconds between requests to one platform
TIMEOUT = 1800  # one yt-dlp run
YT_API = "https://www.googleapis.com/youtube/v3"
TT_PROFILE = re.compile(r"tiktok\.com/@([\w.-]+)/?(?:[?#]|$)")
TT_POST = re.compile(r"tiktok\.com/@[\w.-]+/(?:video|photo)/\d+")
# Video pages only a tool can fetch (never a CDN file): TikTok and YouTube videos, Instagram reels, X and Facebook videos
TOOL_PAGES = re.compile(r"tiktok\.com/@[\w.-]+/video/\d+|youtube\.com/(?:watch\?|shorts/)|youtu\.be/|instagram\.com/(?:[\w.]+/)?(?:p|reel|reels|tv)/|"
                        r"(?:x|twitter)\.com/\w+/status/\d+|facebook\.com/(?:.+/videos/|watch|reel/)")
REHYDRATION = re.compile(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', re.S)
WALLS = (("rate limit", r"\b429\b|rate.?limit|too many requests"),
         ("IP block", r"ip (?:address )?(?:is )?blocked|\b10204\b"),
         ("CAPTCHA", r"captcha|challenge|verify (?:that )?you"),
         ("login wall", r"log ?in|sign ?in|authenticat|cookies"))
# Three tool runs at a time per (platform, exit): each way out paces its own, so three exits download nine at once
# (footage opens every video: 193 TikToks waited ~160 s on one lock of three). A run with no exit (not yt-dlp) shares
# the platform's (platform, None). exits.take() spreads the runs over the exits and keeps their budgets and rests.
LOCKS: dict[tuple[str, str | None], asyncio.Semaphore] = {}


def _lock(platform: str, via: str | None = None) -> asyncio.Semaphore:
    return LOCKS.setdefault((platform, via), asyncio.Semaphore(3))
_spent: dict[str, int] = {}  # video bytes downloaded per account, this read
_last = 0.0  # when the last TikTok page was requested (the polite gap)


class Wall(ValueError):
    """A refusal met twice on one read (kind: 'rate limit', 'CAPTCHA', 'IP block', 'login wall'): that read fails."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def site(url: str, site: str = "") -> str | None:
    """Which of these platforms an account or post URL belongs to, or None."""
    host = urlparse(url).netloc.lower().split(":")[0]
    by_host = next((k for h, k in HOSTS.items() if host == h or host.endswith("." + h)), None)
    return by_host or next((k for k in NAMES if site.lower() in (k, NAMES[k].lower(), *ALIASES.get(k, ()))), None)


async def preview(case, url: str) -> dict:
    """Read one account or post URL into the case, logged out, on the investigator's click:
    {source, status: 'found'|'nothing found'|'failed', added, checked, note}. The note says what was served and what
    wasn't (a wall, a site with no collector yet, a private account)."""
    events = []
    added = await posts.collect(case, [{"url": url}], None, events.append)
    last = next((e for e in reversed(events) if e["type"] == "source" and e["status"] != "running"), None)
    if not last:
        raise ValueError("not an account or post address Hunt can read")
    return {"source": last["source"], "status": last["status"], "added": added, "checked": last["checked"], "note": last["note"]}


def handles(url: str) -> bool:
    """Media URLs that posts._download must hand to download(): TikTok video pages, which only a tool can fetch."""
    return bool(TOOL_PAGES.search(url))


INPROC = True  # video pages through closer._ytdl (in-process yt-dlp, per-exit slots) instead of one yt-dlp process each


async def download(case, url: str) -> tuple[str, str]:
    """yt-dlp fetches a video page's file into the evidence locker: ('evidence/<sha>.<ext>', sha).
    ValueError, in the tool's words, when it can't, or when a cap is reached."""
    account = _account(url)
    if _spent.get(account, 0) >= MAX_ACCOUNT_BYTES:
        raise ValueError(f"{_tool()}: {MAX_ACCOUNT_BYTES >> 20} MB of video already taken from {account} this read; "
                         "the rest is skipped")
    with tempfile.TemporaryDirectory(prefix="hunt-") as tmp:
        if INPROC and not os.environ.get("HUNT_OFFLINE"):  # yt-dlp in this process, a few per exit at once (MediaPuller:
            # one Python started per video was most of a pull's time): full quality, the exits' own slots and pace
            from . import closer
            said_: list = []
            await closer._ytdl(url, Path(tmp), False, best=True, said=said_)
            files = sorted((f for f in Path(tmp).iterdir() if f.suffix != ".part"), key=lambda f: f.stat().st_size, reverse=True)
            if not files:
                said = next((x for x in reversed(said_) if x), "") or "every way out is resting"
                if (kind := _wall(said)) != "tool error":
                    raise Wall(kind, f"{_tool()}: {said}")
                raise ValueError(f"{_tool()}: {said}")
            (file, sha), size = posts._store_file(case, files[0], posts._ext(files[0].name)), files[0].stat().st_size
            _spent[account] = _spent.get(account, 0) + size
            case.audit("media downloaded", {"url": url, "tool": _tool(), "file": file, "bytes": size})
            return file, sha
        for attempt in (1, 2):  # a wall gets one retry after a short back-off
            lines, err, rc = await _run(site(url) or "youtube", _ytdlp("-f", "b", "--max-filesize", str(MAX_VIDEO_BYTES), "--no-playlist",
                                                         "-o", f"{tmp}/%(id)s.%(ext)s", url))
            files = sorted((f for f in Path(tmp).iterdir() if f.suffix != ".part"), key=lambda f: f.stat().st_size, reverse=True)
            said = _said(lines, err, rc)
            if files or _wall(said) == "tool error" or attempt == 2:
                break
            await asyncio.sleep(_api.BACKOFF)
        if not files:
            if (kind := _wall(said)) != "tool error":  # refused twice: this video is skipped, the run carries on
                raise Wall(kind, f"{_tool()}: {said}")
            raise ValueError(f"{_tool()}: " + (said or f"nothing downloaded (bigger than {MAX_VIDEO_BYTES >> 20} MB?)"))
        (file, sha), size = posts._store_file(case, files[0], posts._ext(files[0].name)), files[0].stat().st_size
    _spent[account] = _spent.get(account, 0) + size
    case.audit("media downloaded", {"url": url, "tool": _tool(), "file": file, "bytes": size})
    return file, sha


# Fetchers: (client, account_url, since) -> ([{url, posted_at, text, media: [(kind, url)]}], note)

async def _tiktok(client, url, since):
    m = TT_PROFILE.search(url)
    if not m:  # a video or photo page, or a short link TikTok redirects to one
        return await _tiktok_post(client, url, since)
    r = await _tt_get(client, f"https://www.tiktok.com/@{m[1]}", "webapp.user-detail", "userInfo")
    info = _page_json(r, "webapp.user-detail").get("userInfo") or {}
    if r.status_code != 200 or not info:
        raise _tt_wall(r)
    user, stats, listed = info.get("user") or {}, info.get("stats") or {}, info.get("itemList") or []
    if user.get("privateAccount"):
        raise ValueError("TikTok profile page: a private account; nothing is served logged out")
    if not listed and not os.environ.get("HUNT_OFFLINE"):  # the page lists nothing signed out: yt-dlp lists the profile
        from . import collect
        got, _ = await collect._ytdlp_list("tiktok", f"https://www.tiktok.com/@{m[1]}", None)
        items = [{k: i[k] for k in ("url", "posted_at", "text", "media")} for i in got if not (since and (i["posted_at"] or "") < since)]
        return _done("tiktok", "yt-dlp's profile listing", items, since, "", f"the profile has {stats.get('videoCount', '?')} videos")
    items = [i for i in map(_tt_item, listed) if not (since and i["posted_at"] < since)]
    _spent[f"@{m[1]}"] = 0
    return _done("tiktok", "its server-rendered pages", items, since, "",
                 f"the profile has {stats.get('videoCount', '?')} videos and its page lists {len(listed)} to a logged-out visitor "
                 "(no internal API is called), so videos are read from their own pages: paste links, use From Downloads or the "
                 f"Hunt Browser. Downloads {'allowed' if user.get('downloadSetting', 0) == 0 else 'turned off'} by the uploader")


async def _tiktok_post(client, url, since):
    r = await _tt_get(client, url, "webapp.video-detail", "itemInfo")
    item = (_page_json(r, "webapp.video-detail").get("itemInfo") or {}).get("itemStruct")
    if r.status_code != 200 or not item:
        raise _tt_wall(r)
    post = _tt_item(item)
    items = [] if since and post["posted_at"] < since else [post]
    off = (item.get("author") or {}).get("downloadSetting", 0) != 0 and not item.get("imagePost")
    return _done("tiktok", "its server-rendered pages", items, since, "", "one video page" + (
        "; the uploader turned downloads off, so the cover image the page shows is kept, not the video" if off else
        f"; the video is fetched from the page by {_tool()}"))


async def _youtube(client, url, since):
    key = os.environ.get("HUNT_YOUTUBE_KEY")
    if not key and not os.environ.get("HUNT_OFFLINE"):  # no API key: yt-dlp lists the channel (dates approximate)
        from . import collect
        got, _ = await collect._ytdlp_list("youtube", url, None)
        items = [{k: i[k] for k in ("url", "posted_at", "text", "media")} for i in got if not (since and (i["posted_at"] or "") < since)]
        return _done("youtube", "yt-dlp's channel listing", items, since, "", "titles and approximate dates; videos fetched by yt-dlp")
    if not key:
        raise ValueError("YouTube posts are read through the YouTube Data API, which needs a free key "
                         "(Connect free keys: HUNT_YOUTUBE_KEY)")
    if channel := re.search(r"youtube\.com/channel/(UC[\w-]{22})", url):
        uploads = "UU" + channel[1][2:]
    else:
        handle, user = re.search(r"youtube\.com/(@[\w.-]+)", url), re.search(r"youtube\.com/user/([\w.-]+)", url)
        if not (handle or user):
            raise ValueError("YouTube Data API: give the channel's /@handle, /user/ or /channel/UC… URL")
        data = await _yt(client, "channels", key, part="contentDetails",
                         **({"forHandle": handle[1]} if handle else {"forUsername": user[1]}))
        if not data.get("items"):
            raise ValueError("YouTube Data API: no channel at that URL")
        uploads = data["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    items, token = [], None
    while len(items) < posts.MAX_POSTS:
        data = await _yt(client, "playlistItems", key, part="snippet,contentDetails", playlistId=uploads, maxResults=50,
                         **({"pageToken": token} if token else {}))
        for e in data.get("items", []):
            s, c = e["snippet"], e.get("contentDetails") or {}
            when = c.get("videoPublishedAt") or s["publishedAt"]
            if since and when < since:
                return _yt_done(items, since)
            thumbs = s.get("thumbnails") or {}
            best = next((thumbs[k]["url"] for k in ("maxres", "standard", "high", "medium", "default") if k in thumbs), None)
            items.append({"url": f"https://www.youtube.com/watch?v={c.get('videoId') or s['resourceId']['videoId']}",
                          "posted_at": when, "text": "\n".join(filter(None, (s.get("title"), s.get("description")))),
                          "media": [("image", best)] if best else []})
        token = data.get("nextPageToken")
        if not token:
            break
    return _yt_done(items, since)


FETCHERS = {"tiktok": _tiktok}  # the other NAMES have no collector here yet: posts.collect says so and moves on


def _yt_done(items, since):
    return _done("youtube", "the Data API v3 on your key", items, since, "", "titles, descriptions, dates and thumbnails "
                 "(kept as evidence copies); videos aren't downloaded. API data is to be refreshed or deleted within 30 days "
                 "(YouTube Developer Policies III.E.4)")


async def _yt(client, method, key, **params):
    r = await client.get(f"{YT_API}/{method}", params=params | {"key": key})
    if r.status_code != 200:
        try:
            reason = r.json()["error"]["errors"][0]["reason"]  # quotaExceeded, keyInvalid, playlistNotFound…
        except (ValueError, KeyError, IndexError, TypeError):
            reason = ""
        raise ValueError(f"YouTube Data API: HTTP {r.status_code} {reason}".strip())  # never the URL: it carries the key
    return r.json()


# TikTok pages

def _page_json(r, scope: str) -> dict:
    """One scope of the page's rehydration JSON, or {} when the page doesn't carry it."""
    m = REHYDRATION.search(r.text) if r.status_code == 200 else None
    try:
        data = json.loads(m[1]) if m else {}
    except ValueError:
        return {}
    return (data.get("__DEFAULT_SCOPE__") or data).get(scope) or {}


def _tt_item(item: dict) -> dict:
    author, video, photos = item.get("author") or {}, item.get("video") or {}, item.get("imagePost") or {}
    page = f"https://www.tiktok.com/@{author.get('uniqueId')}/{'photo' if photos else 'video'}/{item['id']}"
    if photos:
        media = [("image", ((i.get("imageURL") or {}).get("urlList") or [None])[0]) for i in photos.get("images", [])]
    elif author.get("downloadSetting", 0) == 0:
        media = [("video", page)]  # download() fetches it from the page
    else:
        media = [("image", video.get("cover"))]  # downloads turned off: the cover the page shows
    return {"url": page, "posted_at": _iso(int(item["createTime"])), "text": item.get("desc") or "",
            "media": [m for m in media if m[1]]}


async def _tt_get(client, url: str, scope: str, key: str):
    """A TikTok page, read again once after a short back-off (through HUNT_PROXY when set) if the first answer was a wall."""
    await _pace()
    r = await client.get(url)
    if not _page_json(r, scope).get(key) and isinstance(_tt_wall(r), Wall):
        await _pace()
        r = await _api.again(client, "GET", url)
    return r


def _tt_wall(r) -> ValueError:
    """What a page without data means: a Wall (a refusal) or a plain error (gone, private)."""
    if r.status_code == 429:
        return Wall("rate limit", "TikTok answered 429 Too Many Requests")
    if "login" in str(r.url):
        return Wall("login wall", "TikTok redirected to a login page")
    if re.search(r"captcha|verify", r.text[:20000], re.I) and not REHYDRATION.search(r.text):
        return Wall("CAPTCHA", "TikTok served a CAPTCHA page")
    status = _page_json(r, "webapp.video-detail").get("statusCode") or _page_json(r, "webapp.user-detail").get("statusCode")
    if status in (10216, 10222):
        return ValueError(f"TikTok says the post or account is private (status {status})")
    if status == 10204:
        return Wall("IP block", "TikTok says this IP address is blocked (status 10204)")
    return ValueError(f"TikTok answered HTTP {r.status_code} with no page data (the post or profile is gone, or a challenge page)")


async def _pace():
    """At least SLEEP seconds between TikTok page requests, across accounts and runs."""
    global _last
    wait = _last + SLEEP - time.monotonic()
    if wait > 0:
        await asyncio.sleep(wait)
    _last = time.monotonic()


# yt-dlp

def _ytdlp(*args) -> list[str]:
    return [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs", "--no-cache-dir", "--no-cookies-from-browser",
            "--retries", "1", "--fragment-retries", "1", "--extractor-retries", "1", "--sleep-requests", str(SLEEP),
            "--socket-timeout", "30", "--user-agent", _api.UA, "-q", "--no-warnings", "--no-progress", *args]  # the way out: _run


async def _run(platform: str, argv: list[str], stop=None) -> tuple[list[str], str, int]:
    """Run a tool under its platform's lock: (stdout lines, stderr, return code). stop(line) → True ends the
    run early (rc -15). A run longer than TIMEOUT is killed (rc -9). A yt-dlp run goes out the exit used longest ago
    for the platform (hunt/exits.py; just the office line, or HUNT_PROXY, when HUNT_EXITS is unset); a rate limit, IP
    block or CAPTCHA rests that exit for the platform and a proxy that doesn't answer rests it for a minute, and the
    run goes out the next exit. A run with her sign-in cookies stays on the first exit: a signed-in session that hops
    addresses can trip the site's security checks."""
    if "yt_dlp" not in argv[:3]:
        return await _exec(platform, argv, stop)
    from . import exits
    tried, got = set(), None
    for _ in exits.exits():
        try:
            e = exits.exits()[0] if "--cookies" in argv else exits.take(platform, tried)
        except exits.Blocked:
            break
        got = await _exec(platform, [*argv[:3], *(["--proxy", e.proxy] if e.proxy else []), *_paced(argv[3:], e.gap(platform))],
                          stop, e.name)
        said = _said(*got)
        answered = got[0] and "".join(got[0]).strip() != "null"  # -J prints null when the way out failed (a dead proxy)
        if "--cookies" in argv or len(exits.exits()) == 1 or answered or not said:
            return got
        if re.search(r"proxy|socks|unable to connect|connection refused", said, re.I):
            e.dead()
        elif _wall(said) in ("rate limit", "IP block", "CAPTCHA"):
            e.rest(platform)
        else:
            return got
        tried.add(e.n)
    return got or ([], "every way out is resting after a block; try again in a few minutes", 1)


def _paced(args: list[str], gap: float) -> list[str]:
    """yt-dlp's gap between its own requests set to the exit's pace for the site (exits.GAPS, the budget's), not a flat
    SLEEP: a TikTok profile listed in 12 s instead of 26 (194 posts, 2026-12-05)."""
    return [str(gap) if i and args[i - 1] == "--sleep-requests" else a for i, a in enumerate(args)]


def _exec_blocking(argv: list[str], stop=None) -> tuple[list[str], str, int]:
    """The same run in a thread: for an event loop that can't start subprocesses. On Windows, importing curl_cffi (or
    maigret) switches the whole process to the selector loop, which raises NotImplementedError here (measured on the
    host PC 2026-12-04: every yt-dlp listing failed that way)."""
    import subprocess
    import threading
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=err)
        killer = threading.Timer(TIMEOUT, proc.kill)
        killer.start()
        lines = []
        try:
            for line in proc.stdout:
                if line.strip():
                    lines.append(line.decode(errors="replace"))
                if stop and lines and stop(lines[-1]):
                    proc.terminate()
                    break
            rc = proc.wait()
        finally:
            killer.cancel()
            if proc.poll() is None:
                proc.kill()
        err.seek(0)
        return lines, err.read().decode(errors="replace"), rc


async def _exec(platform: str, argv: list[str], stop=None, via: str | None = None) -> tuple[list[str], str, int]:
    async with _lock(platform, via):
        with tempfile.TemporaryFile() as err:  # not a pipe: a chatty tool must never block on a full stderr
            try:
                proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=err, limit=16 << 20)
            except NotImplementedError:  # a selector loop on Windows: run it in a thread instead
                return await asyncio.to_thread(_exec_blocking, argv, stop)
            lines = []
            try:
                async with asyncio.timeout(TIMEOUT):
                    while line := await proc.stdout.readline():
                        if line.strip():
                            lines.append(line.decode(errors="replace"))
                        if stop and lines and stop(lines[-1]):
                            proc.terminate()  # read enough
                            break
            except TimeoutError:
                proc.kill()
            except BaseException:  # cancelled, or a bad line: never leave the tool running
                proc.kill()
                await proc.wait()
                raise
            rc = await proc.wait()
            err.seek(0)
            return lines, err.read().decode(errors="replace"), rc


def _said(lines, err, rc) -> str:
    """What went wrong, in the tool's words: its error lines, or a silent failure."""
    said = [l.strip() for l in err.splitlines() if "error" in l.lower()]
    if not said and rc not in (0, -15) and not lines:
        said = [f"exited with code {rc} and no output"]
    return "; ".join(said)[:300]


def _wall(said: str) -> str:
    return next((name for name, pattern in WALLS if re.search(pattern, said, re.I)), "tool error")


def _tool() -> str:
    return f"yt-dlp {version('yt-dlp')}"


def _done(platform, how, items, since, said, extra) -> tuple[list[dict], str]:
    """The fetcher's result. With nothing found and a complaint, the run failed (ValueError)."""
    head, wall = f"{posts.NAMES.get(platform, platform)} via {how}, logged out", f"stopped at a {_wall(said)}: {said}" if said else ""
    if said and not items:
        raise ValueError(f"{head}: {wall}")
    return items, f"{head}: {len(items)} posts" + (f" since {since}" if since else "") + f"; {extra}" \
        + (f". {wall[0].upper()}{wall[1:]}" if wall else "")


def _account(url: str) -> str:
    return (re.search(r"\.com/(@?[\w.-]+)", url) or [None, urlparse(url).netloc])[1]


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds") if ts else None


posts.FETCHERS.update(FETCHERS)
posts.FETCHERS["youtube"] = _youtube  # the Data API on HUNT_YOUTUBE_KEY
posts.NAMES.update(NAMES)
try:  # the app's "Connect free keys" screen (hunt/keys.py) lists keys declared here
    from . import keys
    keys.EXTRA["HUNT_YOUTUBE_KEY"] = {"label": "YouTube Data API", "url": "https://console.cloud.google.com/apis/library/youtube.googleapis.com",
                                      "free": "every upload of a channel with its full description (10,000 units a day); without it, the feed's latest 15"}
except ImportError:
    pass
