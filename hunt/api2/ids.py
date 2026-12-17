"""The case's locked-in ID (hunt/recordsmap/lockin.py):

- GET /api/cases/{slug}/id → {locked, candidates}
  locked: the strongest public identifier that agrees with the subject, or null:
    {identifier, kind, site, url, fullname, licence, location, address, business, status, found_at (UTC ISO), dates: {issued, expires, …} (ISO),
     agreed: ["name", "middle name", "town", …], score, strength: "strong"|"possible", quote}
  candidates: the next records that carry an identifier, best first (at most 5, same shape, no quote)
  (no list of lookups for her: the owner 2026-12-05 "i dont want one"; what Hunt couldn't search is in meta ids_not_searched)
- GET /api/cases/{slug}/possible-id → {} or {identifier, type, issuer, state, name, city, issued, expires, status, url,
  checked_at, screenshot, agreed, decision}: the shape the report reads from case meta `public_id` (lockin.public_id);
  decision is "keep" once she kept it, else null
- POST /api/cases/{slug}/possible-id {decision: "keep" | "not it"} → the same object after her answer ("not it" moves
  to the next best record, or {}); saved in the case's decisions, so every computer sees it
"""

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..app import _body, _case
from ..recordsmap import lockin


async def get_id(req: Request):
    c = _case(req)
    found = lockin.candidates(c)
    return JSONResponse({"locked": lockin.lock_in(c), "candidates": found[:5]})


def _possible(c) -> dict:
    """The card's object plus her answer on it: decision "keep" (she kept it) or null (not answered yet)."""
    p = lockin.public_id(c, lockin.lock_in(c))
    if p:
        p["decision"] = "keep" if lockin.decision(c, p["url"]) == "him" else None
    return p


async def get_possible_id(req: Request):
    """The Possible ID card's one object (meta public_id's shape, plus `decision`), or {}: fresh each read."""
    return JSONResponse(_possible(_case(req)))


async def post_possible_id(req: Request):
    """Her answer on the possible ID, saved with the case (the decisions table, like every "That's them"):
    {decision: "keep"} marks the record "him"; {decision: "not it"} marks it "not him", and lock-in moves to the next
    best record or none. Returns the card's object as GET does (a new ID, or {})."""
    c, b = _case(req), await _body(req)
    decision = {"keep": "him", "not it": "not him"}.get(str(b.get("decision") or "").strip().lower())
    p = lockin.public_id(c, lockin.lock_in(c))
    if not decision:
        raise HTTPException(400, 'decision must be "keep" or "not it"')
    if not p:
        raise HTTPException(409, "there is no possible ID on this case")
    c.decide(p["url"], decision, "possible ID card")
    return JSONResponse(_possible(c))


ROUTES = [Route("/api/cases/{slug}/id", get_id), Route("/api/cases/{slug}/possible-id", get_possible_id),
          Route("/api/cases/{slug}/possible-id", post_possible_id, methods=["POST"])]
