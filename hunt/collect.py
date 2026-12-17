"""Pull every post and media file from a confirmed profile .

Each platform has a fallback chain; a step either lists the profile or says why not, and the next step fills in:
  free     logged out: yt-dlp (TikTok, YouTube), instaloader (Instagram, igfree.py), facebook-gql-scraper (Facebook,
           fbfree.py)
  signed   her session, only when the free route couldn't: gallery-dl with the vault's cookies, then one short, spaced
           visit in the Hunt Browser. LinkedIn and TikTok are never read signed in.
Hunt is free besides compute: no paid route anywhere.
Steps return (items, complete). Items are the Post shape {url, posted_at, text, media: [(kind, url)]} plus extras
(id, handle, thumb, likes, comments, by_others) that go to post_extra. The chain stops at the first complete listing.

Post details only
photos"): every post's caption, full date, counts, comments that matter and its display-size image (a photo's own, a
video's cover), which becomes the post's one media row (kind "image" or "cover") for the scan to review. No video or
full-resolution file is fetched unless media=True (the investigator asked to preserve one); the footage session fetches
a video through yt-dlp only for a post worth a closer look, screenshots it and deletes the video. Images come straight
from the CDN links (never through HUNT_PROXY), deduped by SHA-256. Per-account state is kept in the case's meta table, so
a second run only fetches what's missing.
"""

import asyncio
import json
import os
import re
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import browser, exits, posts, public, vault
from .case import HOME
from .seed import Seed, now
from .sources._api import UA

NAMES = {"instagram": "Instagram", "tiktok": "TikTok", "x": "X", "facebook": "Facebook", "youtube": "YouTube",
         "threads": "Threads", "linkedin": "LinkedIn"}
PARALLEL = 12  # downloads at once, per job: straight from the platforms' CDNs, which take this without throttling
IDLE = 4  # browser scrolls with nothing new before a listing ends
MAX_SCROLLS = 600
VISIT_S = 90  # seconds one signed-in visit may last
WINDOW_DAYS = 182  # the investigator: "to the date of loss and forward; with no date of loss, six months back"
FRESH = timedelta(hours=24)  # a complete listing younger than this isn't redone on a re-run
POST_URL = re.compile(r"instagram\.com/(?:[\w.]+/)?(?:p|reel|reels|tv)/[\w-]+|tiktok\.com/@[\w.-]+/(?:video|photo)/\d+|"
                      r"(?:x|twitter)\.com/\w+/status/\d+|facebook\.com/(?:.+/(?:posts|videos|photos)/|permalink\.php|story\.php|"
                      r"photo|watch|reel/|share/)|youtube\.com/(?:watch|shorts/)|youtu\.be/|threads\.(?:net|com)/@[\w.]+/post/|"
                      r"linkedin\.com/(?:posts/|feed/update/)", re.I)
THROWBACK = re.compile(r"#?\b(?:tbt|throwback|flashback|fbf|tb)\b|\byears? ago\b|\bback in (?:19|20)\d\d\b|#memories\b", re.I)


SIGNED_OUT_ONLY = {"linkedin", "tiktok"}  # LinkedIn shows profile viewers; TikTok's profile-view history can


class Skip(Exception):
    """This step can't serve this account; the chain moves on."""


def platform_of(url: str) -> str | None:
    host = urlparse(url).netloc.lower()
    if host.endswith(("youtube.com", "youtu.be")):
        return "youtube"
    p = public.site(url)
    return p if p in NAMES else None


def _canon(platform: str, url: str) -> str:
    """One address per post however a step wrote it (Instagram /reel/ and /tv/ are /p/, no query, one trailing slash)."""
    if platform == "instagram" and (m := re.search(r"instagram\.com/(?:[\w.]+/)?(?:p|reel|reels|tv)/([\w-]+)", url)):
        return f"https://www.instagram.com/p/{m[1]}/"
    return re.sub(r"[?#].*$", "", url) if platform in ("instagram", "tiktok", "x", "threads") else url


def is_post(url: str) -> bool:
    return bool(POST_URL.search(url))


def handle(url: str) -> str:
    """The username in a profile URL (instagram.com/name/, tiktok.com/@name, x.com/name, threads.com/@name; Facebook's
    /people/Name/123 and profile.php?id=123 give the number, its only stable name)."""
    u = urlparse(url)
    path = [p for p in u.path.split("/") if p]
    if path[:1] == ["people"] and len(path) >= 3:
        return path[2]
    if path[:1] == ["profile.php"] and (m := re.search(r"(?:^|&)id=(\d+)", u.query)):
        return m[1]
    return path[0].lstrip("@") if path else ""


# True dates, from the ID the platform minted when the post was made

def _iso(ts) -> str | None:
    try:
        return datetime.fromtimestamp(float(ts), UTC).isoformat(timespec="seconds") if ts else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def shortcode_id(code: str) -> int:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    n = 0
    for ch in code[:11]:
        n = n * 64 + alphabet.index(ch)
    return n


def id_date(platform: str, pid) -> str | None:
    """X snowflakes, Instagram/Threads media ids (and shortcodes), TikTok ids all carry their creation time."""
    try:
        if platform in ("instagram", "threads") and isinstance(pid, str) and not pid.split("_")[0].isdigit():
            pid = shortcode_id(pid)
        n = int(str(pid).split("_")[0])
    except (TypeError, ValueError):
        return None
    if platform == "x" and n > 1 << 40:
        return _iso(((n >> 22) + 1288834974657) / 1000)
    if platform in ("instagram", "threads") and n > 1 << 40:
        return _iso(((n >> 23) + 1314220021721) / 1000)
    if platform == "tiktok" and n > 1 << 40:
        return _iso(n >> 32)
    return None


FULL_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
URL_ID = {"tiktok": re.compile(r"/(?:video|photo)/(\d{15,})"), "x": re.compile(r"/status/(\d{15,})"),
          "instagram": re.compile(r"/(?:p|reel|tv)/([\w-]{8,})"), "threads": re.compile(r"/post/([\w-]{8,})")}


def _url_id(platform: str, url: str | None) -> str | None:
    """The post's id from its address, for a collector that gave none (the date is then decoded from it)."""
    m = (rx := URL_ID.get(platform)) and rx.search(url or "")
    return m[1] if m else None


def dating(platform: str, item: dict) -> dict:
    """{true_date, date_confidence: confirmed|probable|unknown|throwback-suspected, date_reason}."""
    true, shown = id_date(platform, item.get("id") or _url_id(platform, item.get("url"))), item.get("posted_at")
    if shown and not FULL_DATE.match(str(shown)):  # "1 day ago", "3w": never stored; the ID's date stands instead
        shown = None
    shown = None if item.get("date_from_id") else shown  # a date we made from the ID is no second witness
    if THROWBACK.search(item.get("text") or ""):
        conf, why = "throwback-suspected", "the words say it's an old moment (throwback / years ago)"
    elif true and shown:
        days = abs((datetime.fromisoformat(true.replace("Z", "+00:00")) - _aware(shown)).total_seconds()) / 86400
        conf, why = ("confirmed", "the post's ID and its shown date agree") if days < 1 else \
                    ("probable", f"the post's ID says {true[:10]}, the platform shows {shown[:10]}")
    elif true or shown:
        conf = "probable"
        why = "from the post's ID only" if true else item.get("date_note") or "the platform's shown date (no ID check)"
    else:
        conf, why = "unknown", "no date served"
    return {"true_date": true, "date_confidence": conf, "date_reason": why}


def date_how(item: dict, dates: dict) -> str:
    """How the stored date was obtained, in words for the report."""
    full = FULL_DATE.match(str(item.get("posted_at") or ""))
    if item.get("date_from_id") or (not full and dates.get("true_date")):
        return "decoded from the post's ID (the platform shows no full date)"
    if item.get("date_note"):
        return item["date_note"]
    if item.get("posted_at"):
        return "the platform's own timestamp" + (", checked against the post's ID" if dates.get("date_confidence") == "confirmed" else "")
    return "no date served"


def _aware(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


# The platforms' own JSON → posts. Each takes any dict met while walking a response, and returns a post or None.

def walk(obj):
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            yield o
            stack.extend(reversed(list(o.values())))
        elif isinstance(o, list):
            stack.extend(reversed(o))


def _best(cands) -> str | None:
    cands = [c for c in cands or [] if isinstance(c, dict) and c.get("url")]
    return max(cands, key=lambda c: (c.get("width") or 0) * (c.get("height") or 0))["url"] if cands else None


def ig_node(n: dict, host: str = "instagram") -> dict | None:
    """Instagram (and Threads) media: the v1 API item (taken_at, code) or the older GraphQL node (shortcode)."""
    if "taken_at" in n and n.get("code") and ("image_versions2" in n or "carousel_media" in n or "video_versions" in n):
        nodes = n.get("carousel_media") or [n]
        media = [("video", _best(m["video_versions"])) if m.get("video_versions") else
                 ("image", _best((m.get("image_versions2") or {}).get("candidates"))) for m in nodes]
        user = (n.get("user") or n.get("owner") or {}).get("username") or ""
        url = (f"https://www.threads.com/@{user}/post/{n['code']}" if host == "threads"
               else f"https://www.instagram.com/p/{n['code']}/")
        return {"url": url, "posted_at": _iso(n["taken_at"]), "text": ((n.get("caption") or {}).get("text") or ""),
                "media": [m for m in media if m[1]], "id": str(n.get("pk") or n.get("id") or "").split("_")[0] or n["code"],
                "handle": user, "thumb": _best((n.get("image_versions2") or {}).get("candidates")),
                "likes": n.get("like_count"), "comments": n.get("comment_count"), "sound": _ig_sound(n, user),
                "pinned": bool(n.get("timeline_pinned_user_ids") or n.get("is_pinned")) or None}
    if str(n.get("__typename", "")).startswith("XIGPolaris") and n.get("code") and n.get("pk") and host == "instagram":
        # signed out (2026-12): no timestamp, one 640px picture; the date comes from the ID (dating()), a video from its page
        url = f"https://www.instagram.com/p/{n['code']}/"  # one address per post: /reel/ links redirect here
        media = [("video", url)] if n.get("media_type") == 2 else [("image", n.get("display_uri"))]
        return {"url": url, "posted_at": id_date("instagram", n["pk"]), "text": (n.get("caption") or {}).get("text") or "",
                "media": [m for m in media if m[1]], "id": str(n["pk"]), "handle": (n.get("user") or {}).get("username"),
                "thumb": n.get("display_uri"), "date_from_id": True,
                "carousel_count": n.get("carousel_media_count")}
    if n.get("shortcode") and "taken_at_timestamp" in n and host == "instagram":
        kids = [e["node"] for e in (n.get("edge_sidecar_to_children") or {}).get("edges", [])] or [n]
        media = [("video", k.get("video_url")) if k.get("is_video") else ("image", k.get("display_url")) for k in kids]
        cap = (n.get("edge_media_to_caption") or {}).get("edges") or [{}]
        return {"url": f"https://www.instagram.com/p/{n['shortcode']}/", "posted_at": _iso(n["taken_at_timestamp"]),
                "text": (cap[0].get("node") or {}).get("text") or "", "media": [m for m in media if m[1]],
                "id": str(n.get("id") or n["shortcode"]), "handle": (n.get("owner") or {}).get("username") or "",
                "thumb": n.get("display_url"), "likes": (n.get("edge_liked_by") or n.get("edge_media_preview_like") or {}).get("count"),
                "comments": (n.get("edge_media_to_comment") or {}).get("count")}
    return None


def _ig_sound(n, user):
    from .sounds import ig_sound
    return ig_sound(n, user)


def tt_node(n: dict) -> dict | None:
    if not (n.get("createTime") and n.get("id") and isinstance(n.get("author"), dict) and ("video" in n or "imagePost" in n)):
        return None
    post = public._tt_item(n)
    stats = n.get("stats") or {}
    from .sounds import tt_from_item
    return post | {"id": str(n["id"]), "handle": n["author"].get("uniqueId"), "thumb": (n.get("video") or {}).get("cover"),
                   "likes": stats.get("diggCount"), "comments": stats.get("commentCount"), "pinned": n.get("isPinnedItem") or None,
                   "sound": tt_from_item(n["music"], n["author"].get("uniqueId")) if n.get("music") else None}


def _x_media(entities) -> list:
    out = []
    for m in (entities or {}).get("media") or []:
        if m.get("type") in ("video", "animated_gif"):
            mp4 = [v for v in (m.get("video_info") or {}).get("variants", []) if v.get("content_type") == "video/mp4"]
            if mp4:
                out.append(("video", max(mp4, key=lambda v: v.get("bitrate") or 0)["url"]))
                continue
        if m.get("media_url_https"):
            out.append(("image", m["media_url_https"] + "?name=orig"))
    return out


def x_node(n: dict) -> dict | None:
    legacy = n.get("legacy")
    if not (isinstance(legacy, dict) and n.get("rest_id") and "full_text" in legacy and "created_at" in legacy):
        return None
    if "retweeted_status_result" in legacy:  # a repost of someone else's post
        return None
    user = ((n.get("core") or {}).get("user_results") or {}).get("result") or {}
    name = (user.get("core") or {}).get("screen_name") or (user.get("legacy") or {}).get("screen_name") or "i"
    when = datetime.strptime(legacy["created_at"], "%a %b %d %H:%M:%S %z %Y").astimezone(UTC).isoformat(timespec="seconds")
    text = ((n.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result", {}).get("text") or legacy["full_text"]
    media = _x_media(legacy.get("extended_entities"))
    return {"url": f"https://x.com/{name}/status/{n['rest_id']}", "posted_at": when, "text": text, "media": media,
            "id": n["rest_id"], "handle": name, "thumb": next((u for k, u in media if k == "image"), None),
            "likes": legacy.get("favorite_count"), "comments": legacy.get("reply_count")}


def fb_node(n: dict) -> dict | None:
    """A Facebook Story: its url, and the first creation time, words and media found inside it."""
    if not (n.get("__typename") == "Story" and isinstance(n.get("url"), str) and "facebook.com" in n["url"]
            and (n.get("post_id") or n.get("id"))):
        return None
    when, text, media = None, "", []
    for d in walk(n):
        when = when or d.get("creation_time")
        if not text and isinstance(d.get("message"), dict):
            text = d["message"].get("text") or ""
        if video := d.get("browser_native_hd_url") or d.get("playable_url_quality_hd") or d.get("playable_url"):
            media.append(("video", video))
        elif isinstance(d.get("photo_image"), dict) and d["photo_image"].get("uri"):
            media.append(("image", d["photo_image"]["uri"]))
    if not when:
        return None
    media = list(dict.fromkeys(media))
    return {"url": n["url"], "posted_at": _iso(when), "text": text, "media": media, "id": str(n.get("post_id") or ""),
            "thumb": next((u for k, u in media if k == "image"), None)}


NODES = {"instagram": ig_node, "threads": lambda n: ig_node(n, "threads"), "tiktok": tt_node, "x": x_node, "facebook": fb_node}
FEEDS = {  # the responses worth parsing, per platform (documents are always parsed for embedded JSON)
    "instagram": re.compile(r"/graphql|/api/v1/(?:feed|users/web_profile_info|media)"),
    "threads": re.compile(r"/graphql|/api/"),
    "tiktok": re.compile(r"/api/(?:post/item_list|creator/item_list|item/detail)"),
    "x": re.compile(r"/i/api/graphql/[^/]+/(?:UserTweets|UserMedia|UserTweetsAndReplies|TweetDetail|TweetResultByRestId)"),
    "facebook": re.compile(r"/api/graphql"),
}
EMBEDDED = re.compile(r'<script[^>]+type="application/(?:json|ld\+json)"[^>]*>(.*?)</script>', re.S)


def parse(platform: str, body) -> list[dict]:
    """Every post in one JSON body (a dict, a list, or Facebook's newline-separated chunks)."""
    if isinstance(body, str):
        out = []
        for chunk in body.splitlines():
            try:
                out += parse(platform, json.loads(chunk))
            except ValueError:
                continue
        return out
    node, seen, out = NODES[platform], set(), []
    for d in walk(body):
        p = node(d)
        if p and p["url"] not in seen:
            seen.add(p["url"])
            out.append(p)
    return out


def parse_page(platform: str, html: str) -> list[dict]:
    """Posts in a page's embedded JSON (<script type=application/json>, TikTok's rehydration block)."""
    out = []
    for block in EMBEDDED.findall(html) + public.REHYDRATION.findall(html):
        try:
            out += parse(platform, json.loads(block))
        except ValueError:
            continue
    return out


# Steps: (case, platform, url, emit) → (items, complete)

async def free(case, platform, url, emit):
    """Free tools, never signed in: yt-dlp lists TikTok and YouTube whole; instaloader lists a public Instagram account
    as a logged-out visitor sees it (igfree.py)."""
    if platform == "tiktok":  # its first page is saved, with covers, while the rest is still listed: the review starts on it
        early = []
        loop = asyncio.get_running_loop()
        page = lambda got: loop.call_soon_threadsafe(lambda: early.append(asyncio.ensure_future(_first_page(case, platform, url, got, emit))))  # noqa: E731
        # a media pull wants only what was posted since its start date: the listing stops once it is past it
        # media puller faster"; 194 posts listed in 23.5 s to keep 1); a search still reads the whole history (old birthdays)
        since = window_start(MEDIA_EARLY[(case.name, url)]) if case is not None and (case.name, url) in MEDIA_EARLY else None
        try:
            return await _ytdlp_list(platform, url, None, page, since=since)
        finally:
            await asyncio.gather(*early, return_exceptions=True)  # before the full save: one writer at a time
    if platform == "youtube":
        return await _ytdlp_list(platform, url, None)
    if platform == "instagram":
        from . import igfree
        if exits.off("instagram"):
            raise Skip("Instagram is switched off (HUNT_SKIP)")
        try:
            return await igfree.posts(url, wait=False)  # never waits on Instagram: the rest comes in the background
        except igfree.Blocked as e:
            raise Skip(f"instaloader: {e}") from e
    if platform == "facebook":
        from . import fbfree
        # a media pull reads back to its start date only (NASA's page: 200 posts in 135 s to keep 12); a search reads it all
        since = window_start(MEDIA_EARLY[(case.name, url)]) if case is not None and (case.name, url) in MEDIA_EARLY else None
        try:
            got, note = await fbfree.posts(url, since, FB_LIMIT)
            if not got and since:  # nothing since then: the newest few, for "the last update was on <date>"
                got, note = await fbfree.posts(url, None, 3)
        except fbfree.Blocked as e:
            raise Skip(f"Facebook (logged out): {e}") from e
        if not got:
            raise Skip(note or "Facebook showed no posts logged out")
        return got, bool(since) or len(got) < FB_LIMIT
    if platform == "threads":  # the logged-out profile page carries the latest posts, media included (sources/threads.py)
        from .sources.threads import PAGE
        h = handle(url).lstrip("@")

        async def go(e):
            async with httpx.AsyncClient(proxy=e.proxy, timeout=20, follow_redirects=True, headers={"User-Agent": UA, **PAGE}) as c:
                r = await c.get(f"https://www.threads.com/@{h}")  # threads.net sends a logged-out visitor to a login page
            if r.status_code == 429:
                raise exits.Blocked("Threads asked to slow down")
            return r.text
        got = [p for p in parse_page("threads", await exits.arun("threads", go)) if (p.get("handle") or "").lower() == h.lower()]
        if not got:
            raise Skip("Threads showed no posts logged out")
        return got, False  # only the latest posts: a signed-in read, where there is one, may list more
    raise Skip("no free tool lists this platform without a sign-in")


async def signed(case, platform, url, emit):
    """The fallback: only when free tools and Apify couldn't
    get it, and only on a platform she signed in to. gallery-dl with the session's cookies first (no page is opened),
    then one short, spaced visit in Hunt's browser."""
    if platform in SIGNED_OUT_ONLY:
        raise Skip(f"{NAMES[platform]} is never read signed in (it can show who looked)")
    if not await _connected(platform):
        raise Skip("no account signed in (accounts are optional)")
    if platform == "instagram":
        if not await ig_signed_ready():
            r = exits.resting(SIGNED_SITE, signed_exit())
            raise Skip(f"her Instagram session rests until {time.strftime('%H:%M', time.localtime(r[0]))}" if r
                       else "Instagram is switched off or not signed in")
        try:
            await spend_signed()
            got, complete = await _signed_reads(case, platform, url, emit)
        except exits.Paused as e:
            raise Skip(str(e)) from e
        except Exception as e:  # noqa: BLE001
            if signed_trouble(e):
                raise Skip(f"Instagram challenged her session; it rests and the read goes signed out ({str(e)[:120]})") from e
            raise
        if len(got) > 12:  # gallery-dl pages 12 posts a request: book the rest against the session's budget
            for _ in range(len(got) // 12):
                exits._tokens(SIGNED_SITE, signed_exit(), True)
        return got, complete
    return await _signed_reads(case, platform, url, emit)


async def _signed_reads(case, platform, url, emit):
    if platform in ("instagram", "x", "threads", "facebook") and (cookies := await _cookies(platform)):
        try:
            return await _gallerydl_list(platform, url, cookies)
        except Skip as e:
            emit({"type": "log", "message": f"{NAMES[platform]} gallery-dl: {e}"})
    return await in_browser(case, platform, url, emit)


async def _cookies(platform) -> str | None:
    try:
        return await vault.export(platform) if platform in vault.SITES else None
    except Exception:  # noqa: BLE001  the engine can't start here: the free tools go signed out
        return None


def _secuids() -> dict:
    try:
        return json.loads((HOME / "cache" / "tiktok-secuid.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _keep_secuid(h: str, sec: str | None) -> None:
    if h and sec and sec.startswith("MS4w") and _secuids().get(h) != sec:
        f = HOME / "cache" / "tiktok-secuid.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(_secuids() | {h: sec}), encoding="utf-8")


async def _secuid(h: str) -> str | None:
    """A TikTok account's secUid (its permanent id): from the cache, else its public page (one plain GET)."""
    if sec := _secuids().get(h):
        return sec
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": UA}) as c:
            r = await c.get(f"https://www.tiktok.com/@{h}")
        sec = ((public._page_json(r, "webapp.user-detail").get("userInfo") or {}).get("user") or {}).get("secUid")
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    _keep_secuid(h, sec)
    return sec


async def _ytdlp_list(platform, url, cookies, page=None, since=None):
    base = re.sub(r"/(?:videos|shorts|streams|featured)/?$", "", url.rstrip("/"))
    targets = [f"{base}/videos", f"{base}/shorts", f"{base}/streams"] if platform == "youtube" else [url]
    items, said = await _ytdlp_targets(platform, targets, cookies, page, since)
    if platform == "tiktok" and not items and (sec := await _secuid(handle(url))):
        # yt-dlp's "unable to extract secondary user ID" on some profiles: its tiktokuser: form takes the id directly
        items, said = await _ytdlp_targets(platform, [f"tiktokuser:{sec}"], cookies, page, since)
    if not items and said:
        if (kind := public._wall(said)) != "tool error":
            raise public.Wall(kind, said)
        raise Skip(f"yt-dlp: {said}")
    return items, bool(items)


# shortcut: the newest 300 per YouTube tab (videos, shorts, streams): NASA's whole channel took 309 s through a VPS
# (bench, 2026-12-04); a claimant with more than that since the loss would need a date stop instead
YT_TAB_MAX = 300


PAGE = 24  # TikTok posts listed before the first ones are saved and reviewed (yt-dlp reads ~30 a page)
PAST_STOP = 4  # TikTok lists newest first, after up to 3 pinned posts: this many in a row before the start date end it


def past_since(e: dict, since: str | None) -> bool | None:
    """Was this listed post (a yt-dlp entry) posted before `since` (YYYY-MM-DD)? None when it carries no date."""
    if not since:
        return None
    when = _iso(e.get("timestamp")) or (f"{e['upload_date'][:4]}-{e['upload_date'][4:6]}-{e['upload_date'][6:8]}"
                                         if re.fullmatch(r"\d{8}", str(e.get("upload_date") or "")) else None)
    return None if not when else when[:10] < since[:10]


async def _ytdlp_targets(platform, targets, cookies, page=None, since=None):
    """yt-dlp's flat listing. TikTok's comes one post a line as it is read (-j, --lazy-playlist), and `page(items)` is
    called once with the first PAGE of them (from yt-dlp's reading thread: it must only schedule): the listing took
    18 s for 194 posts, the first page is in after a few (2026-12-05)."""
    items, said = [], ""
    for target in targets:
        streamed = platform == "tiktok"
        argv = public._ytdlp("--flat-playlist", "-j" if streamed else "-J", *(["--cookies", cookies] if cookies else []),
                             *(["--extractor-args", "youtubetab:approximate_date", "--lazy-playlist", "--playlist-end", str(YT_TAB_MAX)]
                               if platform == "youtube" else ["--lazy-playlist"] if streamed else []), target)
        seen, past = [], [0]

        def each(line):  # hands the first page on; with `since`, ends the run once PAST_STOP posts in a row are older
            if not (page and len(seen) < PAGE) and not since:
                return False
            try:
                e = json.loads(line)
            except ValueError:
                return False
            if not e.get("url") or e.get("_type") == "playlist":
                return False
            if page and len(seen) < PAGE:
                seen.append(_ytdlp_item(platform, e))
                if len(seen) == PAGE:
                    page(list(seen))
            if (old := past_since(e, since)) is not None:
                past[0] = past[0] + 1 if old else 0
            return past[0] >= PAST_STOP
        lines, err, rc = await public._run(platform, argv, each if streamed else None)
        try:
            data = {"entries": [json.loads(line) for line in lines]} if streamed else json.loads("".join(lines))
            if (streamed and not lines) or not isinstance(data, dict):  # -J prints null when it failed
                raise ValueError
        except ValueError:
            said = public._said(lines, err, rc) or said
            continue
        if streamed:
            data["channel_id"] = next((e.get("channel_id") for e in data["entries"] if e.get("channel_id")), None)
        if platform == "tiktok":
            _keep_secuid(handle(target) if "tiktok.com" in target else None, data.get("channel_id"))
        for e in data.get("entries") or []:
            if e.get("_type") == "playlist" or not e.get("url"):
                continue
            items.append(_ytdlp_item(platform, e))
    return items, said


COVERS_OF = 12  # a candidate's newest posts whose covers a face check reads


async def covers_of(url: str, folder, n: int = COVERS_OF) -> list[tuple[str, object]]:
    """A TikTok account's newest `n` post covers, saved in `folder`, for a face check across several pictures
    (face.others(case, gal, items={url: these})): [(post url, file path)]. One listing through the exits budget,
    logged out (yt-dlp, its first page only), and the covers straight from TikTok's image servers. [] for another
    platform, a private or empty account, or a listing that fails."""
    from pathlib import Path
    if platform_of(url) != "tiktok":
        return []  # shortcut: TikTok only (Instagram and Facebook reads are paused, 2026-12-05); add them through their collectors
    argv = public._ytdlp("--flat-playlist", "-J", "--playlist-end", str(n), url)
    lines, err, rc = await public._run("tiktok", argv)
    try:
        entries = (json.loads("".join(lines)) or {}).get("entries") or []  # "null" when the listing failed
    except ValueError:
        return []
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    items = [_ytdlp_item("tiktok", e) for e in entries if e.get("url")][:n]

    async def one(client, i, item):
        if not item.get("thumb"):
            return None
        try:
            r = await client.get(item["thumb"])
            r.raise_for_status()
        except httpx.HTTPError:
            return None
        path = folder / f"{i}.jpg"
        path.write_bytes(r.content)
        return item["url"], path
    async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": UA}) as client:  # never HUNT_PROXY
        got = await asyncio.gather(*(one(client, i, item) for i, item in enumerate(items)))
    return [g for g in got if g]


MEDIA_EARLY: dict[tuple[str, str], str | None] = {}  # (case, account) of a media pull -> its injury date: files from the first page on


async def _first_page(case, platform, url, items, emit):
    """The first listed posts saved with their covers, and the review told (the "covers saved" note), while the listing
    goes on. The full save after the listing finds them already there."""
    want = MEDIA_EARLY.get((case.name, url))
    for item in items:
        if want and _before(item, want):  # a media pull keeps from her start date (one older post is picked after the listing)
            continue
        save_meta(case, platform, url, dict(item), "free")
    case.db.commit()
    async with httpx.AsyncClient(timeout=60, follow_redirects=True, headers={"User-Agent": UA}) as client:  # never HUNT_PROXY
        await _thumbs(case, client, url, asyncio.Semaphore(PARALLEL), photos=True)
        saved = _covers(case, url)
        emit({"type": "source", "source": NAMES[platform], "seed": url, "status": "running", "covers": saved, "found": len(items),
              "checked": len(items), "note": "covers saved"})
        if want is not None:  # a media pull: these files start while the listing goes on
            await _media(case, client, pending(case, url), want, emit, NAMES[platform], asyncio.Semaphore(PARALLEL), url)


def _ytdlp_item(platform, e: dict) -> dict:
    thumbs = [t for t in e.get("thumbnails") or [] if t.get("url")]
    thumb = next((t["url"] for t in thumbs if t.get("id") in ("originCover", "cover")), thumbs[-1]["url"] if thumbs else None)
    when, note = _iso(e.get("timestamp")), None
    if not when and e.get("upload_date"):
        when = datetime.strptime(e["upload_date"], "%Y%m%d").replace(tzinfo=UTC).isoformat(timespec="seconds")
    if platform == "youtube" and when and e.get("_type") == "url":  # a channel listing only says "3 weeks ago"
        note = "approximate: YouTube's channel listing says how long ago"
    text = "\n".join(filter(None, (e.get("title"), e.get("description") if e.get("description") != e.get("title") else None)))
    from .sounds import tt_from_listing
    # yt-dlp's Instagram "uploader" is the display name ("Dorian Vell"); its channel / uploader_id is the handle
    return {"url": e["url"], "posted_at": when, "text": text or "", "media": [("video", e["url"])], "id": str(e.get("id") or ""),
            "handle": (e.get("channel") or e.get("uploader_id") if platform == "instagram" else None) or e.get("uploader") or e.get("channel"),
            "thumb": thumb, "likes": e.get("like_count"),
            "comments": e.get("comment_count"), "views": e.get("view_count"), "duration": e.get("duration"), "date_note": note,
            "sound": tt_from_listing(e, handle(e["url"])) if platform == "tiktok" else None}


GDL_URL = {"instagram": "https://www.instagram.com/{h}/posts/", "x": "https://x.com/{h}/timeline",
           "threads": "https://www.threads.com/@{h}", "facebook": "{url}"}


async def _gallerydl_list(platform, url, cookies):
    """gallery-dl's metadata dump (-j), one post per id, signed in with the vault's cookies."""
    target = GDL_URL[platform].format(h=handle(url), url=url)
    argv = [sys.executable, "-m", "gallery_dl", "-j", "--cookies", cookies, "-o", "videos=true", target]
    lines, err, rc = await public._run(platform, argv)
    try:
        msgs = json.loads("".join(lines))
    except ValueError:
        raise Skip(f"gallery-dl: {public._said(lines, err, rc) or 'no output'}")
    return gallerydl_items(platform, msgs), True


def gallerydl_items(platform, msgs: list) -> list[dict]:
    by_post: dict = {}
    for m in msgs:
        if m and m[0] == -1:
            raise Skip(f"gallery-dl: {m[1].get('message')}")
        if not (m and m[0] == 3 and len(m) == 3):  # 3: a file, with its post's metadata
            continue
        src, kw = m[1], m[2]
        pid = str(kw.get("post_shortcode") or kw.get("tweet_id") or kw.get("post_id") or kw.get("id") or src)
        post = by_post.setdefault(pid, {
            "url": kw.get("post_url") or _post_url(platform, kw, pid), "posted_at": _gdl_date(kw.get("post_date") or kw.get("date")),
            "text": kw.get("description") or kw.get("content") or kw.get("message") or "", "media": [],
            "id": str(kw.get("post_id") or kw.get("tweet_id") or pid),
            "handle": kw.get("username") or (kw.get("author") or {}).get("name") or kw.get("owner_name")})
        kind = "video" if kw.get("extension") in posts.VIDEO or kw.get("video_url") else "image"
        post["media"].append((kind, src))
        post.setdefault("thumb", src if kind == "image" else kw.get("display_url"))
    return list(by_post.values())


def _post_url(platform, kw, pid):
    return {"instagram": f"https://www.instagram.com/p/{pid}/",
            "x": f"https://x.com/{(kw.get('author') or {}).get('name', 'i')}/status/{pid}"}.get(platform, pid)


def _gdl_date(s) -> str | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s)).replace(tzinfo=UTC).isoformat(timespec="seconds")
    except ValueError:
        return None


async def in_browser(case, platform, url, emit):
    if platform not in NODES:
        raise Skip("no browser reader for this platform")
    signed = await vault.connected(platform)
    if platform in SIGNED_OUT_ONLY and signed:  # a signed-in profile open shows her to the subject
        raise Skip(f"{NAMES[platform]} profiles are never opened signed in (it can show who looked)")
    return await browser.call(_browse, platform, url, emit, signed)


async def _browse(platform, url, emit, signed):
    t = await browser.tab(platform)
    found: dict = {}
    pending: set = set()

    async def read(resp):
        try:
            kind = resp.request.resource_type
            if kind == "document":
                items = parse_page(platform, await resp.text())
            elif kind in ("xhr", "fetch") and FEEDS[platform].search(resp.url):
                items = parse(platform, await resp.text())
            else:
                return
            for p in items:
                found.setdefault(p["url"], p)
        except Exception:  # noqa: BLE001  a body that's gone or isn't JSON
            pass

    def on_response(resp):
        task = asyncio.ensure_future(read(resp))
        pending.add(task)
        task.add_done_callback(pending.discard)

    t.page.on("response", on_response)
    if signed:
        await browser.spaced(platform, url)  # never back-to-back visits on one platform, nor too many on one profile a day
    started = asyncio.get_running_loop().time()
    try:
        await t.page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        await browser.pause(2, 3)
        if not await browser.human_check(t, emit, timeout=600 if signed else 0):
            raise Skip(f"{NAMES[platform]} showed a login or human check" + ("" if signed else " (not signed in)"))
        idle, last, end = 0, 0, False
        for _ in range(MAX_SCROLLS):
            await browser.scroll(t.page)
            if pending:
                await asyncio.wait(list(pending), timeout=10)
            if len(found) == last:
                idle += 1
                end = await t.page.evaluate("innerHeight + scrollY >= document.body.scrollHeight - 50")
                if idle >= IDLE:
                    break
            else:
                idle, last = 0, len(found)
                if len(found) % 60 < 12:
                    emit({"type": "log", "message": f"{NAMES[platform]}: {len(found)} posts listed so far"})
            if not await browser.human_check(t, emit, timeout=600 if signed else 0):
                break
            if signed and asyncio.get_running_loop().time() - started > VISIT_S:  # never camp on a profile
                emit({"type": "log", "message": f"{NAMES[platform]}: visit kept short ({VISIT_S} s); {len(found)} posts read"})
                break
        if signed:
            vault.used(platform)
        # Signed out, Instagram and Facebook show a first page only; a feed that stopped growing at its end is all
        complete = bool(found) and end and (signed or platform in ("tiktok", "youtube"))
        return list(found.values()), complete
    finally:
        t.page.remove_listener("response", on_response)
        if signed:
            await browser.leave(t)  # off the profile at once


# Comments: the caption is the post's text; of the comments, only those that matter are kept (the owner's replies, and
# anything about the injury, work or an activity: the footage review's own keyword stems), with a count of the rest.

GENERIC = re.compile(r"^(?:[\W_]|happy|birthday|bday|hbd|feliz|cumple(?:años)?|congrat\w*|felicidades|love|luv|nice|beautiful|gorgeous|"
                     r"cute|wow|yes|yay|omg|lol|lmao|haha\w*|amazing|awesome|fire|goals|queen|king|bro|sis|thanks?|thank you|gracias|"
                     r"te amo|te quiero|you|u|so|my|the|a|and|y|de|mi|hermos[oa]|lind[oa]|que|qué|guap[oa]|muy|very|too|look|looks?|"
                     r"great|good|best|always|day|dia|día|have|enjoy|blessed|god|bless|xo|xoxo|\s)+$", re.I)
SPANISH = ["dolor", "lesi[oó]n", "cirug[ií]a", "m[eé]dico", "hospital", "espalda", "rodilla", "cuello", "accidente", "trabaj\\w*",
           "gimnasio", "corr(?:er|iendo)", "bail\\w*", "levant\\w*", "terapia"]
COMMENTS_AT_ONCE = 4  # logged-out comment reads at once per account (TikTok, YouTube)
MAX_COMMENT_POSTS = 40  # posts whose comments are read per account: after the injury first, newest first
# ...more where the site has no hourly budget
DEEP_COMMENT_POSTS = {"tiktok": 80, "youtube": 80}
MENTION = re.compile(r"(?<![\w.])@([A-Za-z0-9_](?:[A-Za-z0-9_.]{0,28}[A-Za-z0-9_])?)")


# Posts that tell most about the person first: their
# own picks (pinned, a titled highlight, a playlist), life-summary captions, work, places and events, home and the people
# close to them. Sponsored posts say least. General rules only; read first, deepest (comments, media, scan).
TELLS = [
    (5, "pinned", lambda t, x: bool(x.get("pinned"))),
    (4, "their own pick", lambda t, x: bool(x.get("highlight_title") or x.get("playlist"))),
    (4, "life summary", re.compile(r"\b(story of my life|(a )?day in (the|my) life|my day at work|what i'?ve been up to|"
                                   r"best (choice|decision) i'?ve? ever made|biggest \w+ of my life|life update|year in review|"
                                   r"recap of my|my journey|(this|that) (year|month|summer) (i|was))\b", re.I)),
    (3, "work", re.compile(r"\b(my (job|work|shift|office|crew|coworkers?|boss|company|business|clients?)|at work|work(ing|ed)? "
                           r"(for|with|at) @|proud to (join|work|be part)|(new|first) (job|day)|hired|promot(ed|ion)|on set|on the clock)\b|"
                           r"#\w*(grapher|graphy|smith|tech|nurse|chef|barber|stylist|artist|engineer|developer|editor|designer|"
                           r"mechanic|electrician|plumber|welder|trucker|driver|contractor|builder|carpenter|realtor|teacher|life)\b", re.I)),
    (3, "school", re.compile(r"\b(class of (19|20)\d\d|high school|university|college|graduat(e|ed|ion)|diploma|degree|alumni|"
                             r"senior (year|night)|freshman|sophomore)\b", re.I)),
    (3, "names them", re.compile(r"\b(my name is|i'?m called|name ?tag|hello,? my name)\b", re.I)),
    (2, "place or event", re.compile(r"📍|\bat @|#\w*(fest|festival|con|expo|tour|live|week|game|race|marathon|wedding)\b|"
                                     r"\b(festival|concert|convention|expo|wedding|graduation|reunion|vacation|trip to|road trip)\b", re.I)),
    (3, "home", re.compile(r"\b(room update|(my|new|desk|gaming|home|studio) setup|setup tour|my room|home tour|room tour|"
                           r"new (place|house|home|apartment|apt|car|truck|bike|ride)|moved in|my (house|apartment|apt|garage|backyard))\b", re.I)),
    (4, "family occasion", re.compile(r"\b(birthday|bday|b-day|cumplea[ñn]os|anivers[aá]rio|christmas|xmas|navidad|thanksgiving|"
                                      r"easter|mother'?s day|father'?s day|d[ií]a de las madres|family|familia|reunion|wedding|"
                                      r"baby shower|gender reveal|graduation|quincea[ñn]era|holidays?)\b", re.I)),
    (3, "someone close", re.compile(r"\b(my|with (my|the)) (girlfriend|boyfriend|wife|husband|partner|fianc[eé]e?|gf|bf|babe|"
                                    r"mom|mother|dad|father|son|daughter|kids?|brother|sister|bro|sis|grandma|grandpa|family|"
                                    r"best friend|bestie)\b|\banniversary\b", re.I)),
    (-5, "sponsored", re.compile(r"#(ad|ads|sponsored|ambassador|partner|gifted|collab)\b|paid partnership|\b(use|discount|promo) "
                                 r"code\b|thanks? (you )?@\w[\w.]* for (sending|the)|link in (my )?bio|\bgiveaway\b", re.I)),
]


def tells(text: str | None, extra: dict | None = None) -> tuple[int, list[str]]:
    """How much a post tells about the person, and why: (score, ["pinned", "life summary", ...]). The words read off
    its slides (slide_text) count as the caption does."""
    x, got = extra or {}, []
    t = " ".join([text or "", *(x.get("slide_text") or []), *(line for _, line in x.get("frame_text") or [])])
    for w, why, rule in TELLS:
        if rule(t, x) if callable(rule) else rule.search(t):
            got.append((w, why))
    return sum(w for w, _ in got), [why for _, why in got]


# Words on every slide: a flyer, a
# shirt, a name tag, a business sign, a diploma, a screenshot. The extract session's reader (extract.image_text, RapidOCR
# on the CPU, fast mode), once per picture: the facts are kept per file hash, so a slide saved twice is read once.
OCR_CACHE = "create table if not exists ocr_cache (sha256 text primary key, facts text)"
SLIDE_TEXT_MAX = 40  # lines kept per post in post_extra.slide_text
SLIDE_THREADS = 4  # pictures read at once (CPU)
FRAME_VIDEOS = 6  # videos whose frames are read at once (CPU; the host PC has the cores)


def _image_text():
    try:
        from .extract import image_text
        return image_text
    except ImportError:  # the extract session's reader isn't in this copy yet
        return None


def slide_text(case, account_url: str | None = None, read=None) -> dict:
    """Read the text on every image of every post (every slide, not only the first) that hasn't been read; keep it in
    post_extra as slide_text (the lines) and facts ([extract fact, kind text_in_image, value.role, where "slide N, …"]).
    {posts, slides, read, cached, lines, seconds}. Blocking (CPU): run it in a thread."""
    read = read or _image_text()
    out = {"posts": 0, "slides": 0, "read": 0, "cached": 0, "lines": 0, "seconds": 0.0}
    if read is None:
        return out | {"how": "no text reader here (extract.image_text)"}
    case.db.execute(OCR_CACHE)
    where, args = ("and p.account_url = ?", (account_url,)) if account_url else ("", ())
    started = time.monotonic()
    rows = [r for r in case.rows(f"select p.id, p.text, p.posted_at, e.extra from posts p join post_extra e on e.post_id = p.id "
                                 f"where 1=1 {where} order by p.posted_at desc", *args)
            if "slides_read" not in json.loads(r["extra"] or "{}")]
    rows = telling_first(rows)  # the posts that tell most are read first
    media = {r["id"]: case.rows("select id, file, sha256 from media where post_id = ? and kind in ('image', 'screenshot') order by id", r["id"])
             for r in rows}
    cached = {}
    for ms in media.values():
        for m in ms:
            if m["sha256"] and m["sha256"] not in cached and (hit := case.rows("select facts from ocr_cache where sha256 = ?", m["sha256"])):
                cached[m["sha256"]] = json.loads(hit[0]["facts"])
    todo = list({m["sha256"] or str(m["id"]): m for ms in media.values() for m in ms
                 if m["sha256"] not in cached and m["file"] and (Path(case.dir) / m["file"]).is_file()}.values())

    def one(m):
        try:
            return m, read(str(Path(case.dir) / m["file"]))
        except Exception:  # noqa: BLE001  a broken picture: nothing read, the rest go on
            return m, []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(SLIDE_THREADS) as pool:  # the reader runs on the CPU and frees the GIL: several at once
        for m, got in pool.map(one, todo):
            cached[m["sha256"] or str(m["id"])] = got
            if m["sha256"]:
                case.db.execute("insert or replace into ocr_cache values (?, ?)", (m["sha256"], json.dumps(got)))
            out["read"] += 1
    for r in rows:
        lines, facts = [], []
        for n, m in enumerate(media[r["id"]], 1):
            got = cached.get(m["sha256"] or str(m["id"]))
            if got is None:
                continue
            out["slides"] += 1
            for f in got:
                lines.append(f["value"]["text"])
                facts.append({**f, "where": f"slide {n}, {f.get('where') or ''}".rstrip(", "), "media_id": m["id"]})
        if media[r["id"]]:
            _set_extra(case, r["id"], slides_read=len(media[r["id"]]), slide_text=lines[:SLIDE_TEXT_MAX], facts=facts[:SLIDE_TEXT_MAX])
            out["posts"] += 1
            out["lines"] += len(lines)
    out["cached"] = sum(len(ms) for ms in media.values()) - out["read"]
    case.db.commit()
    return out | {"seconds": round(time.monotonic() - started, 2)}


def telling_first(rows: list, text=lambda r: r["text"], extra=lambda r: r["extra"]) -> list:
    """rows (already newest first) with the posts that tell most first, sponsored ones last, date order kept within."""
    def tier(r):
        x = extra(r)
        score = tells(text(r), json.loads(x) if isinstance(x, str) else x)[0]
        return 0 if score >= 3 else 2 if score < 0 else 1
    return sorted(rows, key=tier)


def mentions(text: str | None) -> list[str]:
    """The @handles a caption or comment names, lower-case, in order, once each."""
    return list(dict.fromkeys(m.lower() for m in MENTION.findall(text or "")))


SIZE_KEYS = ("verified", "private", "followers")  # a commenter's size, kept only when the comment list carries it


def commenters(got: list[dict]) -> list[dict]:
    """Everyone who commented on one post, with how often: [{handle, name, n}], most first. Kept for every comment read,
    not only those stored: the family and friends who comment are people they may know (people_seen)."""
    seen: dict[str, dict] = {}
    for c in got:
        key = (c.get("handle") or c.get("author") or "").lstrip("@").lower()
        if key:
            e = seen.setdefault(key, {"handle": c.get("handle") and c["handle"].lstrip("@"), "name": c.get("author"), "n": 0})
            e["n"] += 1
            e |= {k: c[k] for k in SIZE_KEYS if c.get(k) is not None}  # their own size, when the comment list says
    return sorted(seen.values(), key=lambda x: -x["n"])


def _relevant(look_for) -> re.Pattern:
    from . import scan
    keys = [k for k in (look_for or []) if k in scan.CATEGORIES] or list(scan.CATEGORIES)
    stems = [w for k in keys for w in scan.CATEGORIES[k].get("keywords") or []] + scan.CATEGORIES.get("injury", {}).get("keywords", [])
    return re.compile(r"\b(?:" + "|".join(stems + SPANISH) + r")\b", re.I)


# Words that say who someone is to them
# file]"): "happy birthday sis", "love you mom", "proud of you son", "feliz cumpleaños hermano".
KIN_WORDS = re.compile(r"\b(mom|mommy|mama|mum|mother|dad|daddy|papa|pops|father|sis|sister|sissy|bro|brother|bruh|son|daughter|"
                       r"baby ?girl|baby ?boy|aunt|auntie|tia|titi|uncle|tio|cousin|cuz|prima|primo|grandma|grandpa|granny|"
                       r"nana|abuela|abuelo|abuelita|vov[oó]|wife|husband|hubby|wifey|babe|fianc[eé]e?|bae|nephew|niece|sobrin[oa]|"
                       r"hermano|hermana|mamá|papá|m[aã]e|pai|irm[aã]o?|filh[oa]|hij[oa]|mijo|mija|family|familia|fam|in-law|"
                       r"stepmom|stepdad|godmother|godfather|madrina|padrino)\b", re.I)


def keep_comment(c: dict, owner: str, words: re.Pattern) -> bool:
    """The owner's own replies, comments about the injury, work or an activity, and comments that say who someone is to
    them (KIN_WORDS: "happy birthday sis" is kept, a bare "happy birthday!" isn't)."""
    text = (c.get("text") or "").strip()
    if (c.get("handle") or "").lower() == (owner or "").lower():
        return bool(text)
    return bool(text) and (bool(KIN_WORDS.search(text)) or bool(words.search(text)) and not GENERIC.match(text))


# Comments that say who the person is, not what they did: a birthday wish dates the birthday, "love you dad" names a
# relation, "congrats on 10 years at X" an employer
# comments"). keep_comment drops them as bare wishes; a few per post are kept beside its own for evidence.read.
IDENTITY_PER_POST = 8
IDENTITY = re.compile(r"\b(?:birthday|bday|b-day|hbd|cumple\w*|turn(?:ing|ed|s)?\s+\d{1,3}|\d{1,3}(?:st|nd|rd|th)\s+(?:birthday|bday)|"
                      r"anniversary|aniversario|years (?:at|with)|mom|mum|mama|mam[aá]|mother|dad|papa|pap[aá]|father|brother|sister|"
                      r"bro|sis|son|daughter|wife|husband|hubby|wifey|uncle|aunt|t[ií]o|t[ií]a|grandma|grandpa|abuel[ao]|cousin|primo|prima|"
                      r"hermano|hermana|hijo|hija|esposo|esposa|nephew|niece)\b", re.I)


def identity_comment(c: dict) -> bool:
    return bool(IDENTITY.search(c.get("text") or ""))


def _ytdlp_comments(info: dict, post_url: str) -> list[dict]:
    out = []
    for c in info.get("comments") or []:
        out.append({"author": c.get("author"), "handle": (c.get("author") or "").lstrip("@"), "text": c.get("text"),
                    "posted_at": _iso(c.get("timestamp")), "posted_at_precision": "second" if c.get("timestamp") else None,
                    "likes": c.get("like_count"), "reply_to": None if c.get("parent") in (None, "root") else c.get("parent"),
                    "url": post_url, "is_owner": c.get("author_is_uploader")})
    return out


# Big accounts
# fucking comment on that huge account"): thousands of fans comment, the family is a handful. Sized from what the case
# already holds (the profile's follower count, the likes its posts get): no extra read.
BIG_FOLLOWERS, BIG_LIKES, BIG_VIEWS = 10_000, 2_000, 20_000  # followers, or a post's median likes or views, from which an account is big
BIG_POSTS, BIG_COMMENTS = 8, 20  # on a big account: personal posts read, comments a post


def is_big(case, account_url: str) -> dict | None:
    """{followers, likes_typical} when the account is big (fans, not friends), else None."""
    size = next((v for v in account_sizes(case).values() if v.get("url") == account_url), None)
    if size is None:  # not one of hers yet (read ahead): its own posts' likes and its profile's count
        from statistics import median
        from .search import counts
        xs = [json.loads(r["extra"] or "{}") for r in case.rows("select e.extra from posts p join post_extra e on e.post_id = p.id "
                                                              "where p.account_url = ?", account_url)]
        typical = lambda k: int(median(v)) if (v := [x[k] for x in xs if isinstance(x.get(k), int)]) else None  # noqa: E731
        attrs = next((json.loads(r["attrs"] or "{}") for r in case.rows("select attrs from findings where url = ?", account_url)), {})
        size = {**counts(attrs), "likes_typical": typical("likes"), "views_typical": typical("views")}
    size = {**size, "followers": size.get("followers") or _state(case, account_url).get("followers")}  # size_of's read
    if (size.get("followers") or 0) >= BIG_FOLLOWERS or (size.get("likes_typical") or 0) >= BIG_LIKES \
            or (size.get("views_typical") or 0) >= BIG_VIEWS:
        return {k: size.get(k) for k in ("followers", "likes_typical", "views_typical")}
    return None


# Creator mode
# content ... it can learn about me from my posts. But the comments on most of that's going to be useless"): a big
# account's own words come first, its most telling posts: what is said (the scan's whisper pool, helpers first, in
# parallel), the words on its covers and slides, and the facts extract reads from them (job, town, family said aloud,
# partner, school, car). Its fans' comments are never read (comments_for on a big account).
CREATOR_POSTS = 100  # own posts heard and read per creator account: every one listed, in creator_pick's order, within the budget
STORY_S = 150  # extract.story's model time per run: newest and oldest first, the rest next run (cached per post)
CREATOR_BUDGET_S = 300  # seconds of hearing and reading a creator account gets
CREATOR_LISTED = 100  # posts listed to choose them from (TikTok, the exits budget)
STORY = re.compile(r"\b(story ?time|my story|life story|about me|my life|part \d+|pt\.? ?\d+|my journey|how i\b|q ?& ?a|q and a|"
                   r"get to know me|who i am|my past|growing up|when i was|the day i|why i\b|how i got|my first|i quit|i got fired|"
                   r"i moved|my dad|my mom|my family|my brother|my sister|my girlfriend|my wife|my son|my daughter)\b", re.I)


FRAME_MAX = 60  # frames read per video
FRAME_EVERY = 2  # seconds between frames read: a caption stays on screen for two or more
FRAME_SAME = 6  # bits apart (of 64) under which a frame is the same picture as the last one read: a talking head
WATERMARK = re.compile(r"^(?:tik ?tok|@[\w.]+|capcut|instagram|reels?)$", re.I)


def frame_text(path, read, tmp: Path, most: int = FRAME_MAX) -> list[list]:
    """The words on screen through a video: one frame a second, 720 px tall,
    a frame that looks like the last one read skipped, each new line once: [[seconds, line], ...]."""
    import shutil
    import subprocess
    from PIL import Image
    from . import reel
    folder = tmp / f"ft_{Path(path).stem}"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run([reel.ffmpeg(), "-v", "error", "-i", str(path), "-vf", f"fps=1/{FRAME_EVERY},scale=-2:720", "-frames:v", str(most),
                        "-q:v", "4", str(folder / "%04d.jpg")], timeout=120)
        out, seen, last = [], set(), None
        for f in sorted(folder.glob("*.jpg")):
            g = Image.open(f).convert("L").resize((9, 8))
            px = list(g.getdata())
            bits = [px[r * 9 + c] < px[r * 9 + c + 1] for r in range(8) for c in range(8)]  # a difference hash
            if last is not None and sum(a != b for a, b in zip(bits, last)) < FRAME_SAME:
                continue
            last = bits
            t = (int(f.stem) - 1) * FRAME_EVERY
            for fact_ in read(str(f)):
                line = " ".join(fact_["value"]["text"].split())
                key = re.sub(r"[^a-z0-9]", "", line.lower())
                if len(key) >= 3 and key not in seen and not WATERMARK.match(line):
                    seen.add(key)
                    out.append([t, line])
        return out
    except (OSError, subprocess.SubprocessError):
        return []
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def creator_pick(rows: list[dict], n: int = CREATOR_POSTS) -> list[dict]:
    """The posts that tell their story, in order: the
    pinned, the most viewed, those whose caption or cover says it's their story (STORY), then the telling and newest."""
    xs = {r["id"]: json.loads(r["extra"] or "{}") for r in rows}
    said = lambda r: " ".join([r["text"] or "", *(xs[r["id"]].get("slide_text") or [])])  # noqa: E731
    pinned = [r for r in rows if xs[r["id"]].get("pinned")]
    viewed = sorted((r for r in rows if isinstance(xs[r["id"]].get("views"), int)), key=lambda r: -xs[r["id"]]["views"])[:8]
    story = [r for r in rows if STORY.search(said(r))]
    out, seen = [], set()
    for r in [*pinned, *viewed, *story, *telling_first(rows)]:
        if r["id"] not in seen:
            seen.add(r["id"])
            out.append(r)
    return out[:n]
CREATOR_AT_ONCE = 10  # videos fetched and heard at once


def empty(f: dict) -> bool:
    """A fact that says nothing: a vehicle with no type, make, model or plate read (extract: 11 of 17 were "photo in
    post" with empty keys)."""
    v = f.get("value")
    return f.get("kind") == "vehicle" and not (isinstance(v, dict) and any(str(v.get(k) or "").strip() for k in ("type", "make", "model", "plate")))


def keep_facts(case, mine: list[dict], facts: list[dict]) -> int:
    """Facts into each post's post_extra.facts by its url, once each (kind and quote): what the report, the detective
    and the dig read. Returns how many were new."""
    by_url: dict[str, list] = {}
    for f in facts:
        if empty(f):
            continue
        by_url.setdefault(f.get("url") or "", []).append(f)
    added = 0
    for p in mine:
        if not by_url.get(p["url"]):
            continue
        x = json.loads((case.rows("select extra from post_extra where post_id = ?", p["id"]) or [{"extra": "{}"}])[0]["extra"] or "{}")
        have = x.get("facts") or []
        keys = {(f.get("kind"), f.get("quote")) for f in have}  # from_posts carries the stored facts back: once each
        new = [f for f in by_url[p["url"]] if (f.get("kind"), f.get("quote")) not in keys][:60]
        if new:
            _set_extra(case, p["id"], facts=have + new)
            added += len(new)
    case.db.commit()
    return added


VEHICLES_SEEN_S = 90  # extract.vehicles_seen's own budget per account


async def own_vehicles(case, account_url: str, mine: list[dict] | None = None) -> dict:
    """The vehicles in an account's own photos and video frames (extract.vehicles_seen: the describer, kept only when
    someone is with it or the post says it's theirs), into post_extra.facts. {seen, with_make_model, seconds} or
    {why} when extract's reader isn't here."""
    started = time.monotonic()
    try:
        from .extract import vehicles_seen
    except ImportError:
        return {"why": "no vehicle reader here (extract.vehicles_seen)"}
    mine = mine if mine is not None else [p for p in posts.list_posts(case) if p.get("account_url") == account_url]
    try:
        facts, stats = await vehicles_seen(mine, case.dir, budget_s=VEHICLES_SEEN_S)
    except Exception as e:  # noqa: BLE001  the describer is down: nothing seen, the rest stands
        return {"why": f"{type(e).__name__}: {str(e)[:120]}"}
    keep_facts(case, mine, facts)
    v = [f["value"] for f in facts if isinstance(f.get("value"), dict)]
    return {"seen": len(facts), "with_make_model": sum(bool(x.get("make") or x.get("model")) for x in v),
            "seconds": round(time.monotonic() - started, 1), "stats": stats}


async def learn_from_own(case, platform: str, account_url: str, emit=lambda e: None, n: int = CREATOR_POSTS,
                         budget: float = CREATOR_BUDGET_S) -> dict:
    """{posts, videos, transcripts, words, facts: {kind: n}, seconds}. The n most telling posts of the account (tells),
    newest first within: each video fetched at low resolution through the site's budget and heard once (scan.hear keeps
    the transcript in post_extra), each cover and slide read for words (slide_text), then extract.from_posts' facts on
    the posts kept in post_extra.facts (kind, value, quote, url)."""
    from . import scan
    started = time.monotonic()
    listed = 0
    if platform == "tiktok" and not os.environ.get("HUNT_OFFLINE"):  # past the first page: the life-story videos are rarely the newest
        try:
            got = await _newest(platform, account_url, CREATOR_LISTED)
        except Exception:  # noqa: BLE001  a refusal: what is listed already is chosen from
            got = []
        for p_ in got:
            save_meta(case, platform, account_url, p_, "creator")
        case.db.commit()
        listed = len(got)
    rows = case.rows("select p.id, p.url, p.text, p.posted_at, e.extra from posts p join post_extra e on e.post_id = p.id "
                     "where p.account_url = ? and p.origin = 'fetched' order by p.posted_at desc", account_url)
    gate = asyncio.Semaphore(CREATOR_AT_ONCE)
    tmp = Path(case.dir) / "frames"
    tmp.mkdir(exist_ok=True)

    async def video_of(r):  # the saved video, else a low-resolution copy now (yt-dlp, the site's exits budget)
        m = case.rows("select id, file, duration from media where post_id = ? and kind = 'video' order by id limit 1", r["id"])
        if m and (Path(case.dir) / m[0]["file"]).is_file():
            return m[0]
        if platform not in ("tiktok", "youtube", "instagram") or os.environ.get("HUNT_OFFLINE"):
            return None
        f = tmp / f"own_{r['id']}.mp4"
        if not f.exists():
            await public._run(platform, public._ytdlp("-f", "worst[ext=mp4]/worst", "-o", str(f), r["url"]))
        if not f.exists():
            return None
        file, sha = posts.store(case, f)
        posts.attach(case, r["id"], "video", file, sha, r["url"])
        f.unlink(missing_ok=True)
        return case.rows("select id, file, duration from media where post_id = ? and sha256 = ?", r["id"], sha)[0]

    async def cover_words(r):  # a video's cover often carries its title in big letters: read like a slide
        x = json.loads(r["extra"] or "{}")
        src = x.get("thumbnail_url")
        if x.get("slide_text") or not src or os.environ.get("HUNT_OFFLINE"):
            return
        read = _image_text()
        if not read:
            return
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as client:
                file, sha = await posts._download(case, client, src)
        except (httpx.HTTPError, ValueError, OSError):
            return
        got = await asyncio.to_thread(read, str(Path(case.dir) / file))
        _set_extra(case, r["id"], slide_text=[f["value"]["text"] for f in got][:SLIDE_TEXT_MAX],
                   facts=[{**f, "where": f"cover, {f.get('where') or ''}".rstrip(", ")} for f in got][:SLIDE_TEXT_MAX])

    async def covered(r):
        async with gate:
            await cover_words(r)
    await asyncio.gather(*(covered(r) for r in rows))  # every listed cover's words first: "storytime", "part 1" are on covers
    rows = case.rows("select p.id, p.url, p.text, p.posted_at, e.extra from posts p join post_extra e on e.post_id = p.id "
                     "where p.account_url = ? and p.origin = 'fetched' order by p.posted_at desc", account_url)
    rows = creator_pick(rows, n)
    out = {"listed": listed or len(rows), "posts": len(rows), "videos": 0, "transcripts": 0, "words": 0, "screen_lines": 0,
           "left": 0, "facts": {}}
    deadline = started + budget

    read = _image_text()
    frames_gate = asyncio.Semaphore(FRAME_VIDEOS)  # frame reading is CPU: a few videos at once

    async def one(r):
        async with gate:
            if time.monotonic() > deadline:  # past the budget: the rest wait for a later pass (order kept)
                out["left"] += 1
                return
            m = await video_of(r)
            if not m:
                return
            out["videos"] += 1
            path = Path(case.dir) / m["file"]

            async def screen():
                if not read or "frame_text" in json.loads(case.rows("select extra from post_extra where post_id = ?", r["id"])[0]["extra"] or "{}"):
                    return []
                async with frames_gate:
                    lines = await asyncio.to_thread(frame_text, path, read, tmp)
                _set_extra(case, r["id"], frame_text=lines[:200],
                           facts=json.loads(case.rows("select extra from post_extra where post_id = ?", r["id"])[0]["extra"] or "{}").get("facts", [])
                           + [{"kind": "text_in_image", "value": {"text": line, "role": "screen"}, "quote": line,
                               "where": f"video {t // 60}:{t % 60:02d}", "by": "ocr", "confidence": 0.5, "media_id": m["id"]}
                              for t, line in lines[:60]])
                return lines
            (said, _, _), lines = await asyncio.gather(scan.hear(case, {"id": r["id"]}, dict(m)), screen())
            out["transcripts"] += bool(said.strip())
            out["words"] += len(said.split())
            out["screen_lines"] += len(lines)
            case.db.commit()
    try:  # a video still in flight at the budget is cut: the story and vehicle readers always get their turn
        await asyncio.wait_for(asyncio.gather(*(one(r) for r in rows)), budget + 20)
    except TimeoutError:
        out["cut"] = True
    await asyncio.to_thread(slide_text, case, account_url)  # photo posts' slides
    case.db.commit()
    try:
        from .extract import from_posts
    except ImportError:  # the extract session's reader isn't in this copy yet: the words are kept for it
        from_posts = None
    if from_posts:
        mine = [p for p in posts.list_posts(case) if p.get("account_url") == account_url and p.get("origin") == "fetched"]
        names = [s_.value for s_ in case.seeds() if s_.kind == "name"]
        subject = {"names": names, "handles": [handle(account_url)]}
        facts = from_posts(mine, subject)
        try:  # the extract session's model reader of whole transcripts, captions and slide text: every own post, newest and oldest first
            from .extract import story
            story = getattr(story, "story", story)  # an older copy exported the module
            told = story(mine, subject, budget_s=STORY_S)
            facts += await told if asyncio.iscoroutine(told) else told
            out["story"] = dict(getattr(story, "stats", {}) or {})
        except ImportError:
            pass
        except Exception as e:  # noqa: BLE001  the model is down: the rule-based facts stand
            out["story_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        keep_facts(case, mine, facts)
        seen = await own_vehicles(case, account_url, mine)  # right after the story: the vehicles in their own pictures
        out["vehicles_seen"] = seen
        for p in posts.list_posts(case):
            if p.get("account_url") == account_url:
                for f in (p.get("extra") or {}).get("facts") or []:
                    out["facts"][f.get("kind")] = out["facts"].get(f.get("kind"), 0) + 1
        case.db.commit()
    out["seconds"] = round(time.monotonic() - started, 1)
    case.audit("learned from own posts", {"account": account_url, **{k: out[k] for k in ("posts", "videos", "transcripts", "seconds")}})
    emit({"type": "log", "message": f"{NAMES.get(platform, platform)}: learned from {out['posts']} of their own posts "
                                    f"({out['transcripts']} heard, {sum(out['facts'].values())} facts)"})
    return out


async def size_of(case, platform: str, account_url: str) -> None:
    """A TikTok account's follower count when the case doesn't hold one: its public page, one GET through the TikTok
    budget, kept in the account's collect state (once per case)."""
    from .search import counts
    attrs = next((json.loads(r["attrs"] or "{}") for r in case.rows("select attrs from findings where url = ?", account_url)), {})
    if platform != "tiktok" or counts(attrs).get("followers") or "followers" in _state(case, account_url):
        return

    async def go(e):
        async with httpx.AsyncClient(proxy=e.proxy, timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as c:
            r = await c.get(f"https://www.tiktok.com/@{handle(account_url)}")
        info = public._page_json(r, "webapp.user-detail").get("userInfo") or {}
        return ((info.get("stats") or {}).get("followerCount"))
    try:
        n = await exits.arun("tiktok", go)
    except Exception:  # noqa: BLE001  a refusal or a changed page: size stays unknown, the account is read as small
        n = None
    _set_state(case, account_url, followers=n if isinstance(n, int) else None)


def personal(text: str | None, extra: dict) -> bool:
    """A post that looks personal: a family occasion, someone close, people tagged or @-named in it."""
    _, why = tells(text, extra)
    return bool({"family occasion", "someone close", "life summary", "home"} & set(why)) or bool(extra.get("tagged")) or bool(mentions(text))


def close_handles(case, account_url: str) -> set[str]:
    """Handles the person tags or @-names on any of their accounts, or who post about them: the people close to them."""
    return {p["handle"] for p in people_seen(case) if p["tagged_them"] or p["mentions"] or p["tagged"]}


def surname_in(case, name: str | None) -> bool:
    """Does a commenter's display name carry the subject's surname?"""
    from . import pivot
    names = [s.value for s in case.seeds() if s.kind == "name"]
    last = {w.lower() for n in names if len(ws := pivot._words(n)) >= 2 for w in ws[-1:]}
    return bool(name) and bool(last & {w.lower() for w in re.findall(r"[A-Za-zÀ-ÿ'-]+", name)})


async def comments_for(case, platform: str, account_url: str, emit, *, injury=None, limit: int | None = None,
                      logged_out: bool = False, cap: int = 300) -> dict:
    """Read the comments of the account's posts that matter most (after the injury, newest first; else the newest), keep
    the relevant ones in the comments table, and note in post_extra how many there were. {posts, read, kept, how}."""
    posts._ensure_comments(case)
    owner, words = handle(account_url), _relevant(case.details().get("look_for"))
    rows = case.rows("select p.id, p.url, p.posted_at, p.text, e.extra from posts p join post_extra e on e.post_id = p.id "
                     "where p.account_url = ? and p.origin = 'fetched' order by p.posted_at desc", account_url)
    rows = [r for r in rows if "comments_read" not in json.loads(r["extra"] or "{}") and not json.loads(r["extra"] or "{}").get("highlight")]
    after = [r for r in rows if injury and (r["posted_at"] or "") >= injury]
    todo = telling_first(after or rows)[:limit or DEEP_COMMENT_POSTS.get(platform, MAX_COMMENT_POSTS)]
    out = {"posts": 0, "read": 0, "kept": 0, "how": None}
    if not os.environ.get("HUNT_OFFLINE"):
        await size_of(case, platform, account_url)
    big = is_big(case, account_url)
    if big:  # fans, not friends: personal posts only,
        # a few comments each, and of those only the people close to them
        todo = [r for r in todo if personal(r["text"], json.loads(r["extra"] or "{}"))][:BIG_POSTS]
        cap = min(cap, BIG_COMMENTS)
        close = close_handles(case, account_url)
        out["big"] = big
    signed = platform == "instagram" and not logged_out and await ig_signed_ready()
    if exits.off(platform):
        out_off = {"posts": 0, "read": 0, "kept": 0, "how": f"{NAMES[platform]} is switched off (HUNT_SKIP)"}
        return out_off
    if platform not in ("tiktok", "youtube", "facebook", "instagram") and not signed:
        out["how"] = f"comments on {NAMES[platform]} need a sign-in (Settings → Accounts)"
        todo = []
    # logged out, a few posts at once (footage: comments were a 65 s long pole); her session one post at a time
    gate = asyncio.Semaphore(COMMENTS_AT_ONCE if platform in ("tiktok", "youtube") else 1)

    async def read(r):
        async with gate:
            if platform == "tiktok":
                return await tt_comments(r["url"], cap, replies=0 if big else REPLY_THREADS), "TikTok's comment list, logged out"
            if platform == "youtube":
                lines, err, rc = await public._run(platform, public._ytdlp("-J", "--skip-download", "--write-comments", "--no-playlist",
                                                                           "--extractor-args", "youtube:max_comments=200,all,50,10", r["url"]))
                return _ytdlp_comments(json.loads("".join(lines) or "null") or {}, r["url"]), "yt-dlp, logged out"
            if platform == "facebook":  # logged out first (fbfree), her session if Facebook won't say
                from . import fbfree
                try:
                    return await fbfree.comments(json.loads(r["extra"]).get("platform_id") or r["url"], FB_COMMENT_LIMIT), "Facebook, logged out"
                except fbfree.Blocked:
                    if logged_out or not await _connected("facebook"):
                        raise
                    from .insite import fb_comments
                    return await browser.call(fb_comments, r["url"]), "Facebook, signed in"
            if not signed:  # logged out: the post page's first comments, with who is tagged (igfree)
                from . import igfree
                d = await igfree.post_details(r["url"]) or {}
                if d.get("tagged"):
                    _set_extra(case, r["id"], tagged=d["tagged"])
                return d.get("comments") or [], "Instagram, logged out (the first comments the post page shows)"
            from .insite import ig_comments
            try:
                await spend_signed()
                return await browser.call(ig_comments, r["url"], json.loads(r["extra"]).get("platform_id")), "Instagram, signed in"
            except Exception as e:  # noqa: BLE001  resting, spent or challenged: the post page's comments, signed out
                if not isinstance(e, exits.Paused) and not signed_trouble(e):
                    raise
                from . import igfree
                d = await igfree.post_details(r["url"]) or {}
                return d.get("comments") or [], "Instagram, logged out (her session was resting)"
    def keep(r, got, how):  # each post's comments are kept the moment they are read: a deadline never loses them
        nonlocal out
        for c in got:  # one spelling of a username everywhere: no "@"
            c["handle"] = (c.get("handle") or "").lstrip("@") or None
        if big:  # a big account's comments are fans': only the owner and the people close to them count
            x = json.loads(r["extra"] or "{}")
            near = close | {h.lower() for h in [*(x.get("tagged") or []), *mentions(r["text"])] if isinstance(h, str)}
            got = [c for c in got if (c.get("handle") or "").lower() in near | {owner.lower()} or surname_in(case, c.get("author"))]
        kept = [c for c in got if keep_comment(c, owner, words)]
        kept += [c for c in got if c not in kept and identity_comment(c)][:IDENTITY_PER_POST]
        posts._comments(case, r["id"], {"visible_comments": kept, "captured_at": now()}, f"comments read by Hunt ({how})")
        _set_extra(case, r["id"], comments_read={"total": len(got), "kept": len(kept), "how": how, "at": now(), "big": bool(big)},
                   commenters=commenters(got), comment_mentions=list(dict.fromkeys(m for c in got for m in mentions(c.get("text")))))
        case.db.commit()
        out = out | {"posts": out["posts"] + 1, "read": out["read"] + len(got), "kept": out["kept"] + len(kept), "how": how}

    async def read_keep(r):
        try:
            got, how = await read(r)
        except Exception as e:  # noqa: BLE001  fbfree.Blocked, a broken page, a tool error: say so, keep what was read
            out["how"] = f"{type(e).__name__}: {str(e)[:120]}"
            return
        keep(r, got, how)
    await asyncio.gather(*(read_keep(r) for r in todo))
    case.db.commit()
    if out["posts"]:
        emit({"type": "log", "message": f"{NAMES[platform]}: {out['read']:,} comments read on {out['posts']} posts, "
                                        f"{out['kept']} kept (the owner's replies, anything about the injury, work or activity, and a few that "
                                        f"name a birthday or a relative)"})
    return out


# Posts by others that name them. With her
# optional Instagram sign-in, the account's Tagged tab (insite.ig_tagged, 60 newest, her session's budget). Logged
# out, no site lists the posts a person is tagged in, so the free web search (exits budget "websearch") is asked for
# posts that say "@handle" on the same site; each is kept with who posted it. Facebook pages are rarely @-named: skipped.
TAG_SITES = {"instagram": ("site:instagram.com/p", "site:instagram.com/reel"), "tiktok": ("site:tiktok.com",)}
IG_POSTER = re.compile(r"^(?:[^@(]*\(@)?([A-Za-z0-9_.]{1,30})\)?\s+(?:on Instagram|•\s*Instagram)", re.I)


def poster_of(url: str, title: str = "") -> str | None:
    """Who posted a post page: the TikTok url says; Instagram's search title does ('Jane (@jane.doe) • Instagram ...')."""
    if m := re.search(r"tiktok\.com/@([\w.-]+)/", url):
        return m[1].lower()
    if m := re.search(r"instagram\.com/([\w.]+)/(?:p|reel)/", url):
        return m[1].lower()
    return (m := IG_POSTER.search(title or "")) and m[1].lower()


def tagged_from(rows: list[dict], platform: str, h: str, have: set[str]) -> list[dict]:
    """Search answers that are another person's post naming @h, as save_meta items (by_others, posted_by, found_as)."""
    out, seen = [], set(have)
    for page in rows:
        for o in page.get("organicResults") or []:
            url, text = (o.get("url") or "").split("?")[0], f"{o.get('title') or ''} {o.get('description') or ''}"
            if not is_post(url) or platform_of(url) != platform or url in seen or h not in mentions(text):
                continue
            by = poster_of(url, o.get("title") or "")
            if by == h:
                continue
            seen.add(url)
            out.append({"url": url, "text": o.get("description") or "", "media": [], "by_others": True, "posted_by": by,
                        "found_as": "mention", "mentions": mentions(text), "handle": by})
    return out


async def tagged_posts(case, platform: str, account_url: str, emit, *, signed: bool = True) -> dict:
    """Other people's posts that @-name this account, found by web search and saved under the account with by_others.
    {found, how}."""
    h = handle(account_url).lower()
    if platform not in TAG_SITES or not h:
        return {"found": 0, "how": f"{NAMES.get(platform, platform)}: no logged-out way to find posts that tag them"}
    have = {r["url"] for r in case.rows("select url from posts where url is not null")}
    items, how = [], "web search for posts naming @" + h
    if platform == "instagram" and signed and await ig_signed_ready():  # her session: the account's own Tagged tab
        from .insite import ig_tagged
        try:
            items = [it for it in await browser.call(ig_tagged, account_url) if it["url"] not in have]
            how = "Instagram's Tagged tab, signed in"
        except Exception as e:  # noqa: BLE001  resting, spent or challenged: the web search below instead
            if not isinstance(e, exits.Paused) and not signed_trouble(e):
                raise
    if not items and not os.environ.get("HUNT_OFFLINE"):  # checks never reach the web
        from .ids import web_rows
        try:
            rows = await web_rows([f'"@{h}" {site}' for site in TAG_SITES[platform]])
        except Exception as e:  # noqa: BLE001  the search is resting or down: say so, the rest of collecting goes on
            return {"found": 0, "how": f"web search: {type(e).__name__}"}
        items = tagged_from(rows, platform, h, have)
    _ensure(case)
    for it in items:
        save_meta(case, platform, f"https://www.tiktok.com/@{it['posted_by']}" if platform == "tiktok" and it.get("posted_by")
                  else f"https://www.instagram.com/{it['posted_by']}/" if it.get("posted_by") else account_url, it,
                  "signed in" if it.get("found_as") == "tagged" else "web search")
    case.db.commit()
    if items:
        emit({"type": "log", "message": f"{NAMES[platform]}: {len(items)} posts by others that name @{h}"})
    return {"found": len(items), "how": how}


def account_sizes(case) -> dict[str, dict]:
    """How big each of the subject's accounts is, so a crowd of commenters reads as fans, not family
    "based off the size those are fans probably not family"): {platform: {url, followers, verified, posts, likes_typical
    (the median likes on its posts Hunt read)}}, from what the case already holds; no read is made. The largest account
    of a platform when there are several."""
    from statistics import median
    from . import posts as _posts
    from .search import counts
    case.db.executescript(_posts.SCHEMA + _posts.EXTRA)  # a case with no post read yet: sizes still come from the profiles
    out: dict[str, dict] = {}
    likes: dict[str, list[int]] = {}
    views: dict[str, list[int]] = {}
    for r in case.rows("select p.account_url, e.extra from posts p join post_extra e on e.post_id = p.id where p.origin = 'fetched'"):
        x = json.loads(r["extra"] or "{}")
        if isinstance(x.get("likes"), int) and not x.get("by_others"):
            likes.setdefault(r["account_url"], []).append(x["likes"])
        if isinstance(x.get("views"), int) and not x.get("by_others"):
            views.setdefault(r["account_url"], []).append(x["views"])
    from .match import norm_url
    him = {norm_url(u) for u, d in case.decisions().items() if d["decision"] == "him"}
    accounts = {r["url"]: json.loads(r["attrs"] or "{}") for r in case.rows("select url, attrs from findings where url is not null")}
    for url in set(likes) | {u for u in accounts if norm_url(u) in him}:  # her accounts and those Hunt collected, never a namesake
        platform = platform_of(url or "")
        if not platform or is_post(url) or url not in likes and not counts(accounts.get(url, {})):
            continue
        attrs = accounts.get(url, {})
        size = {"url": url, **counts(attrs), "verified": attrs.get("verified", attrs.get("is_verified")),
                "likes_typical": int(median(likes[url])) if likes.get(url) else None,
                "views_typical": int(median(views[url])) if views.get(url) else None}
        size = {k: v for k, v in size.items() if v is not None and k in ("url", "followers", "posts", "verified", "likes_typical", "views_typical")}
        have = out.get(platform)
        if not have or (size.get("followers") or 0, len(likes.get(url, []))) > (have.get("followers") or 0, len(likes.get(have["url"], []))):
            out[platform] = size
    return out


def people_seen(case) -> list[dict]:
    """Everyone around the subject's posts, readable by rank (family scoring is rank's): [{handle, name, platform,
    comments, tagged (posts of theirs that name the subject), mentions (times the subject @-names them), tagged_them
    (times the subject tags them), posts (distinct posts), first, last}], most seen first. Computed, never stored."""
    from . import posts as _posts
    case.db.executescript(_posts.SCHEMA + _posts.EXTRA)  # early in a search no post is read yet: nobody, not an error
    rows = case.rows("select p.id, p.source, p.posted_at, p.text, p.account_url, e.extra from posts p "
                     "left join post_extra e on e.post_id = p.id")
    own = {handle(r["account_url"] or "").lower() for r in rows if not json.loads(r["extra"] or "{}").get("by_others")}
    people: dict[tuple, dict] = {}

    def add(h, platform, field, r, n=1, name=None):
        h = (h or "").lstrip("@").lower()
        if not h or h in own:
            return
        p = people.setdefault((h, platform), {"handle": h, "name": None, "platform": platform, "comments": 0, "tagged": 0,
                                              "mentions": 0, "tagged_them": 0, "posts": set(), "first": None, "last": None})
        p[field] += n
        p["name"] = p["name"] or name
        p["posts"].add(r["id"])
        if d := (r["posted_at"] or "")[:10]:
            p["first"], p["last"] = min(p["first"] or d, d), max(p["last"] or d, d)

    counted = set()
    for r in rows:
        x = json.loads(r["extra"] or "{}")
        if x.get("by_others"):
            add(x.get("posted_by"), r["source"], "tagged", r)
            continue
        for c in x.get("commenters") or []:
            add(c.get("handle"), r["source"], "comments", r, c.get("n") or 1, c.get("name"))
        if x.get("commenters") is not None:
            counted.add(r["id"])
        for t in x.get("tagged") or []:
            add(t.get("username") or t.get("handle") if isinstance(t, dict) else t, r["source"], "tagged_them", r)
        for m in mentions(r["text"]):
            add(m, r["source"], "mentions", r)
    try:  # cases read before commenters were recorded: the stored comments count once each
        stored = case.rows("select c.post_id, c.handle, c.author, p.source, p.posted_at from comments c join posts p on p.id = c.post_id")
    except Exception:  # noqa: BLE001  no comments table yet
        stored = []
    for c in stored:
        if c["post_id"] not in counted:
            add(c["handle"], c["source"], "comments", {"id": c["post_id"], "posted_at": c["posted_at"]}, name=c["author"])
    out = [p | {"posts": len(p["posts"])} for p in people.values()]
    return sorted(out, key=lambda p: (-(p["comments"] + 2 * p["tagged"] + p["mentions"] + p["tagged_them"]), p["handle"]))


# Before she decides (lead, 2026-12-05): the top possible accounts she hasn't called yet get their newest posts, the
# comments on them and the posts that tag them read now, logged out only, so the people around each account are in
# front of her when she looks. Below the service's own reads: a site whose every line rests is skipped, not waited on.
AHEAD_ACCOUNTS, AHEAD_POSTS, AHEAD_LISTED = 6, 12, 36  # 36 listed, comments on the 12 that tell most


def _all_resting(site: str) -> bool:
    return all(exits.resting(site, e) for e in exits.exits())


async def _newest(platform: str, url: str, n: int) -> list[dict]:
    """An account's n newest posts, logged out: yt-dlp's first n, instaloader's, fbfree's."""
    if platform in ("tiktok", "youtube"):
        target = re.sub(r"/(?:videos|shorts|streams|featured)/?$", "", url.rstrip("/")) + ("/videos" if platform == "youtube" else "")
        lines, err, rc = await public._run(platform, public._ytdlp("--flat-playlist", "-J", "--playlist-end", str(n), target))
        data = json.loads("".join(lines) or "null") or {}
        return [_ytdlp_item(platform, e) for e in data.get("entries") or [] if e.get("url") and e.get("_type") != "playlist"][:n]
    if platform == "instagram":
        from . import igfree
        return (await igfree.posts(url, limit=n, wait=False))[0][:n]
    if platform == "facebook":
        from . import fbfree
        return (await fbfree.posts(url, None, n))[0][:n]
    return []


AHEAD_ACCOUNT_S = 75  # one account's read ahead at most; what it read by then stays
AHEAD_COMMENTS = 120  # comments a post: the first pages hold the family and friends; a viral post's thousands don't


def chosen_accounts(case, candidates: list[dict]) -> list[dict]:
    """The accounts she said are theirs ("That's them") that Hunt reads logged out."""
    from .match import norm_url
    from .search import theirs
    him = theirs(case)  # hers and the ones the search set itself: their family shows on their own posts
    return [c for c in candidates if c.get("url") and norm_url(c["url"]) in him and not is_post(c["url"])
            and platform_of(c["url"]) in ("tiktok", "youtube", "instagram", "facebook")]


def undecided_top(case, candidates: list[dict], n: int = AHEAD_ACCOUNTS) -> list[dict]:
    """The n likeliest accounts on a platform Hunt reads logged out that she hasn't called 'him' or 'not him' yet."""
    from .match import norm_url
    decided = {u for u, d in case.decisions().items() if d["decision"] in ("him", "not him")}
    left = [c for c in candidates if c.get("url") and platform_of(c["url"]) in ("tiktok", "youtube", "instagram", "facebook")
            and not is_post(c["url"]) and norm_url(c["url"]) not in decided]
    return sorted(left, key=lambda c: -(c.get("probability") or 0))[:n]


async def look_ahead(case, candidates: list[dict], emit) -> dict:
    """Newest AHEAD_POSTS posts, their comments and the posts tagging them, for the top undecided accounts.
    {accounts: [{url, posts, comments, tagged, skipped}], reads} where reads counts listings, posts whose comments were
    read and searches asked: what this spent of the budgets."""
    _ensure(case)

    async def one(c):  # accounts side by side: each site's own budget paces its reads
        url, platform = c["url"], platform_of(c["url"])
        if exits.off(platform) or _all_resting(platform):
            return {"url": url, "skipped": f"{NAMES[platform]} is resting"}, 0
        try:
            got = await _newest(platform, url, AHEAD_LISTED)
        except Exception as e:  # noqa: BLE001  a wall, a block, a tool error: the next account still goes
            return {"url": url, "skipped": f"{type(e).__name__}: {str(e)[:80]}"}, 1
        for p in got:
            save_meta(case, platform, url, p, "look ahead")
        case.db.commit()
        await size_of(case, platform, url) if not os.environ.get("HUNT_OFFLINE") else None
        own = (learn_from_own(case, platform, url, emit) if is_big(case, url) else own_vehicles(case, url)) if c in mine \
            else _nothing()  # hers: a creator's own words and pictures; a personal account's pictures for vehicles
        cm, tg, learned = await asyncio.gather(
            comments_for(case, platform, url, emit, limit=AHEAD_POSTS, logged_out=True, cap=AHEAD_COMMENTS),
            tagged_posts(case, platform, url, emit, signed=False), own)
        return ({"url": url, "posts": len(got), "comments": cm["read"], "tagged": tg["found"]} | ({"own": learned} if learned else {}),
                1 + cm["posts"] + len(TAG_SITES.get(platform, ())) + ((learned or {}).get("videos") or 0))
    async def bounded(c):  # one slow account (a popular namesake, a resting site) never holds up the rest
        try:
            return await asyncio.wait_for(one(c), limit(c))
        except TimeoutError:
            return {"url": c["url"], "skipped": f"past {limit(c):.0f} s (what was read is kept)"}, 1
    limit = lambda c: CREATOR_BUDGET_S + STORY_S + 90 if c in mine else AHEAD_ACCOUNT_S  # noqa: E731
    mine = chosen_accounts(case, candidates)  # her accounts first: their family shows on their own posts
    done = await asyncio.gather(*(bounded(c) for c in mine + [c for c in undecided_top(case, candidates) if c not in mine]))
    out, reads = [a for a, _ in done], sum(n for _, n in done)
    if out:
        case.audit("look ahead", {"accounts": len(out), "reads": reads})
        emit({"type": "log", "message": f"Read ahead on {sum('posts' in a for a in out)} possible accounts: "
                                        f"{sum(a.get('comments', 0) for a in out):,} comments, "
                                        f"{sum(a.get('tagged', 0) for a in out)} posts by others ({reads} reads)"})
    return {"accounts": out, "reads": reads}


# The subject in a relative's pictures
# digging into family profiles as well to look for untagged photos"): each known relative's newest posts, logged out,
# through the exits budget, checked against the face learned from her chosen accounts (face.check: a group photo counts;
# a child's face is never compared). A match is a clue on the relative's account and on hers, and a moment to review.
REL_POSTS = 12


def long_date(iso: str | None) -> str | None:
    """'March 3, 2026' from an ISO date; None without one."""
    try:
        d = datetime.fromisoformat(str(iso)[:10])
    except ValueError:
        return None
    return f"{d:%B} {d.day}, {d.year}"


async def relative_photos(case, emit=lambda e: None, gal=None, relatives=None) -> dict:
    """{accounts, pictures, matched, clues, seconds, skipped}. relatives: search.relatives_view()'s list (built here by
    default); gal: face.gallery() (learned here by default). Nothing happens before a face is known."""
    from . import face, scan
    from .detective import add_clue
    started = time.monotonic()
    _ensure(case)  # a case with no posts saved yet
    if relatives is None:
        from .search import build, relatives_view
        relatives = relatives_view(case, build(case)["candidates"])
    accts = list(dict.fromkeys(a["url"] for r in relatives for a in r.get("accounts") or []
                               if platform_of(a["url"]) in ("tiktok", "instagram", "facebook", "youtube") and not is_post(a["url"])))
    out = {"accounts": len(accts), "pictures": 0, "matched": 0, "clues": 0, "skipped": [], "seconds": 0.0}
    if not accts:
        return out
    gal = gal or await asyncio.to_thread(face.gallery, case)
    if not gal.get("found"):
        return out | {"why": gal.get("why") or "the person's face isn't known yet"}

    async def one(url):  # every relative's account at once: each site's budget paces its own reads
        platform = platform_of(url)
        if exits.off(platform) or _all_resting(platform):
            return url, [], f"{NAMES[platform]} is resting"
        try:
            got = await _newest(platform, url, REL_POSTS)
        except Exception as e:  # noqa: BLE001  a wall, a block: the other relatives still go
            return url, [], type(e).__name__
        pics = []
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": UA}) as client:  # image CDNs
            async def pic(p):
                src = next((u for k, u in p.get("media") or [] if k == "image" and u), None) or p.get("thumb")
                if not src:
                    return None
                try:
                    file, sha = await posts._download(case, client, src)
                except (httpx.HTTPError, ValueError, OSError):
                    return None
                return p, src, file, sha
            pics = [x for x in await asyncio.gather(*(pic(p) for p in got)) if x]
        return url, pics, None
    done = await asyncio.gather(*(one(u) for u in accts))
    out["skipped"] = [why for _, _, why in done if why]
    by = {p["url"]: (url, p, src, file, sha) for url, pics, _ in done for p, src, file, sha in pics}
    out["pictures"] = len(by)
    rows = await asyncio.to_thread(face.check, gal, [(u, Path(case.dir) / v[3]) for u, v in by.items()]) if by else []
    him = [u for u, d in case.decisions().items() if d["decision"] == "him"]
    injury = case.details().get("injury_date")
    _ensure(case)
    case.db.executescript(scan.SCHEMA)
    for r in rows:
        if r["match"] != "yes":
            continue
        url, p, src, file, sha = by[r["url"]]
        h, platform, when = handle(url), platform_of(url), long_date(p.get("posted_at"))
        said = f"A photo posted by @{h}{' on ' + when if when else ''} shows a face similar to the reference photo"
        clue = {"type": "relative_photo", "weight": r["tie"]["weight"], "url": p["url"], "quote": " ".join((p.get("text") or "").split())[:300],
                "text": said, "date": (p.get("posted_at") or "")[:10] or None, "by": h, "pictures": r["tie"].get("pics")}
        out["clues"] += sum(add_clue(case, u, clue) for u in [url, *him])
        pid, _ = save_meta(case, platform, url, {**p, "by_others": True, "posted_by": h, "found_as": "relative_photo",
                                                 "media": [("image", src)], "handle": h}, "relative photos")
        posts.attach(case, pid, "image", file, sha, src)
        mid = case.db.execute("select id from media where post_id = ? and sha256 = ?", (pid, sha)).fetchone()[0]
        scan._insert(case, {"id": pid, "posted_at": p.get("posted_at")}, {"id": mid}, "relative_photo", said, None, None,
                     scan.P_YES_ONCE, injury, file, {"face": r["score"], "by": h})
        out["matched"] += 1
    case.db.commit()
    out["seconds"] = round(time.monotonic() - started, 1)
    if out["matched"]:
        emit({"type": "log", "message": f"{out['matched']} photo{'s' * (out['matched'] != 1)} on relatives' accounts show a face "
                                        "similar to the reference photo"})
    case.audit("relative photos", {k: out[k] for k in ("accounts", "pictures", "matched", "seconds")})
    return out


TT_COMMENTS = "https://www.tiktok.com/api/comment/list/"
REPLY_THREADS = 15  # reply lists read per post: a popular post has hundreds, each a request


async def tt_comments(post_url: str, cap: int = 300, replies: int | None = None) -> list[dict]:
    """A TikTok post's comments and their replies, logged out over plain HTTP (a signed-in view can show the viewer).
    Every page goes through the shared TikTok budget (exits.py): a refusal rests that exit and the page tries the next."""
    vid = post_url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    out, cursor, threads = [], 0, 0

    async def page(path, params):
        async def go(e):
            async with httpx.AsyncClient(proxy=e.proxy, timeout=20, headers={"User-Agent": UA, "Referer": post_url}) as c:
                r = await c.get(TT_COMMENTS + path, params={"aid": "1988", **params})
            if r.status_code in (403, 429) or not r.content:
                raise exits.Blocked(f"TikTok's comment list answered {r.status_code}")
            return r.json()
        return await exits.arun("tiktok", go)

    while len(out) < cap:
        d = await page("", {"aweme_id": vid, "count": 50, "cursor": cursor})
        for x in d.get("comments") or []:
            out.append(_tt_comment(x, post_url))
            if x.get("reply_comment_total") and threads < (REPLY_THREADS if replies is None else replies):  # the owner's answers and family talk sit here
                threads += 1
                r = await page("reply/", {"item_id": vid, "comment_id": x["cid"], "count": 20, "cursor": 0})
                out += [_tt_comment(y, post_url, reply_to=str(x["cid"])) for y in r.get("comments") or []]
        if not d.get("has_more"):
            break
        cursor = d.get("cursor") or cursor + 50
    return out


def _tt_comment(x: dict, post_url: str, reply_to: str | None = None) -> dict:
    u = x.get("user") or {}
    return {"author": u.get("nickname") or u.get("unique_id"), "handle": u.get("unique_id"), "text": x.get("text"),
            "posted_at": _iso(x.get("create_time")), "posted_at_precision": "second", "likes": x.get("digg_count"),
            "reply_to": reply_to, "url": post_url,
            "verified": bool(u.get("custom_verify") or u.get("enterprise_verify_reason")) if "custom_verify" in u else None,
            "private": {0: False, 1: True}.get(u.get("secret")) if "secret" in u else None,
            "followers": u.get("follower_count") if isinstance(u.get("follower_count"), int) and u.get("follower_count") > 0 else None}


FB_LIMIT = 200  # posts listed per Facebook profile, logged out (fbfree: 3 a call)
FB_COMMENT_LIMIT = 150  # comments read per Facebook post: a busy post has thousands, and the relevant ones are rarely past these


async def _connected(platform) -> bool:
    try:
        return await vault.connected(platform)
    except Exception:  # noqa: BLE001  no browser here
        return False


# Instagram with her session: when a sign-in exists and isn't resting
# it goes first, spending a budget of its own (exits.BUDGET["instagram_signed"], 100/h); a challenge or "wait a few
# minutes" rests the session (1 h, doubling) and the same read goes out signed out. Read only: never Stories or
# Highlights signed in, never a follow, like or comment (browser._guard blocks those).
SIGNED_SITE = "instagram_signed"
CHALLENGE = re.compile(r"challenge|checkpoint|wait a few minutes|please wait|try again later|login_required|"
                       r"\b429\b|\b401\b|too many requests|suspicious", re.I)


def signed_exit() -> "exits.Exit":
    """Her Instagram session as a budget key: one Hunt browser holds one Instagram sign-in at a time."""
    return exits.Exit(0, None, "session")


async def ig_signed_ready() -> bool:
    """A signed-in Instagram session exists, Instagram isn't switched off, and the session isn't resting."""
    return not exits.off("instagram") and await _connected("instagram") and not exits.resting(SIGNED_SITE, signed_exit())


async def spend_signed(n: int = 1) -> None:
    """Take n of the session's tokens (waiting its turn), or raise exits.Paused."""
    e = signed_exit()
    for _ in range(n):
        await asyncio.to_thread(e.wait, SIGNED_SITE)


def signed_trouble(err: BaseException) -> bool:
    """A challenge or "wait" from Instagram on her session: rest it (shared, every process) and go signed out."""
    if CHALLENGE.search(str(err)):
        signed_exit().rest(SIGNED_SITE, why=str(err)[:200])
        return True
    return False


async def ig_status() -> dict:
    """For Settings and the status page: {mode: "signed in" | "signed out" | "paused" | "off", signed_in, resumes
    (HH:MM when the mode in use is paused, or her session rests), session: its rest, lines: exits.budget_status}."""
    if exits.off("instagram"):
        return {"mode": "off", "signed_in": False, "resumes": None, "note": "Instagram is switched off (HUNT_SKIP)", "lines": []}
    signed_in = await _connected("instagram")
    rest = exits.resting(SIGNED_SITE, signed_exit()) if signed_in else None
    lines = exits.budget_status("instagram")
    at = lambda t: time.strftime("%H:%M", time.localtime(t))  # noqa: E731
    if signed_in and not rest:
        mode, resumes = "signed in", None
    elif any(not x["resting_until"] for x in lines):
        mode, resumes = "signed out", at(rest[0]) if rest else None
    else:
        mode = "paused"
        ends = [r[0] for r in (exits.resting("instagram", e) for e in exits.exits()) if r] + ([rest[0]] if rest else [])
        resumes = at(min(ends)) if ends else None
    return {"mode": mode, "signed_in": signed_in, "resumes": resumes,
            "session": {"resting_until": at(rest[0]), "why": rest[1]} if rest else None, "lines": lines}


def chain(platform: str, signed_first: bool) -> list:
    steps = CHAINS[platform]
    return sorted(steps, key=lambda s: s[0] != "signed") if signed_first else steps  # her session first, the rest after


CHAINS = {p: [("free", free), ("signed", signed)] for p in NAMES}  # signed-in last, only if needed
CHAINS["linkedin"] = [("free", free)]  # never opened signed in


# Saving: metadata + thumbnails first, then full media

EXTRA_KEYS = ("id", "handle", "likes", "comments", "views", "duration", "by_others", "comment_on", "date_note", "carousel_count",
              "posted_by", "author", "found_as", "mentions", "tagged", "pinned", "playlist",  # author: who wrote a wall post
              "kind", "highlight", "highlight_title", "sound")


def _ensure(case):
    case.db.executescript(posts.SCHEMA + posts.EXTRA + "create table if not exists meta (key text primary key, value text);")


def save_meta(case, platform, account_url, item, via) -> tuple[int, bool]:
    """One post's row and post_extra (no media yet). (post id, new?)"""
    if platform == "instagram":  # one account, one row: never a display-name URL (posts.ig_account), nor handle
        account_url = posts.ig_account(case, account_url, item.get("handle"))
        if not posts.IG_HANDLE.match((item.get("handle") or "").lstrip("@")):
            item = {**item, "handle": None}
    dates = dating(platform, item)
    shown = item.get("posted_at") if FULL_DATE.match(str(item.get("posted_at") or "")) else None
    posted = shown or dates["true_date"]  # never a relative date: the platform's own, else the ID's
    cur = case.db.execute("insert or ignore into posts values (null, ?, ?, ?, ?, ?, 'fetched', ?)",
                          (NAMES[platform], account_url, item["url"], posted, item.get("text") or "", now()))
    pid = cur.lastrowid if cur.rowcount else case.db.execute("select id from posts where source = ? and url = ?",
                                                            (NAMES[platform], item["url"])).fetchone()[0]
    old = case.db.execute("select extra from post_extra where post_id = ?", (pid,)).fetchone()
    extra = json.loads(old[0]) if old else {}
    extra |= {k: item[k] for k in EXTRA_KEYS if item.get(k) not in (None, "")} | dates
    if not item.get("date_note"):  # this copy's date is exact (a YouTube date read from its page): no stale "approximate"
        extra.pop("date_note", None)
    extra |= {"date_how": date_how(item, dates),
              "handle": (item.get("handle") or extra.get("handle") or handle(account_url) or "").lstrip("@") or None}
    extra |= {"platform_id": item.get("id") or extra.get("platform_id"), "collector": extra.get("collector") or via,
              "media_urls": item["media"] or extra.get("media_urls", []), "thumbnail_url": item.get("thumb") or extra.get("thumbnail_url")}
    extra.setdefault("state", "listed")
    case.db.execute("insert or replace into post_extra values (?, ?)", (pid, json.dumps(extra, ensure_ascii=False)))
    return pid, bool(cur.rowcount)


def _extra(case, pid) -> dict:
    row = case.db.execute("select extra from post_extra where post_id = ?", (pid,)).fetchone()
    return json.loads(row[0]) if row else {}


def _set_extra(case, pid, **kv) -> None:
    case.db.execute("insert or replace into post_extra values (?, ?)", (pid, json.dumps(_extra(case, pid) | kv, ensure_ascii=False)))


def pending(case, account_url) -> list[tuple[int, str, str, str | None]]:
    """(post id, kind, url, posted_at) for every media file of the account's posts not saved yet."""
    have = {r[0] for r in case.db.execute("select m.source_url from media m join posts p on p.id = m.post_id "
                                          "where p.account_url = ?", (account_url,))}
    out = []
    for pid, when, extra in case.db.execute("select p.id, p.posted_at, e.extra from posts p join post_extra e on e.post_id = p.id "
                                            "where p.account_url = ? and p.origin = 'fetched'", (account_url,)):
        x = json.loads(extra)
        if x.get("media") == "display" or x.get("last_before_start"):  # details-only collection, or the one post before her start date: the display image is its media; nothing is pending
            continue
        for kind, src in x.get("media_urls") or []:
            if src and src not in have:
                out.append((pid, kind, src, when))
    return out


async def _thumbs(case, client, account_url, sem, photos: bool = True) -> int:
    rows = [(pid, json.loads(e)) for pid, e in case.db.execute(
        "select p.id, e.extra from posts p join post_extra e on e.post_id = p.id where p.account_url = ? and p.origin = 'fetched'",
        (account_url,))]
    first_image = lambda x: next((u for k, u in x.get("media_urls") or [] if k == "image" and u), None)  # noqa: E731  a photo is its own display image
    todo = [(pid, src) for pid, x in rows if not x.get("thumbnail") and
            (src := x.get("thumbnail_url") or ((photos or x.get("last_before_start")) and first_image(x)))]

    async def one(pid, src):
        async with sem:
            try:
                async with client.stream("GET", src) as r:
                    r.raise_for_status()
                    file, _ = await posts._sink(case, r.aiter_bytes(), posts._ext(src, r.headers.get("content-type")))
                _set_extra(case, pid, thumbnail=file, thumbnail_url=src, state="thumb")
                return 1
            except (httpx.HTTPError, ValueError, OSError):
                return 0
    done = sum(await asyncio.gather(*(one(p, s) for p, s in todo)))
    case.db.commit()
    return done


async def _nothing():
    return None


def _covers(case, account_url) -> int:
    """Each post's downloaded display image (its thumbnail) as its one media row: "image" for a photo, "cover" for a video."""
    n = 0
    for pid, extra in case.db.execute("select p.id, e.extra from posts p join post_extra e on e.post_id = p.id "
                                      "where p.account_url = ? and p.origin = 'fetched'", (account_url,)).fetchall():
        x = json.loads(extra)
        if not (file := x.get("thumbnail")):
            continue
        video = any(k == "video" for k, _ in x.get("media_urls") or [])
        n += posts.attach(case, pid, "cover" if video else "image", file, os.path.basename(file).split(".")[0], x.get("thumbnail_url"))
        _set_extra(case, pid, media="display", state="done")
    case.db.commit()
    return n


async def _media(case, client, todo, injury, emit, label, sem, account_url=None) -> int:
    """Download todo [(post, kind, url, posted_at)], posts after the injury first (newest first within each part),
    with "N of M saved" events."""
    cut = injury or ""
    newest = lambda ts: sorted(ts, key=lambda t: t[3] or "", reverse=True)  # noqa: E731
    todo = newest([t for t in todo if (t[3] or "") >= cut]) + newest([t for t in todo if (t[3] or "") < cut])
    said = {r["id"]: (r["text"], r["extra"]) for r in case.rows("select p.id, p.text, e.extra from posts p join post_extra e "
                                                                 "on e.post_id = p.id where p.account_url = ?", account_url)} if account_url else {}
    todo = telling_first(todo, lambda t: said.get(t[0], ("", "{}"))[0], lambda t: said.get(t[0], ("", "{}"))[1])
    saved, total, last = 0, len(todo), [0.0]

    async def one(pid, kind, src, _when):
        nonlocal saved
        async with sem:
            try:
                file, sha = await posts._download(case, client, src)
                posts.attach(case, pid, kind, file, sha, src)
                saved += 1
            except (httpx.HTTPError, ValueError, OSError) as e:
                case.audit("media not saved", {"url": src[:300], "error": f"{type(e).__name__}: {str(e)[:200]}"})
        t = asyncio.get_running_loop().time()
        if t - last[0] > 1.5 or saved == total:
            last[0] = t
            emit({"type": "source", "source": label, "status": "running", "saved": saved, "total": total,
                  "found": saved, "checked": total, "note": f"{saved:,} of {total:,} saved"})
    await asyncio.gather(*(one(*t) for t in todo))
    left = {p for p, *_ in pending(case, account_url)} if account_url else set()
    for pid in {t[0] for t in todo} - left:
        _set_extra(case, pid, state="done")
    case.db.commit()
    return saved


def _state(case, url) -> dict:
    row = case.db.execute("select value from meta where key = ?", (f"collect:{url}",)).fetchone()
    return json.loads(row[0]) if row else {}


YT_EXACT, YT_AT_ONCE = 150, 16  # videos whose exact date is read per channel, and how many pages at once
YT_DATE = re.compile(r'<meta itemprop="(?:datePublished|uploadDate)" content="([^"]+)"|"(?:publishDate|uploadDate)":"([^"]+)"')


async def yt_exact_dates(items: dict, since: str) -> tuple[int, int]:
    """The exact date (with the year) of each video in the window that the listing only dated roughly ("3 weeks ago") or
    not at all (Shorts), from the video's own page: one plain GET through the exits, sixteen at once, the newest first,
    at most YT_EXACT, each page read only until its date. the investigator's reports need the full date.
    (fixed, asked)."""
    margin = (datetime.fromisoformat(since[:10]) - timedelta(days=31)).date().isoformat()
    todo = [p for p in items.values() if p.get("date_note") or not p.get("posted_at")]
    todo = [p for p in todo if not p.get("posted_at") or p["posted_at"][:10] >= margin]
    todo.sort(key=lambda p: p.get("posted_at") or "9999", reverse=True)
    todo, gate, fixed = todo[:YT_EXACT], asyncio.Semaphore(YT_AT_ONCE), 0
    from . import exits

    async def one(p):
        nonlocal fixed
        vid = re.search(r"(?:v=|/shorts/|youtu\.be/)([\w-]{11})", p["url"])
        if not vid:
            return

        async def go(e):
            async with httpx.AsyncClient(proxy=e.proxy, timeout=20, follow_redirects=True, headers={"User-Agent": UA,
                                         "Accept-Language": "en-US,en;q=0.8", "Cookie": "SOCS=CAI; CONSENT=YES+"}) as c:
                text, m = "", None
                async with c.stream("GET", f"https://www.youtube.com/watch?v={vid[1]}") as r:  # stop reading at the date:
                    async for chunk in r.aiter_text():  # a watch page is ~1 MB and the date sits in its first part
                        text += chunk
                        if m := YT_DATE.search(text):
                            break
            if not m:  # a consent page, a bot check: the next way out tries
                raise exits.Blocked("YouTube's page carried no date")
            return m[1] or m[2]
        async with gate:
            try:
                when = await exits.arun("youtube", go)
            except (exits.Blocked, httpx.HTTPError):
                return
        try:
            iso = datetime.fromisoformat(when.replace("Z", "+00:00"))
        except ValueError:
            return
        p["posted_at"] = (iso if iso.tzinfo else iso.replace(tzinfo=UTC)).astimezone(UTC).isoformat(timespec="seconds")
        p.pop("date_note", None)
        fixed += 1
    await asyncio.gather(*(one(p) for p in todo))
    return fixed, len(todo)


def _before(item, start: str) -> bool:
    """Dated (a full date, never "3 weeks ago") before the start date."""
    return bool(FULL_DATE.match(str(item.get("posted_at") or ""))) and item["posted_at"][:10] < start[:10]


def _keep_from(items: dict, start: str) -> str | None:
    """A media pull keeps the posts from her start date on, plus the single newest one before it
    update was on <date>, prior to the date of loss"), which gets its metadata and cover only. Drops the rest from
    items; the kept older post's url, or None."""
    older = sorted((k for k, p in items.items() if _before(p, start)), key=lambda k: items[k]["posted_at"])
    for k in older[:-1]:
        del items[k]
    return older[-1] if older else None


def window_start(injury: str | None) -> str:
    """Where a read's window starts: the date of loss, else six months back."""
    return (injury or "")[:10] or (datetime.now(UTC) - timedelta(days=WINDOW_DAYS)).date().isoformat()


def listed_recently(case, url) -> bool:
    try:
        st = _state(case, url)
    except Exception:  # noqa: BLE001  no meta table yet
        return False
    return bool(st.get("complete") and st.get("listed_at") and datetime.now(UTC) - _aware(st["listed_at"]) < FRESH)


def _set_state(case, url, **kv) -> None:
    case.db.execute("insert or replace into meta values (?, ?)", (f"collect:{url}", json.dumps(_state(case, url) | kv)))
    case.db.commit()


class Private(Exception):  # igfree.Private and the like: re-exported so the step loop can name it
    pass


PRIVATE_NOTE = "No visible content is available, which may be due to privacy settings."  # the investigator: everything is alleged


async def _ig_private(url: str) -> dict | None:
    """The public profile when the account is private, else None. One profile read (igfree caches it for the listing)."""
    from . import igfree
    if exits.off("instagram"):
        return None
    try:
        prof = await igfree.profile(url)
    except Exception:  # noqa: BLE001  walled or resting: the listing finds out its own way
        return None
    return prof if prof and prof.get("private") else None


def _private(case, url: str, label: str, prof: dict, emit) -> dict:
    """A private account's collect ends at once: what is public (picture, bio, name, links) is kept on the account, its
    posts are never asked for, nothing is retried and no exit is rested."""
    public_ = {k: v for k, v in prof.items() if k in ("fullname", "bio", "image", "links", "followers", "verified", "id") and v not in (None, "", [])}
    for f in case.rows("select id, url, attrs from findings where url is not null"):
        from .match import norm_url
        if norm_url(f["url"]) == norm_url(url):
            attrs = json.loads(f["attrs"] or "{}")
            case.db.execute("update findings set attrs = ? where id = ?", (json.dumps(attrs | public_ | {"private": True}, default=str), f["id"]))
    _set_state(case, url, private=True, filling=False, waiting=None, profile=public_)
    case.add_run(f"collect-instagram", Seed("url", url), "private", 0, 0, PRIVATE_NOTE)
    emit({"type": "source", "source": label, "seed": url, "status": "private", "found": 0, "checked": 0, "note": PRIVATE_NOTE,
          "public": public_})
    case.audit("profile collected", {"url": url, "platform": "instagram", "private": True})
    return {"platform": "instagram", "url": url, "listed": 0, "new": 0, "saved": 0, "total": 0, "via": [], "complete": True,
            "private": True, "public": public_, "notes": [PRIVATE_NOTE]}


async def account(case, url: str, emit, *, injury: str | None = None, since: str | None = None,
                  fresh: bool = False, sem: asyncio.Semaphore | None = None,
                  steps: list[str] | None = None, with_comments: bool | None = None, media: bool = False,
                  extras: bool | None = None) -> dict:
    """Collect one profile (or one post) into the case. {platform, url, listed, new, saved, total, via, complete, notes,
    timing}. extras (comments, tagged posts, sounds, slide text) default off for a media pull (media=True: MediaPuller only
    needs the posts and their files) and on otherwise; with_comments follows extras unless given."""
    extras = (not media) if extras is None else extras
    with_comments = extras if with_comments is None else with_comments
    _ensure(case)
    platform = platform_of(url)
    if platform is None:
        raise ValueError("not a profile or post on a platform Hunt collects")
    if is_post(url):
        return await one_post(case, platform, url, emit, media=media)
    label, sem = NAMES[platform], sem or asyncio.Semaphore(PARALLEL)
    if exits.off(platform):  # HUNT_SKIP: no request at all
        note = f"{label} is switched off (HUNT_SKIP): nothing was read"
        emit({"type": "source", "source": label, "seed": url, "status": "skipped", "found": 0, "checked": 0, "note": note})
        return {"platform": platform, "url": url, "listed": 0, "new": 0, "saved": 0, "total": 0, "via": [], "complete": False,
                "notes": [note]}
    if platform == "instagram" and (prof := await _ig_private(url)):  # the first profile read already says so: stop here
        return _private(case, url, label, prof, emit)
    emit({"type": "source", "source": label, "seed": url, "status": "running", "found": 0, "checked": 0, "note": "listing posts"})
    st, items, via, notes, complete = _state(case, url), {}, [], [], False
    timing, t0 = {}, time.monotonic()  # seconds per stage: where a pull's time goes
    if media:
        MEDIA_EARLY[(case.name, url)] = injury

    async def timed(name, work):
        started = time.monotonic()
        try:
            return await work
        finally:
            timing[name] = round(time.monotonic() - started, 1)
    had = case.db.execute("select count(*) from posts where account_url = ? and origin = 'fetched'", (url,)).fetchone()[0]
    since = since or window_start(injury)  # Apify buys the case's window only
    newest = case.db.execute("select max(posted_at) from posts where account_url = ? and origin = 'fetched'", (url,)).fetchone()[0]
    if st.get("complete") and newest and not fresh:  # never buy a post Hunt already saved
        since = max(since, newest[:10])
    if listed_recently(case, url) and not fresh and not steps:
        notes.append(f"listed completely at {st['listed_at'][:16]}; finishing its media")
        complete, via = True, st.get("via", [])
    else:
        for name, step in chain(platform, platform == "instagram" and await ig_signed_ready()):
            if steps and name not in steps:  # only these paths this run (POST …/collect {steps: ["free"]})
                continue
            try:
                got, complete = await step(case, platform, url, emit)
            except Private:  # the listing itself found it private (no profile read before): the same plain end
                return _private(case, url, label, _state(case, url).get("profile") or {}, emit)
            except (Skip, public.Wall, httpx.HTTPError, ValueError, TimeoutError) as e:  # VisitCap too
                notes.append(f"{name}: {str(e)[:200]}")
                emit({"type": "log", "message": f"{label} {name}: {str(e)[:200]}"})
                continue
            except Exception as e:  # noqa: BLE001  the browser died, a tool broke: the next step still runs
                notes.append(f"{name}: {type(e).__name__}: {str(e)[:200]}")
                continue
            for p in got:  # a later step is the fuller one: its copy of a post wins
                items[_canon(platform, p["url"])] = p | {"url": _canon(platform, p["url"]), "_via": name}
            via.append(name)
            notes.append(f"{name}: {len(got)} posts" + ("" if complete else " (not the whole profile)"))
            if complete:
                break
        if platform == "youtube" and items:  # the channel listing only says "3 weeks ago" (and nothing on Shorts)
            fixed, asked = await yt_exact_dates(items, since)
            if asked:
                notes.append(f"exact dates: {fixed} of {asked} videos in the window read from their own pages")
        if platform == "instagram":  # never opened signed in: a highlight can show the person who looked (AGENTS.md)
            notes.append("highlights: not read (Hunt never opens Stories or Highlights signed in)")
        if platform == "facebook" and (not steps or "signed" in steps) and await _connected("facebook"):
            from .insite import fb_about
            about = await fb_about(url)
            _set_state(case, url, about=about)
            notes.append("about: " + (", ".join(f"{k} {v}" for k, v in about.items() if k not in ("how", "note")) or about.get("note", "nothing shown")))
    timing["listing"] = round(time.monotonic() - t0, 1)  # the first page's files included, when they started early
    MEDIA_EARLY.pop((case.name, url), None)
    last = _keep_from(items, injury) if media and injury else None
    for p in items.values():
        pid, _ = save_meta(case, platform, url, p, p.pop("_via"))
        if p["url"] == last:
            _set_extra(case, pid, last_before_start=True)
    case.db.commit()
    new = case.db.execute("select count(*) from posts where account_url = ? and origin = 'fetched'", (url,)).fetchone()[0] - had
    if items:
        _set_state(case, url, listed_at=now(), complete=complete, via=via, count=len(items))
    if platform == "instagram" and not complete and (not steps or "free" in steps):
        fill_later(case, url, emit)
    listed = case.db.execute("select count(*) from posts where account_url = ? and origin = 'fetched'", (url,)).fetchone()[0]
    emit({"type": "source", "source": label, "seed": url, "status": "running", "found": listed, "checked": listed,
          "note": f"{listed:,} posts listed; saving thumbnails"})
    async def pictures():
        async with httpx.AsyncClient(timeout=60, follow_redirects=True, headers={"User-Agent": UA}) as client:  # never HUNT_PROXY
            thumbs = await timed("thumbnails", _thumbs(case, client, url, sem, photos=not media))  # with media the photo itself comes below
            todo = pending(case, url) if media else []
            saved = await timed("media", _media(case, client, todo, injury, emit, label, sem, url)) if media else _covers(case, url)
        # the moment every post's picture is in (comments may still be reading): the review starts on the full set
        listed_now = case.db.execute("select count(*) from posts where account_url = ? and origin = 'fetched'", (url,)).fetchone()[0]
        emit({"type": "source", "source": label, "seed": url, "status": "running", "covers": saved, "found": saved,
              "checked": saved, "note": "covers saved" if listed_now else
              "no posts listed yet: the listing goes on in the background and says here when it is waiting on the site"})
        return thumbs, todo, saved
    # comments and the sounds' context are read while the pictures download, not after
    from . import sounds
    (thumbs, todo, saved), cm, snd, tg = await asyncio.gather(
        pictures(), timed("comments", comments_for(case, platform, url, emit, injury=injury)) if with_comments else _nothing(),
        timed("sounds", sounds.fill(case, platform, url, emit)) if extras else _none_dict(),
        timed("tagged", tagged_posts(case, platform, url, emit)) if with_comments else _nothing())
    if snd.get("posts") or snd.get("how"):
        notes.append(f"sounds: {snd['sounds']} on {snd['posts']} posts, {snd['reused']} reused, {snd['read']} read for context"
                     if snd.get("posts") else f"sounds: {snd['how']}")
    if extras and (media or saved):  # the words on every slide, once its pictures are in (CPU; cached per picture)
        st_ = await timed("slides", asyncio.to_thread(slide_text, case, url))
        if st_.get("slides"):
            notes.append(f"text on slides: {st_['lines']} lines on {st_['slides']} pictures of {st_['posts']} posts")
    if with_comments and tg.get("found"):
        notes.append(f"posts by others naming them: {tg['found']}")
    if with_comments:
        notes.append(f"comments: {cm['read']} read on {cm['posts']} posts, {cm['kept']} kept" + (f" ({cm['how']})" if cm["how"] else ""))
    status = "found" if listed else "nothing found"
    note = f"{listed:,} posts ({new:,} new) via {', '.join(via) or 'nothing'}; " + \
        (f"{saved:,} of {len(todo):,} media saved, {thumbs:,} thumbnails" if media else
         f"post details and {saved:,} display images (no video or full-size files)") + (f". {'; '.join(notes)}" if notes else "")
    case.add_run(f"collect-{platform}", Seed("url", url), status, new, listed, note[:1000])
    emit({"type": "source", "source": label, "seed": url, "status": status, "found": listed, "checked": listed,
          "saved": saved, "total": len(todo), "note": note[:500]})
    case.audit("profile collected", {"url": url, "platform": platform, "listed": listed, "new": new, "via": via,
                                     "complete": complete, "media_saved": saved, "media_total": len(todo)})
    timing["total"] = round(time.monotonic() - t0, 1)
    return {"platform": platform, "url": url, "listed": listed, "new": new, "saved": saved, "total": len(todo), "via": via,
            "complete": complete, "notes": notes, "timing": timing}


async def _none_dict():
    return {}


async def one_post(case, platform, url, emit, media=False) -> dict:
    """Save just this post: yt-dlp reads it, else its page in the Hunt Browser, else Apify (Instagram, Facebook)."""
    item, via, notes = None, None, []
    try:
        lines, err, rc = await public._run(platform, public._ytdlp("-J", "--no-playlist", url))
        e = json.loads("".join(lines))
        item, via = _ytdlp_item(platform, e | {"url": e.get("webpage_url") or url}), "yt-dlp"
    except (ValueError, KeyError) as e:
        notes.append(f"yt-dlp: {str(e)[:120]}")
    if item is None and platform in NODES:
        try:
            item, via = await browser.call(_browse_post, platform, url, emit), "browser"
        except Exception as e:  # noqa: BLE001
            notes.append(f"browser: {str(e)[:120]}")
    if item is None:
        raise ValueError(f"couldn't read that post ({'; '.join(notes)})")
    owner = item.get("handle")
    owner = owner if owner and not re.search(r"\s", owner) else None  # a display name ("Dorian Vell") is no handle
    pid, new = save_meta(case, platform, _profile_url(platform, owner) if owner else url, item | {"url": item["url"] or url}, via)
    async with httpx.AsyncClient(timeout=60, follow_redirects=True, headers={"User-Agent": UA}) as client:
        todo = [(pid, k, s, item.get("posted_at")) for k, s in item["media"]] if media else []
        if media:
            saved = await _media(case, client, todo, None, emit, NAMES[platform], asyncio.Semaphore(PARALLEL))
        else:
            acc = case.db.execute("select account_url from posts where id = ?", (pid,)).fetchone()[0]
            await _thumbs(case, client, acc, asyncio.Semaphore(PARALLEL))
            saved = _covers(case, acc)
    case.audit("post collected", {"url": url, "via": via, "media_saved": saved})
    return {"platform": platform, "url": url, "listed": 1, "new": int(new), "saved": saved, "total": len(todo), "via": [via],
            "complete": True, "notes": notes}


async def _browse_post(platform, url, emit):
    t = await browser.tab(platform)
    found = []

    async def read(resp):
        try:
            if resp.request.resource_type in ("xhr", "fetch") and FEEDS[platform].search(resp.url):
                found.extend(parse(platform, await resp.text()))
        except Exception:  # noqa: BLE001
            pass
    handler = lambda r: asyncio.ensure_future(read(r))  # noqa: E731
    t.page.on("response", handler)
    try:
        await t.page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        await browser.pause(2.5, 3.5)
        found.extend(parse_page(platform, await t.page.content()))
    finally:
        t.page.remove_listener("response", handler)
    key = re.sub(r"[?#].*", "", url).rstrip("/").rsplit("/", 1)[-1]
    return next((p for p in found if key and key in p["url"]), found[0] if found else None) or (_ for _ in ()).throw(
        ValueError("no post data on the page"))


def _profile_url(platform, h) -> str:
    return {"instagram": f"https://www.instagram.com/{h}/", "tiktok": f"https://www.tiktok.com/@{h}", "x": f"https://x.com/{h}",
            "threads": f"https://www.threads.com/@{h}", "youtube": f"https://www.youtube.com/@{h}",
            "facebook": f"https://www.facebook.com/{h}", "linkedin": f"https://www.linkedin.com/in/{h}/"}[platform]


# Instagram in the background: a search takes what is quick (cache, Meta's
# API, the embed, the last read, the Wayback copy) and goes on; the full list is read here as Instagram's budget allows,
# saved into the case, and announced. One fill per account at a time; it tries again after each rest, for hours.
FILLS: dict[str, asyncio.Task] = {}
FILL_WAIT, FILL_TRIES = 600, 36  # every 10 minutes, for 6 hours


def fill_later(case, url, emit) -> None:
    key = f"{case.name}:{url}"
    if key in FILLS and not FILLS[key].done():
        return
    _set_state(case, url, filling=True)
    emit({"type": "log", "message": f"Instagram {handle(url)}: the rest of the posts are read in the background"})
    FILLS[key] = asyncio.create_task(_fill(case, url, emit))


async def _fill(case, url, emit) -> int:
    """The full list for one account, whenever Instagram's budget allows; the new posts it saved."""
    from . import igfree
    got, complete = [], False
    for _ in range(FILL_TRIES):
        try:
            got, complete = await igfree.posts(url)
            if complete:
                break
        except (igfree.Blocked, exits.Blocked) as e:  # every line resting: say so plainly, never a full bar over 0 posts
            if not got:
                why = str(e)[:200] or "Instagram is refusing every way out right now"
                _set_state(case, url, filling=True, waiting=why, retry_at=(datetime.now(UTC) + timedelta(seconds=FILL_WAIT)).isoformat(timespec="seconds"))
                listed = case.db.execute("select count(*) from posts where account_url = ? and origin = 'fetched'", (url,)).fetchone()[0]
                emit({"type": "source", "source": NAMES["instagram"], "seed": url, "status": "running", "waiting": True, "found": listed, "checked": listed,
                      "note": f"Waiting on Instagram: {why}. {listed:,} posts so far; the listing tries again every {FILL_WAIT // 60} minutes."})
        except Exception as e:  # noqa: BLE001  a background read never takes the server down
            emit({"type": "log", "message": f"Instagram background read stopped: {type(e).__name__}: {str(e)[:160]}"})
            break
        await asyncio.sleep(FILL_WAIT)
    new = 0
    for p in got:
        p = p | {"url": _canon("instagram", p["url"])}
        new += save_meta(case, "instagram", url, p, "free")[1]
    case.db.commit()
    listed = case.db.execute("select count(*) from posts where account_url = ? and origin = 'fetched'", (url,)).fetchone()[0]
    _set_state(case, url, filling=False, waiting=None, **({"filled_at": now(), "listed_at": now(), "complete": complete, "count": listed}
                                                          if got else {}))
    if new:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True, headers={"User-Agent": UA}) as client:
            await _thumbs(case, client, url, asyncio.Semaphore(PARALLEL))
        _covers(case, url)
    emit({"type": "source", "source": NAMES["instagram"], "seed": url, "status": "found" if listed else "nothing found",
          "found": listed, "checked": listed, "note": f"{listed:,} posts ({new:,} more read in the background)"
          + ("" if complete else "; not the whole profile yet")})
    return new


async def run(case, accounts: list[str], emit, *, injury=None, fresh=False, steps=None, media=False, extras=None) -> list[dict]:
    """Several profiles at once (three at a time), one shared download pool."""
    sem, gate = asyncio.Semaphore(PARALLEL), asyncio.Semaphore(3)
    emit({"type": "stage", "stage": "collecting"})

    async def one(u):
        async with gate:
            try:
                return await account(case, u, emit, injury=injury, fresh=fresh, sem=sem,
                                     steps=steps if isinstance(steps, list) else None, media=media, extras=extras)
            except ValueError as e:
                emit({"type": "source", "source": u, "seed": u, "status": "failed", "found": 0, "checked": 0, "note": str(e)})
                return {"url": u, "error": str(e)}
    return list(await asyncio.gather(*(one(u) for u in accounts)))


def status(case) -> dict:
    """What has been collected, per account, and the Apify money: for GET /api/cases/{slug}/collect."""
    _ensure(case)
    posts.merge_ig_accounts(case)
    rows = case.rows("select p.account_url, count(distinct p.id) as posts, count(m.id) as media from posts p "
                     "left join media m on m.post_id = p.id where p.origin = 'fetched' and p.account_url is not null "
                     "group by p.account_url")
    out = []
    for r in rows:
        left = len(pending(case, r["account_url"]))
        out.append(r | {"platform": platform_of(r["account_url"]), "media_pending": left} | _state(case, r["account_url"]))
    return {"accounts": out}


async def fetch(client, url, since):
    """posts.FETCHERS shape for a bare profile link with no case: the free and signed-in steps."""
    p = platform_of(url)
    items, notes = [], []
    for name, step in CHAINS[p]:
        try:
            got, done = await step(None, p, url, lambda e: None)
        except (Skip, public.Wall, ValueError, httpx.HTTPError, RuntimeError, TimeoutError) as e:
            notes.append(f"{name}: {str(e)[:120]}")
            continue
        for i in got:
            items.append(i)
        if done:
            break
    seen, out = set(), []
    for i in items:
        u = _canon(p, i["url"])
        if u not in seen and not (since and (i.get("posted_at") or "") < since):
            seen.add(u)
            out.append({"url": u, "posted_at": i.get("posted_at"), "text": i.get("text") or "", "media": i["media"]})
    if not out and notes:
        raise ValueError("; ".join(notes))
    return out, f"{NAMES[p]}: {len(out)} posts via collect.py" + (f" ({'; '.join(notes)})" if notes else "")


# posts.collect hands every platform here to account() (CHAINS); posts.FETCHERS gets fetch() for the ones public.py
# doesn't already serve (TikTok and YouTube fall back to collect.py from there). Offline checks keep their mocks.
if not os.environ.get("HUNT_OFFLINE"):
    for _p in ("instagram", "facebook", "x", "threads", "linkedin"):
        posts.FETCHERS.setdefault(_p, fetch)
posts.NAMES.update(NAMES)


def circle_reads(case=None):
    """The circle session's family search reads (followers, likers, follows): see insite.CircleReads."""
    from .insite import CircleReads
    return CircleReads(case)
