"""Settings → Accounts slots for the Google and X lookups (hunt/lookups.py). No answer ever carries a cookie or token.

- GET    /api/lookups                 → {google: {installed, connected, message}, x: {installed, accounts: [name], message}}
- POST   /api/lookups/google  {encoded} → {connected, message}: GHunt's companion-extension export, pasted once
- POST   /api/lookups/google/disconnect → {connected: false}
- POST   /api/lookups/x  {name?, cookies} → {ok, name | message}: an X account's cookies ('auth_token=…; ct0=…')
- POST   /api/lookups/x/{name}/remove   → {accounts}
"""

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import lookups
from ..app import _body


async def status(req: Request):
    return JSONResponse({"google": lookups.google_status(), "x": lookups.x_status()})


async def google_in(req: Request):
    body = await _body(req)
    if not isinstance(body.get("encoded"), str) or not body["encoded"].strip():
        return JSONResponse({"connected": False, "message": "paste what GHunt's extension exports"}, status_code=400)
    return JSONResponse(await lookups.google_connect(body["encoded"]))


async def google_out(req: Request):
    await lookups.google_disconnect()
    return JSONResponse({"connected": False})


async def x_in(req: Request):
    body = await _body(req)
    if not isinstance(body.get("cookies"), str):
        return JSONResponse({"ok": False, "message": "paste the account's cookies"}, status_code=400)
    got = lookups.x_add(str(body.get("name") or ""), body["cookies"])
    return JSONResponse(got, status_code=200 if got["ok"] else 400)


async def x_out(req: Request):
    lookups.x_remove(req.path_params["name"])
    return JSONResponse({"accounts": lookups.x_status()["accounts"]})


ROUTES = [Route("/api/lookups", status), Route("/api/lookups/google", google_in, methods=["POST"]),
          Route("/api/lookups/google/disconnect", google_out, methods=["POST"]), Route("/api/lookups/x", x_in, methods=["POST"]),
          Route("/api/lookups/x/{name}/remove", x_out, methods=["POST"])]
