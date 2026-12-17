"""Vehicles seen in a person's own photos and video frames, read by the describer (vlm, HUNT_VLM_HOST, the one the
footage scan uses), kept only when the vehicle is plainly theirs to describe.

    facts, stats = await extract.vehicles_seen(posts, case_dir, ask=None, budget_s=90, most=40)

posts     posts.list_posts rows of the person's chosen account (media: [{kind, file, duration}], extra, text)
case_dir  the case folder the media files are under
ask       the describer call (tests pass a stub): ask(image_path) -> {vehicle, type, colour, make, model, years, plate,
          person: in|on|beside|none, who: man|woman|person}
facts     kind "vehicle", value {type, make?, model?, years?, colour?, plate?, seen: True, person}, by "vlm:<model>",
          quote: "A video posted March 3, 2026 shows a man standing beside a white Ford pickup truck." (describe only:
          what the picture shows), url: the post, media: the file and the second of the frame, date: the post's date

Theirs, never a car in the background: a person is in, on or beside it in the picture, or the post's own words say
it's theirs ("my truck", "my new bike", "my baby" beside a car word). Make and model only from a badge or a plainly
known shape (the describer is told so); a rough year as a range; the plate only if readable.
"""

import re
import subprocess
import tempfile
import time
from pathlib import Path

from .schema import fact

ASK = ("Look at this picture. Is there a vehicle (car, pickup truck, SUV, van, motorcycle, scooter, boat, RV)? If yes, "
       "about the largest one: its type, colour, make and model only if a badge or the shape plainly shows it (else ''), "
       "its rough model years as a range like '2015-2019' only if the shape plainly shows the generation (else ''), the "
       "plate's characters only if readable (else ''). Is a person in it, on it, or standing beside it (touching or within "
       "an arm's length)? Answer person 'in', 'on', 'beside' or 'none', and who: 'man', 'woman' or 'person'. Describe only "
       "what is visible; never guess.")
SCHEMA = {"type": "object", "required": ["vehicle", "type", "colour", "make", "model", "years", "plate", "person", "who"],
          "properties": {"vehicle": {"enum": ["yes", "no"]}, "type": {"type": "string", "maxLength": 40},
                         "colour": {"type": "string", "maxLength": 30}, "make": {"type": "string", "maxLength": 30},
                         "model": {"type": "string", "maxLength": 40}, "years": {"type": "string", "maxLength": 20},
                         "plate": {"type": "string", "maxLength": 12}, "person": {"enum": ["in", "on", "beside", "none"]},
                         "who": {"enum": ["man", "woman", "person"]}}}
MINE = re.compile(r"(?i)\b(?:my|our)\s+(?:new\s+|old\s+|first\s+|baby\s+|lil\s+|little\s+)*(truck|car|bike|motorcycle|ride|whip|"
                  r"jeep|van|suv|scooter|boat|rig|harley|tacoma|f-?150|silverado|civic|mustang|camaro|wrangler|ninja|r6)\b")
DOING = {"in": "sitting in", "on": "riding", "beside": "standing beside"}
UNSURE = {"", "unknown", "none", "n/a", "not visible", "unclear"}


def _clean(s) -> str:
    s = str(s or "").strip()
    return "" if s.lower() in UNSURE else s


def _long(d) -> str:
    from datetime import date
    try:
        x = date.fromisoformat(str(d)[:10])
        return f"{x:%B} {x.day}, {x.year}"
    except ValueError:
        return ""


def _words(p: dict) -> str:
    x = p.get("extra") or {}
    return " ".join([str(p.get("text") or ""), *[str(s) for s in x.get("slide_text") or []],
                     *[str(t) for t in (x.get("transcripts") or {}).values()]])


def _frames(path: Path, seconds, out: Path) -> list[tuple[float, str]]:
    """Three frames of a video (a quarter, half and three quarters in) as JPEGs."""
    from .. import reel
    got = []
    for frac in (0.25, 0.5, 0.75):
        t = round(float(seconds or 6) * frac, 1)
        jpg = out / f"{path.stem}_{t}.jpg"
        subprocess.run([reel.ffmpeg(), "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", "-y", str(jpg)],
                       capture_output=True)
        if jpg.exists():
            got.append((t, str(jpg)))
    return got


def _near(p: dict, at) -> str:
    """Words read on screen within 2 s of this frame (extra.frame_text [[seconds, line]]); a photo: its slide text."""
    x = p.get("extra") or {}
    if at is None:
        lines = [str(t) for t in x.get("slide_text") or []]
    else:
        lines = [str(l[1]) for l in x.get("frame_text") or [] if isinstance(l, (list, tuple)) and len(l) > 1
                 and isinstance(l[0], (int, float)) and abs(l[0] - at) <= 2]
    return " / ".join(dict.fromkeys(t.strip() for t in lines if t.strip()))[:300]


async def _describer(image: str, words: str = "") -> dict | None:
    from .. import vlm
    hint = (f"\nWords read from the screen near this moment (the reading may have errors): {words}\nUse them for the make or "
            "model only if they plainly match a badge you can see on the vehicle.") if words else ""
    body = {"model": vlm.MODEL, "stream": False, "format": SCHEMA, "options": {"temperature": 0, "num_predict": 160, "num_ctx": vlm.CONTEXT},
            "messages": [{"role": "user", "content": ASK + hint, "images": [vlm._image(image, 1024)]}]}
    return await vlm._chat(body)


async def vehicles_seen(posts: list[dict], case_dir, ask=None, budget_s: float = 90, most: int = 40) -> tuple[list[dict], dict]:
    from .. import vlm
    ask = ask or _describer
    model = getattr(vlm, "MODEL", "vlm")
    t0, stats = time.monotonic(), {"pictures": 0, "vehicles": 0, "kept": 0, "not_theirs": 0, "stopped": None}
    from .life import vehicles
    said_mine = [p for p in posts or [] if MINE.search(_words(p)) or vehicles([{"url": p.get("url"), "text": _words(p)}])]
    # their own words first ("my truck", "loading up the Honda Pilot"), then the rest (the budget ran out before a named one)
    order = said_mine + [p for p in posts or [] if p not in said_mine]
    out, tmp = [], Path(tempfile.mkdtemp(prefix="seen-"))
    for p in order:
        words, when = _words(p), (p.get("posted_at") or "")[:10] or None
        mine_said = bool(MINE.search(words))
        for m in p.get("media") or []:
            f = Path(case_dir) / str(m.get("file") or "")
            if not m.get("file") or not f.is_file():
                continue
            pics = [(None, str(f))] if m.get("kind") == "image" else _frames(f, m.get("duration"), tmp) if m.get("kind") == "video" else []
            for at, pic in pics:
                if stats["pictures"] >= most or time.monotonic() - t0 > budget_s:
                    stats["stopped"] = "budget"
                    return _merge_same(out), stats
                stats["pictures"] += 1
                try:
                    words_ = _near(p, at)  # a badge the OCR caught ("nnja" on a Kawasaki) helps the describer name it
                    got = await ask(pic, words_) if words_ else await ask(pic)
                except Exception as e:  # noqa: BLE001  no describer: nothing seen, nothing claimed
                    stats["error"] = type(e).__name__
                    return _merge_same(out), stats
                if not got or got.get("vehicle") != "yes":
                    continue
                stats["vehicles"] += 1
                person = got.get("person") if got.get("person") in DOING else None
                if not person and not mine_said:
                    stats["not_theirs"] += 1  # a car in the background, nobody with it, no "my truck": not theirs
                    continue
                v = {"type": _clean(got.get("type")) or "vehicle", "make": _clean(got.get("make")), "model": _clean(got.get("model")),
                     "years": _clean(got.get("years")), "colour": _clean(got.get("colour")).lower(),
                     "plate": re.sub(r"[^A-Z0-9 -]", "", _clean(got.get("plate")).upper()), "seen": True, "person": person}
                v = {k: x for k, x in v.items() if x not in ("", None)}
                named = None if v.get("make") else _named(p, words, v["type"])  # no badge seen: the post's own words name it
                if named:
                    v |= {k: named["value"][k] for k in ("make", "model") if named["value"].get(k)} | {"named_in_post": True}
                badge = None if v.get("make") else _badge(_near(p, at), v["type"])  # or the on-screen read of its badge ("nnja")
                if badge:
                    v |= {"make": badge[0], "model": badge[1], "badge_read": badge[2]}
                kind = "video" if m.get("kind") == "video" else "photo"
                car = " ".join(x for x in (v.get("colour"), v.get("make"), v.get("model"), v["type"]) if x)
                who = got.get("who") if got.get("who") in ("man", "woman") else "a person"
                shows = f"{'a ' if who in ('man', 'woman') else ''}{who} {DOING[person]} a {car}" if person else f"a {car}"
                when_said = _long(when)
                quote = f"A {kind} posted {when_said} shows {shows}." if when_said else f"A {kind} shows {shows}."
                if v.get("plate"):
                    quote = quote[:-1] + f", plate {v['plate']} readable."
                if badge:
                    quote += f" Text read on screen near it: “{badge[2]}”."
                if named:
                    quote += f" The post says “{named['quote']}”."
                elif mine_said and not person:
                    quote += f" The post says “{MINE.search(words)[0]}”."
                out.append(fact("vehicle", v, quote, f"{kind} {m.get('file')}" + (f" at {at}s" if at is not None else ""),
                                f"vlm:{model}", 0.6) | {"url": p.get("url") or "", "date": when, "about": "subject",
                                                       "media": {"file": m.get("file"), "at": at}})
                stats["kept"] += 1
    return _merge_same(out), stats


def _named(p: dict, words: str, seen_type: str) -> dict | None:
    """The one vehicle the post's own words name with a make ("loading up the Honda Pilot"), if its kind fits what the
    picture shows (an SUV seen, a Pilot named); two named, or none: nothing."""
    from .life import vehicles
    said = [f for f in vehicles([{"url": p.get("url"), "posted_at": p.get("posted_at"), "text": words}]) if f["value"].get("make")]
    fits = [f for f in said if not f["value"].get("type") or _kind(f["value"]["type"]) == _kind(seen_type) or _kind(seen_type) == "vehicle"]
    return fits[0] if len(fits) == 1 else None


# a badge word that names one model on its own (a misread one letter off still counts: "nnja"); everyday words that are
# also model names ("focus", "edge", "rebel", "monster") need their make on screen too
BADGE_OWN = {"ninja", "hayabusa", "tacoma", "tundra", "silverado", "wrangler", "4runner", "outback", "forester", "crosstrek",
             "highlander", "pathfinder", "telluride", "sportage", "sorento", "tiguan", "f-150", "f150", "cr-v", "rav4", "camry",
             "corolla", "civic", "accord", "mustang", "camaro", "corvette", "panigale", "goldwing", "sportster"}


def _badge(words: str, seen_type: str):
    """(make, model, the words as read) when the on-screen words near the frame name one model that fits the vehicle seen."""
    if not words:
        return None
    from .. import similar
    from .life import MAKES, MODEL
    read = similar.vehicle_words_in(words, badge=True)  # watermark @handles dropped
    makes = {MAKES[m][0] for w in read for m in MAKES if len(m) >= 4 and similar._same_word(w, m)} | \
            {MAKES[w][0] for w in read if w in MAKES}
    hits = {}
    for w in read:
        for m, (make, typ) in MODEL.items():
            if " " in m or len(m) < 4 or not similar._same_word(w, m):
                continue
            if typ and _kind(seen_type) not in (_kind(typ), "vehicle"):
                continue
            if m in BADGE_OWN or make in makes:
                hits[(make, m)] = w
    if len(hits) != 1:
        return None
    (make, m), w = next(iter(hits.items()))
    model = m.upper() if "-" in m or any(c.isdigit() for c in m) else m.title()
    return make, {"F150": "F-150", "Cr-V": "CR-V"}.get(model, model), w


def _kind(t) -> str:
    t = str(t or "").lower()
    return {"pickup": "truck", "pickup truck": "truck", "bike": "motorcycle", "sedan": "car", "minivan": "van",
            "crossover": "suv", "sport utility vehicle": "suv"}.get(t, t)


def _key(v: dict) -> tuple:
    return (str(v.get("make") or "").lower(), str(v.get("model") or "").lower(), str(v.get("colour") or "").lower(), str(v.get("type") or "").lower())


def _merge_same(facts: list[dict]) -> list[dict]:
    """One fact per vehicle per post (three frames of one video showing the same truck are one sighting)."""
    seen = {}
    for f in facts:
        k = (f.get("url"), _key(f["value"]))
        if k not in seen:
            seen[k] = f
    return list(seen.values())


def same(a: dict, b: dict) -> bool:
    """A vehicle said and one seen are the same: same make (and model when both name one), or, when the picture names no
    make, the same type and colour."""
    ma, mb = str(a.get("make") or "").lower(), str(b.get("make") or "").lower()
    if ma and mb:
        return ma == mb and (not a.get("model") or not b.get("model") or str(a["model"]).lower() in str(b["model"]).lower()
                             or str(b["model"]).lower() in str(a["model"]).lower())
    ca, cb = str(a.get("colour") or "").lower(), str(b.get("colour") or "").lower()
    ta, tb = str(a.get("type") or "").lower(), str(b.get("type") or "").lower()
    kinds = lambda t: {"truck": "truck", "pickup": "truck", "pickup truck": "truck", "motorcycle": "motorcycle", "bike": "motorcycle",
                       "suv": "suv", "car": "car", "sedan": "car"}.get(t, t)
    return bool(ca and ca == cb and ta and tb and kinds(ta) == kinds(tb))
