"""POST /api/intake: an assignment sheet → the new-case form's fields (hunt/intake.py read()). Nothing is saved: she
checks the fields and submits the form. The sheet comes as JSON {text} (pasted), JSON {file: base64, filename} (a PDF or
picture), or a multipart `file` once the app's guard lets multipart through on /api/intake (hunt/app.py Guard).
"""

import base64
import binascii

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import intake
from ..app import _body, _case

MAX_BYTES = 25 << 20


async def post_intake(req: Request):
    if req.headers.get("content-type", "").startswith("multipart/"):
        form = await req.form(max_files=1)
        f = form.get("file")
        if f is None or not hasattr(f, "read"):
            raise HTTPException(400, "send the sheet as a file field named 'file', or JSON {text}")
        data = await f.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES:
            raise HTTPException(400, "the sheet must be a file under 25 MB")
        return JSONResponse(await intake.read(data, f.filename or ""))
    try:
        body = await req.json()
    except ValueError:
        raise HTTPException(400, "body must be JSON {text} or a multipart file")
    if isinstance(body, dict) and isinstance(body.get("file"), str):
        try:
            data = base64.b64decode(body["file"].split(",", 1)[-1], validate=True)  # a data: URL or bare base64
        except (binascii.Error, ValueError):
            raise HTTPException(400, "file must be base64")
        if not data or len(data) > MAX_BYTES:
            raise HTTPException(400, "the sheet must be a file under 25 MB")
        return JSONResponse(await intake.read(data, str(body.get("filename") or "")))
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str) or not text.strip() or len(text) > 200_000:
        raise HTTPException(400, "text must be the sheet's text (under 200,000 characters)")
    return JSONResponse(await intake.read(text=text))


async def subject_file(req: Request):
    """GET: the case's subject file (what the TLO report or sheet said); POST {the intake result}: keep it on the case.
    Fields: intake.SUBJECT_FILE. Send it right after POST /api/cases."""
    c = _case(req)
    if req.method == "POST":
        b = await _body(req)
        return JSONResponse(intake.save_subject_file(c, intake.strip_fields(b)))
    return JSONResponse(intake.subject_file(c))


ROUTES = [Route("/api/intake", post_intake, methods=["POST"]),
          Route("/api/cases/{slug}/subject-file", subject_file, methods=["GET", "POST"])]
