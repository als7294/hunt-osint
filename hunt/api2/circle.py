"""API for the circle (hunt/circle.py): find a person through the people around them.

- POST /api/cases/{slug}/circle   {known?: "Jane Doe (wife); Tom Doe (brother)"} → {job}: runs the circle as a job
- GET  /api/cases/{slug}/circle   → {people (each with label, how and found: plain words to show as is), by_others, showing_up, home_area, routine, days, side_jobs, around} (last run; {} before)
- GET  /api/cases/{slug}/records-map?state=FL&county=Marion → {state, county, free, paid, blocked} (hunt/recordsmap): the
  public-record sites for the subject's state and county; state and county default to the case's own; &run=1 also
  searches each free site Hunt has a reader for under the subject's name (each item's `results`: {rows, url} or {error})
- POST /api/cases/{slug}/relatives {key, name, relation, accounts, decision: "her" | "not her" | "unsure"} → the stored
  call. Her answer on a possible relative card (the report's `possible_relatives`): That's her makes the person known
  (their accounts' friends lists tie the subject's possible accounts, "possible mother, confirmed by the investigator");
  Not her drops them and their ties. The next build re-scores.
- POST /api/cases/{slug}/asks/{id} {answer: "yes" | "no"} → {started, found, moved}: the ui's confirm on one of
  search.asks(report) (ids "relative:<key>"); the same call as /relatives, in the ui's shape.
- POST /api/cases/{slug}/aliases {key, name, decision: "yes" | "no" | "unsure"} → the stored call (+ {job} on a yes: the
  name is a seed now and is searched like the name). The report's `possible_aliases` are the cards.
- POST /api/cases/{slug}/clues/off {url, type, quote, undo?} → {off: [...]}: her "Not right" on one clue of the account
  at url (type: the clue's type or the tie's kind; quote: its words), or its undo. The next build ignores it; audited.
- Undo any confirm: decision null (or "unsure" on /asks) on /relatives, /aliases or /asks makes it undecided again.
- POST /api/cases/{slug}/family → {job}: the investigator's family search (hunt/circle.family_search). Friends and followers
  come from the signed-in browser through `collect.circle_reads(case)` (Instagram, and Facebook friends; Facebook
  likers aren't read yet); without a sign-in it ranks the relatives, searches their accounts and says the reads were skipped.
"""

import asyncio

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import circle, recordsmap
from ..app import DETECTIVE_S, _body, _case, _new_job, _replan


async def get_circle(req: Request):
    return JSONResponse(circle.load(_case(req)))


async def start(req: Request):
    c, body = _case(req), await _body(req) if await req.body() else {}
    if isinstance(body.get("known"), str):
        circle.set_known(c, body["known"])

    async def work(job):
        await circle.run(c, job.emit)
        if body.get("known"):  # people she typed are a steer: the investigator re-plans with them
            from .. import detective
            try:
                await asyncio.wait_for(detective.after_steer(c, job.emit, "after people they know"), DETECTIVE_S)
            except Exception as e:  # the circle stands without it
                c.audit("detective stopped", {"error": f"{type(e).__name__}: {e}"[:300], "when": "after people they know"})
    return _new_job(req, c.name, "circle", work)


def _reads(c):
    """collect's signed-in reader for followers/likers/follows (collect.circle_reads), or None when it can't load."""
    try:
        from ..collect import circle_reads  # provided by the collect session
    except ImportError:
        return None
    return circle_reads(c)


async def family(req: Request):
    c = _case(req)
    return _new_job(req, c.name, "circle", lambda job: circle.family_search(c, _reads(c), job.emit))


async def relative(req: Request):
    from .. import search
    c, body = _case(req), await _body(req)
    if not (body.get("key") or body.get("name")) or not body.get("name"):
        return JSONResponse({"error": "name is needed"}, status_code=400)
    try:
        out = search.decide_relative(c, body, body.get("decision", ""))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    if body.get("decision") == "her" and body.get("accounts"):  # That's her: their lists read, then the re-plan
        out = {**out, "job": _relative_job(req, c, body["accounts"])}
    return JSONResponse(out)


def _relative_job(req, c, accounts: list[str]) -> str | None:
    from .. import detective
    return _replan(req, c, "after a relative she confirmed", lambda emit, pause=None: detective.after_relative(c, accounts, emit, pause))


async def ask(req: Request):
    from .. import search
    c, body = _case(req), await _body(req)
    key = req.path_params["id"]
    entry = next((r for r in (await search.snapshot(c)).get("possible_relatives") or [] if f"relative:{r['key']}" == key), None)
    try:
        out = await search.answer_ask(c, key, body.get("answer", ""))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    if names := out.pop("search", []):  # a yes on an alias: searched like the name, as a job
        out["job"] = _alias_job(req, c, names)
    elif entry and body.get("answer") == "yes" and entry.get("accounts"):
        out["job"] = _relative_job(req, c, entry["accounts"])
    return JSONResponse(out)


def _alias_job(req, c, names):
    from .. import search
    from ..seed import Seed
    import json
    from starlette.exceptions import HTTPException
    try:  # the job's id; None while another job runs on the case (the name is a seed now: the next search takes it)
        return json.loads(_new_job(req, c.name, "search", lambda job: search.fan_out(c, [Seed("name", n) for n in names], job.emit)).body)["job"]
    except HTTPException:
        return None


async def alias(req: Request):
    from .. import search
    c, body = _case(req), await _body(req)
    if not body.get("name"):
        return JSONResponse({"error": "name is needed"}, status_code=400)
    try:
        out = search.decide_alias(c, body, body.get("decision", ""))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return JSONResponse(out | ({"job": _alias_job(req, c, [body["name"]])} if out["decision"] == "yes" else {}))


async def clue_off(req: Request):
    from .. import search
    c, body = _case(req), await _body(req)
    try:
        return JSONResponse({"off": search.clue_off(c, body.get("url", ""), body.get("type", ""), body.get("quote", ""),
                                                    bool(body.get("undo")))})
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


def _place(c) -> tuple[str | None, str | None]:
    return recordsmap.case_place(c)


async def records_map(req: Request):
    c = _case(req)
    st, county = _place(c)
    st, county = req.query_params.get("state") or st, req.query_params.get("county") or county
    if not st:
        return JSONResponse({"state": None, "county": None, "free": [], "paid": [], "blocked": [],
                             "note": "add the subject's state (a location like 'Ocala, FL') to see its record sites"})
    name = next((s.value for s in c.seeds() if s.kind == "name"), None)
    rel_cities = [p.get("city") for p in circle.known(circle.typed(c)) if p.get("city")]  # relatives' cities
    photos = recordsmap.reference_photo_leads(c, rel_cities)  # booking-photo sources, when the case has a name + DOB
    facts = recordsmap.photo_facts(recordsmap.case_places(c, rel_cities))  # "this state doesn't publish booking photos"
    if req.query_params.get("run") and name:  # search every free site Hunt has a reader for, under the subject's name
        out = await recordsmap.query_place(st, county, name)
        recordsmap.save_run(c, st, county, out)  # her report's records paragraphs name each site searched
        return JSONResponse({"state": st.upper(), "county": county, "photo_sources": photos, "photo_facts": facts, **out})
    return JSONResponse({"state": st.upper(), "county": county, "photo_sources": photos, "photo_facts": facts, **recordsmap.for_place(st, county)})


ROUTES = [Route("/api/cases/{slug}/records-map", records_map), Route("/api/cases/{slug}/circle", get_circle),
          Route("/api/cases/{slug}/circle", start, methods=["POST"]), Route("/api/cases/{slug}/family", family, methods=["POST"]),
          Route("/api/cases/{slug}/relatives", relative, methods=["POST"]),
          Route("/api/cases/{slug}/asks/{id}", ask, methods=["POST"]),
          Route("/api/cases/{slug}/aliases", alias, methods=["POST"]),
          Route("/api/cases/{slug}/clues/off", clue_off, methods=["POST"])]
