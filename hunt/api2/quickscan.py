"""Quick scan: drop a few profile links, say what to look for, and Hunt collects those accounts and reviews their
photos and videos. No people search: the links are the subject's because she says so.

    GET  /api/quickscan/options  → {look_for: [{key, label}]}: the built-in things to look for, for the screen's chips
    POST /api/quickscan {links: [profile url…], look_for: [a key from options, or any words…], label?, injury_date?}
         → 201 {slug, job, accounts: [url…], skipped: [link…]}
         Makes a case, records each link as a confirmed account, and starts one job: collect, then the footage scan.
         Anything typed ("jet ski", "carrying a child") is looked for by its words, beside the built-in ones.
         400 when no link is on a platform Hunt collects, or look_for is empty.
    Progress: GET /api/jobs/{job}/events, the usual events: stage (collecting, scanning, done), source (per account:
    found, saved/total), scan (checked/total/found), hit, log. The scan runs over what has been saved so far while
    the rest is still downloading, so the first moments show long before the collect ends; the reel
    (GET /api/cases/{slug}/reel) fills as it goes.
"""

import asyncio
import json
import re
import sqlite3
import time

import numpy as np

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import closer, collect, posts, reel, scan, vlm
from ..app import _body, _details, _new_job, confirm_url
from ..case import Case

COVERS_S = 10  # after posts are listed, how long the first pass waits for their covers (the collector says "covers saved")
EVERY_S = 0.5  # how often, while collecting, a look is taken for something new to review (models stay loaded, so a pass is cheap)


async def options(req: Request):
    return JSONResponse({"look_for": [{"key": k, "label": spec["label"]} for k, spec in scan.CATEGORIES.items()]})


def _links(raw) -> tuple[list[str], list[str]]:
    """(profile urls on a platform Hunt collects, the links that aren't): a bare "tiktok.com/@name" gets its https://."""
    if not isinstance(raw, list) or not all(isinstance(u, str) for u in raw) or len(raw) > 20:
        raise HTTPException(400, "links must be a list of at most 20 profile addresses")
    urls = [u if re.match(r"https?://", u, re.I) else f"https://{u}" for u in (u.strip() for u in raw) if u]
    urls = [re.sub(r"(tiktok\.com/)(?!@)([\w.]+)/?$", r"\1@\2", u, flags=re.I) for u in urls]  # tiktok.com/name lists nothing: profiles live at /@name
    good = list(dict.fromkeys(u for u in urls if collect.platform_of(u)))
    return good, [u for u in urls if u not in good]


async def start(req: Request):
    b = await _body(req)
    urls, skipped = _links(b.get("links"))
    if not urls:
        raise HTTPException(400, "no link is a profile on a platform Hunt collects (Instagram, TikTok, X, Facebook, YouTube, "
                                 "Threads, LinkedIn)")
    details = _details({k: b[k] for k in ("look_for", "injury_date") if k in b})
    look_for = [x.strip()[:100] for x in details.get("look_for") or [] if x.strip()][:20]
    if not look_for:
        raise HTTPException(400, "look_for needs at least one thing to look for")
    injury = details.get("injury_date") or None
    names = [u.rstrip("/").rsplit("/", 1)[-1] for u in urls]
    label = str(b.get("label") or "").strip()[:200] or "Quick review: " + ", ".join(names[:3]) + (" …" if len(names) > 3 else "")
    c = Case.create(label, "", kind="insurance", tool="person", look_for=look_for, **({"injury_date": injury} if injury else {}))
    c.db.execute("insert or replace into meta values ('quickscan', 'on')")
    for u in urls:
        confirm_url(c, u)
    c.audit("quick scan", {"accounts": urls, "look_for": look_for, "injury_date": injury})

    made = _new_job(req, c.name, "scan", lambda job: review(c, urls, job, look_for, "", injury))
    return JSONResponse({"slug": c.name, "job": json.loads(made.body)["job"], "accounts": urls, "skipped": skipped}, 201)


async def review(c, urls: list[str], job, look_for: list[str], limits: str, injury: str | None, **collecting_with):
    """Collect `urls` and review the footage as one job, as a pipeline: while the posts download, the picture model
    and the describer are loaded once and stay loaded, speech is transcribed as each video lands, and a review pass
    runs over whatever is new as soon as the last one ends; then one pass over everything, which frees the models.
    Also what "Get their posts" runs."""
    quiet = lambda e: e.get("type") != "stage" and job.emit(e)  # noqa: E731  a pass during collecting keeps that stage
    covers, listed = asyncio.Event(), None

    def from_collect(e):  # the collector says when an account's covers are all in: the moment to rank them
        if e.get("note") == "covers saved":
            covers.set()
        job.emit(e)
    collecting = asyncio.create_task(collect.run(c, urls, from_collect, injury=injury, **collecting_with))
    loading = asyncio.create_task(_load(job.emit))  # while the profile is still being listed
    collected = asyncio.Event()
    listening = asyncio.create_task(_listen(c, look_for, injury, quiet, collected))
    seen, early, embedder, first = (0, 0), True, None, True
    scan.REVIEWING.add(c.name)
    try:
        while not collecting.done():
            await asyncio.wait([collecting], timeout=EVERY_S)
            saved = _saved(c)
            if saved[1] and not saved[0] and not covers.is_set():  # posts listed, their covers still coming: one pass over the
                listed = listed or time.monotonic()               # whole set beats a pass of words now and the covers after it
                if time.monotonic() - listed < COVERS_S:
                    continue
            if early and saved != seen and not collecting.done():  # something new is listed or on disk: look at it now
                seen = saved
                try:
                    embedder = embedder or await loading
                    await scan.run(c, look_for, limits, injury, quiet, job.pause, clear_faces=False,  # faces once, at the end
                                   embedder=embedder, keep=True, speech=False,  # speech has its own track: pictures don't wait for it
                                   look=closer.FIRST if first else 0)  # the first look opens 3 videos: the next pass has the whole profile
                    first = False
                except Exception as e:  # e.g. no picture model here: the collecting goes on, the last pass reports it
                    early = False
                    job.emit({"type": "log", "message": f"The review of what is saved so far was skipped: {e}"})
        collected.set()
        results = collecting.result()
        if not _saved(c)[1]:  # a wrong link used to end in a few seconds, 0 posts and no word why
            job.emit({"type": "error", "message": empty(results)})
            return
        await job.pause.wait()
        # the last pass (comments, clear faces, anything left) beside the end of the listening: neither waits for the other
        await asyncio.gather(listening, scan.run(c, look_for, limits, injury, job.emit, job.pause, embedder=embedder, keep=True))
        if _undescribed(c) and await vlm.warm():  # the describer was down for a pass and answers now: one more, so she needn't rescan
            await scan.run(c, look_for, limits, injury, job.emit, job.pause, embedder=embedder, keep=True)
        job.emit({"type": "stage", "stage": "done"})
    finally:
        scan.REVIEWING.discard(c.name)
        collecting.cancel(), listening.cancel()
        await vlm.unload()  # the describer was kept loaded for the whole review: the card is free again
        if loading.done() and not loading.cancelled() and not loading.exception():
            loading.result().close()  # the picture model's memory goes back to the card
        loading.cancel()


def empty(results: list[dict]) -> str:
    """Why nothing came back, in plain words, for a review whose accounts listed no post at all."""
    tried = "; ".join(f"{r['url'].split('://')[-1]}: " + (r.get("error") or "; ".join(r.get("notes") or []) or "no posts")
                      for r in results)
    return ("No posts came back from " + ("this link" if len(results) == 1 else "these links") + ". Check that each one "
            "opens the right profile in a browser: the address may be wrong, or the account private, empty or blocking "
            "Hunt for now." + (f" What Hunt tried: {tried}" if tried else ""))[:900]


async def _load(emit):
    """The picture model, loaded once for the whole review, and the describer woken beside it."""
    await scan._card_free(emit)
    waking = asyncio.ensure_future(scan.wake(emit))
    try:
        return await asyncio.to_thread(_embedder)
    finally:
        waking.add_done_callback(lambda f: f.cancelled() or f.exception())  # its answer doesn't matter: it is loaded or it isn't


def _embedder():
    e = reel.Embedder()
    e.images(np.zeros((2, e.side, e.side, 3), np.uint8)), e.text(["ready"])  # a model's first call is slow: not the first real one
    return e


async def _listen(c, look_for, injury, emit, collected: asyncio.Event):
    """Speech on its own track: each video is transcribed and its words read as it lands (scan.words), beside the
    download and the picture review. Ends once the collecting has ended and every saved video has been heard."""
    if not vlm.WHISPER_HOST:
        return
    cats = scan.categories(scan.wanted(c, look_for))
    heard, slots, state = set(), asyncio.Semaphore(scan.SPEAKERS * await vlm.width("whisper")), {"unavailable": None, "waiting": set()}

    async def one(p, m):
        async with slots:
            await scan.words(c, p, m, cats, injury, emit, state)
    while True:
        last = collected.is_set()  # read before listing: what was saved up to the end is in this listing
        new = [(p, m) for p in _posts(c) for m in p["media"] if m["kind"] == "video" and m["id"] not in heard]
        heard |= {m["id"] for _, m in new}
        await asyncio.gather(*(one(p, m) for p, m in new), return_exceptions=True)
        if not new:
            if last:
                return
            await asyncio.sleep(0.5)


def _posts(c) -> list[dict]:
    try:
        return posts.list_posts(c)
    except sqlite3.OperationalError:  # nothing listed yet: the tables aren't there
        return []


def _undescribed(c) -> int:
    try:
        return c.rows("select count(*) as n from hits where what like '%not yet described'")[0]["n"]
    except sqlite3.OperationalError:
        return 0


def _saved(c) -> tuple[int, int]:
    """(media files on disk, posts listed): either one growing is something new to review."""
    try:
        return _media(c), c.rows("select count(*) as n from posts")[0]["n"]
    except sqlite3.OperationalError:
        return 0, 0


def _media(c) -> int:
    try:
        return c.rows("select count(*) as n from media")[0]["n"]
    except sqlite3.OperationalError:  # nothing listed yet: the tables aren't there
        return 0


ROUTES = [Route("/api/quickscan/options", options), Route("/api/quickscan", start, methods=["POST"])]
