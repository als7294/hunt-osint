"""The one-zip download: Report.pdf, Exhibits/, Media/<platform_handle>/ with every saved file, manifest, hashes and logs
(hunt/bundle.py download()). Each zip is also kept in cases/<slug>/exports/.

  GET  /api/cases/{slug}/download.zip            build and send it (?screening=1 for the screening report)
  POST /api/cases/{slug}/download                 the same as a job, for big cases: events stage (last: stage "ready" {file, url, files, sha256, seconds}), then done
  GET  /api/cases/{slug}/downloads/{name}         a zip (or PDF) made earlier, from exports/ (?view=1: a PDF inline, for Hunt's pop-up)

Monitoring (her "check again every month / every 3 months"):
  GET  /api/cases/{slug}/update                   {since, new_posts, title}: what an update would hold now (?since=YYYY-MM-DD)
  GET  /api/cases/{slug}/update.zip               the update: "Update: 6 new posts since October 3, 2026" and its pictures
  POST /api/cases/{slug}/update                   the same as a job (stage "ready" {file, url, ...})
  GET  /api/watch/due                             {count, cases: [{slug, label, every_days, every, next, due}]}
Accounts summary (the Report tab's button):
  POST /api/cases/{slug}/accounts-summary {}      job → stage "ready" {file, url}: a short PDF of the possible accounts only
"""

import asyncio
import re

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .. import bundle, demo, exhibit, report, search, watch
from ..app import _case, _hits, _module, _new_job, _posts, _report

NAME = re.compile(r"[\w.-]+\.(?:zip|pdf)")


def _since(req: Request, c) -> str:
    """Since when an update reaches: ?since=, else her last report, else when watching started, else the report window."""
    asked = req.query_params.get("since") or ""
    if re.fullmatch(r"\d{4}-\d\d-\d\d", asked):
        return asked
    return (report.last_report(c) or watch.state(c).get("started") or report.default_keep_from(c))[:10]


async def _compose(c, export: bool, **kw) -> dict:
    """report.compose as the app's _report does it, with the extra options updates and summaries need."""
    snap, posts, hits = await search.snapshot(c), await _posts(c), await _hits(c)
    checks = await asyncio.to_thread(c.verify, not export)
    scan = _module("scan")
    labels = {k: v.get("label", k) for k, v in getattr(scan, "CATEGORIES", {}).items()}
    return report.compose(c, snap, posts, hits, checks, labels=labels, prefs=demo.PREFS if c.meta("demo") else None, **kw)


async def build(req: Request, c, emit=lambda e: None, update: bool = False) -> dict:
    emit({"type": "stage", "stage": "report", "text": "Writing the update" if update else "Writing the report"})
    rep = await _compose(c, True, update_since=_since(req, c)) if update else await _report(req, c, export=True)
    emit({"type": "stage", "stage": "exhibits", "text": "Making the exhibit screenshots"})
    exhibit.stop_preshoot(c)  # the export shoots what the pull's pre-shoot hasn't yet; what it finished is reused
    async with search.HEAVY:
        await exhibit.make(c, rep, emit)  # one screenshot per post, as she makes them; it becomes the exhibit's file
    if (lay := req.query_params.get("layout")) in ("investigator", "detailed", "profile"):  # the export picker's choice, this download only
        rep["header"]["layout"] = lay
    page = report.to_html(c, rep, pdf=True)
    emit({"type": "stage", "stage": "pdf", "text": "Printing the PDF"})
    async with search.HEAVY:
        pdf = await report.to_pdf(page, rep)
    (c.dir / "exports").mkdir(parents=True, exist_ok=True)  # the PDF on its own, at once: she reads it while the zip packs
    name = f"{c.name}-report-{report.now()[:19].replace(':', '').replace('-', '')}.pdf"
    (c.dir / "exports" / name).write_bytes(pdf)
    emit({"type": "stage", "stage": "pdf", "text": "The PDF is ready", "file": name, "url": f"/api/cases/{c.name}/downloads/{name}"})
    emit({"type": "stage", "stage": "zip", "text": "Packing every saved file"})
    made = await asyncio.to_thread(bundle.download, c, c.dir / "exports", pdf, rep, update)
    c.audit("report exported", {"format": "update" if update else "zip", "screening": rep["screening"],
                                "tampered": rep["checks"]["tampered"]} | ({"since": rep["update_since"]} if update else {}))
    return made


async def get_zip(req: Request):
    c = _case(req)
    made = await build(req, c)
    return FileResponse(made["path"], media_type="application/zip", filename=made["path"].rsplit("/", 1)[-1].rsplit("\\", 1)[-1],
                        headers={"x-bundle-sha256": made["sha256"], "x-files": str(made["files"])})


async def start_zip(req: Request):
    c = _case(req)

    async def work(job):
        made = await build(req, c, job.emit)
        name = made["path"].replace("\\", "/").rsplit("/", 1)[-1]
        job.emit({"type": "stage", "stage": "ready", "text": "Ready", "file": name, "url": f"/api/cases/{c.name}/downloads/{name}", "files": made["files"],
                  "sha256": made["sha256"], "seconds": made["seconds"]})
    return _new_job(req, c.name, "download", work)


async def get_made(req: Request):
    c, name = _case(req), req.path_params["name"]
    path = c.dir / "exports" / name
    if not NAME.fullmatch(name) or not path.is_file():
        raise HTTPException(404, "no such download")
    if name.endswith(".pdf") and req.query_params.get("view") == "1":  # shown in Hunt's own pop-up (MediaPuller): inline, framed by Hunt only
        return FileResponse(path, media_type="application/pdf", filename=name, content_disposition_type="inline",
                            headers={"content-security-policy": "frame-ancestors 'self'"})  # only framing is limited: a default-src 'none' also stopped Chrome's own PDF viewer, so the pop-up stayed blank
    return FileResponse(path, media_type="application/pdf" if name.endswith(".pdf") else "application/zip", filename=name)


async def get_update(req: Request):
    c = _case(req)
    rep = await _compose(c, False, update_since=_since(req, c))
    return JSONResponse({"since": rep["update_since"], "new_posts": len(rep["findings"]), "title": rep["header"]["title"]})


async def get_update_zip(req: Request):
    c = _case(req)
    made = await build(req, c, update=True)
    return FileResponse(made["path"], media_type="application/zip", filename=made["path"].replace("\\", "/").rsplit("/", 1)[-1])


async def start_update(req: Request):
    c = _case(req)

    async def work(job):
        made = await build(req, c, job.emit, update=True)
        name = made["path"].replace("\\", "/").rsplit("/", 1)[-1]
        job.emit({"type": "stage", "stage": "ready", "text": "Ready", "file": name, "url": f"/api/cases/{c.name}/downloads/{name}",
                  "files": made["files"], "sha256": made["sha256"], "seconds": made["seconds"]})
    return _new_job(req, c.name, "update", work)


async def get_due(req: Request):
    return JSONResponse(await asyncio.to_thread(watch.due_list))


async def start_summary(req: Request):
    """A short PDF of the possible accounts only: her synopsis lines and each account's page, no posts."""
    c = _case(req)

    async def work(job):
        job.emit({"type": "stage", "stage": "report", "text": "Writing the accounts summary"})
        rep = await _compose(c, True, accounts_only=True)
        job.emit({"type": "stage", "stage": "pdf", "text": "Printing the PDF"})
        async with search.HEAVY:
            pdf = await report.to_pdf(report.to_html(c, rep, pdf=True), rep)
        (c.dir / "exports").mkdir(parents=True, exist_ok=True)
        name = f"{c.name}-accounts-{report.now()[:19].replace(':', '').replace('-', '')}.pdf"
        (c.dir / "exports" / name).write_bytes(pdf)
        c.audit("report exported", {"format": "accounts summary", "file": name})
        job.emit({"type": "stage", "stage": "ready", "text": "Ready", "file": name, "url": f"/api/cases/{c.name}/downloads/{name}"})
    return _new_job(req, c.name, "accounts summary", work)


ROUTES = [Route("/api/cases/{slug}/update", get_update), Route("/api/cases/{slug}/update.zip", get_update_zip),
          Route("/api/cases/{slug}/update", start_update, methods=["POST"]), Route("/api/watch/due", get_due),
          Route("/api/cases/{slug}/accounts-summary", start_summary, methods=["POST"]),Route("/api/cases/{slug}/download.zip", get_zip), Route("/api/cases/{slug}/download", start_zip, methods=["POST"]),
          Route("/api/cases/{slug}/downloads/{name}", get_made)]
