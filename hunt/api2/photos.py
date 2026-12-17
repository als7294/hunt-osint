"""What pictures say: ExifTool's reading of saved files, and the reverse search of an account's public profile photo.

  POST /api/cases/{slug}/exif                   {read, carrying, serial_ties: [{serial, accounts}], gps: [...], missing}
  POST /api/cases/{slug}/photo-search {url}     {photo, searched, cached, candidates: [url], skipped}
       url: one account already in the case; only its public profile photo's address goes to Google Lens, Bing, TinEye
"""

import asyncio

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import exif, photosearch
from ..app import _case


async def post_exif(req: Request):
    c = _case(req)
    return JSONResponse(await asyncio.to_thread(exif.scan, c))


async def post_photo_search(req: Request):
    c = _case(req)
    url = ((await req.json()) or {}).get("url")
    if not isinstance(url, str) or not url.startswith("http"):
        raise HTTPException(400, "send {url}: an account in this case")
    return JSONResponse(await photosearch.run(c, url))


ROUTES = [Route("/api/cases/{slug}/exif", post_exif, methods=["POST"]),
          Route("/api/cases/{slug}/photo-search", post_photo_search, methods=["POST"])]
