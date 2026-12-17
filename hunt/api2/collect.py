"""Collect a case's confirmed profiles (hunt/collect.py) as a job.

POST /api/cases/{slug}/collect {accounts?: [url…], url?: url, fresh?: false, steps?: ["free"|"signed", …], media?: false} → {job}
     Post details and each post's display image only; media: true also saves the original videos and full-size photos
     (only when she asks to preserve them).
     No accounts and no url: every account marked "him". A profile url collects that profile; a post url saves that post.
     The same job then reviews the footage (quickscan.review) for what the case looks for.
     Events on GET /api/jobs/{id}/events: stage, source (running/found/failed, with saved/total: "412 of 1,030 saved"),
     log, needs_human {platform, reason, tab}, done.
GET  /api/instagram/status → collect.ig_status(): {mode: "signed in"|"signed out"|"paused"|"off", signed_in, resumes
     (HH:MM), session, lines: [{exit, resting_until, why, next_in}]} for Settings / status
GET  /api/cases/{slug}/collect → {accounts: [{account_url, platform, posts, media, media_pending, listed_at, complete,
     via, count}]}  (Hunt is free: no paid route, no money lines)
"""

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import collect, extension
from ..app import _body, _case, _new_job
from . import quickscan


def _targets(c, b: dict) -> list[str]:
    urls = [b["url"]] if b.get("url") else b.get("accounts") or extension.confirmed(c)
    if not isinstance(urls, list) or not all(isinstance(u, str) and u.startswith(("http://", "https://")) for u in urls):
        raise HTTPException(400, "accounts must be a list of http(s) addresses")
    urls = [u for u in urls if collect.platform_of(u)]
    if not urls:
        raise HTTPException(400, "no profile or post on a platform Hunt collects (Instagram, TikTok, X, Facebook, YouTube, "
                                 "Threads, LinkedIn)")
    return urls


async def start(req: Request):
    c, b = _case(req), await _body(req)
    urls, d = _targets(c, b), c.details()
    return _new_job(req, c.name, "collect", lambda job: quickscan.review(
        c, urls, job, d["look_for"], d.get("limits") or "", d.get("injury_date"),
        fresh=b.get("fresh") is True,
        steps=b.get("steps"), media=b.get("media") is True))


async def state(req: Request):
    c = _case(req)
    out = collect.status(c)
    return JSONResponse(out)


async def instagram_status(req: Request) -> JSONResponse:
    return JSONResponse(await collect.ig_status())


ROUTES = [Route("/api/cases/{slug}/collect", start, methods=["POST"]), Route("/api/cases/{slug}/collect", state, methods=["GET"]),
          Route("/api/instagram/status", instagram_status, methods=["GET"])]
