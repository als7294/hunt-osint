"""What the sound on a short video says about the post
of the sounds used if they aren't original audio").

The collector saves each post's sound (post_extra.sound: {id, title, artist, original, url, uses, captions,
hashtags}; captions and hashtags are those of the sound page's top videos). A reused sound is read once, by the local
model, from those captions and hashtags and a web search of its name: what people use it for (a dance challenge, a
workout trend, a lip-sync about an injury or a lawsuit, a "day in my life", a party sound), and whether taking part
means doing something physical or saying something about an injury or a claim. The answer is kept per sound
($HUNT_HOME/cache/sounds), so the same sound on other posts and in other cases costs nothing.

    sound.of(post)                 the post's sound, or None
    await sound.fill(posts)        read every reused sound among these posts that isn't read yet (off the scan's main path)
    sound.matters(post)            True when its reused sound is used for something physical or claim-related
    sound.shown(post)              {title, artist, original, line} for the app, e.g.
                                   line: "Sound: “X” by Y, used for a dance challenge."

Describe only (AGENTS.md): the line says what the sound is and what people use it for. It never says the person in
the video is doing it: that is for a picture to show. An original sound is their own recording: the scan hears it.
"""

import asyncio
import hashlib
import json
import re
import time

from . import vlm, websearch
from .case import HOME

CACHE = HOME / "cache" / "sounds"
NAMELESS = re.compile(r"(original (sound|audio)|sonido original|som original|son original|originalton)\b", re.I)
CACHE_DAYS = 30  # a trend moves on; a sound is read again after this
AT_ONCE = 2  # sounds read at once: the describer's slots are the scan's first
KINDS = ("dance", "workout or sport", "lip-sync or skit", "about an injury, an accident or a lawsuit", "day in my life",
         "party or nightlife", "travel", "comedy", "music only", "other")
PROMPT = """You are told about a sound used on short videos: its title and artist, captions and hashtags of popular \
videos that use it, and web search results about it. Say what people use this sound for, from that evidence only. \
"use": a few plain words that finish the sentence "people use this sound for ...", e.g. "a dance challenge", \
"gym workout videos", "lip-syncing about getting hurt at work". "kind": the closest one. "physical": yes if taking \
part in that use means doing something physical (dancing, a workout, a sport, lifting, running), no if it does not, \
unclear if you can't tell. "claim": yes if the sound is used to talk or lip-sync about an injury, pain, an accident, \
a lawsuit, a settlement or an insurance claim; else no or unclear. "known": no if the evidence doesn't say what the \
sound is used for (then "use" is empty)."""
_text = {"type": "string"}
SCHEMA = {"type": "object", "properties": {"use": _text, "kind": {"enum": list(KINDS)}, "physical": {"enum": ["yes", "no", "unclear"]},
                                           "claim": {"enum": ["yes", "no", "unclear"]}, "known": {"enum": ["yes", "no"]}},
          "required": ["use", "kind", "physical", "claim", "known"]}


def of(post: dict) -> dict | None:
    """The post's sound as the collector saved it, or None."""
    s = (post.get("extra") or {}).get("sound")
    return s if isinstance(s, dict) and (s.get("title") or s.get("id")) else None


def _key(s: dict) -> str:
    return hashlib.sha256(str(s.get("id") or f"{s.get('title')}|{s.get('artist')}").encode()).hexdigest()[:24]


def read(s: dict | None) -> dict | None:
    """What was learned about this sound, from the cache: {use, kind, physical, claim, known, read_at}; None when it
    hasn't been read (or was read too long ago), or the sound is an original."""
    if not s or s.get("original"):
        return None
    try:
        got = json.loads((CACHE / f"{_key(s)}.json").read_text())
    except (OSError, ValueError):
        return None
    seen = got.get("evidence") or {}
    if (s.get("captions") or s.get("hashtags")) and not (seen.get("captions") or seen.get("hashtags")):
        return None  # read from its name alone, before the collector had the sound page's captions: read again with them
    # read with nothing to go on (no captions, a web search that came back empty, perhaps blocked): asked again in an hour
    fresh = CACHE_DAYS * 86400 if got.get("known") or any(seen.values()) else 3600
    return got if time.time() - got.get("read_at", 0) < fresh else None


async def context(s: dict) -> dict | None:
    """Read one reused sound (cached): the model's answer from its name, the top videos' captions and hashtags, and a
    web search. None when the model is down: nothing is cached, so the next scan asks again."""
    if (had := read(s)) is not None or s.get("original"):
        return had
    title, artist = str(s.get("title") or "").strip(), str(s.get("artist") or "").strip()
    captions = [str(c)[:200] for c in s.get("captions") or s.get("top_captions") or [] if c][:10]
    hashtags = [str(h).lstrip("#")[:40] for h in s.get("hashtags") or s.get("top_hashtags") or [] if h][:20]
    found = []
    # Another account's "original sound - x" is reused (the collector says so), but its name says nothing to search for
    if title and not NAMELESS.match(title):  # the name alone often says nothing: what the web says of it
        for q in (f'"{title}" {artist} TikTok sound trend'.replace("  ", " "), f"{title} {artist} TikTok trend".replace("  ", " ")):
            found = [f"{h['title']}: {h['snippet']}"[:300] for h in (await websearch.search([q], 5)).get(q, [])][:5]
            if found:  # the exact name first; without it, the words alone
                break
    ask = (f"Sound: {title!r} by {artist or 'unknown'}" + (f", used in about {s['uses']} videos" if s.get("uses") else "")
           + "\n\nCaptions of popular videos that use it:\n" + ("\n".join(f"- {c}" for c in captions) or "(none given)")
           + "\n\nHashtags on them: " + (", ".join(hashtags) or "(none given)")
           + "\n\nWeb search results:\n" + ("\n".join(f"- {f}" for f in found) or "(none)"))
    body = {"model": vlm.MODEL, "stream": False, "keep_alive": vlm.KEEP_ALIVE, "format": SCHEMA,
            "options": {"temperature": 0, "num_predict": 120, "num_ctx": vlm.CONTEXT},
            "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": ask}]}
    try:
        raw = await vlm._chat(body)  # the describer, which a scan already has loaded: never a second model beside it
    except vlm.VLMUnavailable:
        return None
    if not raw:
        return None
    known = raw.get("known") == "yes" and bool(str(raw.get("use") or "").strip())
    got = {"use": re.sub(r"\s+", " ", str(raw.get("use") or "")).strip(" .")[:80] if known else "",
           "kind": raw.get("kind") if raw.get("kind") in KINDS else "other",
           "physical": raw.get("physical") if known and raw.get("physical") in ("yes", "no") else "unclear",
           "claim": raw.get("claim") if known and raw.get("claim") in ("yes", "no") else "unclear",
           "known": known, "evidence": {"captions": len(captions), "hashtags": len(hashtags), "web": len(found)}, "read_at": time.time()}
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / f"{_key(s)}.json").write_text(json.dumps(got | {"title": title, "artist": artist}))
    return got


async def fill(posts: list[dict]) -> int:
    """Read every reused sound among these posts that isn't read yet, AT_ONCE at a time; the number read now. Meant
    to run beside a scan, after its first moments: the scan asks matters() again before each batch it opens."""
    todo = {_key(s): s for p in posts if (s := of(p)) and not s.get("original") and read(s) is None}
    slots = asyncio.Semaphore(AT_ONCE)

    async def one(s):
        async with slots:
            try:
                return await context(s) is not None
            except Exception:  # noqa: BLE001  a sound that can't be read is only context missing
                return False
    return sum(await asyncio.gather(*(one(s) for s in todo.values())))


def matters(post: dict) -> bool:
    """Is the post's reused sound one people use for something physical, or to talk about an injury or a claim?
    (From what has been read so far; False for an unread or original sound.)"""
    got = read(of(post))
    return bool(got) and "yes" in (got["physical"], got["claim"])


def original(post: dict) -> bool:
    """The post's sound is its own recording: most likely the person's own voice."""
    return bool((of(post) or {}).get("original"))


def shown(post: dict) -> dict | None:
    """For the app, on the post's moment: {title, artist, original, use, physical, claim, line}; None with no sound."""
    s = of(post)
    if not s:
        return None
    got = read(s) or {}
    name = f"“{s.get('title')}”" + (f" by {s['artist']}" if s.get("artist") else "") if s.get("title") else "a sound without a name"
    line = "Sound: original audio." if s.get("original") else \
        f"Sound: {name}, used for {got['use']}." if got.get("use") else f"Sound: {name}."
    return {"title": s.get("title"), "artist": s.get("artist"), "original": bool(s.get("original")), "use": got.get("use") or None,
            "physical": got.get("physical"), "claim": got.get("claim"), "line": line}
