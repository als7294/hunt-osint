"""An address from the street, at dated points in time: the nearest street-level photographs before and after a date.

Two free sources :
  Panoramax   no key; every picture CC BY-SA 4.0, faces and plates blurred by the platform, so a stored copy is fine
              with attribution. GET https://api.panoramax.xyz/api/search?bbox=W,S,E,N&limit=100. US coverage is thin
              (cities, not suburbs).
  Mapillary   better US coverage; needs a free developer token (HUNT_MAPILLARY_TOKEN in keys.env; off when unset).
              Its terms allow use for clients but don't clearly allow keeping copies as exhibits, so its pictures come
              as links only (`storable: False`) until Mapillary says otherwise in writing.
Every read goes through the shared exits budget (sites "panoramax" and "mapillary"). Each picture is shown as the
source serves it (already blurred); Hunt never sharpens or crops it and says nothing beyond where and when it was taken.

    pics = await streetlevel.near(40.7580, -73.9855, around="2025-03-01")
    # [{"date", "taken", "distance_m", "facing", "url" (its page), "image", "contributor", "license", "source",
    #   "storable", "quote"}], oldest first

Run on its own: python -m hunt.streetlevel selftest | python -m hunt.streetlevel <lat> <lon> [<around date>]
"""

import math
import os
from datetime import datetime

from .aerial import _req, geocode  # noqa: F401 (geocode: the same Census lookup for an address)

PANORAMAX = "https://api.panoramax.xyz/api/search"
MAPILLARY = "https://graph.mapillary.com/images"
RADIUS_M = 40
PICS = 4  # the nearest before and after `around` (two each), or the newest four
FACING = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"]


def _box(lat, lon, m=RADIUS_M):
    dl, dn = m / 111320, m / (111320 * max(math.cos(math.radians(lat)), 0.01))
    return [lon - dn, lat - dl, lon + dn, lat + dl]


def _km(lat1, lon1, lat2, lon2):
    p = math.radians
    a = math.sin(p(lat2 - lat1) / 2) ** 2 + math.cos(p(lat1)) * math.cos(p(lat2)) * math.sin(p(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def _pic(lat, lon, plat, plon, when: str, azimuth, **rest) -> dict:
    d = datetime.fromisoformat(when.replace("Z", "+00:00"))
    dist = round(_km(lat, lon, plat, plon) * 1000)
    facing = FACING[round(azimuth / 45) % 8] if isinstance(azimuth, (int, float)) else None
    taken = f"{d.strftime('%B')} {d.day}, {d.year}"
    return {"date": d.date().isoformat(), "taken": taken, "distance_m": dist, "facing": facing, **rest,
            "quote": f"A street-level photograph taken {taken}, about {dist} meters from this point"
                     + (f", facing {facing}." if facing else ".")}


async def panoramax(lat: float, lon: float, transport=None) -> list[dict]:
    w, s, e, n = _box(lat, lon)
    r = await _req("panoramax", "GET", PANORAMAX, transport, params={"bbox": f"{w},{s},{e},{n}", "limit": 100})
    r.raise_for_status()
    out = []
    for f in r.json().get("features", []):
        p, (plon, plat) = f["properties"], f["geometry"]["coordinates"][:2]
        via = next((link["href"] for link in f.get("links", []) if link.get("rel") == "via"), "https://api.panoramax.xyz")
        lic = p.get("license") or "CC-BY-SA-4.0"
        who = p.get("geovisio:producer") or next((x.get("name") for x in f.get("providers", [])), "") or "unknown"
        out.append(_pic(lat, lon, plat, plon, p["datetime"], p.get("view:azimuth"), url=f"{via}/#focus=pic&pic={f['id']}",
                        image=(f.get("assets", {}).get("sd") or f.get("assets", {}).get("hd") or {}).get("href"),
                        contributor=who, license=lic, source=f"Panoramax, {lic}, by {who}", storable=lic.startswith("CC")))
    return out


async def mapillary(lat: float, lon: float, transport=None) -> list[dict]:
    token = os.environ.get("HUNT_MAPILLARY_TOKEN")
    if not token:
        return []  # off unless a token is set
    w, s, e, n = _box(lat, lon)
    r = await _req("mapillary", "GET", MAPILLARY, transport, params={
        "bbox": f"{w},{s},{e},{n}", "limit": 100, "access_token": token,
        "fields": "id,captured_at,compass_angle,computed_geometry,geometry,thumb_1024_url,creator"})
    r.raise_for_status()
    out = []
    for x in r.json().get("data", []):
        plon, plat = (x.get("computed_geometry") or x["geometry"])["coordinates"][:2]
        when = datetime.utcfromtimestamp(x["captured_at"] / 1000).isoformat() + "+00:00"
        who = (x.get("creator") or {}).get("username") or "unknown"
        out.append(_pic(lat, lon, plat, plon, when, x.get("compass_angle"), url=f"https://www.mapillary.com/app/?pKey={x['id']}",
                        image=x.get("thumb_1024_url"), contributor=who, license="CC BY-SA (Mapillary terms)",
                        source=f"Images from Mapillary, CC BY-SA, by @{who}", storable=False))
    return out


def pick(pics: list[dict], around: str | None, n: int = PICS) -> list[dict]:
    """The nearest picture of each day, then the two days nearest before and after `around` (or the newest n days)."""
    by_day = {}
    for p in sorted(pics, key=lambda p: p["distance_m"]):
        by_day.setdefault(p["date"], p)
    days = sorted(by_day)
    if around:
        chosen = [d for d in days if d <= around][-n // 2:] + [d for d in days if d > around][:n // 2]
    else:
        chosen = days[-n:]
    return [by_day[d] for d in sorted(chosen)]


async def near(lat: float, lon: float, around: str | None = None, transport=None) -> list[dict]:
    """Dated street-level photographs within RADIUS_M of the point, oldest first."""
    return pick(await panoramax(lat, lon, transport) + await mapillary(lat, lon, transport), around)


def _selftest():
    import asyncio
    import json

    import httpx

    def feat(i, when, dlat, az):
        return {"id": f"p{i}", "geometry": {"coordinates": [-73.9855, 40.7580 + dlat]},
                "properties": {"datetime": when, "license": "CC-BY-SA-4.0", "geovisio:producer": "Someone", "view:azimuth": az},
                "assets": {"sd": {"href": f"https://img/{i}.jpg"}}, "links": [{"rel": "via", "href": "https://panoramax.example"}]}
    feats = [feat(1, "2019-05-01T10:00:00+00:00", 0.0001, 0), feat(2, "2023-02-01T10:00:00+00:00", 0.0002, 90),
             feat(3, "2023-02-01T11:00:00+00:00", 0.00005, 200), feat(4, "2025-06-01T10:00:00+00:00", 0.0003, 315),
             feat(5, "2026-01-01T10:00:00+00:00", 0.0001, 180)]

    def answer(req):
        assert req.url.host == "api.panoramax.xyz"  # no Mapillary call without a token
        return httpx.Response(200, json={"features": feats})
    os.environ.pop("HUNT_MAPILLARY_TOKEN", None)
    got = asyncio.run(near(40.7580, -73.9855, "2024-01-01", httpx.MockTransport(answer)))
    assert [p["date"] for p in got] == ["2019-05-01", "2023-02-01", "2025-06-01", "2026-01-01"], got
    p = got[1]
    assert p["url"] == "https://panoramax.example/#focus=pic&pic=p3" and p["distance_m"] == 6 and p["facing"] == "south", p
    assert p["storable"] and "Panoramax, CC-BY-SA-4.0, by Someone" == p["source"]
    assert p["quote"] == "A street-level photograph taken February 1, 2023, about 6 meters from this point, facing south.", p
    print("ok", json.dumps(p))


if __name__ == "__main__":
    import asyncio
    import json
    import sys
    if sys.argv[1:] == ["selftest"]:
        _selftest()
    else:
        for x in asyncio.run(near(float(sys.argv[1]), float(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None)):
            print(json.dumps(x))
