"""The live panel : watch and drive the Hunt Browser's headless tabs from anywhere.

POST /api/browser/tabs {platform?, url?}  → {tab, platform, url}   (a platform opens its sign-in page when not connected)
GET  /api/browser/tabs                    → {tabs: [{tab, platform, url}], paused: {platform: {reason, tab, since}}}
(Not /api/browser/open: the old headed Hunt Browser's route in app.py keeps that name.)
GET  /api/browser/{tab}/stream            → SSE: data {jpeg: base64, width, height, url} per frame
POST /api/browser/{tab}/input {type, …}   → {ok}   (type: click|move|down|up|wheel|key|text|back|forward|reload|goto)
POST /api/browser/{tab}/close             → {ok}
WS   /api/browser/{tab}/ws                → the panel on one held-open connection (fast through the public door):
     out {type: "frame", width, height, url} then the JPEG as binary; in {type: "ack"} after drawing each frame,
     {type: "size", width, height}, and the input events above. One frame in flight at a time.
Typed text is never logged or stored.
"""

import asyncio
import base64
import hmac
import json
import re

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from .. import browser, vault
from ..app import _body

HEARTBEAT = 15


def _tab(req: Request) -> "browser.Tab":
    try:
        return browser.get_tab(req.path_params["tab"])
    except LookupError:
        raise HTTPException(404, "no such tab")


async def open_tab(req: Request):
    b = await _body(req)
    platform, url = b.get("platform"), b.get("url")
    if platform is not None and platform not in vault.SITES:
        raise HTTPException(400, f"platform must be one of {', '.join(vault.SITES)}")
    if url is not None and not (isinstance(url, str) and url.startswith(("http://", "https://"))):
        raise HTTPException(400, "url must be an http(s) address")
    if not (platform or url):
        raise HTTPException(400, "give a platform or a url")
    if platform and not url:
        url = vault.SITES[platform][3] if await vault.connected(platform) else vault.LOGIN[platform]
    t = await browser.tab(platform, url)
    return JSONResponse({"tab": t.id, "platform": t.platform, "url": t.page.url})


async def overview(req: Request):
    return JSONResponse({"tabs": browser.tabs(), "paused": browser.paused()})


async def stream(req: Request):
    t = _tab(req)
    q = await browser.watch(t)

    async def frames():
        try:
            while True:
                try:
                    frame = await asyncio.wait_for(q.get(), HEARTBEAT)
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                while frame is not None and not q.empty():  # only the newest picture counts
                    frame = q.get_nowait()
                if frame is None:  # the tab closed
                    yield "event: closed\ndata: {}\n\n"
                    return
                yield f"data: {json.dumps(frame)}\n\n"
                await asyncio.sleep(SSE_GAP)
        finally:
            await browser.unwatch(t, q)

    return StreamingResponse(frames(), media_type="text/event-stream", headers={"cache-control": "no-store"})


SSE_GAP = 0.15  # seconds between SSE frames at most ~7 a second: SSE can't know when the far end has drawn one


def _ws_allowed(ws: WebSocket) -> bool:
    """The guard's rules for a WebSocket (app.Guard passes non-HTTP connections straight through): an allowed host, its
    own origin, and the sign-in cookie, or the front door's cookie through the public door."""
    from .. import door
    from ..app import COOKIE
    host, origin = ws.headers.get("host", ""), ws.headers.get("origin", "")
    if door.HOST and host == door.HOST:
        return origin == f"https://{door.HOST}" and door.valid(ws.cookies.get(door.COOKIE, ""))
    # a literal loopback host (a rebound domain never is), the page's own origin, and the sign-in cookie
    return bool(re.fullmatch(r"(?:127\.0\.0\.1|localhost):\d+", host)) and origin == f"http://{host}" and \
        hmac.compare_digest(ws.cookies.get(COOKIE, "").encode(), str(ws.app.state.token).encode())


INFLIGHT = 2  # pictures sent before the panel acks one: newest-only still holds, a slow link just gets one more


async def socket(ws: WebSocket):
    """The live panel over one held-open connection. Out: a JSON text message {type: "frame", width, height, url}, then
    that frame's JPEG bytes as a binary message. In: JSON {type: ack} after a frame is drawn, {type: size, width,
    height} to fit the page to the panel, and the input events of POST …/input. At most INFLIGHT frames go before the panel
    acks one, so a slow link carries the newest picture instead of a queue of old ones."""
    if not _ws_allowed(ws):
        await ws.close(code=4403)
        return
    try:
        t = browser.get_tab(ws.path_params["tab"])
    except LookupError:
        await ws.close(code=4404)
        return
    await ws.accept()
    # two pictures in flight, not one: the picture after a typed letter never waits a whole round trip for the previous
    # picture's ack (through the reverse proxy that round trip is the lag the owner felt typing a sign-in, 2026-12-04)
    q, drawn = await browser.watch(t), asyncio.Semaphore(INFLIGHT)

    async def frames():
        while True:
            await drawn.acquire()
            f = await q.get()
            while f is not None and not q.empty():  # only the newest picture counts
                f = q.get_nowait()
            if f is None:
                await ws.close()
                return
            await ws.send_text(json.dumps({"type": "frame", "width": f["width"], "height": f["height"], "url": f["url"]}))
            await ws.send_bytes(base64.b64decode(f["jpeg"]))

    pump = asyncio.ensure_future(frames())
    try:
        while True:
            ev = json.loads(await ws.receive_text())
            kind = ev.get("type") if isinstance(ev, dict) else None
            if kind == "ack":
                if drawn._value < INFLIGHT:  # a stray ack never adds a third slot
                    drawn.release()
            elif kind == "size":
                await browser.resize(t, ev.get("width") or 1280, ev.get("height") or 860)
            else:
                try:
                    await browser.send_input(t, ev)
                except ValueError as e:
                    await ws.send_text(json.dumps({"type": "error", "message": str(e)}))
    except (WebSocketDisconnect, ValueError, TypeError):
        pass
    finally:
        pump.cancel()
        await browser.unwatch(t, q)


async def send(req: Request):
    t, b = _tab(req), await _body(req)
    try:
        await browser.send_input(t, b)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return JSONResponse({"ok": True, "url": t.page.url})


async def close(req: Request):
    await browser.close_tab(req.path_params["tab"])
    return JSONResponse({"ok": True})


ROUTES = [Route("/api/browser/tabs", overview, methods=["GET"]), Route("/api/browser/tabs", open_tab, methods=["POST"]),
          Route("/api/browser/{tab}/stream", stream, methods=["GET"]), Route("/api/browser/{tab}/input", send, methods=["POST"]),
          Route("/api/browser/{tab}/close", close, methods=["POST"]), WebSocketRoute("/api/browser/{tab}/ws", socket)]
