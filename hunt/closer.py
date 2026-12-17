"""A closer look at posts Hunt holds only the cover of (hunt/collect.py saves no video and no full-size photo).

the investigator does not keep a video: she screenshots the frame that matters. So a video is fetched to a temporary folder by
the free route, its frames are read into a throwaway index, the scan plans and describes the moments worth a look
and keeps one frame for each hit, and the file is deleted. Nothing of the video stays in the case.

    order = closer.ranked(covers, jobs, said)                       the cover posts, the ones to open first at the top
    index, videos = await closer.read(case, order[:closer.LOOK], embedder, model, folder)
    ... scan.plan(case, index, videos, ...) → describe → hits ...
    closer.forget(videos)
"""

import asyncio
import re
import shutil
from pathlib import Path

import httpx
import numpy as np

from . import posts, public, reel
from .sources._api import UA

LOOK = 30  # posts opened first: full detail on the ones that rank highest
WAVE = 24  # ...then the rest, this many at a time, in the same order
AHEAD = 3  # batches downloading at once: each waits on its slowest video (2 left slots idle; 4 measured no better)
FIRST = 3  # the very first batch: the first moment shows sooner (2026-12-05)
FETCHERS = 9  # videos fetched and decoded at once: three per exit (public._lock) over the three exits
LISTEN = 30  # after the opened posts, this many more with their own sound are only listened to (their words, not their pictures)


def ranked(covers: list[tuple[dict, dict]], jobs: list[dict], said: set[int], trend: set[int] = frozenset(),
           voice: set[int] = frozenset()) -> list[tuple[dict, dict]]:
    """The (post, cover) pairs in the order to open them: a caption that says something looked for first; then a
    reused sound people use for something physical or to talk about an injury or a claim (`trend`, hunt/sound.py);
    then, turn about, the covers the picture search picked (in scan.plan's order: after the date of loss, then by
    score) and the posts with their own sound (`voice`: the person talking, which no cover shows); then the rest as
    given. A cover says little about what is in a video ."""
    picked = {mid: n for n, mid in enumerate(dict.fromkeys(j["media"]["id"] for j in jobs if j["media"]["kind"] == "cover"))}
    first = [pm for pm in covers if pm[0]["id"] in said] + [pm for pm in covers if pm[0]["id"] in trend and pm[0]["id"] not in said]
    left = [pm for pm in covers if pm[0]["id"] not in said and pm[0]["id"] not in trend]
    seen = sorted((pm for pm in left if pm[1]["id"] in picked), key=lambda pm: picked[pm[1]["id"]])
    heard = [pm for pm in left if pm[1]["id"] not in picked and pm[0]["id"] in voice]
    turns = [pm for pair in zip(seen, heard) for pm in pair] + seen[len(heard):] + heard[len(seen):]
    return first + turns + [pm for pm in left if pm[1]["id"] not in picked and pm[0]["id"] not in voice]


async def fetch(post: dict, folder: Path, audio: bool = False) -> Path | None:
    """The post's video as a file in `folder`, by the free route only: the direct link the listing gave while it
    still works, else yt-dlp on the post's page (never Apify): the smallest copy at 540p or under that has its sound
    (on 10 TikToks 39% of the bytes of the default; enough to see what happens and to hear it). None when neither
    gives a file. `audio`: the sound
    alone where the platform offers it apart (Instagram, YouTube), else the whole file (TikTok)."""
    folder.mkdir(parents=True, exist_ok=True)
    links = [u for k, u in (post.get("extra") or {}).get("media_urls") or [] if k == "video" and u]
    for link in (u for u in links if not public.handles(u)):
        out, size = folder / "video.mp4", 0
        try:  # straight from the platform's file server, like the collector: never through HUNT_PROXY
            async with httpx.AsyncClient(timeout=60, follow_redirects=True, headers={"User-Agent": UA}) as client:
                async with client.stream("GET", link) as r:
                    r.raise_for_status()
                    with out.open("wb") as f:
                        async for chunk in r.aiter_bytes(1 << 16):
                            size += len(chunk)
                            if size > public.MAX_VIDEO_BYTES:
                                raise ValueError("bigger than one video may be")
                            f.write(chunk)
            if size:
                return out
        except (httpx.HTTPError, OSError, ValueError):
            out.unlink(missing_ok=True)  # an expired link: the post's page still works
    page = next((u for u in [*links, post.get("url") or ""] if public.handles(u)), None)
    if not page:
        return None
    await _ytdl(page, folder, audio)
    files = sorted((f for f in folder.iterdir() if f.suffix not in (".part", ".ytdl")), key=lambda f: f.stat().st_size, reverse=True)
    return files[0] if files else None


def _download(page: str, folder: Path, audio: bool, proxy: str | None, gap: float = public.SLEEP, best: bool = False) -> str:
    """yt-dlp in this process (in a worker thread), the same options as public._ytdlp's command line: no Python
    started per video (seconds each on Windows: 193 TikToks spent most of their download time starting yt-dlp).
    "" when it worked, else what yt-dlp said."""
    import yt_dlp
    opts = {"format": "ba/b" if audio else "b", **({} if best else {"format_sort": ["res:540", "+size"]}),  # best: evidence, full size
            "max_filesize": public.MAX_VIDEO_BYTES,
            "noplaylist": True, "outtmpl": f"{folder}/%(id)s.%(ext)s", "quiet": True, "no_warnings": True, "noprogress": True,
            "retries": 1, "fragment_retries": 1, "extractor_retries": 1, "sleep_interval_requests": gap,
            "socket_timeout": 30, "http_headers": {"User-Agent": UA}, "cachedir": False}
    if proxy:
        opts["proxy"] = proxy
    if not audio:  # YouTube offers some videos only as separate picture and sound (2026-12-17): merged into one mp4
        from .reel import ffmpeg
        opts |= {"format": "b/bv*+ba", "merge_output_format": "mp4", "ffmpeg_location": ffmpeg()}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:  # one per download: cheap once the module is loaded, and never shared by two threads
            ydl.download([page])
        return ""
    except Exception as e:  # noqa: BLE001  yt-dlp's DownloadError and anything under it: its words decide what comes next
        return str(e) or type(e).__name__


# Video downloads per exit at once (their own slots, apart from listings), and the exits that carry no video bytes:
# vps1's tunnel dropped every 20 s under a scan's downloads (exits.log, 3 of 10 runs, 2026-12-05), and the lead
# moved its share to the direct line and vps2, 4 each.
VIDEO_SLOTS, NO_BULK = 4, {"vps1"}
_SLOTS: dict[str, asyncio.Semaphore] = {}


def _slots(exit_name: str | None) -> asyncio.Semaphore:
    return _SLOTS.setdefault(exit_name or "", asyncio.Semaphore(VIDEO_SLOTS))


async def _ytdl(page: str, folder: Path, audio: bool, best: bool = False, said: list | None = None) -> bool:
    """The page's video through the exits, as public._run does for the command line: the exit free soonest for the
    platform (exits.take: its budget, never homebox outside the live service's Instagram), VIDEO_SLOTS at a time per
    exit and never through NO_BULK; a block rests that exit for the platform, a dead proxy rests it everywhere, and
    the download goes out the next exit."""
    from . import exits
    platform, tried = public.site(page) or "youtube", set()
    for _ in exits.exits():
        # an exit with a free slot first: the pace alone sent 100 of 194 TikToks to the direct line's 3 slots while the
        # faster vps2 did 45 (2026-12-05); when every exit is full, wait on the one the pace picks
        full = {x.n for x in exits.exits() if _slots(x.name).locked()} - tried
        tried |= {x.n for x in exits.exits() if x.name in NO_BULK}  # video bytes never go out these
        try:
            e = exits.take(platform, tried | full)
        except exits.Blocked:
            try:
                e = exits.take(platform, tried)
            except exits.Blocked:  # Paused too: switched off, or every exit is resting
                return False
        async with _slots(e.name):
            got = await asyncio.to_thread(_download, page, folder, audio, e.proxy, e.gap(platform), best)  # the budget's pace
        if said is not None:
            said.append(got)
        said_ = got
        if not said_:
            return True
        if re.search(r"proxy|socks|unable to connect|connection refused", said_, re.I):
            e.dead()
        elif re.search(r"timed out", said_, re.I):
            pass  # slow from this exit (a 30 s read timeout, 2026-12-05): the next exit, without resting this one
        elif public._wall(said_) in ("rate limit", "IP block", "CAPTCHA"):
            e.rest(platform)
        else:
            return False  # a private or removed video: another exit won't change that
        tried.add(e.n)
    return False


async def read(case, picks: list[tuple[dict, dict]], embedder, model: str, folder: Path, fetcher=None):
    """Fetch these posts' videos, FETCHERS at a time, and read each one's frames as soon as it lands:
    (a throwaway index of the frames, [(post, the video as a media dict under its cover's id)]). A post whose
    video can't be had is left out; the caller falls back on its cover."""
    slots = asyncio.Semaphore(FETCHERS)

    def frames(file):
        seconds = posts.duration(file)
        return seconds, reel.frames(file, seconds, embedder.side)

    async def one(p, m):
        async with slots:
            try:
                file = await (fetcher or fetch)(p, folder / str(m["id"]))
                seconds, shots = await asyncio.to_thread(frames, file) if file else (None, [])
            except Exception:  # noqa: BLE001  a wall, a dead link, a file ffmpeg can't read: this post keeps its cover
                return None
            return (p, m | {"kind": "video", "file": str(file), "duration": seconds}, shots) if shots else None
    got = [g for g in await asyncio.gather(*(one(p, m) for p, m in picks)) if g]
    index = reel.Index(case, model, keep=False)
    flat = [a for _, _, shots in got for _, a in shots]
    emb = await asyncio.to_thread(embedder.images, np.stack(flat)) if flat else np.zeros((0, 1), np.float32)
    at = 0
    for p, m, shots in got:
        index.add(emb[at:at + len(shots)], m["id"], p["id"], [t for t, _ in shots], reel.FRAME)
        index.done.add(m["id"])
        at += len(shots)
    return index, [(p, m) for p, m, _ in got]


def forget(videos: list[tuple[dict, dict]]) -> None:
    """Delete the fetched files: the frames the hits kept are all that stays."""
    for _, m in videos:
        shutil.rmtree(Path(m["file"]).parent, ignore_errors=True)
