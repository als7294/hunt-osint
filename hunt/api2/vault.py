"""Accounts (hunt/vault.py): which platforms the Hunt Browser is signed in to. Never a cookie value.

GET  /api/accounts[?check=1]              → [{platform, label, status: connected|not_connected|reconnect, last_used, login}]
POST /api/accounts/{platform}/disconnect  → the same list
POST /api/accounts/{platform}/connect {username, password} → {status: connected|code|human|wrong, message, handle?, how?, tab?}
POST /api/accounts/{platform}/connect/code {code}        → the same (409 when no sign-in waits for a code)
     Instagram, Facebook, TikTok. The password is used once by Hunt's browser and never stored, logged or echoed.
(Not /api/vault: api2/lists.py serves the people vault there.)
POST /api/accounts/google/ghunt             → {connected, message}: after she signed in to Google in the live panel
     (POST /api/browser/tabs {platform: "google"} opens Google's own sign-in page), GHunt's sign-in is built from that
     session (vault.google_ghunt): no paste, no token in any answer.
Signing in is done by a person in the live panel: POST /api/browser/tabs {platform}. Settings never asks for a password.
"""

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import vault
from ..app import _body


async def status(req: Request):
    return JSONResponse(await vault.status(check=req.query_params.get("check") == "1"))


async def disconnect(req: Request):
    platform = req.path_params["platform"]
    if platform not in vault.SITES:
        raise HTTPException(404, "no such platform")
    await vault.disconnect(platform)
    return JSONResponse(await vault.status())


async def connect(req: Request):
    platform, b = req.path_params["platform"], await _body(req)
    if platform not in vault.CONNECT:
        raise HTTPException(404, f"connecting by password works for {', '.join(sorted(vault.CONNECT))}")
    user, password = b.get("username"), b.get("password")
    if not (isinstance(user, str) and user.strip() and isinstance(password, str) and password):
        raise HTTPException(400, "give a username and a password")
    return JSONResponse(await vault.connect(platform, user.strip(), password))  # the password goes no further


async def code(req: Request):
    platform, b = req.path_params["platform"], await _body(req)
    if platform not in vault.CONNECT:
        raise HTTPException(404, "no such platform")
    if not (isinstance(b.get("code"), (str, int)) and str(b["code"]).strip()):
        raise HTTPException(400, "give the code")
    try:
        return JSONResponse(await vault.submit_code(platform, str(b["code"])))
    except LookupError as e:
        raise HTTPException(409, str(e))


async def google_ghunt(req: Request):
    return JSONResponse(await vault.google_ghunt())


ROUTES = [Route("/api/accounts/google/ghunt", google_ghunt, methods=["POST"]),
          Route("/api/accounts/{platform}/connect", connect, methods=["POST"]),
          Route("/api/accounts/{platform}/connect/code", code, methods=["POST"]),
          Route("/api/accounts", status, methods=["GET"]), Route("/api/accounts/{platform}/disconnect", disconnect, methods=["POST"])]
