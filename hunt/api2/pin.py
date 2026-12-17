"""The PIN page (hunt/door.py): GET /hunt shows it, POST /hunt/pin {pin} opens Hunt for 30 days on that browser."""

from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse
from starlette.routing import Route

from .. import door

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>Hunt</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #f5f5f7; color: #1d1d1f;
         font: 17px/1.4 -apple-system, "SF Pro Text", "Segoe UI", system-ui, sans-serif; }
  form { width: min(360px, calc(100vw - 48px)); padding: 44px 36px 36px; border-radius: 30px; background: #fff; text-align: center;
         box-shadow: 0 0 0 .5px rgba(0,0,0,.08), 0 24px 60px rgba(0,0,0,.12); }
  h1 { margin: 0 0 6px; font-size: 34px; letter-spacing: -.03em; } p { margin: 0 0 26px; color: #6e6e73; }
  input { width: 100%; box-sizing: border-box; height: 72px; border: 0; border-radius: 20px; background: #f0f0f3; text-align: center;
          font: 600 34px/1 ui-monospace, "SF Mono", Menlo, monospace; letter-spacing: .5em; text-indent: .5em; color: inherit; outline: none; }
  input:focus { box-shadow: 0 0 0 3px rgba(232,25,79,.35); }
  button { margin-top: 16px; width: 100%; height: 56px; border: 0; border-radius: 99px; background: #e8194f; color: #fff;
           font: inherit; font-size: 18px; font-weight: 600; cursor: pointer; } button:active { transform: scale(.98); }
  .no { margin: 18px 0 0; color: #b3261e; font-weight: 600; }
</style>
<form method="post" action="/hunt/pin" autocomplete="off"><h1>Hunt</h1><p>Enter your PIN</p>
<input name="pin" type="password" inputmode="numeric" pattern="[0-9]{4}" maxlength="4" required autofocus aria-label="PIN" __OFF__>
<button type="submit" __OFF__>Open</button>__NOTE__</form></html>"""


def _address(req: Request) -> str:
    """Who is knocking: the address the front web server saw (it puts it first in X-Forwarded-For)."""
    return req.headers.get("x-forwarded-for", "").split(",")[0].strip() or (req.client.host if req.client else "")


def _page(note: str = "", status: int = 200, off: bool = False) -> HTMLResponse:
    html = PAGE.replace("__NOTE__", f'<p class="no" role="alert">{note}</p>' if note else "").replace("__OFF__", "disabled" if off else "")
    return HTMLResponse(html, status, headers={"cache-control": "no-store", "x-robots-tag": "noindex"})


def _wait(seconds: int) -> HTMLResponse:
    return _page(f"Too many wrong tries. Try again in {max(1, round(seconds / 60))} minutes.", 429, off=True)


async def show(req: Request):
    if door.valid(req.cookies.get(door.COOKIE, "")):
        return RedirectResponse("/v2/", 303)
    left = door.locked(_address(req))
    return _wait(left) if left else _page()


async def enter(req: Request):
    who = _address(req)
    if left := door.locked(who):
        return _wait(left)
    typed = (parse_qs((await req.body()).decode("utf-8", "replace")).get("pin") or [""])[0]
    if not door.check(who, typed):
        left = door.locked(who)
        return _wait(left) if left else _page("That PIN isn’t right.", 403)
    r = RedirectResponse("/v2/", 303)
    r.set_cookie(door.COOKIE, door.issue(), max_age=door.DAYS * 86400, httponly=True, samesite="lax", path="/",
                 secure=req.headers.get("x-forwarded-proto", req.url.scheme) == "https")
    return r


ROUTES = [Route("/hunt", show), Route("/hunt/", show), Route("/hunt/pin", enter, methods=["POST"])]
