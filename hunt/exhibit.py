"""One screenshot per post exhibit, the way the investigator makes them : the whole picture (or the
frame footage chose from a video), the username, the caption, the full date with the year, and only the comments that
matter. the owner, 2026-12-04: she needs this screenshot, not the original file.

The live post page is not reliable logged out (TikTok shows "Something went wrong" where the videos go, Instagram and
Facebook put up sign-in walls, and a page shot is the viewport only), so the exhibit is composed from what Hunt saved: the
media file, the post's fields from collect (handle, caption, true date, comments) and footage's frame time `t0`. Every
card says it was composed by Hunt and links the original post, so nobody takes it for a capture of the live page.

Each card is printed by the same headless Chromium as the PDF, saved under cases/<slug>/evidence/<sha256>.png like any
evidence file, and becomes that exhibit's file: the exhibit index hashes it, the download puts it in Exhibits/.
Made once per exhibit content (meta 'exhibit_cards' maps its content key to the file), so a re-export reuses it.

Run on its own: python -m hunt.exhibit selftest
"""

import asyncio
import base64
import hashlib
import html
import json
import os
import re
import tempfile
from pathlib import Path

WIDTH = 900  # px: readable on a page and at full size
TABS = 4  # cards rendered at once in the one local browser (nothing leaves the machine)


def _picture(case, x: dict) -> tuple[bytes, str] | None:
    """The exhibit's picture: the photo, or the still footage kept (its file, when the video itself is gone), or a frame of
    a video still held (at footage's frame_t, passed as t0); children's faces
    hidden when the report setting says so (report._hide_children). None when there's no picture."""
    from . import reel, report
    path = report._evidence_path(case, x.get("file"))
    if not path or not path.is_file():
        return None
    if path.suffix.lower() in report.VIDEO:
        with tempfile.TemporaryDirectory() as tmp:
            t = x.get("t0") if isinstance(x.get("t0"), (int, float)) else 1.0
            out = reel.still(path, float(t), Path(tmp) / "frame.jpg", 1280)
            if not out or not Path(out).is_file():
                return None
            data, mime = Path(out).read_bytes(), "image/jpeg"
    else:
        data = path.read_bytes()
        mime = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    if x.get("blurred") or x.get("children"):
        data, mime = report._hide_children(data, x.get("children"), bool(x.get("blurred") and not x.get("children"))) or (data, mime)
    return data, mime


def card_html(x: dict, tz: str, picture: tuple[bytes, str] | None, composed_on: str) -> str:
    """The card: platform and @username, the picture full width, the caption, the full posted date with the year (and the
    time in the investigator's zone when the post has one), the comments that matter, then where the original is."""
    from . import report
    e = html.escape
    who = f"@{str(x['username']).lstrip('@')}" if x.get("username") else "username not saved"
    when = x.get("posted_at")
    posted = (_clock(when, tz) if len(str(when)) > 10 else report._long(when)) if when else "Date not shown on the post"
    img = (f'<img src="data:{picture[1]};base64,{base64.b64encode(picture[0]).decode()}">' if picture else "")
    frame = f'<div class=frame>Frame at {int(x["t0"]) // 60}:{int(x["t0"]) % 60:02d} of the video</div>' \
        if picture and isinstance(x.get("t0"), (int, float)) and "video" in (x.get("kind") or "") else ""
    comments = "".join(f"<li>{e(c)}</li>" for c in x.get("comments") or [])
    return (f"<!doctype html><meta charset=utf-8><style>{CSS}</style><body><div class=card>"
            f"<div class=head><span class=user>{e(who)}</span><span class=site>{e(x.get('platform') or '')}</span></div>"
            f"{img}{frame}"
            + (f"<p class=cap>{e(x['caption'])}</p>" if x.get("caption") else "")
            + f"<p class=date>Posted {e(posted)}</p>"
            + (f"<ul class=comments>{comments}</ul>" if comments else "")
            + f"<p class=foot>No screenshot of the post's own page was possible"
              + (f" ({e(x['why_card'])})" if x.get("why_card") else "") + ". Exhibit composed on "
              f"{e(composed_on)} from the post as saved"
            + (f" (date {e(x['date_how'])})" if x.get("date_how") else "") + f". Original: {e(x.get('url') or 'not saved')}</p>"
            "</div></body>")


def _clock(ts: str, tz: str) -> str:
    """'March 3, 2026 at 4:12 PM EST': date and time both in the investigator's zone (a post at 02:00 UTC on the 16th
    was posted on the 15th in Florida)."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo
    t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    t = (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(ZoneInfo(tz))
    return f"{t:%B} {t.day}, {t.year} at " + f"{t:%I:%M %p}".lstrip("0") + f" {t.tzname()}"


CSS = """
body{margin:0;background:#fff;font:15px/1.4 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;color:#111}
.card{width:%dpx;border:1px solid #dbdbdb}
.head{display:flex;justify-content:space-between;align-items:center;padding:12px 16px;border-bottom:1px solid #efefef}
.user{font-weight:700;font-size:16px}.site{color:#555;font-size:14px}
img{display:block;width:100%%;height:auto}
.frame{font-size:12px;color:#555;padding:4px 16px;background:#f5f5f5}
.cap{margin:12px 16px 4px;white-space:pre-wrap}.date{margin:4px 16px 10px;font-weight:600}
.comments{margin:0 16px 10px;padding:8px 0 0 18px;border-top:1px solid #efefef;font-size:14px}
.foot{margin:0;padding:8px 16px;border-top:1px solid #efefef;font-size:11px;color:#666;word-break:break-all}
""" % WIDTH


async def _shoot(pages: list[str]) -> list[bytes]:
    """Each card as a PNG, one browser for all; nothing leaves the machine."""
    from . import postshot
    if not postshot.can_spawn():  # a selector loop on Windows can't start the browser: its own thread and loop
        return await postshot.own_loop(_shoot, pages)
    from playwright.async_api import async_playwright
    from .report import _browser
    async with async_playwright() as p:
        browser = await _browser(p)
        try:
            out: list = [None] * len(pages)
            queue = iter(range(len(pages)))

            async def tab():  # TABS tabs take turns at the cards: 150 cards 13 s → about a third of that
                page = await browser.new_page(viewport={"width": WIDTH, "height": 600}, device_scale_factor=1)
                await page.route("**/*", lambda route: route.abort())
                for i in queue:
                    await page.set_content(pages[i], wait_until="load")
                    out[i] = await page.locator(".card").screenshot(type="png")
            await asyncio.gather(*(tab() for _ in range(min(TABS, len(pages)))))
            return out
        finally:
            await browser.close()


async def make(case, rep: dict, emit=lambda e: None) -> int:
    """Give every post exhibit in a composed report (report.compose) its screenshot: first a real one of the post's own
    page, cropped as a person would (hunt/postshot.py); only when none is possible the labelled card, which says so.
    Each E-… exhibit's file becomes that screenshot, its sha256 the screenshot's, the original media kept as
    'media_file'. Account captures stay as they are (page screenshots already). How many were made new.
    Screenshots run in one lane per site (TikTok, Facebook, Instagram, web pages… side by side), each lane one at a time
    and paced by the exits' shared per-site budget; `emit` gets "34 of 120 screenshots" as they land."""
    from . import report
    tz = rep["header"]["timezone"]
    cards = json.loads(case.meta("exhibit_cards") or "{}")
    todo, made, jobs = [], 0, []  # jobs: (x, key, lane) still to shoot, in exhibit order

    def keep():  # after each real capture: a stopped or failed export keeps what it shot (PC proof: 73 lost at 30 min)
        case.db.execute("insert or replace into meta values ('exhibit_cards', ?)", (json.dumps(cards),))
        case.db.commit()

    for x in rep["exhibits"]:
        if str(x["id"]).startswith("W-") and not x.get("file") and x.get("url") and not os.environ.get("HUNT_OFFLINE"):
            key = "web:" + hashlib.sha256(x["url"].encode()).hexdigest()[:20]  # an Internet Mining page: its top, once
            if (have := cards.get(key)) and (case.dir / "evidence" / have["file"]).is_file():
                _use(x, have["file"], case)
                x["capture"] = have["capture"]
            else:
                jobs.append((x, key, "web"))
            continue
        if not str(x["id"]).startswith("E-"):
            continue
        fields = {k: x.get(k) for k in ("file", "username", "caption", "comments", "posted_at", "url", "platform", "t0",
                                        "blurred", "children", "kind", "date_how", "item", "frame")}
        key = hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()[:24]
        have = cards.get(key)
        if have and (case.dir / "evidence" / have["file"] if isinstance(have, dict) else case.dir / "evidence" / have).is_file():
            have = have if isinstance(have, dict) else {"file": have}
            if "post's page" in (have.get("capture") or "") and _black(case, have["file"], have.get("media")):
                have = None  # a shot taken before the picture loaded: shot again (or the card)
        if have:
            _use(x, have["file"], case)
            x.update(capture=have.get("capture"), date_shown=have.get("date_shown"), flags=have.get("flags") or [], tip_file=have.get("tip_file"), date_tip=have.get("date_tip"),
                     posted_line=have.get("posted_line"), posted_source=have.get("posted_source"))
            continue
        jobs.append((x, key, PLATFORM.get(str(x.get("platform") or "").lower()) or "other"))

    shots, total, done = {}, sum(lane != "other" for *_, lane in jobs), [0]

    async def lane(name: str, mine: list):
        room = asyncio.Semaphore(WIDE.get(name, AT_ONCE))
        await asyncio.gather(*(one(name, x, key, room) for x, key in mine))

    async def one(name: str, x: dict, key: str, room):
        async with room:
            if name == "web":
                from . import postshot
                try:
                    got = await postshot.shoot(x["url"], "web")
                except Exception as e:  # noqa: BLE001  no picture for this entry, never a failed export
                    got = {"why": type(e).__name__}
            else:
                got = _preshot(case, x) or await _real(x)  # shot ahead when the pull finished: no wait at export
            shots[key] = got
            if name == "web" and got and got.get("png"):  # kept at once: a stopped export keeps what it shot
                cards[key] = {"file": _save(case, got["png"]), "capture": f"screenshot of the web page, {got['how']}"}
                keep()
            if name != "other":
                done[0] += 1
                emit({"type": "stage", "stage": "exhibits", "text": f"{done[0]} of {total} screenshots"})

    by_lane: dict[str, list] = {}
    for x, key, name in jobs:
        by_lane.setdefault(name, []).append((x, key))
    if total:
        emit({"type": "stage", "stage": "exhibits", "text": f"0 of {total} screenshots"})
    await asyncio.gather(*(lane(n, m) for n, m in by_lane.items()))

    # every picture's own data in one ExifTool run, not one per exhibit (150 posts: 9.8 s → one call)
    tags = await asyncio.to_thread(_tags, case, [x for x, _, name in jobs if name != "web"])
    for x, key, name in jobs:  # results in exhibit order, so numbering and the saved map never depend on which lane won
        if name == "web":
            if (shots.get(key) or {}).get("png"):  # saved in its lane; no picture: the entry stays without one
                _use(x, cards[key]["file"], case)
                x["capture"] = cards[key]["capture"]
                made += 1
            continue
        real = shots.get(key)
        why = (real or {}).get("why")
        real = real if real and real.get("png") else None
        x["flags"] = flags(case, x, tags)
        if real and real.get("unavailable"):  # the post itself shows only an unavailable or deleted item: said, not hidden
            x["flags"].append(f"The post's shared item shows \u201c{real['unavailable']}\u201d on the platform.")
        if line := posted_line(x, tz, real):
            x["posted_line"], x["posted_source"] = line
        if real:
            if x.get("posted_line") and not shows_year(real):  # the page hid the year: the full date goes in the picture, under the capture
                real = {**real, "png": await asyncio.to_thread(date_bar, real["png"], x["posted_line"])}
            cards[key] = {"file": _save(case, real["png"]), "capture": f"screenshot of the post's page, {real['how']}", "media": real.get("media"),
                          "tip_file": f"evidence/{_save(case, real['tip_png'])}" if real.get("tip_png") else None,
                          "date_tip": real.get("date_tip"),
                          "date_shown": real.get("date_shown"), "flags": x["flags"], "posted_line": x.get("posted_line"),
                          "posted_source": x.get("posted_source")}
            keep()
            _use(x, cards[key]["file"], case)
            x.update(capture=cards[key]["capture"], date_shown=cards[key]["date_shown"], tip_file=cards[key]["tip_file"],
                     date_tip=cards[key]["date_tip"])
            made += 1
            continue
        x["why_card"] = why or ("the post was not opened online for this capture" if os.environ.get("HUNT_OFFLINE") else "no link to the post was saved")
        todo.append((x, key, card_html(x, tz, await asyncio.to_thread(_picture, case, x), report._long(report.now()))))
    for (x, key, _), png in zip(todo, await _shoot([d for _, _, d in todo]) if todo else []):
        cards[key] = {"file": _save(case, png), "capture": f"composed from the saved post (no real screenshot: {x['why_card']})",
                      "flags": x["flags"], "posted_line": x.get("posted_line"), "posted_source": x.get("posted_source")}
        _use(x, cards[key]["file"], case)
        x["capture"] = cards[key]["capture"]
        made += 1
    if made:
        keep()
        case.audit("exhibit screenshots", {"made": made, "real": sum("page" in (x.get("capture") or "") for x in rep["exhibits"])})
    await asyncio.to_thread(children, case, rep)
    return made


def date_bar(png: bytes, line: str) -> bytes:
    """The screenshot with one plain bar under it carrying the full date with the year ("Posted Saturday, November 15,
    2026 at 9:00 PM ET"). the investigator, 2026-12-05: every post exhibit shows the full date inside the picture; she hovers the
    date to make the year show, and where the page shows none (Instagram's "November 15", TikTok's "1d ago") the bar
    carries it. Added under the capture, never over it."""
    import io
    from PIL import Image, ImageDraw, ImageFont
    shot = Image.open(io.BytesIO(png)).convert("RGB")
    size = max(18, round(shot.width / 45))
    try:
        font = ImageFont.load_default(size=size)
    except TypeError:  # an older Pillow: its one small built-in face
        font = ImageFont.load_default()
    pad = round(size * 0.7)
    out = Image.new("RGB", (shot.width, shot.height + size + 2 * pad), "white")
    out.paste(shot, (0, 0))
    draw = ImageDraw.Draw(out)
    draw.line([(0, shot.height), (shot.width, shot.height)], fill=(200, 200, 200))
    draw.text((pad, shot.height + pad), line, fill="black", font=font)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def shows_year(shot: dict) -> bool:
    """The capture itself shows the year (the page's own date, or the platform's tooltip she would hover for)."""
    return bool(re.search(r"\b(?:19|20)\d\d\b", f"{shot.get('date_shown') or ''} {shot.get('date_tip') or ''}"))


def children(case, rep: dict) -> None:
    """Child-face boxes that fit each exhibit's own file. A hit's boxes are fractions of the original photo, so on a page
    screenshot they'd land in the wrong place: every image exhibit that isn't a composed card (post-page screenshots,
    account captures, record pages) is looked at once with face.people (cached in meta exhibit_children). A composed
    card already has the faces pixelated inside it (_picture), so it is marked hidden and nothing pixelates it again."""
    from . import report
    if not rep.get("pixelate_children", False):
        return
    cache = json.loads(case.meta("exhibit_children") or "{}")
    todo = []
    for x in rep["exhibits"]:
        if not x.get("file"):
            continue
        if str(x.get("capture") or "").startswith("composed"):
            if x.get("blurred") or x.get("children"):
                x.update(hidden=True, children=None)
            continue
        path = report._evidence_path(case, x["file"])
        if path and path.is_file() and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".img"):
            todo.append((x, path))
    new = sorted({str(p) for x, p in todo if p.name not in cache})
    if new:
        try:
            from . import face
            for f, got in zip(new, face.people([], [Path(f) for f in new], compare=False)):
                cache[Path(f).name] = got["children"]
            case.db.execute("insert or replace into meta values ('exhibit_children', ?)", (json.dumps(cache),))
            case.db.commit()
        except Exception:  # no face models here: a picture whose post had a child is blurred whole (unsure counts as a child)
            pass
    for x, path in todo:
        boxes = cache.get(path.name)
        if boxes is None:  # not looked at: keep the post's own call, as a whole-picture blur when it had one
            if x.get("blurred") and x.get("screenshot"):
                x["children"] = None
            continue
        x["children"], x["blurred"] = boxes or None, bool(boxes)  # this very picture was looked at: its boxes decide


SOURCES = {"page": "from the page's own time stamp", "tooltip": "from the platform's own date tooltip",
           "saved": "from the post as saved"}
REPOST = re.compile(r"(?i)#?\brepost(?:ed|ing)?\b|#regram\b|\bregram(?:med)?\b|\bvia @\w+|\bcredit:? @\w+|\b(?:📸|🎥):? @\w+")


def posted_line(x: dict, tz: str, shot: dict | None = None) -> tuple[str, str] | None:
    """('Posted Saturday, November 15, 2026 at 9:00 PM ET', source): day, month, year and time in her zone, from the
    page's own machine time stamp first, then the platform's tooltip, then the post as saved (its true date from collect,
    or the post ID). None when no date is known."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tries = []
    if shot and shot.get("date_stamp"):
        tries.append((shot["date_stamp"], "page"))
    if shot and (shot.get("date_tip") or shot.get("date_shown")) and (m := re.search(
            r"([A-Z][a-z]+, )?([A-Z][a-z]+ \d{1,2}, \d{4}) at (\d{1,2}:\d\d\s?[AP]M)",
            (shot.get("date_tip") or shot["date_shown"]).replace("\u202f", " "))):
        local = datetime.strptime(f"{m[2]} {m[3].replace(' ', '')}", "%B %d, %Y %I:%M%p")
        local = local.replace(tzinfo=ZoneInfo(shot["tz"])) if shot.get("tz") else local.astimezone()  # the zone the browser showed it in
        tries.append((local.isoformat(), "tooltip"))
    if x.get("posted_at"):
        tries.append((x["posted_at"], x.get("date_how") and f"from {x['date_how']}" or "saved"))
    for ts, src in tries:
        try:
            t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        except ValueError:
            continue
        source = SOURCES.get(src, src)
        if len(str(ts)) <= 10:  # a date with no time
            return f"Posted {t:%A}, {t:%B} {t.day}, {t.year} (no time shown)", source
        t = (t if t.tzinfo else t.replace(tzinfo=ZoneInfo("UTC"))).astimezone(ZoneInfo(tz))
        zone = {"America/New_York": "ET", "America/Chicago": "CT", "America/Denver": "MT", "America/Phoenix": "MT",
                "America/Los_Angeles": "PT"}.get(tz, t.tzname())
        return f"Posted {t:%A}, {t:%B} {t.day}, {t.year} at {t:%I:%M %p}".replace(" 0", " ") + f" {zone}", source
    return None


def _tags(case, xs: list[dict]) -> dict:
    """ExifTool's tags for every exhibit's picture at once: {path: tags}."""
    from . import exif, report
    paths = list(dict.fromkeys(p for x in xs if (p := report._evidence_path(case, x.get("media_file") or x.get("file"))) and p.is_file()))
    return exif.read(paths) if paths else {}


def flags(case, x: dict, tags: dict | None = None) -> list[str]:
    """Lines for things the picture itself says: taken more than a day before it was posted (the file's own date, read
    with ExifTool; most platforms strip it, and then nothing is said), and a caption that calls it a repost."""
    from datetime import datetime
    from . import exif, report
    out = []
    path = report._evidence_path(case, x.get("media_file") or x.get("file"))
    posted = str(x.get("posted_at") or "")[:10]
    if path and path.is_file() and posted:
        tags = (tags if tags is not None else exif.read([path])).get(str(path), {})
        taken = min((str(tags[k])[:10].replace(":", "-") for k in ("DateTimeOriginal", "CreateDate") if tags.get(k)), default=None)
        try:
            if taken and (datetime.fromisoformat(posted) - datetime.fromisoformat(taken)).days > 1:
                out.append(f"Photo taken earlier: {report._long(taken)} (from the file's own data), posted {report._long(posted)}.")
        except ValueError:
            pass
    if x.get("caption") and REPOST.search(x["caption"]):
        out.append("The caption describes this as a repost of another account's content.")
    return out


PLATFORM = {"instagram": "instagram", "facebook": "facebook", "tiktok": "tiktok", "x": "x", "twitter": "x", "threads": "threads"}


async def _real(x: dict) -> dict | None:
    """A real screenshot of the post (hunt/postshot.py), or None offline, without a link, or when none was possible."""
    if x.get("frame"):  # she chose this frame of the video: the card shows it, with its time in the video
        t = int(x.get("t0") or 0)
        return {"why": f"the investigator chose the frame at {t // 60}:{t % 60:02d} of the video"}
    if x.get("item"):  # a later photo of a post of several: the page shows the first, so this one is a card of its own photo
        return {"why": f"item {x['item'] + 1} of a post of several; the post's page shows the first"}
    if os.environ.get("HUNT_OFFLINE") or not x.get("url"):
        return None
    platform = PLATFORM.get(str(x.get("platform") or "").lower())
    if not platform:
        return None
    from . import postshot
    try:
        return await postshot.shoot(x["url"], platform)
    except Exception as e:  # noqa: BLE001  one failed screenshot gives the labelled card, never a failed export
        return {"why": f"the screenshot browser failed ({type(e).__name__}: {str(e).splitlines()[0][:120]})"}


# Shots at once per site lane (each still paced by the exits' per-site gaps and hourly budget). Instagram: two, which is
# one per exit (exits.FLIGHT keeps it at 1 in flight per exit; it blocked all three lines on 2026-12-04 under test probes,
# not exports).
WIDE = {"instagram": 2}
AT_ONCE = 6  # the rest: tabs in each exit's open browser (postshot keeps it), not a browser each (2026-12-17: was 2)
_preshooting: dict[str, asyncio.Task] = {}  # case name -> its pull's background pre-shoot


def _black(case, file: str, media: list | None) -> bool:
    """A saved real shot to take again: blank where the post's media sits (postshot.blank), or taken before the shot
    waited for its pictures to be drawn (no media boxes kept then), so it may be black."""
    from .postshot import blank
    if media is None:
        return True
    try:
        return blank((case.dir / "evidence" / file).read_bytes(), media)
    except (OSError, ValueError):
        return True


def _preshot(case, x: dict) -> dict | None:
    """The real shot taken ahead for this post's page (preshoot), as _real returns it, or None. Not for a chosen video
    frame or a later item of a post: those are cards whatever the page shows (_real)."""
    if x.get("frame") or x.get("item") or not x.get("url"):
        return None
    got = json.loads(case.meta("preshots") or "{}").get(x["url"])
    if not got or not (case.dir / "evidence" / got["file"]).is_file() or _black(case, got["file"], got.get("media")):
        return None  # none, or shot before its picture loaded: the export shoots it again
    tip = case.dir / "evidence" / got["tip_file"] if got.get("tip_file") else None
    return {k: v for k, v in got.items() if k not in ("file", "tip_file")} | {
        "png": (case.dir / "evidence" / got["file"]).read_bytes(), "tip_png": tip.read_bytes() if tip and tip.is_file() else None}


async def preshoot(case, emit=lambda e: None) -> int:
    """Real screenshots of every saved post's page, taken in the background as soon as a pull's collect finishes, so
    "Make the document" finds them made
    way"). Kept by post URL in meta 'preshots' (the export's own key needs report fields that only exist then). Inside
    the exits' budget like the export, never the last-resort direct line; a site that is paused or refusing stops its
    lane, and anything not shot here is shot at export. How many it shot."""
    from . import posts, postshot
    have = json.loads(case.meta("preshots") or "{}")
    by_lane: dict[str, list[str]] = {}
    since = case.meta("media_since") or ""  # a pull keeps from her start date: older posts never reach the document
    for p in posts.list_posts(case):
        if (p.get("posted_at") or "")[:10] < since:
            continue
        lane = PLATFORM.get(str(p.get("source") or "").lower())
        if lane and p.get("url") and p["url"] not in have and p["url"] not in by_lane.get(lane, []):
            by_lane.setdefault(lane, []).append(p["url"])
    made = [0]

    async def lane(site: str, urls: list[str]):
        room, stop = asyncio.Semaphore(WIDE.get(site, AT_ONCE)), asyncio.Event()

        async def shot(url: str):
            async with room:
                if stop.is_set():
                    return
                try:
                    got = await postshot.shoot(url, site, last_resort=False)
                except Exception as e:  # noqa: BLE001  that post is shot at export instead
                    got = {"why": f"{type(e).__name__}: {e}"}
                if not got.get("png"):
                    if re.search(r"paused|refused every exit|switched off", got.get("why") or "", re.I):
                        stop.set()  # out of budget or walled everywhere: the rest wait for the export
                    return
                have[url] = {"file": _save(case, got["png"]), "tip_file": _save(case, got["tip_png"]) if got.get("tip_png") else None,
                             **{k: got.get(k) for k in ("how", "date_tip", "date_shown", "date_stamp", "unavailable", "media")}}
                case.db.execute("insert or replace into meta values ('preshots', ?)", (json.dumps(have),))
                case.db.commit()
                made[0] += 1
        await asyncio.gather(*(shot(u) for u in urls))
    await asyncio.gather(*(lane(k, v) for k, v in by_lane.items()))
    return made[0]


async def profile_fronts(case, shoot=None, emit=lambda e: None) -> int:
    """Exhibit 1 of a pull, for each account she gave
    screenshot of the profile as soon as you click onto it … their profile, their follower counts, their bio, and the
    grid underneath, whatever fits"): the profile's front page as it opens, logged out, through the exits and inside
    that site's budget (postshot.shoot top=True). Saved as the account's capture, which the report prints before that
    account's posts. One per account, never twice; a refusal leaves the account without one. How many it saved.
    `shoot(url, site)` is the test seam."""
    if shoot is None:
        from . import postshot
        shoot = lambda url, site: postshot.shoot(url, site, emit, signed=False, last_resort=False, top=True)
    from . import match
    made, hers = 0, {u for u, d in case.decisions().items() if u and d["decision"] == "him"}  # decisions are keyed by the normalised address
    seen = set()
    for f in case.rows("select id, url, site from findings order by id"):
        url, site, key = f["url"], PLATFORM.get(str(f["site"]).lower()), match.norm_url(f["url"])
        if key not in hers or key in seen or not site:
            continue
        seen.add(key)
        if case.rows("select 1 from captures where finding_id = ? and kind = 'screenshot'", f["id"]):
            continue
        try:
            got = await shoot(url, site)
        except Exception as e:  # noqa: BLE001  the document still builds, without that picture
            got = {"why": f"{type(e).__name__}: {e}"}
        if got.get("png"):
            case.add_capture(f["id"], got["png"], "")
            case.db.commit()
            made += 1
        else:
            emit({"type": "log", "message": f"The profile page of {url} was not captured: {got.get('why') or 'no picture came back'}"})
    return made


def start_preshoot(case) -> None:
    """preshoot in the background (never holds the pull's job); one per case."""
    running = _preshooting.get(case.name)
    if os.environ.get("HUNT_OFFLINE") or (running and not running.done()):  # offline checks never reach a live page
        return
    _preshooting[case.name] = t = asyncio.get_running_loop().create_task(preshoot(case))
    t.add_done_callback(lambda f: f.cancelled() or f.exception())  # a failure only leaves posts for the export


def stop_preshoot(case) -> None:
    """The export takes over: it keeps what the pre-shoot finished and shoots the rest of what she picked."""
    if (t := _preshooting.pop(case.name, None)) and not t.done():
        t.cancel()


def _save(case, png: bytes) -> str:
    """Kept as evidence under its SHA-256, like any evidence file."""
    name = f"{hashlib.sha256(png).hexdigest()}.png"
    (case.dir / "evidence").mkdir(parents=True, exist_ok=True)
    (case.dir / "evidence" / name).write_bytes(png)
    return name


def _use(x: dict, name: str, case) -> None:
    from . import bundle
    date = (x.get("posted_at") or "")[:10] or "undated"
    handle = "".join(ch for ch in str(x.get("username") or "post") if ch.isalnum() or ch in "._-")[:30]
    readable = f"{date}_{(x.get('platform') or 'post').lower()}_{handle}_screenshot_{name[:8]}.png"
    from datetime import datetime, timezone
    shot = case.dir / "evidence" / name  # captured = when this screenshot was made (its file), not when the photo was saved
    when = datetime.fromtimestamp(shot.stat().st_mtime, timezone.utc).isoformat(timespec="seconds") if shot.exists() else x.get("captured")
    x.update(media_file=x.get("file"), file=f"evidence/{name}", sha256=name.split(".")[0], name=readable,
             zip_name=bundle.exhibit_path(x["no"], readable), screenshot=True, captured=when)


def selftest() -> None:
    """A made-up post with a picture becomes one card PNG, saved and hashed; a second run reuses it."""
    import io
    import os
    import shutil
    os.environ["HUNT_HOME"] = home = tempfile.mkdtemp()
    try:
        from PIL import Image
        from .case import Case
        c = Case.create("Exhibit selftest", "fictional")
        pic = io.BytesIO()
        Image.new("RGB", (640, 480), "steelblue").save(pic, "PNG")
        sha = hashlib.sha256(pic.getvalue()).hexdigest()
        (c.dir / "evidence").mkdir(parents=True, exist_ok=True)
        (c.dir / "evidence" / f"{sha}.png").write_bytes(pic.getvalue())
        rep = {"header": {"timezone": "America/New_York"}, "exhibits": [
            {"no": 1, "id": "E-1", "file": f"evidence/{sha}.png", "username": "example_user", "platform": "Instagram",
             "caption": "Moving day", "posted_at": "2026-03-03T21:12:00+00:00", "url": "https://instagram.example/p/1",
             "comments": ["friend_a: you lifted that alone?"], "kind": "photo"},
            {"no": 2, "id": "A-1", "file": f"evidence/{sha}.png"}]}
        assert asyncio.run(make(c, rep)) == 1
        x = rep["exhibits"][0]
        png = (c.dir / x["file"]).read_bytes()
        assert png[:4] == b"\x89PNG" and hashlib.sha256(png).hexdigest() == x["sha256"] and x["media_file"].endswith(".png")
        assert x["zip_name"].startswith("Exhibits/01_2026-03-03_instagram_example_user_screenshot_"), x["zip_name"]
        assert rep["exhibits"][1]["file"] == f"evidence/{sha}.png"  # account captures stay
        rep["exhibits"][0] = {"no": 1, "id": "E-1", "file": f"evidence/{sha}.png", "username": "example_user", "platform": "Instagram",
                              "caption": "Moving day", "posted_at": "2026-03-03T21:12:00+00:00", "url": "https://instagram.example/p/1",
                              "comments": ["friend_a: you lifted that alone?"], "kind": "photo"}
        assert asyncio.run(make(c, rep)) == 0 and rep["exhibits"][0]["sha256"] == x["sha256"]  # reused
        page = card_html(x, "America/New_York", None, "December 4, 2026")
        assert "March 3, 2026 at 4:12 PM EST" in page and "@example_user" in page and "Exhibit composed on" in page and "Hunt" not in page, page
        assert "composed from the saved post" in x["capture"] and "No screenshot of the post's own page was possible" in \
            card_html(x, "America/New_York", None, "December 4, 2026")
        global _real  # a real capture of the post's page wins over the card, and says what it is
        real_fn = _real

        async def fake_real(ex):
            return {"png": pic.getvalue(), "how": "logged out", "date_shown": "2w"}
        _real = fake_real
        try:
            rep2 = {"header": {"timezone": "America/New_York"}, "exhibits": [{**rep["exhibits"][0], "caption": "another post", "no": 1}]}
            rep2["exhibits"][0].update(file=f"evidence/{sha}.png")
            assert asyncio.run(make(c, rep2)) == 1
            # one lane per site: TikTok and Instagram shots overlap; TikTok two at once, Instagram never; progress as they land
            live, peak, per = {}, {}, {}

            async def slow_real(ex):
                site = ex["platform"]
                live[site] = live.get(site, 0) + 1
                peak[site] = max(peak.get(site, 0), live[site])
                await asyncio.sleep(0.05)
                live[site] -= 1
                per.setdefault(site, []).append(ex["caption"])
                return {"png": pic.getvalue(), "how": f"logged out, {ex['caption']}"}
            _real, said = slow_real, []
            rep3 = {"header": {"timezone": "America/New_York"}, "exhibits": [
                {**rep["exhibits"][0], "id": f"E-{i}", "no": i, "platform": p_, "caption": f"lane {i}"}
                for i, p_ in enumerate(["TikTok", "Instagram", "TikTok", "Instagram", "TikTok"], 1)]}
            assert asyncio.run(make(c, rep3, said.append)) == 5
            assert peak == {"TikTok": min(3, AT_ONCE), "Instagram": WIDE["instagram"]} and per == {"TikTok": ["lane 1", "lane 3", "lane 5"], "Instagram": ["lane 2", "lane 4"]}, (peak, per)
            assert [e["text"] for e in said] == [f"{n} of 5 screenshots" for n in range(6)], said
            assert [x_["capture"] for x_ in rep3["exhibits"]] == [f"screenshot of the post's page, logged out, lane {i}" for i in range(1, 6)]
            assert len(json.loads(c.meta("exhibit_cards"))) >= 7  # each kept on the case as it was made
        finally:
            _real = real_fn
        y = rep2["exhibits"][0]
        # the page showed "2w", no year: the picture is the capture with the full date on a bar under it
        barred = hashlib.sha256(date_bar(pic.getvalue(), "Posted Tuesday, March 3, 2026 at 4:12 PM ET")).hexdigest()
        assert y["capture"] == "screenshot of the post's page, logged out" and y["date_shown"] == "2w" and y["sha256"] == barred != sha, y
        # the date line: the page's own stamp first, in her zone, with its source; a tooltip's text; the saved date
        ny = "America/New_York"
        assert posted_line({}, ny, {"date_stamp": "2026-11-16T02:00:00.000Z"}) == ("Posted Sunday, November 15, 2026 at 9:00 PM ET",
                                                                                   "from the page's own time stamp")
        assert posted_line({"posted_at": "2026-03-03T21:12:00+00:00"}, ny, {"date_shown": "2w"})[1] == "from the post as saved"
        assert posted_line({"posted_at": "2026-03-03T21:12:00+00:00", "date_how": "the post's ID"}, ny)[1] == "from the post's ID"
        assert posted_line({"posted_at": "2026-03-03"}, ny)[0] == "Posted Tuesday, March 3, 2026 (no time shown)"
        assert posted_line({}, ny) is None
        # the flags: a photo taken more than a day before it was posted (the file's own data), and a repost caption
        from . import exif
        real_read = exif.read
        exif.read = lambda paths: {str(p): {"DateTimeOriginal": "2025:03:03 10:00:00"} for p in paths}
        try:
            got = flags(c, {"file": f"evidence/{sha}.png", "posted_at": "2026-11-15T21:00:00+00:00", "caption": "#repost via @someone"})
        finally:
            exif.read = real_read
        assert got == ["Photo taken earlier: March 3, 2025 (from the file's own data), posted November 15, 2026.",
                       "The caption describes this as a repost of another account's content."], got
        exif.read = lambda paths: {str(p): {} for p in paths}  # stripped, as most platforms do: nothing is said
        try:
            assert flags(c, {"file": f"evidence/{sha}.png", "posted_at": "2026-11-15", "caption": "a day out"}) == []
        finally:
            exif.read = real_read
        late = card_html({**x, "posted_at": "2026-11-16T02:00:00+00:00"}, "America/New_York", None, "December 4, 2026")
        assert "Posted November 15, 2026 at 9:00 PM EST" in late, late  # the date in her zone, not UTC's
        print("ok")
    finally:
        shutil.rmtree(home, True)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["selftest"]:
        selftest()
