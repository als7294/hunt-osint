"""The footage reel (hunt/reel.py):

    GET /api/cases/{slug}/reel               the case's moments for what it looks for, ranked: after the injury first
    GET /api/cases/{slug}/reel/search?q=     anything typed ("ladder", "jet ski", "mowing"): a lookup, no rescan
    GET /api/cases/{slug}/reel/frame?media=&t=   one video frame as a JPEG (made once, kept in the case's frames folder)

A moment is a photo, a stretch of video (t0-t1, shown by its best frame at t) or, in a search, a caption:
{media_id, post_id, kind, t, t0, t1, score, categories, thumb, clip, sentence, quote, quote_t, quotes, quote_translation, lang, day,
 hit_id, verdict, status, who, who_text, children,
 posted_at, days_after, timing, source, platform, url, caption, sound}. `sound` (hunt/sound.py; null when the post has
none): {title, artist, original, use, physical, claim, line}; `line` is one plain sentence to show under the moment,
e.g. "Sound: “X” by Y, used for a dance challenge." or "Sound: original audio." It says what the sound is used for,
never that the person in the video is doing it. `clip` is what review shows for a video's moment, on loop
report): a video Hunt opened and did not keep gives the short MP4 kept of the moment (scan._clip, with its sound, the
whole file is the moment); a saved video gives itself with a `#t=start,end` fragment. Put it in
<video muted loop autoplay playsinline> with `thumb` as the poster; null for photos and captions. `sentence`, `who` and `children` (boxes of children's faces as
fractions of the picture, for pixelating) come from the scan's hit on that moment when there is one.
Three kinds of moment come from the scan rather than the picture search:
- words that name the claim's details from her restrictions text (`categories` has "about_case", and "talks" when it is
  said rather than written): the first category, one moment a post, newest day first. `quote` is the first line
  that says it exactly as transcribed, `quote_t` its second in the video (null when the speech model gave no times),
  `quotes` every such line [{t, text, translation?}], `quote_translation` English beside a line in another language
  (a translation, never the record), `lang` the language spoken, `caption` the caption exactly as written, `thumb`
  the clearest frame around the quote;
- anything else said in a video (`categories` has "talks" beside the category the words matched);
- the clearest pictures of the account's main face (`categories: ["face"]`).
Every moment has `day` (YYYY-MM-DD). The answer also has `counts` over every moment, not just the page: {all, activity
(anything physical), about_case (also as injury_talks), talks, face, and one per category}, and `days`: [{day, moments,
about_case}] newest first. Order: about_case first; then what is seen since the date of loss (with none, in the last
six months); then the clear-face pictures; then everything from before; by score within each.
"""

import asyncio
import json
from datetime import date
from pathlib import Path

import numpy as np
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .. import collect, reel, scan, sound
from ..app import _case


SOUND_LIFT = 0.1  # added to a moment's score, for its place in the order only, when its sound's use matters to the case


def ranked(c, q: str | None, limit: int) -> dict:
    index = reel.Index(c)
    c.db.executescript(scan.SCHEMA)
    d = c.details()
    rows = index.rows()
    if q:
        found = [m | {"categories": [q]} for m in reel.search(c, q, limit, index)]
    else:
        cats = scan.categories(scan.wanted(c, d["look_for"])) if len(index) else {}  # nothing indexed yet (no scan, the demo case): no moments
        cats = {k: spec for k, spec in cats.items() if spec["prompts"]}  # the picture search: not the words-only category
        scores, cuts = reel.judge(c, index, {k: spec["label"] for k, spec in cats.items()}) if cats else ([], {})
        merged = {}
        for j, k in enumerate(cats):
            least = np.where(rows["kind"] == reel.FRAME, cuts[k][1], cuts[k][0])
            for m in reel.moments(scores[:, j], rows, least):
                same = merged.setdefault((m["media_id"], None if m["t0"] is None else round(m["t0"] / reel.MERGE_S)),
                                         m | {"categories": []})
                same["categories"].append(k)
                if m["score"] > same["score"]:
                    same.update({x: m[x] for x in ("score", "t", "t0", "t1", "frames")})
        found = list(merged.values())
    media = {m["id"]: m for m in c.rows("select id, post_id, kind, file, duration from media")}
    posts = {p["id"]: p for p in c.rows("select id, source, url, posted_at, text from posts")}
    sounds = {r["post_id"]: sound.shown({"extra": {"sound": json.loads(r["sound"])}}) for r in c.rows(
        "select post_id, json_extract(extra, '$.sound') as sound from post_extra where json_extract(extra, '$.sound') is not null")}
    first = {}
    for m in media.values():
        first.setdefault(m["post_id"], m)
    hits = {}
    for h in scan.hits(c):
        hits.setdefault(h["media_id"], []).append(h)
    about = {}
    if not q:
        # Moments the picture search doesn't make: the clear-face pictures, what is said in a video, and their own words
        # about the accident, injury or claim (one moment a post: what is said, else the caption)
        for h in (h for hs in hits.values() for h in hs):
            said = h["what"].startswith(scan.SAID)
            if h["category"] == scan.ABOUT and (said or h["what"].startswith("Caption:")):
                if h["post_id"] not in about or (said and not about[h["post_id"]]["what"].startswith(scan.SAID)):
                    about[h["post_id"]] = h
            elif h["media_id"] and (h["category"] == scan.FACE or said):
                about[("other", h["id"])] = h
            elif h["t0"] is not None and (media.get(h["media_id"]) or {}).get("kind") == "cover":
                about[("other", h["id"])] = h  # a moment found in a video that was opened and not kept: its hit is all there is
        opened = {h["media_id"] for h in about.values() if h["t0"] is not None and (media.get(h["media_id"]) or {}).get("kind") == "cover"}
        found = [m for m in found if m["media_id"] not in opened]  # ...and it replaces the pick made from the cover alone
    theirs = [{"media_id": h["media_id"], "post_id": h["post_id"],
               "kind": "caption" if not h["media_id"] else "photo" if h["t0"] is None else "frame",
               "t": h["t0"], "t0": h["t0"], "t1": h["t1"], "score": h["p"] or 0.0, "frames": 1, "categories": [h["category"]],
               "hit": h} for h in about.values()]
    if not len(index) and not q:  # nothing indexed (the demo case, a scan from before the index): the other hits are the reel
        merged, own = {}, {h["id"] for h in about.values()}
        for h in (h for hs in hits.values() for h in hs if h["media_id"] and h["id"] not in own):
            same = merged.setdefault((h["media_id"], h["t0"]), {
                "media_id": h["media_id"], "post_id": h["post_id"], "kind": "photo" if h["t0"] is None else "frame",
                "t": h["t0"], "t0": h["t0"], "t1": h["t1"], "score": h["p"] or 0.0, "frames": 1, "categories": []})
            same["categories"].append(h["category"])
        found = list(merged.values())
    found += theirs
    out = []
    for m in found:
        p = posts.get(m["post_id"]) or {}
        md = media.get(m["media_id"]) or first.get(m["post_id"])  # a caption is shown by its post's first picture
        when, days = scan.timing(p.get("posted_at"), d.get("injury_date"))
        on = [h for h in hits.get(m["media_id"], []) if (m["t0"] is None or h["t0"] is None
              or (h["t0"] <= m["t1"] + reel.MERGE_S and h["t1"] >= m["t0"] - reel.MERGE_S))
              and not (m["t0"] is None and h["t0"] is not None)]  # a cover never borrows the words of a moment inside its video
        own = m.pop("hit", None)  # a moment made from a hit is that hit's
        h = own or next((h for h in on if h["category"] in m["categories"]),
                        next((h for h in on if h["category"] != scan.FACE), None))  # a face picture never stands in for a moment
        spoken = next((x for x in ([own] if own else [h, *on])
                       if x and x["category"] in m["categories"] and x["what"].startswith(scan.SAID)), None)
        if spoken and "talks" not in m["categories"]:
            m["categories"] = m["categories"] + ["talks"]
        file = md and f"/evidence/{c.name}/{Path(md['file']).name}"
        video = bool(md) and md["kind"] == "video"
        thumb = f"/api/cases/{c.name}/reel/frame?media={md['id']}&t={m['t'] or 0:.1f}" if video else file
        if (video or own) and h and h["category"] in m["categories"] and Path(h["file"] or "").suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            thumb = f"/evidence/{c.name}/{Path(h['file']).name}"  # the frame the scan kept: the clearest of the moment
        # the video itself, as a media fragment: a <video> plays just this stretch (a second before to two after)
        clip = f"{file}#t={max(m['t0'] - 1, 0):.1f},{m['t1'] + 2:.1f}" if video and m["t0"] is not None else None
        if h and h.get("clip"):  # a video opened, not kept: the clip kept of this moment (scan._clip) is the whole of it
            clip = f"/evidence/{c.name}/{Path(h['clip']).name}"
        out.append(m | {"score": round(m["score"], 3), "thumb": thumb, "clip": clip, "platform": p.get("source"),
                        "sentence": h["what"] if h else None,
                        # what is said, word for word: the first line that says it, when, and every such line
                        "quote": (spoken["quotes"][0]["text"] if spoken["quotes"] else spoken["what"][len(scan.SAID):].strip(" “”")) if spoken else None,
                        "quote_t": spoken["t0"] if spoken else None, "quotes": spoken["quotes"] if spoken else [],
                        "quote_translation": spoken["quotes"][0].get("translation") if spoken and spoken["quotes"] else None,
                        "lang": spoken["lang"] if spoken else None, "day": (p.get("posted_at") or "")[:10] or None,
                        "hit_id": h and h["id"], "verdict": h and h["verdict"], "status": h and h["status"],
                        "who": h["who"] if h else "unknown", "who_text": h["who_text"] if h else None,
                        "children": h["children"] if h else [],
                        "posted_at": p.get("posted_at"), "days_after": days, "timing": when, "source": p.get("source"),
                        "url": p.get("url"), "caption": p.get("text"), "sound": sounds.get(m["post_id"])})
    # Her window: the date of loss forward; with none, the last six months first
    recent = collect.window_start(None)  # the same six months collection and the report use
    later = (lambda m: m["timing"] != "after") if d.get("injury_date") else (lambda m: (m["posted_at"] or "")[:10] < recent)
    theirs = lambda m: scan.ABOUT in m["categories"]  # noqa: E731  their own words about the case come first, a day at a time
    # a reused sound people use for something physical or to talk about an injury or a claim lifts its moment a little
    lift = lambda m: SOUND_LIFT if m["sound"] and "yes" in (m["sound"]["physical"], m["sound"]["claim"]) else 0  # noqa: E731
    # the investigator's order (her answers, 2026-12-04): their own words about the case; then what they are seen doing since the
    # date of loss; then the posts kept for a clear face; then everything from before
    face = lambda m: m["categories"] == [scan.FACE]  # noqa: E731
    out.sort(key=lambda m: (not theirs(m), later(m) and not face(m), face(m),
                            -date.fromisoformat(m["day"]).toordinal() if theirs(m) and m["day"] else 0, -(m["score"] + lift(m))))
    # one row per description: moments that would borrow the same scan description (or, with none, the same post's caption)
    # are one moment, shown by its best frame, so the list never repeats a line under different pictures
    seen, kept = set(), []
    for m in out:
        key = ("hit", m["hit_id"]) if m["hit_id"] else ("post", m["post_id"]) if not m["quote"] else ("own", id(m))
        if key not in seen:
            seen.add(key)
            kept.append(m)
    out = kept
    counts = {"all": len(out), "activity": sum(any(k in scan.PHYSICAL for k in m["categories"]) for m in out)}
    days = {}
    for m in out:
        days.setdefault(m["day"], {"day": m["day"], "moments": 0, scan.ABOUT: 0})
        days[m["day"]]["moments"] += 1
        days[m["day"]][scan.ABOUT] += theirs(m)
    for m in out:
        for k in m["categories"]:
            if k != "activity":
                counts[k] = counts.get(k, 0) + 1
    counts["injury_talks"] = counts.get(scan.ABOUT, 0)  # its first name, kept for the screen that reads it
    return {"moments": out[:limit], "q": q, "counts": counts,
            "days": sorted(days.values(), key=lambda x: x["day"] or "", reverse=True), "indexed": {"rows": len(index), "media": len(index.done), "model": index.model},
            "injury_date": d.get("injury_date")}


def _limit(req: Request) -> int:
    try:
        return max(1, min(500, int(req.query_params.get("limit", 100))))
    except ValueError:
        raise HTTPException(400, "limit must be a number")


async def get_reel(req: Request):
    from ..search import threaded  # its own sqlite connection: a scan may be using the case's one in another thread
    return JSONResponse(await threaded(ranked, _case(req), None, _limit(req)))


async def get_search(req: Request):
    q = (req.query_params.get("q") or "").strip()
    if not q:
        raise HTTPException(400, "q is what to look for")
    from ..search import threaded
    return JSONResponse(await threaded(ranked, _case(req), q[:200], _limit(req)))


async def get_frame(req: Request):
    c = _case(req)
    try:
        media, t = int(req.query_params["media"]), max(0.0, float(req.query_params.get("t", 0)))
    except (KeyError, ValueError):
        raise HTTPException(400, "media is a media id and t a time in seconds")
    row = c.rows("select file, sha256 from media where id = ? and kind = 'video'", media)
    if not row:
        raise HTTPException(404, "no such video")
    shot = await asyncio.to_thread(reel.still, c.dir / row[0]["file"], t,
                                   c.dir / "frames" / f"{row[0]['sha256']}_{int(t * 10):06d}.jpg", 640)
    if not shot:
        raise HTTPException(404, "no frame at that time")
    return FileResponse(shot, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


ROUTES = [
    Route("/api/cases/{slug}/reel", get_reel),
    Route("/api/cases/{slug}/reel/search", get_search),
    Route("/api/cases/{slug}/reel/frame", get_frame),
]
