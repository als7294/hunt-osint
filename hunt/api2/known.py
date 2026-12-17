"""API for the "What we know" tab: what their own posts say about them, as the profile report words it, and her call
on each line.

- GET  /api/cases/{slug}/profile-lines → {work, school, vehicles, hometown, area: [{id, text, decision}], rejected:
                                         [{id, kind, text}]}: described sentences, each with its link in brackets at the
                                         end ("A video posted March 3, 2026 says: “…” (url)."). The same lines as the
                                         report (report.profile_lines, area_sentence, hometown_sentence). decision is
                                         "right" once she confirmed it (the text then has no "possible"), else null;
                                         the ones she called not right are in `rejected`, for her undo.
- POST /api/cases/{slug}/profile-lines {id, decision: "right" | "not right" | null} → {id, decision, job?}: her call, kept in
                                         case meta `fact_decisions` (hunt/factcalls.py); null takes it back. `job` is the
                                         investigator's re-plan after it (detective.after_fact_call), when one started.
"""

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import factcalls, search
from ..app import _body, _case, _replan, _report


async def _lines(req: Request, c) -> dict:
    rep = await _report(req, c)
    p = rep.get("profile") or {}
    one = lambda s: [s] if s else []
    return {"area": one(rep.get("area_line")), "hometown": one(rep.get("hometown_line")), "work": p.get("work") or [],
            "school": p.get("school") or [], "vehicles": p.get("vehicles") or []}


async def get_profile_lines(req: Request):
    c = _case(req)
    ds = factcalls.decisions(c)
    out = {k: [{"id": (i := factcalls.fact_id(k, t)), "text": t, "decision": (ds.get(i) or {}).get("decision")} for t in v]
           for k, v in (await _lines(req, c)).items()}
    return JSONResponse(out | {"rejected": [{"id": i, "kind": d["kind"], "text": d["text"]} for i, d in ds.items() if d["decision"] == "not right"]})


async def post_profile_line(req: Request):
    c, b = _case(req), await _body(req)
    fid, decision = b.get("id"), b.get("decision")
    kind = str(fid or "").partition(":")[0]
    was = factcalls.decisions(c).get(fid)
    text = next((t for t in (await _lines(req, c)).get(kind, []) if factcalls.fact_id(kind, t) == fid), None) or (was or {}).get("text")
    if not text:
        return JSONResponse({"error": "no such line"}, status_code=400)
    snap = await search.snapshot(c)  # the plain fact, where Hunt knows it: the investigator's lock-in reads it (steer)
    job = search.employer(c) or {}
    value = (snap.get(kind) or {}).get("place") if kind in ("area", "hometown") \
        else job.get("name") if kind == "work" and job.get("name") and job["name"].lower() in text.lower() else None
    try:
        out = factcalls.decide(c, kind, text, decision, value or (was or {}).get("value"))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    from .. import detective  # her call, or its undo, steers the investigator (steer eaac17f): a re-plan job, which waits
    if run := getattr(detective, "after_fact_call", None):  # its turn behind a running job; absent until steer's side merges
        out["job"] = _replan(req, c, "after a fact call", lambda emit, pause=None: run(c, emit, pause=pause))
    return JSONResponse(out)


ROUTES = [Route("/api/cases/{slug}/profile-lines", get_profile_lines),
          Route("/api/cases/{slug}/profile-lines", post_profile_line, methods=["POST"])]
