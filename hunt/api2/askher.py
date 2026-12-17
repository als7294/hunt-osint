"""API for the one question Hunt asks the investigator when look-alike accounts can't be told apart (hunt/tellapart.py).

- GET  /api/cases/{slug}/question  → {question: {id, text, kind, about: [url]} | null, gaps: [...]}: what Hunt needs from
                                     her now (null when the file can still settle it, or nothing is left to ask)
- POST /api/cases/{slug}/question  {id, answer} → {id, status, added}: her answer (stored and added as a seed or a person
                                     she knows); {id, dismiss: true} or an empty answer dismisses it, never asked again;
                                     {id, undo: true} → {id, status: "undone", removed} takes an answer back.
                                     GET also returns answered: [{id, text, answer, added, status}], newest first
"""

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import search, tellapart
from ..app import _body, _case


async def get_question(req: Request):
    c = _case(req)
    report = search.build(c)
    return JSONResponse({"question": tellapart.question_kept(c, report), "gaps": tellapart.gaps(c, report), "answered": tellapart.answered(c)})


async def post_answer(req: Request):
    c, body = _case(req), await _body(req)
    qid, text = body.get("id"), "" if body.get("dismiss") is True else body.get("answer")
    if not isinstance(qid, str) or not isinstance(text, (str, type(None))):
        return JSONResponse({"error": "id and answer (text) or dismiss: true are needed"}, status_code=400)
    try:
        if body.get("undo") is True:  # she was wrong: the answer and what it added are taken back
            return JSONResponse(tellapart.undo(c, qid))
        q = tellapart.question_kept(c, search.build(c))  # its words, kept with her answer for the list of past answers
        return JSONResponse(tellapart.answer(c, qid, text, q["text"] if q and q["id"] == qid else None))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


ROUTES = [Route("/api/cases/{slug}/question", get_question), Route("/api/cases/{slug}/question", post_answer, methods=["POST"])]
