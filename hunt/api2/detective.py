"""API for the AI detective (hunt/detective.py).

- GET  /api/cases/{slug}/next       → {note, moves: [{text, status, found, at, why?}], updated}: what Hunt thinks next
                                    (note null before a pass); a pass runs on its own after each search and each choice
- POST /api/cases/{slug}/detective  → {job}: one pass now; events "move"
- GET  /api/cases/{slug}/trail      → [{ts, text}]: every step in plain English ("How we found them")
- POST /api/cases/{slug}/mentions   → {job}: the Internet Mining Search (pages that name the person beyond their accounts)
- GET  /api/cases/{slug}/mentions   → {ran_at, queries, mentions, name_and_city, name_only} ({} before a run); each mention
                                    carries `keep` (True kept, False skipped, None undecided)
- POST /api/cases/{slug}/mentions/keep  {url, keep: true|false|null} → {url, keep}
- POST /api/cases/{slug}/suggestions/no  {value} → {value, no: [every value she declined]}: a "Hunt noticed" suggestion
                                    she answered No: kept on the case, never dug by the investigator
"""

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import detective
from ..app import _body, _case, _new_job


async def get_trail(req: Request):
    return JSONResponse(detective.trail(_case(req)))


async def get_next(req: Request):
    return JSONResponse(detective.next_state(_case(req)))


async def start(req: Request):
    c = _case(req)
    return _new_job(req, c.name, "detective", lambda job: detective.think(c, job.emit, "when asked"))


async def suggestion_no(req: Request):
    from starlette.exceptions import HTTPException
    b = await _body(req)
    v = b.get("value")
    if not isinstance(v, str) or not v.strip() or len(v) > 500:
        raise HTTPException(400, "value must be the suggestion's text")
    return JSONResponse({"value": v.strip(), "no": detective.set_suggest_no(_case(req), v)})


async def get_mentions(req: Request):
    return JSONResponse(detective.load_mentions(_case(req)))


async def run_mentions(req: Request):
    c = _case(req)
    return _new_job(req, c.name, "mentions", lambda job: detective.mentions(c, job.emit))


async def keep(req: Request):
    c, body = _case(req), await _body(req)
    if not isinstance(body.get("url"), str) or body.get("keep") not in (True, False, None):
        return JSONResponse({"error": "url and keep (true, false or null) are needed"}, status_code=400)
    return JSONResponse(detective.keep_mention(c, body["url"], body.get("keep")))


ROUTES = [Route("/api/cases/{slug}/mentions/keep", keep, methods=["POST"]), Route("/api/cases/{slug}/mentions", get_mentions), Route("/api/cases/{slug}/mentions", run_mentions, methods=["POST"]),
          Route("/api/cases/{slug}/trail", get_trail), Route("/api/cases/{slug}/next", get_next), Route("/api/cases/{slug}/detective", start, methods=["POST"]),
          Route("/api/cases/{slug}/suggestions/no", suggestion_no, methods=["POST"])]
