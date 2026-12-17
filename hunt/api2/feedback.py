"""Beta notes: the investigator writes what's wrong or missing from any screen; the owner reads them.

  POST /api/feedback {screen, note, case?}  → {ok, id}; one JSON line appended to $HUNT_HOME/feedback.jsonl
  GET  /api/feedback                       → {feedback: [{id, ts, screen, note, case}]}, newest first
  GET  /api/help/guide.pdf                 → her guide , opened in a tab
"""

import json
import threading
from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .. import case as casemod
from ..app import _body
from ..seed import now

LOCK = threading.Lock()  # one writer at a time, so lines never interleave


def _file():
    return casemod.HOME / "feedback.jsonl"


def _read() -> list[dict]:
    f = _file()
    if not f.exists():
        return []
    out = []
    for line in f.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue  # a half-written line from a crash: skip it, keep the rest
    return out


async def post_feedback(req: Request):
    b = await _body(req)
    screen, note, case = b.get("screen"), b.get("note"), b.get("case")
    if not isinstance(note, str) or not note.strip() or len(note) > 10_000:
        raise HTTPException(400, "note must be text (under 10,000 characters)")
    if not isinstance(screen, str) or len(screen) > 200 or (case is not None and (not isinstance(case, str) or len(case) > 200)):
        raise HTTPException(400, "screen must be text; case, if given, a case name")
    with LOCK:
        entry = {"id": len(_read()) + 1, "ts": now(), "screen": screen.strip(), "note": note.strip(), "case": case}
        _file().parent.mkdir(parents=True, exist_ok=True)
        with open(_file(), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return JSONResponse({"ok": True, "id": entry["id"]})


async def get_feedback(req: Request):
    return JSONResponse({"feedback": _read()[::-1]})


GUIDE = Path(__file__).resolve().parents[2] / "docs" / "Hunt-guide.pdf"


async def guide(req: Request):
    """The guide, inline so the browser shows it in its own tab (the top bar's Help)."""
    if not GUIDE.is_file():
        raise HTTPException(404, "the guide isn't in this copy of Hunt")
    return FileResponse(GUIDE, media_type="application/pdf", headers={"content-disposition": 'inline; filename="Hunt-guide.pdf"'})


ROUTES = [Route("/api/feedback", post_feedback, methods=["POST"]), Route("/api/feedback", get_feedback),
          Route("/api/help/guide.pdf", guide)]
