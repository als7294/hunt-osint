"""An address from above, at dated points in time: the yard, driveway and vehicles around the injury date.

USDA's NAIP aerial photographs (public domain; every US state about every two years, 0.3-1 m a pixel; Florida 2010-2025,
30 cm since 2023), found and cropped through Microsoft's Planetary Computer (free, no account, no key):
  STAC search  POST https://planetarycomputer.microsoft.com/api/stac/v1/search  {collections: [naip], intersects: point}
  crop         GET  .../api/data/v1/item/crop/{w},{s},{e},{n}.png?collection=naip&item=<id>&assets=image&asset_bidx=image|1,2,3
Esri's World Imagery Wayback was the first idea, but it is Living Atlas content under Esri's licence: commercial use
needs a separate licence and stored copies aren't allowed . NAIP has neither problem.

What leaves the machine: the point (or, for an address, the address to the US Census Bureau's free geocoder). Every read
goes through the shared exits budget (sites "census" and "naip").

    shots = await aerial.history(28.5434, -81.3731, around="2025-03-01")
    # [{"date": "2023-01-12", "year": 2023, "gsd_m": 0.3, "url": <crop png>, "item": <STAC id>, "source": ..., "quote"}]

Run on its own: python -m hunt.aerial selftest | python -m hunt.aerial <lat> <lon> [<around date>]
"""

import math
import os
from datetime import date

import httpx

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
CROP = "https://planetarycomputer.microsoft.com/api/data/v1/item/crop/{box}.png"
CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
SOURCE = "USDA NAIP aerial photograph (public domain), via Microsoft Planetary Computer"
METERS = 60  # half the side of the square shown: a house, its yard and driveway
SHOTS = 4  # dates returned: the nearest before and after `around`, then the newest
CLOSE_M = 35  # half the side of the close view the describer is asked about: the lot and its driveway, enlarged (25 cut driveways off)
LOOK_BACK = 5  # capture dates searched for a vehicle, newest first: older ones say little about who lives there now
BANDS = "assets=image&asset_bidx=image%7C1%2C2%2C3"
LOOK = {"house": "one detached house with its own driveway at the centre of the picture (not a parking lot, apartment "
                 "complex or commercial building)",
        "vehicle": "a car, truck or van parked on the driveway of the house at the centre of the picture"}


def _box(lat: float, lon: float, m: float) -> str:
    dl, dn = m / 111320, m / (111320 * max(math.cos(math.radians(lat)), 0.01))
    return f"{lon - dn:.6f},{lat - dl:.6f},{lon + dn:.6f},{lat + dl:.6f}"


def pick(items: list[dict], around: str | None, n: int = SHOTS) -> list[dict]:
    """One item per capture date (finest first), then the dates nearest `around` on both sides, then the newest."""
    by_day = {}
    for it in sorted(items, key=lambda i: i["properties"].get("gsd") or 9):
        by_day.setdefault(it["properties"]["datetime"][:10], it)
    days = sorted(by_day)
    if around:
        before = [d for d in days if d <= around][-2:]
        after = [d for d in days if d > around][:2]
        chosen = list(dict.fromkeys(before[-1:] + after[:1] + before[:-1] + after[1:] + days[::-1]))
    else:
        chosen = days[::-1]
    return [by_day[d] for d in sorted(chosen[:n])]


async def _req(site: str, method: str, url: str, transport=None, **kw) -> httpx.Response:
    """One read through the shared exits budget (hunt/exits.py): a 429 rests that exit for the site."""
    from . import exits

    async def go(e):
        async with httpx.AsyncClient(timeout=60, transport=transport, proxy=e.proxy) as c:
            r = await c.request(method, url, **kw)
        if r.status_code == 429:
            raise exits.Blocked(f"{site}: 429")
        return r
    return await exits.arun(site, go)


async def geocode(address: str) -> tuple[float, float] | None:
    """A US street address → (lat, lon), from the Census Bureau's public geocoder; None when it has no match."""
    r = await _req("census", "GET", CENSUS, params={"address": address, "benchmark": "Public_AR_Current", "format": "json"})
    m = r.json().get("result", {}).get("addressMatches") if r.status_code == 200 else None
    return (m[0]["coordinates"]["y"], m[0]["coordinates"]["x"]) if m else None


async def history(lat: float, lon: float, around: str | None = None, meters: float = METERS, transport=None,
                  n: int = SHOTS) -> list[dict]:
    """Dated aerial views of the square `meters` around the point, oldest first (n=0: every capture date)."""
    r = await _req("naip", "POST", STAC, transport, json={"collections": ["naip"], "intersects": {"type": "Point", "coordinates": [lon, lat]}, "limit": 100})
    r.raise_for_status()
    items = r.json().get("features", [])
    box = _box(lat, lon, meters)
    out = []
    for it in pick(items, around, n or len(items)):
        d = it["properties"]["datetime"][:10]
        when = date.fromisoformat(d)
        out.append({"date": d, "year": when.year, "gsd_m": it["properties"].get("gsd"), "item": it["id"], "source": SOURCE,
                    "url": CROP.format(box=box) + f"?collection=naip&item={it['id']}&{BANDS}&max_size=1024",
                    "close": CROP.format(box=_box(lat, lon, CLOSE_M)) + f"?collection=naip&item={it['id']}&{BANDS}&width=512&height=512",
                    "quote": f"An aerial photograph taken {when.strftime('%B')} {when.day}, {when.year} shows the area within "
                             f"{meters:.0f} meters of this point."})
    return out


async def image(shot: dict) -> bytes:
    """The PNG of one view, to keep with the case (an exhibit needs the picture itself, not a link)."""
    r = await _req("naip", "GET", shot["url"])
    r.raise_for_status()
    return r.content


async def look(shot: dict) -> dict:
    """The describer on the close view of one capture: {house, vehicle}: yes, no or unclear."""
    import tempfile

    from . import vlm
    r = await _req("naip", "GET", shot["close"])
    r.raise_for_status()
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(r.content)
    try:
        return (await vlm.describe([f.name], LOOK)).get("answers", {})
    finally:
        os.unlink(f.name)


def _when(shot: dict) -> str:
    d = date.fromisoformat(shot["date"])
    return f"{d.strftime('%B')} {d.day}, {d.year}"


async def keep(lat: float, lon: float, date_of_loss: str | None = None, transport=None, looker=None) -> list[dict]:
    """The views to save as evidence once an address is locked in, each with `why`:
    the captures nearest before and after the date of loss (or, with no date, the newest); and, when the newest close
    view shows a detached house with a driveway, the newest capture whose close view shows a vehicle on that driveway.
    The describer's answers are leads for her to look at; the picture is the evidence."""
    seen, ask = {}, looker or look

    async def looker(s):  # one describer call per capture
        if s["date"] not in seen:
            seen[s["date"]] = await ask(s)
        return seen[s["date"]]
    every = await history(lat, lon, transport=transport, n=0)  # oldest first, one per date
    if not every:
        return []
    out = {}
    if date_of_loss:
        before = [s for s in every if s["date"] <= date_of_loss][-1:]
        after = [s for s in every if s["date"] > date_of_loss][:1]
        out |= {s["date"]: s | {"why": "the newest before the date of loss"} for s in before}
        out |= {s["date"]: s | {"why": "the first after the date of loss"} for s in after}
    else:
        out[every[-1]["date"]] = every[-1] | {"why": "the newest"}
    if (await looker(every[-1])).get("house") == "yes":
        for s in list(reversed(every))[:LOOK_BACK]:
            if (await looker(s)).get("vehicle") == "yes":
                out[s["date"]] = (out.get(s["date"]) or s) | {
                    "why": "the newest showing a vehicle on the driveway",
                    "quote": f"An aerial photograph taken {_when(s)} shows a vehicle parked on the driveway of the house "
                             "at the centre."}
                break
    return [out[d] for d in sorted(out)]


def _selftest():
    import asyncio
    import json

    def item(i, d, gsd):
        return {"id": f"fl_{i}", "properties": {"datetime": f"{d}T16:00:00Z", "gsd": gsd}}
    items = [item("a", "2025-05-16", 0.3), item("b", "2023-01-12", 0.3), item("c", "2023-01-12", 0.6), item("d", "2021-12-02", 0.6),
             item("e", "2019-11-30", 0.6), item("f", "2017-10-30", 1.0), item("g", "2010-06-21", 1.0)]
    got = [i["properties"]["datetime"][:10] for i in pick(items, "2022-06-01")]
    assert got == ["2019-11-30", "2021-12-02", "2023-01-12", "2025-05-16"], got
    assert pick(items, "2022-06-01")[2]["id"] == "fl_b"  # the finer of two the same day
    assert [i["id"] for i in pick(items, None, 2)] == ["fl_b", "fl_a"]

    def answer(req):
        return httpx.Response(200, json={"features": items})
    shots = asyncio.run(history(28.5434, -81.3731, "2022-06-01", transport=httpx.MockTransport(answer)))
    assert [s["year"] for s in shots] == [2019, 2021, 2023, 2025] and "January 12, 2023" in shots[2]["quote"], shots
    assert "item=fl_b" in shots[2]["url"] and "/crop/-81.373" in shots[2]["url"]
    looks = {"2025-05-16": {"house": "yes", "vehicle": "no"}, "2023-01-12": {"house": "yes", "vehicle": "yes"}}

    async def looker(shot):
        return looks.get(shot["date"], {"house": "yes", "vehicle": "no"})
    kept = asyncio.run(keep(28.5, -81.3, transport=httpx.MockTransport(answer), looker=looker))
    assert [(k["date"], k["why"]) for k in kept] == [("2023-01-12", "the newest showing a vehicle on the driveway"),
                                                     ("2025-05-16", "the newest")], kept
    assert "January 12, 2023 shows a vehicle" in kept[0]["quote"] and "close" in kept[0]
    kept = asyncio.run(keep(28.5, -81.3, "2022-06-01", transport=httpx.MockTransport(answer), looker=lambda s: _no()))
    assert [k["date"] for k in kept] == ["2021-12-02", "2023-01-12"], kept
    print("ok", json.dumps(shots[2]))


async def _no():
    return {"house": "no", "vehicle": "no"}


if __name__ == "__main__":
    import asyncio
    import json
    import sys
    if sys.argv[1:] == ["selftest"]:
        _selftest()
    else:
        for s in asyncio.run(history(float(sys.argv[1]), float(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None)):
            print(json.dumps(s))
