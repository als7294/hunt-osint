"""Clean a document (hunt/sanitize.py), for the home screen's "Clean a document":

  POST /api/sanitize   JSON {file: base64 or data: URL, filename}, or a multipart `file` once the app's guard lets
                       multipart through on /api/sanitize → {name, url, removed, by_kind: {NAME, DOB, ADDRESS, PHONE, EMAIL,
                       CLAIM, SSN, DATE, LINK}, notes}
  GET  /api/sanitize/{id}/{name}   the cleaned file (attachment)

PDF in → PDF out, Word (.docx) in → .docx out, text in → .txt out; a .doc is refused (save it as .docx). Cleaned copies are
kept under HUNT_HOME/sanitized for a day, then removed; the original is never stored.
"""

import base64
import binascii
import re
import secrets
import shutil
import time

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .. import case as casemod, report, sanitize
from ..app import _body

MAX_BYTES = 40 << 20
KEEP_S = 24 * 3600
ID = re.compile(r"[A-Za-z0-9_-]{16,40}")


def _dir():
    return casemod.HOME / "sanitized"


async def post_sanitize(req: Request):
    if req.headers.get("content-type", "").startswith("multipart/"):
        form = await req.form(max_files=1)
        f = form.get("file")
        if f is None or not hasattr(f, "read"):
            raise HTTPException(400, "send the document as a file field named 'file'")
        data, name = await f.read(MAX_BYTES + 1), f.filename or ""
    else:
        try:
            body = await req.json()
            data = base64.b64decode(str(body.get("file") or "").split(",", 1)[-1], validate=True)
        except (ValueError, binascii.Error, AttributeError):
            raise HTTPException(400, "send the document as a file")
        name = str(body.get("filename") or "")
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(400, "the document must be a file under 40 MB")
    if name.lower().endswith(".doc"):
        raise HTTPException(400, "old Word files (.doc) can't be read: open it in Word and save it as .docx")
    try:
        out = await sanitize.clean(data, name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    for old in _dir().glob("*") if _dir().is_dir() else []:  # yesterday's copies go
        if time.time() - old.stat().st_mtime > KEEP_S:
            shutil.rmtree(old, ignore_errors=True)
    sid = secrets.token_urlsafe(18)
    safe = re.sub(r"[^\w. -]+", "_", out["name"]).strip() or "cleaned"
    (_dir() / sid).mkdir(parents=True)
    (_dir() / sid / safe).write_bytes(out["data"])
    removed, by_kind = sanitize.summary(out["counts"])
    return JSONResponse({"name": safe, "url": f"/api/sanitize/{sid}/{safe}", "removed": removed, "by_kind": by_kind,
                         "notes": out["notes"]})


async def get_cleaned(req: Request):
    sid, name = req.path_params["id"], req.path_params["name"]
    path = _dir() / sid / name
    if not ID.fullmatch(sid) or "/" in name or "\\" in name or name.startswith(".") or not path.is_file():
        raise HTTPException(404, "no such cleaned file")
    return FileResponse(path, filename=name)


def cleaned_path(url: str):
    """The file behind a /api/sanitize/{id}/{name} url this computer made, or None."""
    m = re.fullmatch(r"/api/sanitize/([^/]+)/([^/]+)", url or "")
    if not m or not ID.fullmatch(m[1]) or m[2].startswith(".") or "\\" in m[2]:
        return None
    path = _dir() / m[1] / m[2]
    return path if path.is_file() else None


async def keep_as_template(req: Request):
    """POST {kind: "social"|"mining"}: the cleaned copy becomes her template for that report kind (report.template_from_file)
    → {kind, folder, file, title, headings, synopsis_sample}."""
    sid, name = req.path_params["id"], req.path_params["name"]
    path = _dir() / sid / name
    if not ID.fullmatch(sid) or "/" in name or "\\" in name or name.startswith(".") or not path.is_file():
        raise HTTPException(404, "no such cleaned file")
    b = await _body(req)
    try:
        return JSONResponse(report.template_from_file(str(b.get("kind") or ""), path))
    except ValueError as e:
        raise HTTPException(400, str(e))


ROUTES = [Route("/api/sanitize", post_sanitize, methods=["POST"]), Route("/api/sanitize/{id}/{name}", get_cleaned),
          Route("/api/sanitize/{id}/{name}/template", keep_as_template, methods=["POST"])]
