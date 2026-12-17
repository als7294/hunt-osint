"""Where the subject has lived, with one-tap looks at each place: GET /api/cases/{slug}/places →
{addresses: [{address, from, to, county, street_view, map, aerial: [{name, url}], viewed}]}.
POST /api/cases/{slug}/places/viewed {address, her_words?} records that she opened a look at that address (once, with
the time) and keeps her own line about what she saw, in the case's meta `places_viewed`: [{address, opened_at, her_words}].
The report may only say a map search was made of an address that is in that list.

From the case's subject file (the TLO drop). Each address is geocoded once (geo.named: Nominatim, cached, 1 a second)
for Street View at its spot and for its county, which picks the county's property viewer (aerial photos, parcel lines)
out of the records map. An address OpenStreetMap doesn't know still gets a map link; its aerial list stays empty.
"""

import json
import re
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import geo, intake, recordsmap
from ..app import _case

STATE = re.compile(r",\s*([A-Z]{2})\b(?:\s+\d{5}(?:-\d{4})?)?\s*$")


def links(address: str, state: str | None, hit: dict | None) -> dict:
    """The looks at one address, from its geocoder hit (or None)."""
    county = m[1].strip() if hit and (m := re.search(r"([^,]+?) County\b", hit.get("label", ""))) else None
    st = state or (m[1] if (m := STATE.search(address)) else None)
    aerial = [{"name": e["name"], "url": e["url"]} for e in recordsmap.lookup(st, county, type="property") if e["county"]] \
        if st and county else []
    return {"county": county, "map": f"https://www.google.com/maps/search/?api=1&query={quote(address)}",
            "street_view": f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={hit['lat']:.6f},{hit['lon']:.6f}" if hit else None,
            "aerial": aerial[:2]}


def viewed(c) -> list[dict]:
    """The addresses she has opened a look at: [{address, opened_at, her_words}] (meta `places_viewed`)."""
    return json.loads(c.meta("places_viewed") or "[]")


async def post_viewed(req: Request):
    c, b = _case(req), await req.json()
    address = str(b.get("address") or "").strip()
    if not address:
        raise HTTPException(400, "address is required")
    rows = viewed(c)
    row = next((r for r in rows if r["address"] == address), None)
    if row is None:  # the first open is the one that counts: a second look doesn't move the time
        row = {"address": address, "opened_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "her_words": ""}
        rows.append(row)
    if "her_words" in b:
        row["her_words"] = str(b["her_words"] or "").strip()[:500]
    c.db.execute("insert or replace into meta values ('places_viewed', ?)", (json.dumps(rows),))
    return JSONResponse(row)


async def get_places(req: Request):
    c = _case(req)
    out, seen = [], {r["address"]: r for r in viewed(c)}
    for a in intake.subject_file(c).get("addresses") or []:
        a = a if isinstance(a, dict) else {"address": str(a)}
        if not a.get("address"):
            continue
        try:
            hit = next(iter(await geo.named(a["address"], country="us")), None)
        except (httpx.HTTPError, OSError, ValueError):  # offline, or the geocoder refused: the map link still works
            hit = None
        out.append({k: a.get(k) for k in ("address", "from", "to")} | links(a["address"], a.get("state"), hit) | {"viewed": seen.get(a["address"])})
    return JSONResponse({"addresses": out})


async def towns(req: Request):
    """GET /api/towns?q=Orlando,Fort Myers → {towns: [...]}: which of the names are US towns, from geo's offline GeoNames table
    (nothing leaves the machine). The search box tags a bare town she types as a place."""
    table = geo._table()
    names = [n.strip() for n in (req.query_params.get("q") or "").split(",") if n.strip()][:20]
    return JSONResponse({"towns": [n for n in names if (geo._key(n), "us") in table]})


ROUTES = [Route("/api/cases/{slug}/places", get_places), Route("/api/cases/{slug}/places/viewed", post_viewed, methods=["POST"]), Route("/api/towns", towns)]
