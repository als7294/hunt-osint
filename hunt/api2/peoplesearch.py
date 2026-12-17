"""People-search pages (hunt/peoplesearch.py): the detective reads them in the Hunt browser; she can also paste one back.

- GET  /api/cases/{slug}/people-search        → {links: [{site, url}], read: [{site, listings, fitting}]}
- POST /api/cases/{slug}/people-search {site, text}  (the page's text, or its saved HTML)
      → {listings, fitting, seeds: [{kind, value}], job?}: the fitting listings' details become seeds, and when there are
        any a job searches them at once and runs the detective's next pass
"""

import json

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import peoplesearch
from ..app import _body, _case, _new_job

MAX_PAGE = 2_000_000  # characters of a pasted or saved page


async def get_links(req: Request):
    c = _case(req)
    return JSONResponse({"links": peoplesearch.links(c), "read": json.loads(c.meta(peoplesearch.KEY) or "[]")})


async def paste(req: Request):
    c = _case(req)
    b = await _body(req)
    text, site = str(b.get("text") or "")[:MAX_PAGE], str(b.get("site") or "a people-search page")[:60]
    if not text.strip():
        return JSONResponse({"error": "paste the page's text, or its saved HTML"}, status_code=400)
    got = peoplesearch.take(c, site, text)
    if got["seeds"]:
        from .. import detective, search
        from ..seed import Seed
        seeds = [Seed(s["kind"], s["value"]) for s in got["seeds"]]

        async def work(job):
            await search.fan_out(c, seeds, job.emit)
            await detective.think(c, job.emit, f"after a {site} page")
        got["job"] = json.loads(_new_job(req, c.name, "search", work).body)["job"]
    return JSONResponse(got)


ROUTES = [Route("/api/cases/{slug}/people-search", get_links),
          Route("/api/cases/{slug}/people-search", paste, methods=["POST"])]
