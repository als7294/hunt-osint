"""The sound on a TikTok or an Instagram Reel, and, for a reused sound, its public context
tiktok/reels, it should also consider the social context of the sounds used if they arent original audio").

Saved per post in post_extra["sound"]: {id, title, artist, album, url, original (the poster's own audio), reused, how,
uses, captions (up to 10 of the sound page's videos), hashtags (up to 20, no #), context (the full read)}; an original or
unread sound has uses None and empty captions and hashtags.
Where it comes from, cheapest first:
- TikTok: yt-dlp's listing already carries the track, artists and album: no request per post. "original sound - <x>"
  is the poster's own audio when <x> is the poster; another account's handle there is a reused sound.
- a reused TikTok sound's id: one logged-out post page per distinct sound (not per post), through exits;
- its context, read once per sound and cached across cases (HUNT_HOME/cache/sounds): the sound page's usage count and
  the captions of the videos it shows, logged out through exits. TikTok's app API (yt-dlp's tiktok:sound) is never used.
- Instagram Reels: the post's own clips_metadata where the read carries it (her signed-in feed read). Instagram's
  logged-out list carries no audio, and an audio page needs a sign-in: said in the note, nothing guessed.
Footage turns this into meaning; Hunt itself only records what the platforms show.
"""

import json
import os
import re

import httpx

from . import exits, public
from .case import HOME
from .sources._api import UA

ORIGINAL = re.compile(r"^(?:original sound|sonido original|som original|son original|originalton)\s*(?:[-–]\s*(?P<who>.+))?$", re.I)
EMPTY = {"uses": None, "captions": [], "hashtags": []}
TOP = 10  # videos of a sound whose captions are kept (footage reads up to 10 captions, 20 hashtags)


def tt_from_listing(e: dict, poster: str | None) -> dict | None:
    """The sound fields of one yt-dlp TikTok entry (flat listing included)."""
    title, artists = e.get("track"), e.get("artists") or ([e["artist"]] if e.get("artist") else [])
    if not title:
        return None
    m = ORIGINAL.match(title.strip())
    who = (m["who"] or "").strip().lstrip("@").lower() if m else ""
    own = bool(m) and (not who or _is_poster(who, poster, artists))
    return {"title": title, "artist": ", ".join(artists) or None, "album": e.get("album"), "id": None, "url": None,
            "original": own, "reused": not own, "how": "TikTok's listing (yt-dlp)", **EMPTY}


def _is_poster(who: str, poster: str | None, artists: list) -> bool:
    """'original sound - X' is the poster's own when X is the poster's handle or the name TikTok shows for them."""
    return who == (poster or "").lower() or (len(artists) == 1 and artists[0].lower() == who and not poster)


def tt_from_item(music: dict, poster: str | None) -> dict:
    """A TikTok item's own music object (the post page, the browser's listing)."""
    mid = str(music.get("id") or "") or None
    title = music.get("title") or ""
    m = ORIGINAL.match(title.strip())
    who = (m["who"] or "").strip().lstrip("@").lower() if m else ""
    own = bool(music.get("original")) and (not who or _is_poster(who, poster, [music.get("authorName") or ""]))
    return {"title": title or None, "artist": music.get("authorName"), "album": music.get("album") or None, "id": mid,
            "url": f"https://www.tiktok.com/music/{_slug(title)}-{mid}" if mid else None, "original": own, "reused": not own,
            "how": "TikTok's post page", **EMPTY}


def ig_sound(n: dict, poster: str | None) -> dict | None:
    """A Reel's clips_metadata (Instagram's v1 item): licensed music, or original audio (the poster's or someone else's)."""
    cm = n.get("clips_metadata") or {}
    if not cm:
        return None
    mi = ((cm.get("music_info") or {}).get("music_asset_info")) or {}
    oi = cm.get("original_sound_info") or {}
    if mi:
        aid = str(mi.get("audio_cluster_id") or mi.get("audio_asset_id") or mi.get("id") or "") or None
        return {"title": mi.get("title"), "artist": mi.get("display_artist"), "album": None, "id": aid,
                "url": f"https://www.instagram.com/reels/audio/{aid}/" if aid else None, "original": False, "reused": True,
                "how": "the Reel's own data", **EMPTY}
    if oi:
        owner = ((oi.get("ig_artist") or {}).get("username") or "").lower()
        aid = str(oi.get("audio_asset_id") or "") or None
        own = not owner or owner == (poster or "").lower()
        return {"title": oi.get("original_audio_title") or "Original audio", "artist": owner or None, "album": None, "id": aid,
                "url": f"https://www.instagram.com/reels/audio/{aid}/" if aid else None, "original": own, "reused": not own,
                "how": "the Reel's own data", **EMPTY}
    return None


def flat(ctx: dict) -> dict:
    """The context in footage's flat keys: uses, captions (up to 10), hashtags (up to 20, no #)."""
    top = ctx.get("top") or []
    return {"uses": ctx.get("uses"), "captions": [t["text"] for t in top if t.get("text")][:TOP],
            "hashtags": list(dict.fromkeys(h.lower() for t in top for h in t.get("tags") or []))[:20]}


def _slug(title: str) -> str:
    return re.sub(r"[^\w]+", "-", title or "sound").strip("-") or "sound"


# The context of a reused TikTok sound: read once per sound, cached across cases

def _cache(sid: str):
    return HOME / "cache" / "sounds" / f"tiktok-{sid}.json"


def context_from_page(data: dict, url: str) -> dict:
    """The sound page's own JSON (webapp.music-detail): its usage count and the captions of the videos it carries."""
    info = data.get("musicInfo") or {}
    music, stats = info.get("music") or {}, info.get("stats") or {}
    top = []
    for it in _walk(data):
        if isinstance(it, dict) and it.get("desc") is not None and it.get("id") and isinstance(it.get("author"), (dict, str)):
            who = it["author"].get("uniqueId") if isinstance(it["author"], dict) else it["author"]
            top.append({"url": f"https://www.tiktok.com/@{who}/video/{it['id']}", "text": it.get("desc") or "",
                        "tags": re.findall(r"#(\w+)", it.get("desc") or "")})
        if len(top) >= TOP:
            break
    return {"id": str(music.get("id") or "") or None, "title": music.get("title"), "artist": music.get("authorName"),
            "original": music.get("original"), "uses": stats.get("videoCount"), "url": url, "top": top}


def _walk(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk(v)


async def _get(url: str) -> httpx.Response:
    """One logged-out GET to tiktok.com through the exits (a block rests that exit and moves to the next)."""
    if os.environ.get("HUNT_OFFLINE"):
        raise exits.Blocked("offline")

    async def go(e):
        async with httpx.AsyncClient(proxy=e.proxy, timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as c:
            r = await c.get(url)
        if r.status_code in (403, 429):
            raise exits.Blocked(f"TikTok answered {r.status_code}")
        return r
    return await exits.arun("tiktok", go)


async def context(sound: dict) -> dict | None:
    """A reused TikTok sound's public context, from the cache or its page; None when it can't be read."""
    sid = sound.get("id")
    if not sid:
        return None
    try:
        return json.loads(_cache(sid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    try:
        r = await _get(sound.get("url") or f"https://www.tiktok.com/music/sound-{sid}")
    except (exits.Blocked, httpx.HTTPError):
        return None
    ctx = context_from_page(public._page_json(r, "webapp.music-detail"), sound.get("url") or str(r.url))
    if ctx.get("id") or ctx.get("uses") is not None:
        _cache(sid).parent.mkdir(parents=True, exist_ok=True)
        _cache(sid).write_text(json.dumps(ctx, ensure_ascii=False), encoding="utf-8")
    return ctx


async def fill(case, platform: str, account_url: str, emit=lambda e: None) -> dict:
    """For an account's saved posts: a reused TikTok sound's id (one post page per distinct sound) and its context
    (one sound page per sound, cached). {posts, sounds, reused, read, how}."""
    from . import collect
    out = {"posts": 0, "sounds": 0, "reused": 0, "read": 0, "how": None}
    if platform == "instagram":
        out["how"] = "Instagram shows a Reel's audio only signed in; logged-out reads carry none"
        return out
    if platform != "tiktok":
        return out
    rows = case.rows("select p.id, p.url, e.extra from posts p join post_extra e on e.post_id = p.id where p.account_url = ? "
                     "and p.origin = 'fetched'", account_url)
    groups: dict = {}
    for r in rows:
        x = json.loads(r["extra"] or "{}")
        if (s := x.get("sound")):
            out["posts"] += 1
            groups.setdefault((s.get("title"), s.get("artist")), []).append((r, x))
    out["sounds"] = len(groups)
    poster = collect.handle(account_url)
    walled = False  # TikTok's sound page answered with a check (a captcha) logged out: stop asking for the rest
    for (title, artist), members in groups.items():
        s = members[0][1]["sound"]
        if not s.get("reused"):
            continue
        out["reused"] += 1
        if walled:  # the name and artist from the listing stay; no page that would only show the check again
            continue
        if not s.get("id"):  # one post page names the sound's id for every post using it
            try:
                r = await _get(members[0][0]["url"])
                music = ((public._page_json(r, "webapp.video-detail").get("itemInfo") or {}).get("itemStruct") or {}).get("music") or {}
                if music.get("id"):
                    s = tt_from_item(music, poster) | {"how": "TikTok's listing, its id from one post page"}
            except (exits.Blocked, httpx.HTTPError):
                pass
        if s.get("reused") and (ctx := await context(s)):
            if ctx.get("uses") is None and not ctx.get("top"):  # a page with nothing in it: TikTok's check, not a sound
                walled = True
                out["how"] = "TikTok's sound page shows a check to logged-out visitors; the sounds' names and artists are kept"
                continue
            s = s | flat(ctx) | {"context": ctx}
            out["read"] += 1
        for r, x in members:
            collect._set_extra(case, r["id"], sound=x["sound"] | {k: v for k, v in s.items() if v is not None})
    case.db.commit()
    if out["reused"]:
        emit({"type": "log", "message": f"TikTok: {out['reused']} reused sounds on {out['posts']} posts, {out['read']} read for context"})
    return out
