"""Get their media: drop profile links or @handles, pick the date Hunt starts from, and every photo and video posted
since then comes back as a dated still to tick; the ticked ones become the court-style document (the Download report).

    POST /api/pull {links: [profile url…], since: "YYYY-MM-DD"}
         → 201 {slug, job, accounts: [url…], skipped: [link…]}
         Makes a case, records each link as a chosen account kept whole from `since`, and starts one job: collect
         (inside the exits' per-site budget, Instagram through igfree's never-wait path), no footage review.
         400 when no link is on a platform Hunt collects, or `since` is not a date.
    GET  /api/cases/{slug}/stills → {since, stills: [{post_id, item, kind, file, posted_at, platform, handle, url, of}]}: one
         per photo or video since the start date, newest first; a carousel gives one per item (item 0 is the cover).
         file: the still under evidence/ (a photo, or a video's cover frame), null for a later video in a carousel.
    GET  /api/cases/{slug}/picked → {posts: [[post id, item]…] | null, since}
    POST /api/cases/{slug}/picked {posts: [[post id, item]…]} → {posts}: what she ticked; the report keeps exactly those
         (report._keep_all), each its own exhibit. The document is the usual Download job: POST /api/cases/{slug}/download.
Progress: GET /api/jobs/{job}/events (stage collecting/done, source per account).
"""

import asyncio
import json
import os
import re
import subprocess
from pathlib import Path
from datetime import date

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .. import collect, exhibit, posts, reel, report
from ..app import _body, _case, _new_job, confirm_url
from ..case import Case
from .quickscan import _links


PICS_TRIED: set[str] = set()  # cases this process has already tried to fetch profile pictures for


async def profile_pics(c, urls: list[str]) -> None:
    """Each pulled account's profile picture, kept with the case (avatars table) and named in meta pull_avatars
    {profile url: evidence file}, for History's cards. One logged-out
    profile read per account (followup.read_profile); an account that can't be read just has no picture."""
    import io
    import os
    import httpx
    from PIL import Image
    from .. import photo
    from ..followup import read_profile
    from ..search import UA, avatar_url
    if os.environ.get("HUNT_OFFLINE"):
        return
    got = json.loads(c.meta("pull_avatars") or "{}")
    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={"User-Agent": UA}, proxy=os.environ.get("HUNT_PROXY")) as http:
        async def one(u):
            try:
                img = avatar_url(await hedged(lambda: read_profile(http, {"url": u}, c), lambda a: bool(avatar_url(a or {}))) or {})
                if not img:
                    return
                r = await http.get(img)
                r.raise_for_status()
                with Image.open(io.BytesIO(r.content)) as im:
                    c.add_avatar(img, r.content, photo.dhash(im))
                got[u] = Path(c.rows("select evidence from avatars where url = ?", img)[0]["evidence"]).name
                c.db.execute("insert or replace into meta values ('pull_avatars', ?)", (json.dumps(got),))
                c.db.commit()  # each picture shows as it arrives, not after the last account's
            except Exception:  # blocked, gone or not an image: that account shows no picture
                return
        await asyncio.gather(*(one(u) for u in urls if u not in got))  # every account at once
    c.db.execute("insert or replace into meta values ('pull_avatars', ?)", (json.dumps(got),))
    c.db.commit()


HEDGE_S = 1.0  # a profile read TikTok hasn't answered by then gets a second one out another exit (1.4–3.1 s measured, 12-05)


async def hedged(make, good=bool, after: float = HEDGE_S):
    """The first good answer of `make()`, a second try started `after` seconds in if the first is still out (the exits
    send it out another line): the profile picture in about 2 s however slow TikTok's first answer is. None if neither."""
    tasks = [asyncio.ensure_future(make())]
    try:
        done, _ = await asyncio.wait(tasks, timeout=after)
        if done and (r := _ok(tasks[0], good)) is not None:
            return r
        if not done:
            tasks.append(asyncio.ensure_future(make()))
        pending = {t for t in tasks if not t.done()}
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if (r := _ok(t, good)) is not None:
                    return r
        return None
    finally:
        for t in tasks:
            t.cancel()


def _ok(t, good):
    try:
        r = t.result()
    except Exception:  # noqa: BLE001  that try failed: the other may not
        return None
    return r if good(r) else None


def pics(c) -> list[str]:
    """The pulled accounts' profile pictures as URLs; the first time a case without any is listed, they're fetched in the
    background (pulls made before this existed)."""
    got = c.meta("pull_avatars")
    if got is None and c.name not in PICS_TRIED:
        PICS_TRIED.add(c.name)
        urls = [u for u, d in c.decisions().items() if u and d["decision"] == "him"]
        asyncio.get_event_loop().create_task(profile_pics(Case.open(c.name), urls))
    return [f"/evidence/{c.name}/{name}" for name in json.loads(got or "{}").values()]


def _since(raw) -> str:
    try:
        return date.fromisoformat(str(raw)[:10]).isoformat()
    except ValueError:
        raise HTTPException(400, "since must be a date like 2026-03-02") from None


async def start(req: Request):
    b = await _body(req)
    urls, skipped = _links(b.get("links"))
    if not urls:
        raise HTTPException(400, "no link is a profile on a platform Hunt collects (Instagram, TikTok, X, Facebook, YouTube, "
                                 "Threads, LinkedIn)")
    since = _since(b.get("since"))
    names = [u.rstrip("/").rsplit("/", 1)[-1] for u in urls]
    # the label is what the report calls the person until she names them: their handles, nothing else
    c = Case.create(", ".join(f"@{n.lstrip('@')}" for n in names[:3]) + (" …" if len(names) > 3 else ""), "", kind="insurance", tool="person")
    c.db.execute("insert or replace into meta values ('media_since', ?)", (since,))
    c.db.commit()
    for u in urls:
        confirm_url(c, u)
        report.set_keep_account(c, u, True, since)  # her start date: the document keeps from here
    c.audit("media pull", {"accounts": urls, "since": since})
    made = _pull(req, c, urls, since)
    return JSONResponse({"slug": c.name, "job": json.loads(made.body)["job"], "accounts": urls, "skipped": skipped}, 201)


def _pull(req, c, urls, since):
    async def work(job):
        # injury = the start of the read's window (collect.window_start); media: every photo and video saved, so a video
        # tile plays and she can pick its frame
        pics_first = asyncio.create_task(profile_pics(Case.open(c.name), urls))  # beside the read, on its own handle: the screen shows who is being pulled from the first moment
        # the profile's front page first, as it opens, beside the read; offline checks never reach a live page
        fronts = asyncio.create_task(exhibit.profile_fronts(Case.open(c.name), emit=job.emit)) if not os.environ.get("HUNT_OFFLINE") else None
        await collect.run(c, urls, job.emit, injury=since, media=True)
        await asyncio.gather(pics_first, *([fronts] if fronts else []), return_exceptions=True)
        exhibit.start_preshoot(c)  # each post's real screenshot, shot now in the background so the document is quick
        job.emit({"type": "stage", "stage": "done"})
    return _new_job(req, c.name, "collect", work)


async def again(req: Request):
    """POST /api/cases/{slug}/repull: History's "Run again" on a MediaPuller case. The same accounts are read again from
    the same start date; what is already saved stays, new posts join it. → {job}"""
    c = _case(req)
    since = c.meta("media_since")
    if not since:
        raise HTTPException(400, "this case isn't a MediaPuller one")
    urls = [u for u, d in c.decisions().items() if u and d["decision"] == "him"]
    c.audit("media pull again", {"accounts": urls, "since": since})
    return _pull(req, c, urls, since)


def stills(c) -> list[dict]:
    """One still per photo or video posted since the case's start date (see the module notes), newest first."""
    since = c.meta("media_since") or ""
    files = {(r["post_id"], r["source_url"]): r["file"] for r in c.rows("select post_id, source_url, file from media")} \
        if c.rows("select 1 from sqlite_master where name = 'media'") else {}
    out = []
    for p in posts.list_posts(c):
        x = p.get("extra") or {}
        if (p.get("posted_at") or "")[:10] < since or x.get("last_before_start"):  # the one post kept from before her date is never a still to tick
            continue
        urls = [(k, u) for k, u in x.get("media_urls") or []] or [("video" if re.search(r"/(video|reel|reels|shorts)/", p["url"] or "")
                                                                   else "image", None)]
        acct = (p.get("account_url") or "").rstrip("/")
        for i, (k, u) in enumerate(urls):
            own = files.get((p["id"], u))  # the saved photo or video itself
            out.append({"post_id": p["id"], "item": i, "of": len(urls), "kind": "video" if k == "video" else "photo",
                        "file": (x.get("thumbnail") if i == 0 else None) or (own if k == "image" else None),
                        "video": own if k == "video" else None, "frame": frames(c).get(f"{p['id']}:{i}"),
                        "posted_at": p.get("posted_at"), "platform": p.get("source"), "url": p.get("url"),
                        "handle": x.get("handle") or acct.rsplit("/", 1)[-1].lstrip("@")})
    return out


def last_before(c) -> dict:
    """{account url: date} for each account whose only saved posts are from before her start date (collect keeps that
    one newest post, flagged last_before_start): "the last update was on <date>, prior to the date of loss"."""
    since, by = c.meta("media_since") or "", {}
    for p in posts.list_posts(c):
        if p.get("account_url") and p.get("posted_at"):
            by.setdefault(report.norm_url(p["account_url"]), []).append(
                (p["posted_at"][:10], bool((p.get("extra") or {}).get("last_before_start")) or p["posted_at"][:10] < since))
    return {k: max(d for d, _ in v) for k, v in by.items() if all(old for _, old in v)}


def frames(c) -> dict:
    """The frame she chose for each video item: {"<post id>:<item>": seconds into the video}."""
    return json.loads(c.meta("picked_frames") or "{}")


async def frame(req: Request):
    """POST {post_id, item, t}: the frame of that video the document shows (its time in seconds); t null goes back to the cover."""
    c, b = _case(req), await _body(req)
    pid, item, t = b.get("post_id"), b.get("item"), b.get("t")
    one = next((s_ for s_ in stills(c) if s_["post_id"] == pid and s_["item"] == item), None)
    if not one or not one["video"]:
        raise HTTPException(404, "no saved video for that item")
    if t is not None and (not isinstance(t, (int, float)) or not 0 <= t <= 6 * 3600):
        raise HTTPException(400, "t must be the seconds into the video")
    got = frames(c)
    got.pop(f"{pid}:{item}", None) if t is None else got.__setitem__(f"{pid}:{item}", round(float(t), 2))
    c.db.execute("insert or replace into meta values ('picked_frames', ?)", (json.dumps(got),))
    c.db.commit()
    c.audit("frame picked", {"post": pid, "item": item, "t": t})
    return JSONResponse({"post_id": pid, "item": item, "t": got.get(f"{pid}:{item}")})


async def get_stills(req: Request):
    c = _case(req)
    out = stills(c)
    for s_ in out:  # what the page plays: the H.264 copy below, never the platform's own file (TikTok's is HEVC)
        s_["clip"] = f"/api/cases/{c.name}/preview?post={s_['post_id']}&item={s_['item']}" if s_["video"] else None
    got = json.loads(c.meta("pull_avatars") or "{}")
    old = last_before(c)  # nothing since her date: the screen says when the last update was
    accounts = [{"url": u, "handle": u.rstrip("/").rsplit("/", 1)[-1].lstrip("@"), "pic": f"/evidence/{c.name}/{got[u]}" if u in got else None,
                 "last_before": old.get(report.norm_url(u))}
                for u, d in c.decisions().items() if u and d["decision"] == "him"]  # who is being pulled: known before the first post is saved
    return JSONResponse({"since": c.meta("media_since"), "stills": out, "accounts": accounts})


PREVIEWS = asyncio.Semaphore(2)  # copies made at once: the CPU stays free for everything else


def _preview(src: Path, out: Path) -> Path | None:
    """The whole video as a small silent H.264 MP4 (540 px on its short side) that any browser plays; the same seconds
    as the original, so a frame chosen on it is taken from the original at that time (exhibit._picture)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    fit = f"scale='if(gt(iw,ih),-2,min({reel.CLIP_SIDE},iw))':'if(gt(iw,ih),min({reel.CLIP_SIDE},ih),-2)'"
    part = out.with_suffix(".part.mp4")
    subprocess.run([reel.ffmpeg(), "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-an", "-vf", fit, "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(part)],
                   capture_output=True, timeout=600)
    if part.exists() and part.stat().st_size:
        part.replace(out)
    return out if out.exists() else None


async def preview(req: Request):
    c = _case(req)
    try:
        pid, item = int(req.query_params.get("post", "")), int(req.query_params.get("item", ""))
    except ValueError:
        raise HTTPException(400, "post and item must be numbers") from None
    one = next((s_ for s_ in stills(c) if s_["post_id"] == pid and s_["item"] == item and s_["video"]), None)
    src = report._evidence_path(c, one["video"]) if one else None
    if not src or not src.is_file():
        raise HTTPException(404, "no saved video for that item")
    out = c.dir / "previews" / f"{src.stem}.mp4"
    if not out.is_file():
        async with PREVIEWS:
            if not out.is_file() and not await asyncio.to_thread(_preview, src, out):
                raise HTTPException(500, "the video couldn't be turned into a preview")
    return FileResponse(out, media_type="video/mp4")


async def picked(req: Request):
    c = _case(req)
    if req.method == "POST":
        got = (await _body(req)).get("posts")
        if not isinstance(got, list) or len(got) > 5000 or not all(
                isinstance(t, list) and len(t) == 2 and all(isinstance(v, int) for v in t) for t in got):
            raise HTTPException(400, "posts must be a list of [post id, item] pairs")
        by = {(s_["post_id"], s_["item"]): s_ for s_ in stills(c)}
        pick = [{"post_id": pid, "item": i, "file": by[pid, i]["file"], "kind": by[pid, i]["kind"], "video": by[pid, i]["video"]}
                for pid, i in sorted({tuple(t) for t in got}) if (pid, i) in by]
        c.db.execute("insert or replace into meta values ('picked_posts', ?)", (json.dumps(pick),))
        c.db.commit()
        c.audit("posts picked", {"count": len(pick)})
    raw = c.meta("picked_posts")
    pick = json.loads(raw) if raw else None
    return JSONResponse({"posts": [[t["post_id"], t["item"]] if isinstance(t, dict) else [t, 0] for t in pick] if pick is not None
                         else None, "since": c.meta("media_since")})


async def investigate(req: Request):
    """POST /api/cases/{slug}/investigate: a MediaPuller case goes to the AI Investigator. It stops being a MediaPuller
    case (scan.run skips those) and the usual "Get their posts" job runs: what's missing is fetched, then the review.
    → {job} like POST /api/cases/{slug}/collect."""
    from . import collect as get
    c = _case(req)
    c.db.execute("delete from meta where key = 'media_since'")
    c.db.execute("insert or replace into meta values ('quickscan', 'on')")
    c.db.commit()
    c.audit("sent to the AI Investigator", {})
    return await get.start(req)


ROUTES = [Route("/api/pull", start, methods=["POST"]), Route("/api/cases/{slug}/repull", again, methods=["POST"]), Route("/api/cases/{slug}/investigate", investigate, methods=["POST"]), Route("/api/cases/{slug}/picked", picked, methods=["GET", "POST"]),
          Route("/api/cases/{slug}/stills", get_stills), Route("/api/cases/{slug}/frame", frame, methods=["POST"]),
          Route("/api/cases/{slug}/preview", preview)]
