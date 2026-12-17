"""The Hunt app: a web server for this machine only, implementing the project notes.

`hunt app` binds 127.0.0.1 on a random port and opens the browser at /login?t=<token>.
Every request passes Guard: exact Host, the launch-token cookie, same-origin writes,
no CORS, a strict CSP. Long work runs as jobs whose events stream over SSE.
"""

import asyncio
import contextlib
import hashlib
import hmac
import importlib
import inspect
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sys
import tempfile
import types
import threading
import urllib.parse
import time
import traceback
import webbrowser
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime, timezone
from importlib.metadata import version
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.datastructures import MutableHeaders, UploadFile
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.middleware import Middleware
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import graph, hindsight, keys, learning, leads, match, people_search, pivot, profile, report, search, sources, vlm
from . import bundle, demo, inbox, minimise, notes, pack, recheck, seen, setup, watch  # the project notes
from . import facebook  # the project notes
from . import api2  # the new frontend's routes 
from . import browser, extension  # the project notes
from . import door  # the PIN front door, when Hunt is reached from outside (HUNT_PUBLIC_HOST)
from .case import DATES, DECISIONS, DETAILS, EVIDENCE_NAME, HOME, KINDS, Case, all_cases, residence
from .match import ICD203, norm_url
from .seed import Seed, detect, from_fields, now
from .sources import voter

STATIC = Path(__file__).parent / "static"
COOKIE = "hunt"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
HIT_STATUSES = ("kept", "not relevant", "in report", "new")  # new: back to undecided (her undo in the Reel)
HEARTBEAT = 15  # seconds between SSE comments on a quiet job
JOB_KEEP = 3600  # seconds a finished job is kept for replay
THROTTLE = 0.25  # seconds between `scan` progress events (~4/s); the latest one wins
IDLE = 600  # a job nobody watches and that saves nothing for this long stops itself
NAMESAKE = 0.2
VERDICTS = [label for _, label in ICD203]


# --- security -------------------------------------------------------------------------------

# What a tab from an earlier start of Hunt shows: each start has its own sign-in link (no script, no outside links)
SIGNED_OUT = ("<!doctype html><meta charset=utf-8><title>Hunt</title><body style=\"font:16px/1.5 system-ui;background:#131418;"
              "color:#F1F2F4;max-width:34em;margin:15vh auto;padding:0 24px\"><h1 style=\"font-size:24px\">Open Hunt again</h1>"
              "<p>You're signed out. Open Hunt again from your sign-in link or the PIN page.</p>")


class Guard:
    """the project notes "Security rules", on every request before any route runs."""

    def __init__(self, app, token: str, port: int):
        self.app, self.token = app, token.encode()
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{h}" for h in self.hosts}
        if door.HOST:  # the front web server passes its own name on: there the PIN stands in for the sign-in link
            self.hosts.add(door.HOST)
            self.origins.add(f"https://{door.HOST}")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def secured(message):
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h.setdefault("x-content-type-options", "nosniff")
                h.setdefault("content-security-policy", CSP)
                h.setdefault("referrer-policy", "no-referrer")
            await send(message)

        if problem := self.problem(Request(scope)):
            status, message = problem
            if scope["method"] == "GET" and not scope["path"].startswith("/api/") and message.startswith("not signed in"):
                return await HTMLResponse(SIGNED_OUT, status)(scope, receive, secured)  # a page load in a stale tab
            return await JSONResponse({"error": message}, status)(scope, receive, secured)
        await self.app(scope, receive, secured)

    def problem(self, req: Request) -> tuple[int, str] | None:
        if req.headers.get("host") not in self.hosts:
            return 403, "wrong host"
        if req.url.path.startswith("/api/capture/"):  # Hunt Capture: extension origin + key, never the cookie
            return extension.problem(req)
        if req.headers.get("sec-fetch-site", "none") not in ("same-origin", "none"):
            return 403, "cross-site request"
        outside, pin_page = bool(door.HOST) and req.headers.get("host") == door.HOST, req.url.path in door.OPEN
        if outside:
            if not pin_page and not door.valid(req.cookies.get(door.COOKIE, "")):
                return 404, "Not Found"  # no door cookie: nothing here says Hunt exists
        elif req.url.path == "/login":
            ok = req.method == "GET" and hmac.compare_digest(req.query_params.get("t", "").encode(), self.token)
            return None if ok else (403, "this sign-in link isn't valid; restart `hunt app`")
        elif not hmac.compare_digest(req.cookies.get(COOKIE, "").encode(), self.token):
            return 403, "not signed in: open Hunt from the link `hunt app` printed"
        if req.method not in ("GET", "HEAD"):
            if req.headers.get("origin") not in self.origins:
                return 403, "cross-origin request"
            if outside and pin_page:
                return None  # the PIN form posts as a plain form
            kind = req.headers.get("content-type", "").split(";")[0].strip().lower()
            want = "multipart/form-data" if req.url.path.endswith(("/media", "/logo", "/facebook", "/reference")) else "application/json"
            if req.url.path in ("/api/intake", "/api/sanitize") and kind == "multipart/form-data":
                want = kind  # a document dropped as a file (assignment sheet, TLO report, one to clean); pasted text still comes as JSON
            if kind != want:
                return 415, f"content type must be {want}"
        return None


async def login(req: Request):
    r = RedirectResponse("/#/me" if req.query_params.get("to") == "me" else "/v2/", 303)  # `hunt me` opens About you
    r.set_cookie(COOKIE, req.app.state.token, httponly=True, samesite="strict", path="/")
    return r


# --- jobs -----------------------------------------------------------------------------------

class Job:
    """A background task whose events are kept for SSE replay."""

    def __init__(self, slug: str, kind: str):
        self.id, self.slug, self.kind = secrets.token_hex(8), slug, kind
        self.events: list[tuple[int, str]] = []  # (id, JSON); id = position + 1
        self.state, self.finished, self.task = "running", False, None
        self.pause = asyncio.Event()
        self.pause.set()
        self._loop, self._thread = asyncio.get_running_loop(), threading.get_ident()
        self._changed = asyncio.Event()
        self._held, self._last_scan = None, 0.0
        self.ended = None  # time.monotonic() when it finished, for pruning
        self.after: list = []  # her steers made while it ran: each starts once it has finished (_replan, post_decision)
        self.watchers, self.unwatched = 0, time.time()  # open /events streams; wall clock, to compare with file times
        self.begun = self.unwatched

    def saved_at(self) -> float:
        """When the case last changed on disk (its db, the db's WAL, a new evidence file); 0 for no case."""
        d = HOME / "cases" / self.slug
        return max((p.stat().st_mtime for p in (d / "case.db", d / "case.db-wal", d / "evidence") if p.exists()), default=0) \
            if self.slug else 0

    def stop(self, why: str = "cancelling"):
        """Her Cancel: wake a paused job and cancel its task."""
        self.pause.set()
        self.task.cancel()
        self.state = "cancelled"
        self.emit({"type": "log", "message": why})

    def stop_if_idle(self, now: float) -> bool:
        """Nobody on the page for IDLE and nothing saved for IDLE: stop. A job still saving keeps going, even unwatched."""
        if self.finished or self.watchers or now - self.unwatched < IDLE or now - max(self.saved_at(), self.begun) < IDLE:
            return False
        with contextlib.suppress(Exception):  # the audit line must not keep a stuck job alive
            Case.open(self.slug).audit("stopped: nobody watching", {"job": self.id, "kind": self.kind})
        self.stop("stopped: nobody watching")
        return True

    def emit(self, event: dict):
        """Plain and non-blocking; safe to call from worker threads."""
        if threading.get_ident() != self._thread:
            self._loop.call_soon_threadsafe(self._add, event)
        else:
            self._add(event)

    def _add(self, event: dict):
        if event.get("type") == "scan":
            t = time.monotonic()
            if t - self._last_scan < THROTTLE:
                self._held = event  # sent before the next other event, or replaced by a newer one
                return
            self._last_scan, self._held = t, None
        elif self._held:
            held, self._held = self._held, None
            self._append(held)
        self._append(event)

    def _append(self, event: dict):
        self.events.append((len(self.events) + 1, json.dumps(event, ensure_ascii=False, default=str)))
        self._changed.set()
        self._changed = asyncio.Event()

    RUNNING = 0  # a case's jobs running now, kept in HOME/running.txt so a deploy waits for them (scripts/deploy-pc.sh)
    LIVE: set = set()  # those jobs; counted, not added and subtracted, so a missed finally can't leave the count stuck

    @classmethod
    def _note(cls):
        cls.LIVE = {j for j in cls.LIVE if not j.finished and not (j.task and j.task.done())}
        cls.RUNNING = len(cls.LIVE)
        with contextlib.suppress(OSError):
            (HOME / "running.txt").write_text(str(cls.RUNNING))

    async def _watch(self):
        while not self.finished:
            await asyncio.sleep(60)
            self.stop_if_idle(time.time())

    def start(self, work):
        """Run `work(job)` (a coroutine function) as this job's task."""
        self.begun = time.time()  # a job that hasn't saved yet counts from its start
        if self.slug:
            Job.LIVE.add(self)
            Job._note()

        async def go():
            try:
                await work(self)
                self.state = "done"
                self.emit({"type": "done", "ok": True})
            except asyncio.CancelledError:
                self.state = "cancelled"
                self.emit({"type": "error", "message": "cancelled"})
            except Exception as e:  # the job fails, the server doesn't
                self.state = "failed"
                at = next((f"{Path(f.filename).name}:{f.lineno}" for f in reversed(traceback.extract_tb(e.__traceback__))
                           if "/hunt/" in f.filename.replace("\\", "/")), None)  # Hunt's own line that raised it
                self.emit({"type": "error", "message": f"{type(e).__name__}: {e}", **({"at": at} if at else {})})
            finally:
                self.finished, self.ended = True, time.monotonic()
                self._changed.set()
                if self.slug:
                    Job.LIVE.discard(self)
                    Job._note()
                for then in self.after:  # a steer that waited: started now, never dropped
                    try:
                        nxt = then()
                    except Exception as e:  # noqa: BLE001  one failed start must not stop the next
                        print(f"hunt: a steer that waited for job {self.id} did not start: {type(e).__name__}: {e}", flush=True)
                        continue
                    if nid := getattr(nxt, "id", nxt):  # the screen follows it like any job (ui walk, 2026-12-05)
                        self._append({"type": "next", "job": nid})
        self.task = asyncio.create_task(go())
        if self.slug:
            self._watcher = asyncio.create_task(self._watch())  # kept, so the loop doesn't drop it
        return self


def _active(req: Request, slug: str) -> Job | None:
    return next((j for j in req.app.state.jobs.values() if j.slug == slug and not j.finished), None)


def _job(req: Request) -> Job:
    job = req.app.state.jobs.get(req.path_params["id"])
    if not job:
        raise HTTPException(404, "no such job")
    return job


EXPORTS = {"download", "update", "accounts summary"}  # jobs that only build files from what the case holds


Job._note()  # a fresh start: nothing is running (a crash may have left a count behind)


def _new_job(req: Request, slug: str, kind: str, work) -> JSONResponse:
    act = _active(req, slug)  # an export only reads what is saved, so it may run beside a pull or search
    if act and not (kind in EXPORTS and act.kind not in EXPORTS):  # "Make the document" shouldn't wait for the reading)
        raise HTTPException(409, "this case already has a job running")
    if kind not in EXPORTS and (why := Case.open(slug).blocked()):  # a case she closed: no new reads, but she exports it
        raise HTTPException(409, why)
    jobs = req.app.state.jobs
    for old in [k for k, j in jobs.items() if j.finished and time.monotonic() - j.ended > JOB_KEEP]:
        del jobs[old]  # finished jobs stay an hour for SSE replay, then go
    job = Job(slug, kind)
    req.app.state.jobs[job.id] = job
    job.start(work)
    return JSONResponse({"job": job.id})


async def job_events(req: Request):
    job = _job(req)
    try:
        sent = int(req.headers.get("last-event-id") or req.query_params.get("last_event_id") or 0)
    except ValueError:
        sent = 0

    async def stream():
        nonlocal sent
        job.watchers += 1
        try:
            while True:
                changed = job._changed
                new = job.events[sent:]
                for i, data in new:
                    yield f"id: {i}\ndata: {data}\n\n"
                    sent = i
                if new:
                    continue
                if job.finished:
                    return
                try:
                    await asyncio.wait_for(changed.wait(), HEARTBEAT)
                except TimeoutError:
                    yield ": heartbeat\n\n"
        finally:  # she left the page (or the stream ended): the idle clock starts when the last one goes
            job.watchers -= 1
            if not job.watchers:
                job.unwatched = time.time()

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"cache-control": "no-store"})


async def job_control(req: Request):
    job, action = _job(req), req.path_params["action"]
    if action not in ("pause", "resume", "cancel"):
        raise HTTPException(404, "no such action")
    if not job.finished:
        if action == "pause":
            job.pause.clear()
            job.state = "paused"
        elif action == "resume":
            job.pause.set()
            job.state = "running"
        else:
            job.stop()
            return JSONResponse({"state": job.state})
        job.emit({"type": "log", "message": {"pause": "paused", "resume": "resumed"}[action]})
    return JSONResponse({"state": job.state})


# --- helpers --------------------------------------------------------------------------------

def _case(req: Request) -> Case:
    try:
        return Case.open(req.path_params["slug"])
    except LookupError:
        raise HTTPException(404, "no such case")


async def _body(req: Request) -> dict:
    try:
        body = await req.json()
    except ValueError:
        raise HTTPException(400, "body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "body must be a JSON object")
    return body


def _module(name: str):
    """hunt.posts / hunt.scan, built separately; None until they're installed."""
    try:
        return importlib.import_module(f"hunt.{name}")
    except ImportError:
        return None


def _needs(*names: str) -> list:
    mods = [_module(n) for n in names]
    if not all(mods):
        raise HTTPException(501, "posts and media scanning aren't installed in this build yet")
    return mods


async def _call(fn, *args, **kw):
    """Await an async function; run a plain one in a worker thread so the server stays responsive."""
    if inspect.iscoroutinefunction(fn):
        return await fn(*args, **kw)
    return await asyncio.to_thread(fn, *args, **kw)


async def _hits(c: Case) -> list[dict]:
    scan = _module("scan")
    return await _call(scan.hits, c) if scan else []


async def _posts(c: Case) -> list[dict]:
    posts = _module("posts")
    return await _call(posts.list_posts, c) if posts else []


def _flagged(hits: list[dict]) -> list[dict]:
    return [h for h in hits if h.get("status") != "not relevant"]


def _str_list(v, field: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise HTTPException(400, f"{field} must be a list of strings")
    return [x.strip() for x in v if x.strip()]


def _audited(c: Case, action: str) -> list[dict]:
    return c.rows("select rowid, ts from audit where action = ? order by ts", action)


def _search_step(c: Case) -> str:
    """'done' once the latest search finished; 'todo' if none ran or the app closed mid-search."""
    last = c.rows("select action from audit where action in ('search', 'search finished') order by ts desc, rowid desc limit 1")
    if last:
        return "done" if last[0]["action"] == "search finished" else "todo"
    return "done" if c.rows("select 1 from runs limit 1") else "todo"  # searched before this was logged


async def _accounts(c: Case) -> int:
    """The accounts "Is it them?" shows, not every raw hit (a common handle has hundreds)."""
    return sum(map(search.in_person, (await search.snapshot(c))["candidates"]))


# --- cases ----------------------------------------------------------------------------------

async def startup(req: Request):
    checks = []
    health = asyncio.create_task(sources.health())  # one HEAD per source; runs while the rest are checked

    def check(id, label, ok, detail, items=None):
        checks.append({"id": id, "label": label, "ok": bool(ok), "detail": detail, **({"items": items} if items else {})})

    slugs = all_cases()
    root = HOME / "cases"
    root.mkdir(parents=True, exist_ok=True)
    check("cases", "Case folder", os.access(root, os.W_OK), f"{len(slugs)} case{'s' * (len(slugs) != 1)} in {root}")
    checked, tampered = 0, []
    for s in slugs:
        v = await asyncio.to_thread(Case.open(s).verify, True)  # unchanged files aren't re-read
        checked += v["checked"]
        tampered += [f"{s}/{t}" for t in v["tampered"]]
    check("evidence", "Evidence files unchanged", not tampered,
          f"{checked} files re-hashed" + (f"; changed since saved: {', '.join(tampered[:5])}" if tampered else ""))
    tags = vlm.URL.replace("/api/chat", "/api/tags")
    try:
        async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
            names = {m["name"] for m in (await client.get(tags)).json().get("models", [])}
        check("ai", "Local AI model", vlm.MODEL in names,
              f"{vlm.MODEL} is installed" if vlm.MODEL in names else f"Ollama runs, but {vlm.MODEL} isn't pulled: "
                                                                       f"ollama pull {vlm.MODEL}")
    except (httpx.HTTPError, ValueError):
        check("ai", "Local AI model", False, "Ollama isn't running (start the Ollama app)")
    proxy = os.environ.get("HUNT_PROXY")
    try:
        async with httpx.AsyncClient(timeout=5, proxy=proxy) as client:
            await client.head("https://raw.githubusercontent.com/")
        online = True
    except httpx.HTTPError:
        online = False
    check("network", "Internet", online, "reachable" + (" through the proxy" if proxy else "") if online
          else "no connection" + (" through the proxy" if proxy else ""))
    check("proxy", "Proxy", proxy and online, ("in use; sites see the proxy, not you" if online else "set but not working")
          if proxy else "not set: sites see this computer's address")
    try:
        rows = await health
        ready = [r for r in rows if r["ready"]]
        known = keys.status()  # every key Hunt reads, once each: the same list as the keys screen and the pills below
        missing = [r["source"] for r in rows if r["key_required"] and not r["key_set"]]
        check("sources", "Search sources", len(ready) == len(rows),
              f"{len(ready)} of {len(rows)} ready; {sum(k['set'] for k in known)} of {len(known)} keys set"
              + (f"; needs a key: {', '.join(missing)}" if missing else ""),
              [{k: r[k] for k in ("source", "ready", "reachable", "key", "key_set", "key_required", "detail")} for r in rows])
    except Exception as e:  # a broken probe mustn't hide the other checks
        check("sources", "Search sources", False, f"couldn't check: {type(e).__name__}: {e}")
    checks += await _browser_checks()
    try:  # optional: OpenCV and the two face models, for comparing faces with a reference photo
        from . import face
        face._cv2(), face._path(face.DETECTOR), face._path(face.EMBEDDER)
        check("face", "Face comparison (optional)", True, "ready, for cases where you turn it on")
    except Exception as e:  # optional, so not a failure of Hunt, but not ready either
        check("face", "Face comparison (optional)", False, f"not set up: {e}. Only needed to compare faces with a reference photo")
    return JSONResponse({"version": version("hunt-osint"), "proxy": bool(proxy), "checks": checks})


async def _browser_checks() -> list[dict]:
    """The Hunt Browser row: hunt.browser.status()  as one check, with a sign-in state per
    platform in `items` [{platform, label, url, state}] and `checked_at`."""
    fn = getattr(_module("browser"), "status", None)
    if not fn:
        return []
    try:
        st = await _call(fn)
    except Exception as e:
        return [{"id": "browser", "label": "Hunt Browser", "ok": False, "detail": f"status unavailable: {e}"}]
    b = st.get("browser") or {}
    if not b.get("available"):
        return [{"id": "browser", "label": "Hunt Browser", "ok": False,
                 "detail": "not installed (for logged-in platforms): uv run playwright install chromium"}]
    items = [{**{k: x[k] for k in ("platform", "label", "url")}, "state": st.get(x["platform"], "unknown")}
             for x in st.get("logins", [])]
    said = {state: [x["label"] for x in items if x["state"] == state] for state in ("signed_in", "signed_out", "unknown")}
    detail = "; ".join(f"{words}: {', '.join(said[state])}" for state, words in
                       (("signed_in", "signed in"), ("signed_out", "not signed in"), ("unknown", "not checked yet"))
                       if said[state])
    stopped = st.get("stopped") or {}  # hard stops : capture is off there until she resumes it
    if stopped:
        detail = f"Hunt Capture stopped recording {', '.join(stopped)}" + (f"; {detail}" if detail else "")
    return [{"id": "browser", "label": f"Hunt Browser {b.get('version') or ''}".strip(), "ok": not stopped, "detail": detail,
             "items": items, "checked_at": st.get("checked_at"), "stopped": stopped}]


def case_type(c: Case) -> str:
    """Which tool made the case, from the marker each one already leaves in meta: MediaPuller sets media_since, the
    AI Investigator's paste-links scan sets quickscan; everything else (and every older case) is a Hunt search."""
    return "media" if c.meta("media_since") else "detective" if c.meta("quickscan") else "hunt"


def _faces(c: Case) -> dict:
    """The accounts marked theirs, for a case's row: their profile pictures (as saved) and the sites they're on."""
    from .collect import platform_of
    from .match import norm_url
    from .search import avatar_url
    him = {norm_url(u) for u, d in c.decisions().items() if u and d["decision"] == "him"}
    stored = {r["url"]: r["evidence"] for r in c.rows("select url, evidence from avatars")}
    pics = []
    for f in c.rows("select url, attrs from findings"):
        if norm_url(f["url"] or "") in him and (img := avatar_url(json.loads(f["attrs"] or "{}"))) in stored:
            pics.append(f"/evidence/{c.name}/{Path(stored[img]).name}")
    sites = list(dict.fromkeys(k for u in him if (k := platform_of(u))))
    return {"pics": list(dict.fromkeys(pics))[:3], "sites": sites}


def _pulled(c: Case) -> dict:
    """A MediaPuller case's card line: the photos and videos it pulled and how many accounts."""
    if case_type(c) != "media":
        return {}
    from .api2.pull import pics, stills
    got = stills(c)
    videos = sum(s["kind"] == "video" for s in got)
    accounts = sum(1 for u, d in c.decisions().items() if u and d["decision"] == "him")
    return {"photos": len(got) - videos, "videos": videos, "accounts": accounts, "pics": pics(c)}


async def list_cases(req: Request):
    out = []
    for s in all_cases():
        c = Case.open(s)
        d = c.details()
        st = c.status()
        out.append({"slug": s, "label": d["label"], "kind": d["kind"], "reference": d["reference"], "tool": d["tool"],
                    "created": d["created"], "updated": c.db.execute("select max(ts) from audit").fetchone()[0],
                    "headline": await _cached_headline(c), "closed": bool(st["closed"]), "legal_hold": bool(st["legal_hold"]),
                    "demo": bool(c.meta("demo")), "type": case_type(c), **_faces(c), **_pulled(c)})
    return JSONResponse(sorted(sorted(out, key=lambda x: x["created"] or "", reverse=True), key=lambda x: x["demo"]))  # the demo last


HEADLINES = HOME / "cache" / "headlines.json"  # slug → [stamp, headline]; only counts, never a name
_headlines: dict | None = None


async def _cached_headline(c: Case) -> str:
    """_headline scores every account in the case, so the list keeps each answer until the case's database or what
    Hunt has learned changes. Kept on disk too: the first History after a start is as quick as the rest."""
    global _headlines
    if _headlines is None:
        try:
            _headlines = json.loads(HEADLINES.read_text())
        except (OSError, ValueError):
            _headlines = {}
    wal = c.dir / "case.db-wal"  # its size, not its time: opening a case makes a new, empty one
    stamp = [(c.dir / "case.db").stat().st_mtime_ns, wal.stat().st_size if wal.exists() else 0, str(learning._stamp())]
    if (_headlines.get(c.name) or [None])[0] != stamp:
        _headlines[c.name] = [stamp, await _headline(c)]
        HEADLINES.parent.mkdir(parents=True, exist_ok=True)
        HEADLINES.with_suffix(".tmp").write_text(json.dumps(_headlines))
        HEADLINES.with_suffix(".tmp").replace(HEADLINES)
    return _headlines[c.name][1]


async def _headline(c: Case) -> str:
    confirmed = c.decisions().get("", {}).get("decision") == "him"
    if _audited(c, "report exported"):
        return "Confirmed · report ready" if confirmed else "Report ready"
    if flagged := len(_flagged(await _hits(c))):
        return f"{flagged} flagged post{'s' * (flagged != 1)}"
    if confirmed:
        return "Confirmed"
    if n := await _accounts(c):
        return f"{n} account{'s' * (n != 1)} found"
    return "No accounts found" if _search_step(c) == "done" else "Not searched yet"


async def create_case(req: Request):
    b = await _body(req)
    label, purpose = str(b.get("label") or "").strip(), str(b.get("purpose") or "").strip()
    if not label:
        raise HTTPException(400, "label is required")
    kind = b.get("kind") or "insurance"  # a label only
    if kind not in KINDS:
        raise HTTPException(400, f"kind must be one of {', '.join(KINDS)}")
    if b.get("tool", "person") != "person":
        raise HTTPException(400, "tool must be 'person'")
    details = {**_details(b), "kind": kind, "tool": "person"}
    details = {k: v for k, v in details.items() if v not in ("", None)}
    seeds = [s for raw in _str_list(b.get("seeds"), "seeds") for s in detect(raw)]
    fields = b.get("fields") if isinstance(b.get("fields"), dict) else {}
    seeds += from_fields(fields)
    if isinstance(fields.get("q"), str) and fields["q"].strip():  # free text: the Ask screen's patterns, no model
        from .api2.ask import clues
        seeds += [s for k in clues(fields["q"][:2000], profile.rules(fields["q"][:2000])) if k["seed"] for s in detect(k["seed"])]
    seeds = list(dict.fromkeys(seeds))
    for k in ("injury_date", "limits"):  # the form's own fields for two case details
        if isinstance(fields.get(k), str) and fields[k].strip() and k not in b:
            details |= _details({k: fields[k]})
    c = Case.create(label, purpose, **details)
    c.add_seeds(seeds)
    start = report.case_defaults()  # her Settings, copied in once: this case keeps them even if she changes Settings later
    for k, v in start.items():
        c.db.execute("insert or replace into meta values (?, ?)", (k, v))
    if b.get("records") is True or fields.get("records") is True:  # the case's own switch wins over the default
        c.db.execute("insert or replace into meta values ('records', 'on')")
    elif b.get("records") is False or fields.get("records") is False:
        c.db.execute("insert or replace into meta values ('records', 'off')")
    if isinstance(fields.get("people"), list):  # people around the subject, for the circle search (hunt/circle.py)
        c.db.execute("insert or replace into meta values ('people', ?)", (json.dumps([str(p)[:200] for p in fields["people"][:50]]),))
    if profile_url := next((s.value for s in seeds if s.kind == "url"), None):
        confirm_url(c, profile_url)
    c.audit("case details", {"label": label, **details, "subject_residence": details.get("subject_residence", "unknown"),
                             "seeds": [asdict(s) for s in seeds]})
    return JSONResponse({"slug": c.name}, 201)


def confirm_url(c: Case, url: str):
    """A profile URL she gave is the subject's: a candidate at once, already confirmed, so the rest can rise from it."""
    from .seed import Finding
    name = {k: n for k, n, _ in search.MAIN}.get(search.platform_of(url)) or \
        (urllib.parse.urlparse(url).hostname or url).removeprefix("www.")
    if not c.rows("select 1 from findings where url = ?", url):
        c.add_finding(Finding("investigator", Seed("url", url), name, url, {}))
    c.decide(url, "him", "the profile she gave")


EDITABLE = ("reference", "injury_date", "limits", "look_for", "client", "adjuster", "file_number", "assignment_date",
            "subject_dob", "recommendations", "subject_residence")


def _details(b: dict) -> dict:
    """The editable case details present in a request body, validated. '' clears a field."""
    out = {}
    for k in EDITABLE:
        if k not in b:
            continue
        v = b[k]
        if k == "look_for":
            out[k] = _str_list(v, k)
        elif v is None or v == "":
            out[k] = ""
        elif not isinstance(v, str) or len(v) > 4000:
            raise HTTPException(400, f"{k} must be text of at most 4,000 characters")
        elif k == "subject_residence":
            if not (code := residence(v)):
                raise HTTPException(400, "subject_residence must be a country's ISO 3166 code, US- and a state, or "
                                         "unknown: like GB or US-AZ")
            out[k] = "" if code == "unknown" else code  # "unknown" is audited as said, and stored as no residence
        elif k in DATES:
            try:
                date.fromisoformat(v)
            except ValueError:
                raise HTTPException(400, f"{k} must be YYYY-MM-DD")
            out[k] = v
        else:
            out[k] = v.strip()
    return out


async def update_details(req: Request):
    """Fill in or correct the report's header fields after the wizard: client, adjuster, dates…"""
    c = _case(req)
    changes = _details(await _body(req))
    if not changes:
        raise HTTPException(400, f"send one or more of: {', '.join(EDITABLE)}")
    c.set_details(**changes)
    c.audit("case details", changes)
    d = c.details()
    job = _replan(req, c, "after her look-for list changed") if "look_for" in changes else None
    return JSONResponse({"details": {k: d[k] for k in (*DETAILS, "purpose", "created")}, "job": job})


async def get_case(req: Request):
    c = _case(req)
    job = _active(req, c.name)
    running = lambda kind: job and job.kind == kind
    hits = await _hits(c)
    d = c.details()
    return JSONResponse({
        "slug": c.name,
        "details": {k: d[k] for k in (*DETAILS, "purpose", "created")},
        "seeds": [{"kind": s.kind, "value": s.value} for s in c.seeds()],
        "steps": {"search": "running" if running("search") else _search_step(c),
                  "identity": "done" if c.decisions() else "todo",
                  "posts": "running" if running("scan") else "done" if _audited(c, "scan") else "todo",
                  "report": "done" if _audited(c, "report exported") else "todo"},
        "status": c.status(),
        "demo": bool(c.meta("demo")), "type": case_type(c),
        "blocked": c.blocked(),
        "active_job": {"id": job.id, "kind": job.kind} if job else None,
        "counts": {"accounts": await _accounts(c), "flagged": len(_flagged(hits)),
                   "evidence": sum(1 for f in (c.dir / "evidence").iterdir() if EVIDENCE_NAME.match(f.name))},
        "face": _face_state(c),
    })


# --- Face comparison with a reference photo: opt-in, gated by where the subject lives  ----

def _face_state(c: Case) -> dict:
    from . import face
    refs = json.loads(c.meta("face_references") or "[]")
    return {"on": bool(face.basis(c)),
            "references": [f"/evidence/{c.name}/{Path(r).name}" for r in refs]}


async def face_on(req: Request):
    """Back on for this case (it is on by default)."""
    from . import face
    c = _case(req)
    face.enable(c)
    return JSONResponse(_face_state(c))


async def face_off(req: Request):
    from . import face
    c = _case(req)
    face.disable(c)
    return JSONResponse(_face_state(c))


async def add_reference(req: Request):
    """Reference photos (multipart files[]), streamed and hashed like /media; SVG refused, HEIC converted."""
    from . import face
    c = _case(req)
    form = await req.form(max_files=10, max_fields=5)
    tmp = Path(tempfile.mkdtemp(prefix=".upload-", dir=c.dir))
    try:
        added = 0
        for i, f in enumerate([*form.getlist("files[]"), *form.getlist("files")]):
            if not isinstance(f, UploadFile):
                continue
            ext = Path(f.filename or "").suffix.lower()
            head = (await f.read(1024)).lower()
            await f.seek(0)
            if ext == ".svg" or b"<svg" in head:
                raise HTTPException(415, "SVG files aren't accepted")
            dest = tmp / f"reference{i}{ext if ext[1:].isalnum() else '.img'}"
            with open(dest, "wb") as out:
                while chunk := await f.read(1 << 20):
                    out.write(chunk)
            face.add_reference(c, await _heic_to_jpeg(dest) if ext in (".heic", ".heif") else dest)
            added += 1
        if not added:
            raise HTTPException(400, "no files")
        return JSONResponse(_face_state(c))
    finally:
        await form.close()
        shutil.rmtree(tmp, ignore_errors=True)


async def remove_reference(req: Request):
    from . import face
    c = _case(req)
    face.remove_reference(c, req.path_params["sha"])
    return JSONResponse(_face_state(c))


async def add_seeds(req: Request):
    """{seeds: [str], from?: {seed: source url}}. `from` names the account a seed was taken from (a lead): the
    matcher never counts that seed for that account, so an account can't corroborate itself."""
    c, b = _case(req), await _body(req)
    seeds = [s for raw in _str_list(b.get("seeds"), "seeds") for s in detect(raw)]
    taken = b.get("from") or {}
    if not isinstance(taken, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.startswith(("http://", "https://"))
                                              and len(v) <= 2000 for k, v in taken.items()):
        raise HTTPException(400, "from must map each seed to the http(s) URL of the account it came from")
    sources = {s.value: url for raw, url in taken.items() for s in detect(raw)} | taken  # "username:x" or just "x"
    added_from = {s.value: sources[s.value] for s in seeds if s.value in sources}
    c.add_seeds(seeds, sources, typed=True)  # without `from`, she typed it: hers now
    c.audit("seeds added", {"seeds": [asdict(s) for s in seeds], **({"from": added_from} if added_from else {})})
    job = _replan(req, c, "after new names or handles") if seeds else None
    return JSONResponse({"seeds": [{"kind": s.kind, "value": s.value} for s in c.seeds()], "job": job})


async def get_suggestions(req: Request):
    """More to search, from the accounts that look like the person (pivot.suggestions): handles, emails and sites
    they list. Leads to check, searched only when the investigator says so."""
    from . import detective
    c = _case(req)
    no = {v.lower() for v in detective.suggest_no(c)}  # what she answered No is never suggested again
    return JSONResponse({"suggestions": [s for s in pivot.suggestions(await search.snapshot(c)) if s["value"].lower() not in no][:24]})


async def case_json(req: Request):
    return JSONResponse(await search.snapshot(_case(req)))


# --- jobs: search and scan --------------------------------------------------------------------

async def start_search(req: Request):
    c = _case(req)
    capture = (await _body(req)).get("capture", True) is not False
    searched = {(r["seed_kind"], r["seed"]) for r in c.rows("select seed_kind, seed from runs")}
    seeds = [s for s in c.seeds() if (s.kind, s.value) not in searched] or c.seeds()  # new seeds, else a re-run
    if not seeds:
        raise HTTPException(400, "add a seed first")

    async def work(job):
        chosen = lambda: {u for u, d in c.decisions().items() if u and d.get("decision") == "him"}
        had = chosen()
        await search.run(c, seeds, job.emit, capture=capture, pause=job.pause)
        for u in sorted(chosen() - had):  # That's them while it searched: the deep follow a choice starts (its username
            try:  # everywhere, followers and family, Facebook where they live, faces) runs now, not never (self-test 12-05)
                await asyncio.wait_for(search.second_pass(c, u, job.emit), search.SECOND_S)
            except Exception as e:  # noqa: BLE001  a slow or broken site: her choice and the search stand
                c.audit("follow-up stopped", {"error": f"{type(e).__name__}: {e}"[:300]})
        circle = _module("circle")  # the people around them, once she typed some or an account is confirmed (hunt/circle.py)
        if circle and hasattr(circle, "after_search"):
            await circle.after_search(c, job.emit)
        await _detective(c, job.emit, pause=job.pause)
    return _new_job(req, c.name, "search", work)


async def _detective(c: Case, emit, url: str | None = None, pause: asyncio.Event | None = None):
    """the investigator's next moves on their own (hunt/detective.py), capped so a slow site or model never holds the job."""
    from . import detective
    try:
        await asyncio.wait_for(detective.after_choice(c, url, emit, pause=pause) if url else detective.after_search(c, emit),
                               DETECTIVE_S)  # pause: Pause holds the dig between rounds (steer)
    except Exception as e:  # the search and her decision stand without it
        c.audit("detective stopped", {"error": f"{type(e).__name__}: {e}"[:300]})


DETECTIVE_S = 1800  # most a detective pass may take after a search or a choice: its dig runs until a round pays nothing


def _replan(req: Request, c: Case, what: str, run=None) -> str | None:
    """A steer other than That's them (Not them, Unsure, a new name or handle, her look-for list) re-plans the
    investigator (detective.after_steer, or `run(emit)`) as a job: its id. While a job runs, the steer waits and starts
    the moment that job ends
    break it"): the running job's id is returned to follow."""
    if c.blocked():
        return None
    if running := _active(req, c.name):
        running.after.append(lambda: _replan(req, c, what, run))
        return running.id
    from . import detective

    async def work(job):
        try:
            await asyncio.wait_for(run(job.emit, job.pause) if run else detective.after_steer(c, job.emit, what, pause=job.pause), DETECTIVE_S)
        except Exception as e:  # her change stands without it
            c.audit("detective stopped", {"error": f"{type(e).__name__}: {e}"[:300], "when": what})
    job = Job(c.name, "steer")
    req.app.state.jobs[job.id] = job
    job.start(work)
    c.audit("steer started", {"when": what, "job": job.id})
    return job.id


def _window(d: dict) -> str | None:
    """No start date: reads take the whole profile , not just the claim's period."""
    return None


async def start_scan(req: Request):
    c = _case(req)
    posts, scan = _needs("posts", "scan")
    check_everything = (await _body(req)).get("check_everything") is True
    accounts = [{"url": x["url"], "site": x["site"]} for x in (await search.snapshot(c))["candidates"]
                if x["decision"] == "him"]
    if not accounts:
        raise HTTPException(409, "mark at least one account as the subject’s on Is it them? first")
    d = c.details()

    async def work(job):
        async with search.HEAVY:  # the modules announce their own stages: collecting, scanning
            n = await _call(posts.collect, c, accounts, None, job.emit)
        await job.pause.wait()
        # scan.run holds its own scan.GPU lock (one scan at a time on the card): a running scan no longer blocks searches
        await _call(scan.run, c, d["look_for"], d["limits"] or "", d["injury_date"], job.emit, job.pause,
                    check_everything=check_everything)
        c.audit("scan", {"accounts": len(accounts), "posts_collected": n, "check_everything": check_everything})
        job.emit({"type": "stage", "stage": "done"})
    await _end_hunt(req, c.name)
    return _new_job(req, c.name, "scan", work)


HUNT_JOBS = ("search", "follow", "steer", "circle")  # the hunt's own digging: it runs until she sends the case to Fetch


async def _end_hunt(req: Request, slug: str):
    """Sending the case to Fetch ends the hunt
    or timed out"): a hunt job still digging is cancelled so Fetch can start."""
    if (j := _active(req, slug)) and j.kind in HUNT_JOBS:
        j.pause.set()
        j.task.cancel()
        await asyncio.wait({j.task}, timeout=15)


# --- is it him? -------------------------------------------------------------------------------

SUMMARY = {"username": "use one of the subject's usernames", "name": "show a matching name", "place": "are in a matching place",
           "email": "are tied to the subject's email", "link": "link to another of the subject's profiles",
           "photo": "share a profile photo", "confirmed": "were confirmed by you", "phone": "list the subject's phone number",
           "dob": "show a matching birth date or age", "employer": "name the subject's employer",
           "described": "mention something from your description"}


def _plain(reason: str) -> str:
    """A reason without its weight: the app and the report never show weights."""
    return reason.split(" ", 1)[1] if reason[:1] in "+-" else reason


def _agreeing(c: dict) -> set[str]:
    return {tag for tag, r in zip(c["tags"], c["reasons"]) if float(r.split(" ", 1)[0]) > 0}


async def get_person(req: Request):
    c = _case(req)
    snap = await search.snapshot(c)
    found = [x for x in snap["candidates"] if search.in_person(x)]
    people = [x for x in found if not report._record(x)]  # accounts they run; public records about them are listed apart
    counts = Counter(t for x in people for t in _agreeing(x))
    namesakes = [x for x in snap["candidates"] if not search.in_person(x) and x["probability"] < NAMESAKE
                 and "name" in _agreeing(x)]
    # Between namesakes and the person: usually a handle-only match, capped at "roughly even chance" until a
    # second identifier agrees. Listed so each can be confirmed or ruled out by hand.
    possible = [x for x in snap["candidates"] if not search.in_person(x) and NAMESAKE <= x["probability"] < search.LIKELY
                and x.get("decision") != "not him" and not report._record(x)]
    return JSONResponse({
        "accounts": [{"url": x["url"], "site": x["site"], "handle": _handle(x), "verdict": x["verdict"],
                      "probability": x["probability"], "reasons": [_plain(r) for r in x["reasons"]],
                      "decision": x["decision"], "avatar": _avatar(c, x),
                      "face": {k: x["face"][k] for k in ("match", "score", "why")} if x.get("face") else None} for x in people],
        "reference": _face_state(c)["references"] if c.meta("face_basis") != "off" else [],
        "summary": [{"tag": t, "text": f"{n} of {len(people)} accounts {SUMMARY.get(t, t)}", "count": n}
                    for t, n in counts.most_common()],
        "weakest_verdict": min((x["verdict"] for x in people), key=VERDICTS.index, default=None),
        "possible": [{"url": x["url"], "site": x["site"], "handle": _handle(x), "verdict": x["verdict"],
                      "probability": x["probability"], "decision": x["decision"], "avatar": _avatar(c, x),
                      "why": "only the username agrees" if _agreeing(x) <= {"username"}
                      else _plain(next((r for r in x["reasons"] if r[:1] == "+"), x["reasons"][0] if x["reasons"] else "")),
                      "reasons": [_plain(r) for r in x["reasons"]]}
                     for x in sorted(possible, key=lambda x: (_handle(x).lower(), -x["probability"]))],
        "namesakes": [{"url": x["url"], "site": x["site"], "label": x["attrs"].get("fullname") or x["attrs"].get("name")
                       or _handle(x), "why": [_plain(r) for r in x["reasons"]], "decision": x["decision"]}
                      for x in namesakes],
        "records": [{"url": x["url"], "site": x["site"], "source": report._record(x), "summary": report._summary(x, c.details()["injury_date"]),
                     "attrs": x["attrs"], "verdict": x["verdict"], "probability": x["probability"],
                     "reasons": [_plain(r) for r in x["reasons"]], "name_only": _agreeing(x) <= {"name"},
                     "decision": x["decision"], "fetched": min((e["at"] for e in x["evidence"]), default=None)}
                    for x in found if report._record(x)],
        "coverage": [{"source": r["source"], "status": r["status"], "found": r["found"], "note": r["note"]}
                     for r in c.rows("select source, status, found, note from runs where source in "
                                     f"({', '.join('?' * len(report.RECORDS))}) order by rowid", *report.RECORDS)],
        "decision": snap["decision"],
        "profile": _profile(found, snap.get("published_emails", [])),
        "people_search": people_search.search_links(c.seeds()),
    })


RECORD_DATES = ("last_update", "filed", "registered", "issued", "formed")  # when a record shows its address


def _profile(found: list[dict], published: list[dict] = ()) -> dict:
    """The person as a people-search result: names, birth years, places (newest first), phones, emails and usernames,
    each {value, sources, as_of}, from the accounts and records judged to be them (search.in_person) only."""
    facts = {k: {} for k in ("names", "born", "places", "phones", "emails", "usernames")}

    def add(kind, key, value, source, when=""):
        f = facts[kind].setdefault(key, {"value": value, "sources": [], "as_of": ""})
        f["sources"] += [source] if source not in f["sources"] else []
        f["as_of"] = max(f["as_of"], when)

    handles = {match._alnum(_handle(x)) for x in found if not report._record(x)}
    for x in found:
        a, record = x["attrs"], report._record(x)
        source = x["site"] if record else f"{x['site']} {_handle(x)}"
        fetched = max((e["at"] for e in x["evidence"]), default="")  # an account shows where it is now
        when = max((str(a[k])[:10] for k in RECORD_DATES if record and re.match(r"\d{4}-", str(a.get(k) or ""))), default=fetched)
        for n in (a.get("fullname"), a.get("name")):
            if isinstance(n, str) and n.strip() and match._alnum(n) not in handles:
                last, comma, first = " ".join(n.split()).partition(",")  # records write "VELL, DANA"
                n = f"{first.strip()} {last}" if comma else last
                if key := " ".join(sorted(match._clean(n).split())):  # "Dana M. Vell" and "VELL, DANA" are one name
                    add("names", key, n.title() if n.isupper() else n, source)
        if y := _born(a):
            add("born", y, y, source)
        if t := people_search.town(match.place_text(a)):
            add("places", t.lower(), t, source, when)
        for ph in _each(a.get("phone")) + _each(a.get("phones")):
            if d := people_search.us_phone(str(ph)):
                add("phones", d, f"({d[:3]}) {d[3:6]}-{d[6:]}", source)
            elif len(re.sub(r"\D", "", str(ph))) >= 7:
                add("phones", re.sub(r"\D", "", str(ph)), str(ph).strip(), source)
        for e in _each(a.get("email")) + _each(a.get("emails")):
            if isinstance(e, str) and re.fullmatch(r"[^@\s*]+@[^@\s*]+\.\w+", e):  # not a masked one
                add("emails", e.lower(), e.lower(), source)
        for u in [] if record else [_handle(x), *_each(a.get("other_usernames"))]:
            if isinstance(u, str) and re.fullmatch(r"[\w.-]{2,40}", u):
                add("usernames", u.lower(), u, source)
    theirs = {match.norm_url(x["url"]) for x in found}
    for e in published:  # shown on a site they run, or its RDAP record (emails.collect), while that account is theirs
        if match.norm_url(e["from_url"]) in theirs:
            add("emails", e["value"], e["value"], e["why"].removeprefix("listed on "))
    out = {k: sorted(v.values(), key=lambda f: (-len(f["sources"]), str(f["value"]))) for k, v in facts.items()}
    out["places"].sort(key=lambda f: f["as_of"] or "9", reverse=True)  # undated: what a page shows now
    return out


def _each(v) -> list:
    return v if isinstance(v, list) else [v] if v else []


def _born(a: dict) -> int | None:
    """The birth year a record or profile gives: from a date of birth or birth year, else from an age."""
    said = next((str(a[k]) for k in match.DOB_KEYS if a.get(k)), "")
    if m := re.search(r"\b(?:19|20)\d\d\b", said):
        return int(m[0])
    age = str(next((a[k] for k in match.AGE_KEYS if a.get(k)), "")).strip()
    return date.today().year - int(age) if age.isdigit() else None


_handle = report._handle  # one rule on screen and in the report: a site an email is registered on has no handle of its own


def _avatar(c: Case, x: dict) -> str | None:
    e = next((e for e in x["evidence"] if e["kind"] == "profile photo"), None)
    return f"/evidence/{c.name}/{Path(e['file']).name}" if e else None


async def get_people(req: Request):
    """Family and associates from what the case already holds (graph.associates): names and citations."""
    c = _case(req)
    snap = await search.snapshot(c)
    out = graph.associates(await _posts(c), snap["candidates"], c.seeds(), graph.photo_labels(c), case_key=c.name)
    hidden = set(json.loads(c.meta("people_hidden") or "[]"))
    for person in out["people"]:
        person["hidden"] = person["id"] in hidden
    return JSONResponse(out)


async def hide_person(req: Request):
    """{hidden: bool}: "Not relevant" on an associate hides them from the screen and the report, audited; undoable."""
    c, b = _case(req), await _body(req)
    pid, on = req.path_params["id"], b.get("hidden", True) is not False
    hidden = set(json.loads(c.meta("people_hidden") or "[]"))
    (hidden.add if on else hidden.discard)(pid)
    c.db.execute("insert or replace into meta values ('people_hidden', ?)", (json.dumps(sorted(hidden)),))
    c.audit("associate not relevant" if on else "associate shown again", {"id": pid})
    return JSONResponse({"hidden": sorted(hidden)})


async def _evidence(c: Case) -> tuple:
    snap = await search.snapshot(c)
    hits = [{"who": "unknown", "post_id": None, "p": None, "category": None, "status": None, **h,  # the keys leads reads; machine readings stop at "likely"
             "verdict": report.cap(h["verdict"]) if h.get("verdict") in report.VERDICTS else h.get("verdict")}
            for h in await _hits(c)]
    return c.details(), await _posts(c), hits, snap["candidates"]


async def get_timeline(req: Request):
    """The subject across posts, scan hits, public records and stated life events, injury date marked (leads.timeline)."""
    c = _case(req)
    details, posts, hits, cands = await _evidence(c)
    return JSONResponse({"injury_date": details.get("injury_date"), "events": leads.timeline(details, posts, hits, cands)})


async def get_leads(req: Request):
    """Each stated restriction against the evidence dated after the injury (leads.leads): leads, never findings."""
    c = _case(req)
    details, posts, hits, cands = await _evidence(c)
    people = graph.associates(posts, cands, c.seeds(), graph.photo_labels(c), case_key=c.name)["people"]
    out, said = leads.leads(details, posts, hits, cands, people), json.loads(c.meta("lead_status") or "{}")
    for x in out["leads"]:  # a scan lead's status is its flag's; a caption's or record's is what she set here
        if x["kind"] != "scan" and x["id"] in said:
            x["status"] = said[x["id"]]
    return JSONResponse(out)


async def set_lead(req: Request):
    """{status: "in report" | "kept" | "not relevant" | null} for a lead from a caption or a record, audited. (A scan lead is
    kept or set aside through its flag, POST /hits/{id}, so the Posts step and the report agree.)"""
    c, b = _case(req), await _body(req)
    status, lid = b.get("status"), req.path_params["id"]
    if status not in ("in report", "kept", "not relevant", None):
        raise HTTPException(400, "status must be in report, kept, not relevant or null")
    said = json.loads(c.meta("lead_status") or "{}")
    said.pop(lid, None) if status is None else said.update({lid: status})
    c.db.execute("insert or replace into meta values ('lead_status', ?)", (json.dumps(said),))
    c.audit("lead " + (status or "status cleared"), {"id": lid})
    return JSONResponse({"id": lid, "status": status})


async def mark_photo_person(req: Request):
    """{media_id, label}: the investigator marks who is in a kept photo; the same label in several photos is one person."""
    c, b = _case(req), await _body(req)
    has_media = c.rows("select 1 from sqlite_master where type = 'table' and name = 'media'")
    if not isinstance(b.get("media_id"), int) or not has_media or not c.rows("select 1 from media where id = ?", b["media_id"]):
        raise HTTPException(400, "media_id must be one of this case's media")
    if not isinstance(b.get("label"), str) or not b["label"].strip() or len(b["label"]) > 200:
        raise HTTPException(400, "label must be text of at most 200 characters")
    return JSONResponse({"id": graph.label_photo(c, b["media_id"], b["label"])})


async def post_decision(req: Request):
    c = _case(req)
    b = await _body(req)
    decision, url, note = b.get("decision"), b.get("url"), b.get("note")
    if decision not in DECISIONS:
        raise HTTPException(400, f"decision must be one of {', '.join(DECISIONS)}")
    if url is not None and not (isinstance(url, str) and url.startswith(("http://", "https://"))):
        raise HTTPException(400, "url must be a profile URL")
    before = await search.snapshot(c)
    if url:
        urls = [url]
    else:  # the whole person: every account in it, then the person-level call
        urls = [x["url"] for x in before["candidates"] if search.in_person(x)] + [""]
    was = c.decisions()
    for u in urls:
        if u and decision != "him" and (was.get(match.norm_url(u)) or {}).get("decision") == "him":
            search.retract(c, u)  # That's them taken back: the names and handles taken from it stop being searched
        c.decide(u, decision, note if isinstance(note, str) else None)
        with contextlib.suppress(Exception):  # learning from her call must never break the call itself
            accts = [x for x in before["candidates"] if x.get("kind", "account") == "account"]
            if hit := next(((i, x) for i, x in enumerate(accts, 1) if match.norm_url(x["url"]) == match.norm_url(u)), None):
                from . import face  # its result for this account, when the check ran (score, quality, model)
                learning.record(c, hit[1], decision, face.results(c).get(u) or face.results(c).get(hit[1]["url"]),
                                b.get("face_shown") is True)  # nothing called this before 2026-12-05: learning.db stayed empty
                hindsight.record(c, hit[1], decision, hit[0])
        if decision == "him" and u.split("#")[0] in voter.BUILT.values():  # a voter record is theirs: keep its household (V5)
            with contextlib.suppress(LookupError, ValueError, OSError):  # not in this case, or the local table is gone
                voter.confirm(c, u)
    with contextlib.suppress(Exception):  # her call, or her Undo, is a new fact: the locked-in public ID is checked again
        from .recordsmap import lockin
        await asyncio.to_thread(lockin.refresh, c)
    after = await search.snapshot(c)
    job = running = None
    if decision == "him" and url and not c.blocked():
        def follow():  # her choice sets off the second pass as a job: GET /api/jobs/{job}/events, then re-read /results
            if c.blocked():
                return None
            if busy := _active(req, c.name):
                busy.after.append(follow)
                return None
            j = Job(c.name, "follow")
            req.app.state.jobs[j.id] = j
            c.audit("follow started", {"url": url, "job": j.id})
            return j.start(lambda jj: _follow(c, url, jj.emit, jj.pause))
        if running := _active(req, c.name):
            # a job is running: this one is read again as hers near a search's end, and its deep follow runs once the
            # search is done (start_search); after any other job, the follow job starts the moment it ends
            c.db.execute("insert or replace into meta values ('followed', ?)", (json.dumps(
                [u for u in json.loads(c.meta("followed") or "[]") if match.norm_url(u) != match.norm_url(url)]),))
            if running.kind != "search":
                running.after.append(follow)
        else:
            job = follow()
    replan = _replan(req, c, f"after deciding {url}") if url and decision != "him" else None  # Not them / Unsure re-plan
    return JSONResponse({"decision": decision, "accounts": [u for u in urls if u], "moved": moved(before, after, set(urls)),
                         "platforms": after["platforms"], "following": bool(job or running),
                         "job": job.id if job else running.id if running else replan})


async def _follow(c: Case, url: str, emit, pause: asyncio.Event | None = None):
    try:
        await asyncio.wait_for(search.second_pass(c, url, emit), search.SECOND_S)
    except Exception as e:  # a slow or broken site: the decision itself stands
        c.audit("follow-up stopped", {"error": f"{type(e).__name__}: {e}"[:300]})
        emit({"type": "log", "message": f"the second pass stopped early: {type(e).__name__}"})
    await _detective(c, emit, url, pause)


def moved(before: dict, after: dict, decided: set[str]) -> list[dict]:
    """The accounts a decision re-ranked (5 points or more), biggest move first, each with the reasons it gained or lost:
    {url, site, platform, from, to, verdict, why}."""
    was = {x["url"]: x for x in before["candidates"]}
    out = []
    for x in after["candidates"]:
        old = was.get(x["url"])
        if x["url"] in decided or not old or abs(x["probability"] - old["probability"]) < 0.05:
            continue
        new = [_plain(r) for r in x["reasons"] if _plain(r) not in {_plain(o) for o in old["reasons"]} and not r.startswith("+0.0")]
        out.append({"url": x["url"], "site": x["site"], "platform": search.platform_of(x["url"]), "from": old["probability"],
                    "to": x["probability"], "verdict": x["verdict"], "why": "; ".join(new) or "its ties to the accounts you decided changed"})
    return sorted(out, key=lambda m: -abs(m["to"] - m["from"]))


# --- posts and media ----------------------------------------------------------------------------

async def add_media(req: Request):
    c = _case(req)
    posts, = _needs("posts")
    form = await req.form(max_files=1000, max_fields=20)
    tmp = Path(tempfile.mkdtemp(prefix=".upload-", dir=c.dir))
    try:
        paths = []
        for f in [*form.getlist("files[]"), *form.getlist("files")]:
            if not isinstance(f, UploadFile):
                continue
            ext = Path(f.filename or "").suffix.lower()
            head = (await f.read(1024)).lower()
            await f.seek(0)
            if ext == ".svg" or b"<svg" in head:
                raise HTTPException(415, "SVG files aren't accepted")
            # the investigator's own file name, made safe: posts audits it and the evidence bundle shows it
            name = re.sub(r"[^\w.\- ]+", "_", Path(f.filename or "").name).strip(" .")[:120]
            (tmp / str(len(paths))).mkdir()
            dest = tmp / str(len(paths)) / (name if ext[1:].isalnum() and name else f"file{ext if ext[1:].isalnum() else ''}")
            with open(dest, "wb") as out:  # streamed: Starlette spools the upload to disk, we copy in chunks
                while chunk := await f.read(1 << 20):
                    out.write(chunk)
            paths.append(await _heic_to_jpeg(dest) if ext in (".heic", ".heif") else dest)
        if not paths:
            raise HTTPException(400, "no files")
        platform, posted_at = form.get("platform") or None, form.get("posted_at") or None
        ids = await _call(posts.add_files, c, paths, platform, posted_at)  # it audits each file
        return JSONResponse({"added": len(ids)})
    finally:
        await form.close()
        shutil.rmtree(tmp, ignore_errors=True)


async def _heic_to_jpeg(path: Path) -> Path:
    out = path.with_suffix(".jpg")
    if not shutil.which("sips"):  # off macOS: pillow-heif
        try:
            await asyncio.to_thread(_module("posts").heic_with_pillow, path, out)
        except Exception:
            raise HTTPException(415, "couldn't convert that HEIC photo")
        return out
    proc = await asyncio.create_subprocess_exec("sips", "-s", "format", "jpeg", str(path), "--out", str(out),
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    if await proc.wait() != 0 or not out.exists():
        raise HTTPException(415, "couldn't convert that HEIC photo")
    return out


async def get_posts(req: Request):
    c = _case(req)
    posts, hits = await _posts(c), await _hits(c)
    by_post = {p["id"]: p for p in posts}
    for h in hits:  # the audience the platform showed (Public, Friends…), as information
        if aud := report.audience(h, by_post):
            h["audience"] = aud
    flagged = _flagged(hits)
    weekly = Counter()
    for kind, items in (("posts", posts), ("flagged", flagged)):
        for x in items:
            if week := _week(x.get("posted_at")):
                weekly[week, kind] += 1
    weeks = sorted({w for w, _ in weekly})
    return JSONResponse({
        "counts": {"read_automatically": sum(p.get("origin") == "fetched" for p in posts),
                   "added_by_you": sum(p.get("origin") == "added" for p in posts),
                   "captured": sum(p.get("origin") == "captured" for p in posts),
                   "flagged": len(flagged), "by_category": dict(Counter(h.get("category") for h in flagged))},
        "weekly": [{"week": w, "posts": weekly[w, "posts"], "flagged": weekly[w, "flagged"]} for w in weeks],
        "hits": hits, "posts": posts,
    })


def _week(when) -> str | None:
    try:
        y, w, _ = date.fromisoformat(str(when)[:10]).isocalendar()
        return f"{y}-W{w:02d}"
    except ValueError:
        return None


async def set_hit(req: Request):
    c = _case(req)
    scan, = _needs("scan")
    status = (await _body(req)).get("status")
    if status not in HIT_STATUSES:
        raise HTTPException(400, f"status must be one of {', '.join(HIT_STATUSES)}")
    try:
        hit_id = int(req.path_params["id"])
    except ValueError:
        raise HTTPException(404, "no such hit")
    return JSONResponse(await _call(scan.set_status, c, hit_id, status))  # it audits the change


# --- case lifecycle: close, reopen, legal hold, delete --------------------------------------------------

def _reason(b: dict) -> str | None:
    r = b.get("reason")
    if r is not None and (not isinstance(r, str) or len(r) > 2000):
        raise HTTPException(400, "reason must be text of at most 2,000 characters")
    return (r or "").strip() or None


async def close_case(req: Request):
    c = _case(req)
    if _active(req, c.name):
        raise HTTPException(409, "wait for the running job to finish, or cancel it")
    if not c.meta("closed"):
        c.close(_reason(await _body(req)))
        watch.stop(c, "the case is closed")
    return JSONResponse(c.status())


async def reopen_case(req: Request):
    c = _case(req)
    if c.meta("closed"):
        c.reopen()  # watching doesn't restart by itself: turn it on again if it's still wanted
    return JSONResponse(c.status())


async def hold_case(req: Request):
    c = _case(req)
    b = await _body(req)
    if not isinstance(b.get("on"), bool):
        raise HTTPException(400, "send {on: true} or {on: false}")
    if bool(c.meta("legal_hold")) != b["on"]:
        c.set_hold(b["on"], _reason(b))
    return JSONResponse(c.status())


async def delete_case(req: Request):
    """Move the whole case folder to the Trash (Finder's Put Back restores it). Never under a legal hold."""
    c = _case(req)
    b = await _body(req)
    if b.get("confirm") != c.name:
        raise HTTPException(400, f"to delete, send confirm: {c.name!r}")
    if c.meta("legal_hold"):
        raise HTTPException(409, "this case is on legal hold; lift the hold first")
    if _active(req, c.name):
        raise HTTPException(409, "wait for the running job to finish, or cancel it")
    d = c.details()
    rid = c.audit("case deleted", {"reason": _reason(b), "to": "Trash"})
    from .case import close_all
    for i in range(6):  # background readers (pictures, list) may reopen it for a moment: close all, retry briefly
        close_all(c.name)
        try:
            await asyncio.to_thread(inbox._trash, c.dir)
            break
        except OSError as e:
            if i == 5:
                raise HTTPException(500, f"couldn't move the case to the Trash: {e}")
            await asyncio.sleep(0.5)
    # The case's own log went to the Trash with it. This line outlives both, so it keeps nothing that names the
    # subject: not the label or purpose, and the slug (made from the label) only as a hash (K6, AP13)
    from . import trainlog
    trainlog.forget(c.name)  # its lines in the training log go with it
    with open(HOME / "deleted-cases.log", "a") as f:
        f.write(json.dumps({"ts": now(), "case": hashlib.sha256(c.name.encode()).hexdigest()[:16], "created": d["created"],
                            "reason": _reason(b), "audit_rowid": rid}) + "\n")
    return JSONResponse({"deleted": c.name, "to": "Trash"})


# --- the investigator's report settings -------------------------------------------------------------

async def get_settings(req: Request):
    return JSONResponse(report.settings())


async def get_keys(req: Request):
    """The free keys: which are set and where from, never a value (hunt/keys.py)."""
    return JSONResponse({"keys": keys.status()})


async def post_keys(req: Request):
    try:
        return JSONResponse({"keys": keys.save(await _body(req))})
    except ValueError as e:
        raise HTTPException(400, str(e))


async def get_me(req: Request):
    """The training answer key: what's locked (a fingerprint and counts), never what it says (hunt/profile.py)."""
    return JSONResponse(profile.status())


async def post_me(req: Request):
    """Lock the training answer key, replacing the last one ({"attest": true} required; {"add": true}: adding to it).
    The criteria come back this once."""
    b = await _body(req)
    text = b.get("text")
    if not isinstance(text, str):
        raise HTTPException(400, "text must be your description")
    try:
        return JSONResponse(await profile.lock(text, add=b.get("add") is True, attest=b.get("attest") is True))
    except ValueError as e:
        raise HTTPException(400, str(e))


async def forget_me(req: Request):
    """Forget the answer key: the file to the Trash, its key out of the Keychain (profile.forget)."""
    try:
        return JSONResponse(profile.forget())
    except ValueError as e:
        raise HTTPException(404, str(e))


async def public_preview(req: Request):
    """Read public preview, on her click, for one confirmed account :
    hunt.public.preview(case, url), sync or async, returning at least {note}. 501 until that module exists."""
    c, b = _case(req), await _body(req)
    url = b.get("url")
    if not (isinstance(url, str) and url.startswith("https://")):
        raise HTTPException(400, "url must be the account's https address")
    mine = [u for u, x in c.decisions().items() if u and x["decision"] == "him"]
    if not any(norm_url(url) == u or norm_url(url).startswith(u + "/") for u in mine):
        raise HTTPException(400, "preview reads only an account you confirmed as the subject's, or a post on one")
    if why := c.blocked():
        raise HTTPException(409, why)
    if extension.platform(url) == "Facebook":  # her click reads what Facebook serves logged out (C6: not every search)
        seed = Seed("url", url)
        found, checked, note = await sources.facebook.search(seed)
        for f in found:
            c.add_finding(f)
        c.add_run("facebook", seed, "found" if found else "nothing found", len(found), checked, note)
        return JSONResponse({"source": "Facebook", "status": "found" if found else "nothing found", "added": 0,
                             "checked": checked, "note": note or "Read what Facebook shows logged out for this profile."})
    fn = getattr(_module("public"), "preview", None)
    if not fn:
        raise HTTPException(501, "the public preview reader isn't installed yet")
    try:
        return JSONResponse(await _call(fn, c, url))
    except ValueError as e:
        raise HTTPException(400, str(e))


async def post_settings(req: Request):
    b = await _body(req)
    if "logo" in b:  # {"logo": null} removes it; a new one comes through /api/settings/logo
        if b.pop("logo") is not None:
            raise HTTPException(400, "upload a logo with POST /api/settings/logo; send logo: null to remove it")
        report.save_logo(None)
    try:
        return JSONResponse(report.save_settings(**b))
    except ValueError as e:
        raise HTTPException(400, str(e))


async def post_logo(req: Request):
    form = await req.form(max_files=1, max_fields=1)
    try:
        f = form.get("file")
        if not isinstance(f, UploadFile):
            raise HTTPException(400, "send the logo as a file field named 'file'")
        data = await f.read(report.LOGO_MAX + 1)
        try:
            report.save_logo(data)
        except ValueError as e:
            raise HTTPException(415, str(e))
    finally:
        await form.close()
    return JSONResponse(report.settings())


async def get_logo(req: Request):
    path = report.logo_path()
    if not path:
        raise HTTPException(404, "no logo set")
    return FileResponse(path, media_type="image/png" if path.suffix == ".png" else "image/jpeg")


# --- report and evidence ------------------------------------------------------------------------

async def _report(req: Request, c: Case, export: bool = False) -> dict:
    screening = req.query_params.get("screening") == "1"
    snap, posts, hits = await search.snapshot(c), await _posts(c), await _hits(c)
    checks = await asyncio.to_thread(c.verify, not export)  # exports re-hash every file
    scan = _module("scan")
    labels = {k: v.get("label", k) for k, v in getattr(scan, "CATEGORIES", {}).items()}
    return report.compose(c, snap, posts, hits, checks, screening=screening, labels=labels,
                          prefs=demo.PREFS if c.meta("demo") else None)  # the fictional demo: DEMO firm, never hers


async def get_report(req: Request):
    return JSONResponse(await _report(req, _case(req)))


async def export_report(req: Request):
    c = _case(req)
    fmt = req.path_params["fmt"]
    if fmt not in ("html", "pdf", "json"):
        raise HTTPException(404, "report formats: html, pdf, json")
    rep = await _report(req, c, export=True)
    html = report.to_html(c, rep, pdf=fmt == "pdf")
    if fmt == "html":
        body, media = html.encode(), "text/html; charset=utf-8"
    elif fmt == "json":
        body, media = json.dumps(report.to_json(c, rep), indent=2, ensure_ascii=False).encode(), "application/json"
    else:
        async with search.HEAVY:
            body, media = await report.to_pdf(html, rep), "application/pdf"
    view = fmt == "html" and req.query_params.get("view") == "1"  # "Web page": shown in a tab, not downloaded
    c.audit("report exported", {"format": fmt, "screening": rep["screening"], "tampered": rep["checks"]["tampered"]}
            | ({"view": True} if view else {}))
    name = f"{c.name}-report{'-screening' if rep['screening'] else ''}.{fmt}"
    if view:  # sandboxed: no script, no requests, not this origin; it prints as the download does
        return Response(body, media_type=media, headers={
            "content-disposition": f'inline; filename="{name}"',
            "content-security-policy": "sandbox allow-modals; default-src 'none'; img-src data:; style-src 'unsafe-inline'"})
    return Response(body, media_type=media, headers={"content-disposition": f'attachment; filename="{name}"'})


async def evidence(req: Request):
    name = req.path_params["name"]
    if not EVIDENCE_NAME.match(name):
        raise HTTPException(404, "no such evidence")
    path = _case(req).dir / "evidence" / name
    if not path.is_file():
        raise HTTPException(404, "no such evidence")
    ext = name.rsplit(".", 1)[1].lower()
    if ext in ("html", "htm", "svg", "xml", "xhtml", "mhtml", "mht"):  # never rendered as a page from our origin
        return FileResponse(path, media_type="text/plain; charset=utf-8", headers={"content-security-policy": "sandbox"})
    return FileResponse(path, media_type=_sniff(path) if ext == "img" else mimetypes.guess_type(name)[0]
                        or "application/octet-stream")


def _sniff(path: Path) -> str:
    """Profile photos are stored as .img; give the browser their real type (nosniff is on)."""
    with open(path, "rb") as f:
        head = f.read(12)
    for magic, mime in ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG", "image/png"), (b"GIF8", "image/gif")):
        if head.startswith(magic):
            return mime
    return "image/webp" if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else "application/octet-stream"


class Frontend(StaticFiles):
    """hunt/static/, revalidated on every load so an update never leaves a stale app.js behind."""

    def file_response(self, full_path, *args, **kw):
        r = super().file_response(full_path, *args, **kw)
        r.headers["cache-control"] = "no-cache"
        if Path(full_path).name == "sw.js":  # the install service worker (ui session) may control the whole app, not only its folder
            r.headers["service-worker-allowed"] = "/"
        return r


mimetypes.add_type("application/manifest+json", ".webmanifest")  # "Install Hunt": Chrome and Edge want this type
for _ext, _mime in ((".otf", "font/otf"), (".woff2", "font/woff2"), (".woff", "font/woff")):  # Windows' table has no font types: the PC served Hermoon untyped and the investigator never saw it
    mimetypes.add_type(_mime, _ext)


# --- quality of life: the Downloads inbox, the evidence bundle, links  ----------------

def _inbox_args(params) -> tuple[Path, float]:
    folder = Path(str(params.get("folder") or inbox.DOWNLOADS)).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise HTTPException(400, "folder must be a folder on this computer")
    try:
        days = float(params.get("days") or 7)
    except (TypeError, ValueError):
        days = 0
    if not 0 < days <= 365:
        raise HTTPException(400, "days must be between 0 and 365")
    return folder, days


def _shown(item: dict) -> dict:
    return {k: v for k, v in item.items() if k != "path"}


async def get_inbox(req: Request):
    c = _case(req)
    folder, days = _inbox_args(req.query_params)
    items = await asyncio.to_thread(inbox.scan, folder, days, c)
    return JSONResponse({"folder": str(folder), "days": days, "files": [_shown(i) for i in items]})


async def post_inbox(req: Request):
    c = _case(req)
    b = await _body(req)
    folder, days = _inbox_args(b)
    take = b.get("take")
    if not isinstance(take, list) or not take or not all(isinstance(t, dict) and isinstance(t.get("id"), str)
                                                         for t in take):
        raise HTTPException(400, "take must be a list of {id, url?, platform?, handle?, posted_at?}")
    take = {t["id"]: t for t in take}
    for t in take.values():
        if any(t.get(k) is not None and not isinstance(t[k], str) for k in ("url", "platform", "handle", "posted_at")):
            raise HTTPException(400, "url, platform, handle and posted_at must be strings")
        if t.get("url") and not t["url"].startswith(("http://", "https://")):
            raise HTTPException(400, "url must be the post's or profile's link")
        if t.get("posted_at"):
            try:
                datetime.fromisoformat(t["posted_at"])
            except ValueError:
                raise HTTPException(400, "posted_at must be YYYY-MM-DD or an ISO date-time")
    items = await asyncio.to_thread(inbox.scan, folder, days, c)
    if missing := sorted(set(take) - {i["id"] for i in items}):
        raise HTTPException(409, f"no longer in the folder: {', '.join(missing)}; list it again")
    chosen = [inbox.amend(i, t.get("url"), platform=t.get("platform"), handle=(t.get("handle") or "").lstrip("@"),
                          posted_at=t.get("posted_at")) for i in items if (t := take.get(i["id"]))]
    done = await asyncio.to_thread(inbox.take, c, chosen, b.get("keep") is True)
    return JSONResponse({"files": [_shown(i) for i in done]})


async def evidence_zip(req: Request):
    c = _case(req)
    out = Path(tempfile.mkdtemp(prefix=".bundle-", dir=c.dir))
    made = await asyncio.to_thread(bundle.make, c, out)
    return FileResponse(made["path"], media_type="application/zip", filename=Path(made["path"]).name,
                        headers={"x-bundle-sha256": made["sha256"]}, background=BackgroundTask(shutil.rmtree, out, True))


async def unfurl(req: Request):
    url = req.query_params.get("url", "")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "url must be a link")
    return JSONResponse(inbox.from_url(url))


async def start_recheck(req: Request):
    c = _case(req)
    accounts = await recheck.confirmed(c)
    if not accounts:
        raise HTTPException(409, "mark at least one account as the subject’s on Is it them? first")

    async def work(job):
        await recheck.run(c, accounts, job.emit, job.pause)
    return _new_job(req, c.name, "recheck", work)


async def get_changes(req: Request):
    c = _case(req)
    rows = c.rows(f"select rowid, ts, action, detail from audit where action in "
                  f"({', '.join('?' * len(recheck.CHANGES))}, 'recheck') order by rowid desc", *recheck.CHANGES)
    shaped = [{"cite": f"M-a{r['rowid']}", "ts": r["ts"], "change": r["action"], **json.loads(r["detail"])} for r in rows]
    return JSONResponse({"checks": [x for x in shaped if x["change"] == "recheck"],
                         "changes": [x for x in shaped if x["change"] != "recheck"]})


async def get_notes(req: Request):
    c, q = _case(req), req.query_params
    try:
        return JSONResponse({"notes": notes.list_notes(c, q.get("about") or None, q.get("ref"))})
    except ValueError as e:
        raise HTTPException(400, str(e))


async def post_note(req: Request):
    c = _case(req)
    b = await _body(req)
    if not isinstance(b.get("text"), str) or (b.get("replaces") is not None and type(b["replaces"]) is not int):
        raise HTTPException(400, "text must be a string, and replaces a note's number")
    try:
        return JSONResponse(notes.add(c, b["text"], b.get("about") or "case", b.get("ref"), b.get("replaces")), 201)
    except ValueError as e:
        raise HTTPException(400, str(e))


async def get_watch(req: Request):
    return JSONResponse(watch.state(_case(req)))


async def post_watch(req: Request):
    c = _case(req)
    b = await _body(req)
    every = b.get("every_days", 7)
    if not isinstance(b.get("on"), bool) or type(every) is not int:
        raise HTTPException(400, "on must be true or false, and every_days a number of days")
    if not b["on"]:
        return JSONResponse(watch.stop(c, "turned off"))
    if not await recheck.confirmed(c):
        raise HTTPException(409, "mark at least one account as the subject’s on Is it them? first")
    try:
        return JSONResponse(watch.start(c, every))
    except ValueError as e:
        raise HTTPException(400 if "every_days" in str(e) else 409, str(e))


async def get_alerts(req: Request):
    return JSONResponse({"alerts": watch.alerts(_case(req))})


async def post_alerts_seen(req: Request):
    return JSONResponse({"marked": watch.mark_seen(_case(req))})


async def get_background(req: Request):
    return JSONResponse({"on": watch.background()})


async def post_background(req: Request):
    on = (await _body(req)).get("on")
    if not isinstance(on, bool):
        raise HTTPException(400, "on must be true or false")
    try:
        return JSONResponse({"on": await asyncio.to_thread(watch.keep_watching, on)})
    except OSError as e:
        raise HTTPException(409, str(e))


async def _watch_job(app, c: Case) -> dict:
    """A watch run as a job: the app shows it like a scan, and nothing else starts on the case meanwhile."""
    job, out = Job(c.name, "watch"), {}
    app.state.jobs[job.id] = job

    async def work(job):
        out.update(await watch.run(c, job.emit, job.pause))
        job.emit({"type": "stage", "stage": "done"})
    await job.start(work).task
    if job.state != "done":
        raise RuntimeError(json.loads(job.events[-1][1]).get("message", job.state) if job.events else job.state)
    return out


async def _watch_loop(app):
    """While Hunt runs, due watched cases are checked from here, one at a time (hunt/watch.py)."""
    lock = None
    while True:
        await asyncio.sleep(watch.TICK)
        try:
            lock = lock or watch.take_lock()  # None while a background `hunt watch` is mid-run: next tick
            if lock:
                await watch.tick(lambda c: _watch_job(app, c),
                                 skip=lambda slug: any(j.slug == slug and not j.finished for j in app.state.jobs.values()))
        except Exception as e:  # one bad round mustn't end watching
            print(f"hunt app: watching: {type(e).__name__}: {e}", file=sys.stderr)


def _folder(value) -> Path:
    folder = Path(str(value or inbox.DOWNLOADS)).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise HTTPException(400, "folder must be a folder on this computer")
    return folder


async def post_pack(req: Request):
    c = _case(req)
    b = await _body(req)
    folder, passphrase = _folder(b.get("folder")), b.get("passphrase")
    try:
        made = await asyncio.to_thread(pack.pack, c, folder, passphrase if isinstance(passphrase, str) else "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(409, str(e))
    return JSONResponse({"name": Path(made["path"]).name, **made})


async def get_archives(req: Request):
    folder = _folder(req.query_params.get("folder"))
    return JSONResponse({"folder": str(folder), "files": pack.archives(folder)})


async def post_unpack(req: Request):
    b = await _body(req)
    folder, name = _folder(b.get("folder")), b.get("name")
    if not isinstance(name, str) or "/" in name or not name.endswith(pack.SUFFIX):
        raise HTTPException(400, f"name must be a {pack.SUFFIX} file in the folder")
    if not isinstance(b.get("passphrase"), str) or not isinstance(b.get("replace", False), bool):
        raise HTTPException(400, "passphrase must be text, and replace true or false")
    if b.get("replace") and any(not j.finished for j in req.app.state.jobs.values()):
        raise HTTPException(409, "wait for the running job to finish: replacing moves a case to the Trash")
    try:
        return JSONResponse(await asyncio.to_thread(pack.unpack, folder / name, b["passphrase"], b.get("replace", False)))
    except ValueError as e:
        raise HTTPException(400, str(e))


async def get_seen(req: Request):
    """Every other case on this computer, looked through for the same identifiers (K2: audited in the case
    whenever what it found changes, so a screen redrawn doesn't fill the log)."""
    c = _case(req)
    r = await asyncio.to_thread(seen.for_case, c, req.query_params.get("screening") == "1")
    if r.get("checked"):
        found = sorted(m["case"] for m in r["matches"])
        if c.meta("seen_audited") != json.dumps(found):
            c.audit("seen lookup", {"identifiers": len(seen.identifiers(c)), "matches": found})
            c.db.execute("insert or replace into meta values ('seen_audited', ?)", (json.dumps(found),))
    return JSONResponse(r)


async def post_seen(req: Request):
    """The wizard's lookup, before the case exists: logged in ~/Hunt/seen-lookups.log with counts and hashed
    case names only, since the line outlives every case."""
    b = await _body(req)
    ids = seen.from_seeds(_str_list(b.get("seeds"), "seeds"))
    r = await asyncio.to_thread(seen.lookup, ids, None)
    with open(HOME / "seen-lookups.log", "a") as f:
        f.write(json.dumps({"ts": now(), "identifiers": len(ids), "matches": [
            hashlib.sha256(m["case"].encode()).hexdigest()[:16] for m in r.get("matches", [])]}) + "\n")
    return JSONResponse(r)


async def get_setup(req: Request):
    rows, items = await asyncio.gather(asyncio.to_thread(setup.doctor), setup.plan())
    return JSONResponse({"version": version("hunt-osint"), "doctor": rows, "items": items})


async def post_setup(req: Request):
    item, size = req.path_params["item"], (await _body(req)).get("size")
    planned = next((i for i in await setup.plan() if i["id"] == item), None)
    if not planned:
        raise HTTPException(404, f"{item}: nothing to install")
    if not planned["installable"]:
        raise HTTPException(409, planned["detail"])
    if type(size) is not int or size != planned["size"]:
        raise HTTPException(400, f"send size: {planned['size']}, the download size you showed and the investigator accepted")

    if _active(req, ""):
        raise HTTPException(409, "a download is already running")
    job = Job("", "setup")  # not a case's job (_new_job opens the case): "" keeps it to one download at a time
    req.app.state.jobs[job.id] = job
    job.start(lambda job: setup.install(item, size, job.emit))
    return JSONResponse({"job": job.id})


async def get_worklist(req: Request):
    c = _case(req)
    done = c.rows("select coalesce(max(audit), 0) as n from captured_pages") if c.rows(
        "select 1 from sqlite_master where name = 'captured_pages'") else [{"n": 0}]
    pending = c.db.execute("select count(*) from audit where action = 'capture page' and rowid > ?", (done[0]["n"],)).fetchone()[0]
    return JSONResponse({"worklist": recheck.worklist(c), "uncompared_captures": pending})


async def post_worklist_open(req: Request):
    c = _case(req)
    if why := c.blocked():  # the demo case too: closed, so no click of it ever opens a page
        raise HTTPException(409, why)
    b = await _body(req)
    if not isinstance(b.get("account"), str) or not isinstance(b.get("confirmed", False), bool):
        raise HTTPException(400, "account must be the account's URL, and confirmed true or false")
    try:
        item = recheck.open_from_worklist(c, b["account"], b.get("confirmed", False))
    except LookupError as e:
        raise HTTPException(404, str(e))
    _linkedin_gate(item["url"], None, b.get("confirmed", False))  # signed in? (worklist open is its own audit row)
    try:
        opened = await asyncio.to_thread(browser.open_url, item["url"], req.url.port, c.name)
    except (ValueError, LookupError) as e:
        raise HTTPException(409, str(e))
    return JSONResponse(opened | {"warning": item["warning"]})


async def post_compare(req: Request):
    return JSONResponse({"changes": await asyncio.to_thread(recheck.diff_captures, _case(req))})


async def get_minimise(req: Request):
    return JSONResponse(await asyncio.to_thread(minimise.plan, _case(req)))


async def post_minimise(req: Request):
    c = _case(req)
    b = await _body(req)
    if type(b.get("count")) is not int or type(b.get("bytes")) is not int:
        raise HTTPException(400, "send count and bytes: the numbers shown to the investigator")
    if _active(req, c.name):
        raise HTTPException(409, "this case has a job running")
    try:
        return JSONResponse(await asyncio.to_thread(minimise.purge, c, b["count"], b["bytes"]))
    except ValueError as e:
        raise HTTPException(409, str(e))
    except OSError as e:
        raise HTTPException(409, f"nothing was moved: {e}")


async def get_demo(req: Request):
    exists = (HOME / "cases" / demo.SLUG / "case.db").exists()
    return JSONResponse({"exists": exists, "slug": demo.SLUG, "label": demo.LABEL})


async def post_demo(req: Request):
    reset = (await _body(req)).get("reset") is True
    if reset and _active(req, demo.SLUG):
        raise HTTPException(409, "the demo case has a job running")
    try:
        c = await asyncio.to_thread(demo.build, reset)
    except FileNotFoundError as e:
        raise HTTPException(409, str(e))
    return JSONResponse({"slug": c.name, "label": demo.LABEL})


def _watching(app):
    @asynccontextmanager
    async def lifespan(_):
        task = asyncio.create_task(_watch_loop(app))
        yield
        task.cancel()
        await browser.shutdown()  # closes Hunt's headless browser (hunt/browser.py)
    return lifespan


QOL_ROUTES = [
    Route("/api/cases/{slug}/inbox", get_inbox),
    Route("/api/cases/{slug}/inbox", post_inbox, methods=["POST"]),
    Route("/api/cases/{slug}/evidence.zip", evidence_zip),
    Route("/api/unfurl", unfurl),
    Route("/api/cases/{slug}/recheck", start_recheck, methods=["POST"]),
    Route("/api/cases/{slug}/changes", get_changes),
    Route("/api/cases/{slug}/notes", get_notes),
    Route("/api/cases/{slug}/notes", post_note, methods=["POST"]),
    Route("/api/cases/{slug}/watch", get_watch),
    Route("/api/cases/{slug}/watch", post_watch, methods=["POST"]),
    Route("/api/cases/{slug}/alerts", get_alerts),
    Route("/api/cases/{slug}/alerts/seen", post_alerts_seen, methods=["POST"]),
    Route("/api/watch/background", get_background),
    Route("/api/watch/background", post_background, methods=["POST"]),
    Route("/api/cases/{slug}/pack", post_pack, methods=["POST"]),
    Route("/api/case-archives", get_archives),
    Route("/api/case-archives/unpack", post_unpack, methods=["POST"]),
    Route("/api/cases/{slug}/seen-before", get_seen),
    Route("/api/seen-before", post_seen, methods=["POST"]),
    Route("/api/setup", get_setup),
    Route("/api/setup/{item}", post_setup, methods=["POST"]),
    Route("/api/cases/{slug}/worklist", get_worklist),
    Route("/api/cases/{slug}/worklist/open", post_worklist_open, methods=["POST"]),
    Route("/api/cases/{slug}/captures/compare", post_compare, methods=["POST"]),
    Route("/api/cases/{slug}/minimise", get_minimise),
    Route("/api/cases/{slug}/minimise", post_minimise, methods=["POST"]),
    Route("/api/demo", get_demo),
    Route("/api/demo", post_demo, methods=["POST"]),
]


# --- Facebook: pages and screenshots the investigator saved there  -------------

FB_PAGES = {".html", ".htm", ".mhtml", ".mht", ".webarchive"}
FB_PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif"}


def _relative(name: str | None) -> Path:
    """An upload's own relative path (a folder upload keeps 'Page_files/photo.jpg'), never one that leaves."""
    name = (name or "").replace("\\", "/")
    parts = [part for part in name.split("/") if part not in ("", ".")]
    if not parts or name.startswith("/") or ":" in parts[0] or ".." in parts or "\0" in name:
        raise HTTPException(400, "file names must be relative paths without '..'")
    return Path(*parts)


def _saved_at(value) -> datetime | None:
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        raise HTTPException(400, "saved_at must be an ISO date-time")
    return when.astimezone().replace(tzinfo=None) if when.tzinfo else when


async def add_facebook(req: Request):
    c = _case(req)
    posts, = _needs("posts")
    form = await req.form(max_files=5000, max_fields=20)
    tmp = Path(tempfile.mkdtemp(prefix=".upload-", dir=c.dir))
    try:
        pages, pictures, skipped = [], [], []
        for f in [*form.getlist("files[]"), *form.getlist("files")]:
            if not isinstance(f, UploadFile):
                continue
            rel = _relative(f.filename)
            ext = rel.suffix.lower()
            head = (await f.read(1024)).lower()
            await f.seek(0)
            # a saved page's _files folder also holds scripts, styles and SVG icons: listed, never stored
            if ext not in FB_PAGES | FB_PICTURES or ext in FB_PICTURES and b"<svg" in head:
                skipped.append(str(rel))
                continue
            dest = tmp / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(dest, "wb") as out:  # streamed, as in add_media
                while chunk := await f.read(1 << 20):
                    out.write(chunk)
            if ext in FB_PAGES:
                pages.append(dest)
            elif not any(part.endswith("_files") for part in rel.parts[:-1]):  # a page's pictures come with it
                pictures.append(await _heic_to_jpeg(dest) if ext in (".heic", ".heif") else dest)
        if not pages and not pictures:
            raise HTTPException(400, "no saved Facebook pages or screenshots")
        saved_at = _saved_at(form.get("saved_at"))
        try:
            done = await asyncio.to_thread(_import_facebook, c, posts, pages, pictures, tmp, saved_at)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return JSONResponse(done | {"skipped": skipped})
    finally:
        await form.close()
        shutil.rmtree(tmp, ignore_errors=True)


def _import_facebook(c: Case, posts, pages: list[Path], pictures: list[Path], tmp: Path, saved_at) -> dict:
    """Each page hashed into evidence, then its posts; a screenshot with a post's date line becomes that
    post, any other picture is added as a plain file."""
    found = added = 0
    for i, page in enumerate(pages):
        file, sha = posts.store(c, page, "plist" if page.suffix.lower() == ".webarchive" else page.suffix.lower()[1:])
        items = facebook.parse_saved(page, saved_at=saved_at, media_dir=tmp / f".media-{i}")
        new = posts.add_posts(c, items, evidence=file)
        found, added = found + len(items), added + len(new)
        c.audit("facebook page imported", {"name": page.name, "sha256": sha, "posts": len(items), "added": len(new)})
    for shot in pictures:
        item = facebook.parse_screenshot(shot)
        new = posts.add_posts(c, [item], kind="screenshot") if item["posted_at"] else \
            posts.add_files(c, [shot], "Facebook", None)
        found, added = found + 1, added + len(new)
    return {"added": added, "posts": found, "pages": len(pages), "screenshots": len(pictures)}


async def record_links(req: Request):
    """The court portals and race-results sites Hunt never queries, prefilled for her to open; and whether the
    OpenPowerlifting table is loaded (with the download size to show before she loads it)."""
    seeds, loaded = _case(req).seeds(), sources.activity.meta()
    return JSONResponse({"courts": sources.courts.search_links(seeds), "activity": sources.activity.search_links(seeds),
                         "powerlifting": {"loaded": loaded or None,
                                          "size": None if loaded else await setup._content_length(sources.activity.OPL)}})


async def load_powerlifting(req: Request):
    """POST {size}: the one-time OpenPowerlifting download (public domain), once she has seen its size."""
    size = (await _body(req)).get("size")
    if type(size) is not int or size != await setup._content_length(sources.activity.OPL):
        raise HTTPException(400, "send size: the download size you showed and the investigator accepted")
    if _active(req, ""):
        raise HTTPException(409, "a download is already running")
    job = Job("", "setup")  # one download at a time, as for setup
    req.app.state.jobs[job.id] = job

    async def work(job):
        job.emit({"type": "progress", "item": "powerlifting",
                  "message": f"Downloading OpenPowerlifting results ({size / 2**20:.0f} MB), then loading them"})
        return await sources.activity.update()
    job.start(work)
    return JSONResponse({"job": job.id})


async def facebook_links(req: Request):
    return JSONResponse({"links": facebook.search_links(_case(req).seeds())})


FACEBOOK_ROUTES = [
    Route("/api/cases/{slug}/facebook", add_facebook, methods=["POST"]),
    Route("/api/cases/{slug}/facebook/links", facebook_links),
    Route("/api/cases/{slug}/records/links", record_links),
    Route("/api/powerlifting", load_powerlifting, methods=["POST"]),
]


# --- Hunt Capture: the browser extension's routes, and the app's pairing screens  -

CAPTURE_FILES = {  # form field → (stored extension, magic bytes it must start with)
    "screenshot": [(".jpg", b"\xff\xd8\xff"), (".png", b"\x89PNG")],
    "archive": [(".mhtml", b"")],  # checked below: an MHTML is a MIME message, multipart/related
    "video": [(".webm", b"\x1aE\xdf\xa3"), (".mp4", b"")],
}


async def pairing_new(req: Request):
    return JSONResponse(extension.new_code(req.url.port))


async def pairing_status(req: Request):
    return JSONResponse(extension.status())


async def pairing_forget(req: Request):
    extension.forget()
    print("hunt app: Hunt Capture unpaired", file=sys.stderr)
    return JSONResponse(extension.status())


async def case_checklist(req: Request):
    return JSONResponse({"accounts": await asyncio.to_thread(extension.checklist, _case(req))})


async def case_captures(req: Request):
    return JSONResponse({"captures": extension.feed(_case(req))})


async def capture_pair(req: Request):
    b = await _body(req)
    try:
        key = extension.pair(str(b.get("code") or ""), req.headers["origin"], str(b.get("name") or ""))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    print(f"hunt app: Hunt Capture paired ({req.headers['origin']})", file=sys.stderr)  # each capture audits it too
    return JSONResponse({"key": key})


async def capture_hello(req: Request):
    cases = [{"slug": s, "label": Case.open(s).details()["label"]} for s in all_cases()]
    active = next((c for c in cases if c["slug"] == browser.active_case()), None)
    state = browser.capture()
    label = next((c["label"] for c in cases if c["slug"] == state["case"]), None)
    return JSONResponse({"version": version("hunt-osint"), **extension.status(), "cases": cases, "active_case": active,
                         "capture": state | {"label": label},
                         "stopped": browser.stops(), "guided": browser.guided()["on"]})


def _capture_state(b: dict) -> dict:
    case = b.get("case") or None
    if case is not None:
        try:
            Case.open(str(case))
        except LookupError:
            raise HTTPException(404, "no such case")
    if b.get("on") and not case:
        raise HTTPException(400, "choose a case to capture into")
    return browser.set_capture(case, bool(b.get("on")))


async def capture_state(req: Request):  # the extension's popup turned capture on or off
    state = _capture_state(await _body(req))
    print(f"hunt app: Hunt Capture {'on for ' + state['case'] if state['on'] else 'off'} (from the browser)", file=sys.stderr)
    return JSONResponse(state)


async def capture_problem(req: Request):  # the extension hit an error; Hunt shows the latest ones
    message = str((await _body(req)).get("message") or "")[:300]
    browser.problem(message)
    print(f"hunt app: Hunt Capture problem: {message}", file=sys.stderr)
    return JSONResponse({"ok": True})


async def browser_capture(req: Request):  # Hunt's own screens turned capture on or off
    state = _capture_state(await _body(req))
    return JSONResponse(state)


async def capture_signins(req: Request):
    try:
        return JSONResponse(browser.record(await _body(req)))
    except ValueError as e:
        raise HTTPException(400, str(e))


async def browser_status(req: Request):
    browser.repoint(req.url.port)  # an open Hunt Browser follows Hunt to its new port; nothing else changes
    return JSONResponse(await asyncio.to_thread(browser.status))


def _linkedin_gate(url: str, case: Case | None, confirmed: bool):
    """One gate for every LinkedIn profile page Hunt opens: LinkedIn can show the member who viewed a profile, so she
    confirms while signed in (never tip off the subject). The view is audited. Raises 409 to ask."""
    if extension.platform(url) != "LinkedIn" or not (acct := extension.account_of(url)):
        return
    try:
        signed_in = json.loads(browser.STATUS.read_text()).get("linkedin") == "signed_in"
    except (OSError, ValueError):
        signed_in = False
    asks = ["You're signed in to LinkedIn in the Hunt Browser, so it can show this member that you viewed their "
            "profile: browse logged out, or set profile viewing to private, then confirm."] if signed_in else []
    if asks and not confirmed:
        raise HTTPException(409, " ".join(asks))
    if case:
        case.audit("linkedin view", {"url": url, "account": acct, "signed_in": signed_in, "warned": bool(asks)})


async def browser_open(req: Request):
    b = await _body(req)
    case = None
    if b.get("case") is not None:
        try:
            case = Case.open(str(b["case"]))
        except LookupError:
            raise HTTPException(404, "no such case")
    _linkedin_gate(str(b.get("url") or ""), case, b.get("confirmed") is True)
    size = b.get("window") or {}
    if size and not (isinstance(size, dict) and all(isinstance(size.get(k), int) and 300 <= size[k] <= 5000
                                                      for k in ("width", "height"))):
        raise HTTPException(400, "window must be {width, height} in pixels, 300 to 5000")
    try:
        return JSONResponse(await asyncio.to_thread(browser.open_url, str(b.get("url") or ""), req.url.port, b.get("case"),
                                                    (size["width"], size["height"]) if size else None))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(503, str(e))


async def browser_sign_out(req: Request):
    try:
        where = await asyncio.to_thread(browser.sign_out)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except OSError as e:
        raise HTTPException(500, f"couldn't move the profile to the Trash: {e}")
    print("hunt app: Hunt Browser profile moved to the Trash" if where else "hunt app: no Hunt Browser profile", file=sys.stderr)
    return JSONResponse({"moved_to": where} | await asyncio.to_thread(browser.status))


async def capture_checklist(req: Request):
    b = await _body(req)
    try:
        c = Case.open(str(b.get("case") or ""))
    except LookupError:
        raise HTTPException(404, "no such case")
    return JSONResponse({"accounts": await asyncio.to_thread(extension.checklist, c)})


async def _capture_upload(req: Request, field: str, work):
    """A capture upload: the case, the page's URL (a supported site's https page), one file of the right
    kind streamed to a temp dir, then `work(case, form, path, tmp)` in a worker thread."""
    form = await req.form(max_files=1, max_fields=10)
    try:
        try:
            c = Case.open(str(form.get("case") or ""))
        except LookupError:
            raise HTTPException(404, "no such case")
        if why := c.blocked():
            raise HTTPException(409, why)
        site = extension.platform(form.get("url"))
        if not site:
            raise HTTPException(400, f"url must be a page on {', '.join(sorted(set(extension.SITES.values())))}")
        browser.stopped(form.get("url"))  # a stop clears on the next attempt: this one
        f = form.get(field)
        if not isinstance(f, UploadFile):
            raise HTTPException(400, f"no {field}")
        head = await f.read(2048)
        await f.seek(0)
        ext = next((e for e, magic in CAPTURE_FILES[field] if magic and head.startswith(magic)), None)
        if field == "archive" and b"multipart/related" in head.lower():
            ext = ".mhtml"
        if field == "video" and head[4:8] == b"ftyp":
            ext = ".mp4"
        if not ext:
            raise HTTPException(415, f"that isn't a {field} Hunt Capture sends")
        tmp = Path(tempfile.mkdtemp(prefix=".capture-", dir=c.dir))
        try:
            path = tmp / f"{field}{ext}"
            with open(path, "wb") as out:
                while chunk := await f.read(1 << 20):
                    out.write(chunk)
            return JSONResponse(await asyncio.to_thread(work, c, form, path, tmp))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    finally:
        await form.close()


def _record(form, when: str) -> dict:
    """The capture record's fields from what the extension sent with an upload ; times in UTC."""
    return extension.record(form["url"], extension.utc(form.get(when)), str(form.get("capture_version") or "")[:40] or None,
                            form.get("session") if form.get("session") in ("signed_in", "signed_out") else None)


async def capture_view(req: Request):
    return await _capture_upload(req, "screenshot", lambda c, form, path, tmp: extension.add_view(
        c, form["url"], path, extension.utc(form.get("viewed_at")), form.get("title") or "",
        form.get("kind") if form.get("kind") in ("view", "manual", "frame") else "view", _record(form, "viewed_at")))


def _page_work(c, form, path, tmp):
    done = extension.add_page(c, form["url"], path, extension.utc(form.get("viewed_at")), tmp / "media",
                              _record(form, "viewed_at"))
    diff = getattr(recheck, "diff_captures", None)  # the project notes: Check again's comparison, once it's merged
    return done | {"changes": diff(c) if diff else []}


async def capture_page(req: Request):
    return await _capture_upload(req, "archive", _page_work)


async def capture_recording(req: Request):
    return await _capture_upload(req, "video", lambda c, form, path, tmp: extension.add_recording(
        c, form["url"], path, extension.utc(form.get("started_at")), _record(form, "started_at")))


async def capture_revoked(req: Request):  # the extension saw a checkpoint/challenge/suspension address
    b = await _body(req)
    site = extension.platform(str(b.get("url") or ""))
    reason = extension.revoked(site, str(b.get("url") or ""))
    if not site or not reason:
        raise HTTPException(400, "that address isn't one a platform shows a checked or blocked account")
    state = browser.capture()
    case = Case.open(state["case"]) if state["case"] else None
    return JSONResponse(browser.stop(site, reason, b.get("url"), case))


async def capture_guided(req: Request):  # one press of Next: Hunt decides the step and audits it before it happens
    b = await _body(req)
    try:
        c = Case.open(str(b.get("case") or ""))
    except LookupError:
        raise HTTPException(404, "no such case")
    url = str(b.get("url") or "")
    if not extension.platform(url):
        raise HTTPException(400, "url must be a page on a supported site")
    if b.get("missed"):  # the step's capture never came back: the lock was released by its timer
        return JSONResponse({"audit": await asyncio.to_thread(extension.guided_missed, c, url)})
    visited = [str(v) for v in b.get("visited") or [] if isinstance(v, str)][:500]
    try:
        return JSONResponse(await asyncio.to_thread(extension.guided, c, url, bool(b.get("at_bottom")), visited))
    except PermissionError as e:
        raise HTTPException(403, str(e))


async def browser_guided(req: Request):  # guided mode's switch, from Hunt only, with her acknowledgement
    if req.method == "GET":
        return JSONResponse(browser.guided())
    b = await _body(req)
    state = browser.capture()
    try:
        return JSONResponse(browser.set_guided(bool(b.get("on")), b.get("acknowledged") is True, b.get("note"),
                                               Case.open(state["case"]) if state["case"] else None))
    except ValueError as e:
        raise HTTPException(400, str(e))


async def capture_override(req: Request):  # she confirmed one of her own contact clicks the extension asked about
    b = await _body(req)
    if not extension.platform(str(b.get("url") or "")):
        raise HTTPException(400, "url must be a page on a supported site")
    browser.her_click(str(b.get("what") or ""), str(b["url"]))
    return JSONResponse({"ok": True})


async def browser_resume(req: Request):  # she resumes a stopped platform, deliberately, from Hunt
    b = await _body(req)
    state = browser.capture()
    left = browser.resume(str(b.get("platform") or ""), Case.open(state["case"]) if state["case"] else None)
    return JSONResponse({"stopped": left})


async def browser_accounts(req: Request):
    if req.method == "GET":
        return JSONResponse(browser.accounts())
    try:
        return JSONResponse(browser.set_accounts(await _body(req)))
    except ValueError as e:  # a stopped platform's account can't change
        raise HTTPException(409, str(e))


CAPTURE_ROUTES = [
    Route("/api/pairing", pairing_status),
    Route("/api/pairing", pairing_new, methods=["POST"]),
    Route("/api/pairing/forget", pairing_forget, methods=["POST"]),
    Route("/api/cases/{slug}/checklist", case_checklist),
    Route("/api/cases/{slug}/captures", case_captures),
    Route("/api/capture/pair", capture_pair, methods=["POST"]),
    Route("/api/capture/hello", capture_hello, methods=["POST"]),
    Route("/api/capture/checklist", capture_checklist, methods=["POST"]),
    Route("/api/capture/view", capture_view, methods=["POST"]),
    Route("/api/capture/page", capture_page, methods=["POST"]),
    Route("/api/capture/recording", capture_recording, methods=["POST"]),
    Route("/api/capture/signins", capture_signins, methods=["POST"]),
    Route("/api/capture/state", capture_state, methods=["POST"]),
    Route("/api/capture/problem", capture_problem, methods=["POST"]),
    Route("/api/browser/capture", browser_capture, methods=["POST"]),
    Route("/api/browser/status", browser_status),
    Route("/api/browser/open", browser_open, methods=["POST"]),
    Route("/api/browser/sign-out", browser_sign_out, methods=["POST"]),
    Route("/api/browser/resume", browser_resume, methods=["POST"]),
    Route("/api/browser/accounts", browser_accounts, methods=["GET", "POST"]),
    Route("/api/capture/revoked", capture_revoked, methods=["POST"]),
    Route("/api/capture/guided", capture_guided, methods=["POST"]),
    Route("/api/capture/override", capture_override, methods=["POST"]),
    Route("/api/browser/guided", browser_guided, methods=["GET", "POST"]),
]


# --- the app ------------------------------------------------------------------------------------

async def _http_error(req, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, exc.status_code)


async def _server_error(req, exc: Exception):
    print(f"hunt app: {type(exc).__name__}: {exc}", file=sys.stderr)
    return JSONResponse({"error": "something went wrong on this computer; see the terminal"}, 500)


def make_app(token: str, port: int) -> Guard:
    keys.load()  # free keys saved in Hunt go into the environment the sources read
    routes = [
        Route("/login", login),
        Route("/api/startup", startup),
        Route("/api/me", get_me),
        Route("/api/me", post_me, methods=["POST"]),
        Route("/api/me", forget_me, methods=["DELETE"]),
        Route("/api/cases", list_cases),
        Route("/api/cases", create_case, methods=["POST"]),
        Route("/api/cases/{slug}", get_case),
        Route("/api/cases/{slug}/seeds", add_seeds, methods=["POST"]),
        Route("/api/cases/{slug}/suggestions", get_suggestions),
        Route("/api/cases/{slug}/case.json", case_json),
        Route("/api/cases/{slug}/search", start_search, methods=["POST"]),
        Route("/api/cases/{slug}/scan", start_scan, methods=["POST"]),
        Route("/api/jobs/{id}/events", job_events),
        Route("/api/jobs/{id}/{action:str}", job_control, methods=["POST"]),
        Route("/api/cases/{slug}/person", get_person),
        Route("/api/cases/{slug}/people", get_people),
        Route("/api/cases/{slug}/timeline", get_timeline),
        Route("/api/cases/{slug}/leads", get_leads),
        Route("/api/cases/{slug}/leads/{id}", set_lead, methods=["POST"]),
        Route("/api/cases/{slug}/people/photo", mark_photo_person, methods=["POST"]),
        Route("/api/cases/{slug}/people/{id}/hide", hide_person, methods=["POST"]),
        Route("/api/cases/{slug}/decisions", post_decision, methods=["POST"]),
        Route("/api/cases/{slug}/media", add_media, methods=["POST"]),
        Route("/api/cases/{slug}/posts", get_posts),
        Route("/api/cases/{slug}/hits/{id}", set_hit, methods=["POST"]),
        Route("/api/cases/{slug}/details", update_details, methods=["POST"]),
        Route("/api/cases/{slug}/face", face_on, methods=["POST"]),
        Route("/api/cases/{slug}/face", face_off, methods=["DELETE"]),
        Route("/api/cases/{slug}/reference", add_reference, methods=["POST"]),
        Route("/api/cases/{slug}/reference/{sha}", remove_reference, methods=["DELETE"]),
        Route("/api/cases/{slug}/close", close_case, methods=["POST"]),
        Route("/api/cases/{slug}/reopen", reopen_case, methods=["POST"]),
        Route("/api/cases/{slug}/hold", hold_case, methods=["POST"]),
        Route("/api/cases/{slug}/delete", delete_case, methods=["POST"]),
        Route("/api/settings", get_settings),
        Route("/api/settings", post_settings, methods=["POST"]),
        Route("/api/settings/logo", get_logo),
        Route("/api/keys", get_keys),
        Route("/api/keys", post_keys, methods=["POST"]),
        Route("/api/cases/{slug}/preview", public_preview, methods=["POST"]),
        Route("/api/settings/logo", post_logo, methods=["POST"]),
        Route("/api/cases/{slug}/report", get_report),
        Route("/api/cases/{slug}/report.{fmt:str}", export_report),
        Route("/evidence/{slug}/{name}", evidence),
    ] + QOL_ROUTES + FACEBOOK_ROUTES + CAPTURE_ROUTES + api2.routes() + ([Mount("/", app=Frontend(directory=STATIC, html=True))] if STATIC.is_dir() else [])
    app = Starlette(routes=routes, exception_handlers={HTTPException: _http_error, Exception: _server_error},
                    middleware=[Middleware(_Zip)])
    app.state.token, app.state.jobs = token, {}
    return Guard(app, token, port)


class _Zip:
    """gzip for the frontend and JSON (script 409 KB -> 137 KB, styles 212 -> 45 on the investigator's line, ui session 2026-12-05);
    never for event streams, evidence, media or downloads, where it would buffer or break byte ranges."""
    SKIP = (".pdf", ".zip", ".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".m4a", ".mp3")

    def __init__(self, app):
        from starlette.middleware.gzip import GZipMiddleware
        self.app, self.zip = app, GZipMiddleware(app, minimum_size=1000)

    async def __call__(self, scope, receive, send):
        p = scope.get("path", "") if scope["type"] == "http" else ""
        plain = not p or p.startswith("/evidence/") or "/events" in p or "/download" in p or p.lower().endswith(self.SKIP)
        await (self.app if plain else self.zip)(scope, receive, send)


def _warm_ocr():
    """Load the OCR engine once at start, so the first scanned sheet isn't 8 s (extract session, 2026-12-05)."""
    try:
        from .extract import docs
        docs.ocr(b"")
    except Exception:  # noqa: BLE001  no extract package or no OCR here: the first scan just loads it then
        pass


def serve(to: str = ""):
    """`hunt app`: this machine only, a random port, the browser opened with a one-time sign-in link
    (`to="me"`: on the About you page, for `hunt me`)."""
    import uvicorn
    token = secrets.token_urlsafe(32)
    sock = socket.socket()
    sock.bind(("127.0.0.1", int(os.environ.get("HUNT_PORT") or 0)))  # HUNT_PORT: a fixed port, for development
    port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/login?t={token}" + ("&to=me" if to == "me" else "")
    app = make_app(token, port)
    threading.Thread(target=_warm_ocr, daemon=True).start()
    app.app.router.lifespan_context = _watching(app.app)  # watched cases are checked while Hunt runs 
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=1))
    print(f"Hunt is running on this computer only. If your browser doesn't open, visit:\n  {url}\n"
          "Press Ctrl+C to stop.", file=sys.stderr)
    if os.environ.get("HUNT_NO_BROWSER") != "1":  # set on a headless host (the host PC): no browser, no Ollama wake
        threading.Timer(0.5, webbrowser.open, (url,)).start()
        threading.Thread(target=setup.wake_ollama, daemon=True).start()  # the local model's app, if installed and asleep
    server.run(sockets=[sock])
