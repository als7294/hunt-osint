"""A subject's public photos → place facts: where things seen in each picture are on the map.

photo.py guesses a country or area for one photo (GeoCLIP plus the vision model). This reads the narrower clues an
investigator looks for in a person's own photos and turns each into a dated place fact for rank's running "possible
current area":

  written   a town or state written in the picture (a banner, a shirt print, a welcome sign)
  landmark  a named landmark or building the vision model recognises
  business  a business sign whose name OpenStreetMap places in one area only (a chain spread over several is dropped)
  phone     a US phone number on a sign: its area code's town or state (libphonenumber, offline)
  plate     the state printed on a US licence plate
  team      a sports team on clothing or a flag: the team's home city
  gps       the camera's GPS, when the file still has it

Free and local: the describer (vlm.py, the PC's model) names what is visible; geo.py resolves names (GeoNames offline
for US towns and states, OpenStreetMap's Nominatim otherwise, cached, 1 request a second). Only the names leave the
machine, never the picture.

A fact says what the picture shows and where that thing is, never that the person lives or was there:
    {"type": "place", "kind": "business", "place": "Orlando, Florida, United States", "lat": 28.54, "lon": -81.38,
     "level": "city", "radius_km": 10, "confidence": 0.5, "url": <post url>, "image": <picture url or file>,
     "posted_at": "2026-03-03", "quote": "A sign in the picture reads 'Lake Eola Park'."}
`confidence` is a starting value per kind (CONFIDENCE), not yet measured on real cases: rank adds facts up.

Run on its own: python -m hunt.placeclues selftest | python -m hunt.placeclues <image> [...]
"""

import asyncio
import re

from PIL import Image

from . import geo, vlm

# measured on 104 geotagged Commons photos : the share of each kind's facts that were right.
# One photo's fact is a lead at best: an area counts only when several photos agree (rank's "possible current area").
CONFIDENCE = {"gps": 0.8, "written": 0.5, "landmark": 0.5, "business": 0.3, "phone": 0.3, "plate": 0.2, "team": 0.1}
LEVEL_KM = {"point": 0.1, "city": 10, "state": 300, "country": 1500}
ONE_AREA_KM = 50  # a business name is placed only when every OpenStreetMap match lies within this of the first
PHONE = re.compile(r"\(?\b([2-9]\d{2})\)?[\s.-]?[2-9]\d{2}[\s.-]?\d{4}\b")

_list = {"type": "array", "items": {"type": "string"}, "maxItems": 8}
SCHEMA = {"type": "object", "properties": {
    "scene": {"type": "string"}, "text": _list, "country": {"type": "string"}, "places_written": _list, "landmarks": _list, "businesses": _list,
    "plates": _list, "teams": {"type": "array", "maxItems": 4, "items": {"type": "object", "properties": {
        "team": {"type": "string"}, "home_city": {"type": "string"}}, "required": ["team", "home_city"]}}},
    "required": ["scene", "text", "country", "places_written", "landmarks", "businesses", "plates", "teams"]}
PROMPT = """You help an investigator note what in a photo can be found on a map. Fill the JSON fields in order, \
from what is visible only:

scene: one sentence on what the photo shows.
text: every legible piece of text, copied exactly.
country: the country the signs, plates, language and text show, in English, or "unknown".
places_written: town, city, county or state names that are written in the picture, as written.
landmarks: famous landmarks or distinctive named buildings you can name with certainty (e.g. "Cinderella Castle, \
Magic Kingdom"). None when unsure.
businesses: names of shops, restaurants or venues on visible signs, as written.
plates: the US state printed on each readable licence plate (e.g. "Florida"). None when unreadable.
teams: sports teams whose name or logo is visible on clothing, flags or signs, each with the city the team plays in.

Leave a field empty when nothing of that kind is visible. Never invent text, names or plates that aren't there."""


async def observe(path: str) -> dict:
    """What the describer sees that a map can place, as SCHEMA; {} when it gave no usable answer."""
    body = {"model": vlm.MODEL, "stream": False, "format": SCHEMA, "keep_alive": vlm.KEEP_ALIVE,
            "options": {"temperature": 0, "num_predict": 500, "num_ctx": vlm.CONTEXT},
            "messages": [{"role": "system", "content": PROMPT},
                         {"role": "user", "content": "The photo.", "images": [vlm._image(path)]}]}
    return await vlm._chat(body) or {}


def _strs(v) -> list[str]:
    return [s.strip() for s in (v if isinstance(v, list) else []) if isinstance(s, str) and s.strip()]


def leads(obs: dict, ocr: list[str] = ()) -> list[tuple[str, str, str]]:
    """(kind, what to look up, quote) for each clue in one photo's observation and OCR lines, before any lookup."""
    out = [("written", p, f"The words '{p}' are written in the picture.") for p in _strs(obs.get("places_written"))]
    out += [("landmark", p, f"The picture shows {p}.") for p in _strs(obs.get("landmarks"))]
    out += [("business", b, f"A sign in the picture reads '{b}'.") for b in _strs(obs.get("businesses"))]
    out += [("plate", p, f"A licence plate in the picture reads '{p}'.") for p in _strs(obs.get("plates"))]
    out += [("team", t["home_city"], f"Clothing or a sign in the picture shows the {t['team']} name or logo.")
            for t in obs.get("teams") or [] if isinstance(t, dict) and _strs([t.get("team")]) and _strs([t.get("home_city")])]
    for line in [*_strs(obs.get("text")), *ocr]:
        for m in PHONE.finditer(line):
            out.append(("phone", m[1], f"A phone number with area code {m[1]} is written in the picture."))
    return list({(k, q.lower()): (k, q, s) for k, q, s in out}.values())


async def _country(name) -> str | None:
    """The ISO code of the country the describer says the photo shows; None when unknown."""
    name = str(name or "").strip()
    if not name or name.lower() in ("unknown", "none", "n/a"):
        return None
    p = (await geo.locate([name])).get(name)
    return p.country_code if p and p.rank <= 4 else None


def _level(p: "geo.Place") -> str:
    return "city" if p.rank >= geo.CITY or p.size_km <= geo.LOCAL_KM else "state" if p.region else "country"


async def resolve(kind: str, what: str, cc: str | None = None) -> dict | None:
    """Where one clue is: {place, lat, lon, level}, or None when it can't be placed, could be several places, or lies
    outside the country the photo shows (`cc`: a "Florida" street sign in Buenos Aires is not the state of Florida)."""
    if kind in ("phone", "plate") and cc and cc != "us":
        return None  # US area codes and plate states only
    if kind == "phone":
        what = geo._area_code(what)
        if not what:
            return None
    if kind in ("written", "plate", "team", "phone"):
        p = (await geo.locate([what])).get(what)
        if p and cc and p.country_code != cc:
            return None
        return p and {"place": p.label, "lat": p.lat, "lon": p.lon, "level": _level(p)}
    hits = await geo.named(what, country=cc)
    if not hits or any(geo._km(hits[0]["lat"], hits[0]["lon"], h["lat"], h["lon"]) > ONE_AREA_KM for h in hits):
        return None  # nothing, or a chain / common name in several places
    h = hits[0]
    return {"place": h["label"], "lat": h["lat"], "lon": h["lon"], "level": "point" if kind == "landmark" else "city"}


async def photo_facts(path: str, url: str = "", image: str = "", posted_at: str = "") -> list[dict]:
    """Every place fact one picture gives. `url` is the post, `image` the picture's own address or file."""
    base = {"type": "place", "url": url, "image": image or path, "posted_at": posted_at}
    out = []
    with Image.open(path) as img:
        from .photo import exif
        gps = exif(img).get("gps")
    if gps:
        out.append(base | {"kind": "gps", "place": f"{gps[0]:.5f}, {gps[1]:.5f}", "lat": gps[0], "lon": gps[1],
                           "level": "point", "radius_km": LEVEL_KM["point"], "confidence": CONFIDENCE["gps"],
                           "quote": "The picture file carries camera GPS coordinates."})
    ocr, shops = await asyncio.to_thread(_ocr, path)
    obs = await observe(path)
    obs["businesses"] = [*_strs(obs.get("businesses")), *shops]
    cc = await _country(obs.get("country"))
    for kind, what, quote in leads(obs, ocr):
        if where := await resolve(kind, what, cc):
            if kind == "plate" and where["level"] == "city":
                continue  # a plate names a state; a town match is a misread
            out.append(base | {"kind": kind, **where, "radius_km": LEVEL_KM[where["level"]],
                               "confidence": CONFIDENCE[kind], "quote": quote})
    return out


def _ocr(path: str) -> tuple[list[str], list[str]]:
    """(text lines, business names) read by OCR: extract.image_text where the extract branch is in (RapidOCR, any OS,
    with a role per line), else Apple Vision on the Mac (photo.read_text, no roles)."""
    try:
        from .extract import image_text
    except ImportError:
        from .photo import read_text
        return read_text(path), []
    got = [f["value"] for f in image_text(path) if isinstance(f.get("value"), dict) and f["value"].get("text")]
    return [v["text"] for v in got], [v["text"] for v in got if v.get("role") == "business_name"]


async def facts(photos: list[dict]) -> list[dict]:
    """Place facts for a subject's photos: each {path, url, image, posted_at}, one at a time (one describer)."""
    out = []
    for p in photos:
        try:
            out += await photo_facts(p["path"], p.get("url", ""), p.get("image", ""), p.get("posted_at", ""))
        except vlm.VLMUnavailable:
            raise
        except (OSError, ValueError):
            continue  # an unreadable picture gives no facts
    return out


def _selftest():
    import json
    import tempfile
    obs = {"scene": "a street corner", "text": ["Lake Eola Park", "Call (407) 555-0199"], "places_written": ["Orlando, FL"],
           "landmarks": [], "businesses": ["Lake Eola Park", "Starbucks"], "plates": ["Florida"],
           "teams": [{"team": "Orlando Magic", "home_city": "Orlando, Florida"}]}
    got = leads(obs)
    assert ("phone", "407", "A phone number with area code 407 is written in the picture.") in got, got
    assert {k for k, _, _ in got} == {"written", "business", "plate", "team", "phone"}, got
    assert all("lives" not in s and "was there" not in s for _, _, s in got)

    async def named(q, near=None, country=None):
        return {"lake eola park": [{"name": "Lake Eola Park", "lat": 28.543, "lon": -81.373, "label": "Lake Eola Park, Orlando"}],
                "starbucks": [{"name": "Starbucks", "lat": 28.5, "lon": -81.4, "label": "Starbucks, Orlando"},
                              {"name": "Starbucks", "lat": 47.6, "lon": -122.3, "label": "Starbucks, Seattle"}]}.get(q.lower(), [])

    async def locate(texts):
        fl = geo.Place("x", 27.8, -81.7, "us", "US-FL", 8, "Florida, United States", 800)
        orl = geo.Place("x", 28.54, -81.38, "us", "US-FL", 16, "Orlando, Florida, United States", 30)
        return {t: orl if "orlando" in t.lower() else fl if "florida" in t.lower() else None for t in texts}

    async def observe_(path):
        return obs
    geo.named, geo.locate, real = named, locate, (geo.named, geo.locate)
    globals()["observe"] = observe_
    with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
        Image.new("RGB", (64, 64), "white").save(f.name)
        got = asyncio.run(facts([{"path": f.name, "url": "https://example.com/p/1", "posted_at": "2026-03-03"}]))
    kinds = sorted(f["kind"] for f in got)
    assert kinds == ["business", "phone", "plate", "team", "written"], kinds  # Starbucks: a chain, dropped
    b = next(f for f in got if f["kind"] == "business")
    assert b["lat"] == 28.543 and b["url"] == "https://example.com/p/1" and b["posted_at"] == "2026-03-03" and b["level"] == "city", b
    assert next(f for f in got if f["kind"] == "plate")["level"] == "state"
    # a photo from Argentina: the US "Florida" and a US area code are never placed there
    assert asyncio.run(resolve("written", "Florida", "ar")) is None and asyncio.run(resolve("phone", "407", "ar")) is None
    assert asyncio.run(resolve("written", "Orlando, FL", "us"))["lat"] == 28.54
    print("ok", json.dumps(b))


if __name__ == "__main__":
    import json
    import sys
    if sys.argv[1:] == ["selftest"]:
        _selftest()
    else:
        for path in sys.argv[1:]:
            for f in asyncio.run(photo_facts(path)):
                print(json.dumps(f))
