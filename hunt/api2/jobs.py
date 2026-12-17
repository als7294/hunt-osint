"""What's running, for the top bar's quiet pill (shell.js). Cancel is the existing POST /api/jobs/{id}/cancel.

    GET /api/jobs/running → {jobs: [{id, slug, kind, label, state, stage, done, total, pull}]}
        One per unfinished job that belongs to a case, oldest first. stage: the latest stage event in plain words;
        done/total: the latest counts any event carried (null when none has: the ring just turns). pull: a MediaPuller case.
"""

import json

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..case import Case

WORDS = {"asking": "Searching", "finding": "Matching", "collecting": "Saving posts", "scanning": "Reviewing footage",
         "following": "Reading the accounts she chose", "rechecking": "Checking again", "capturing": "Taking screenshots"}
COUNTED = {"scan", "source", "collect", "progress"}  # the job's own counts; a sub-step's "2 of 2" would read as finished


def summary(job) -> dict:
    stage, done, total = "", None, None
    for _, raw in reversed(job.events):  # newest first: the first stage and the first counts found are the latest
        e = json.loads(raw)
        if not stage and e.get("type") == "stage":
            stage = e.get("text") or WORDS.get(e.get("stage"), str(e.get("stage") or "").capitalize())
        if total is None and e.get("type") in COUNTED and isinstance(e.get("total"), int) and e["total"] > 0:
            got = next((e[k] for k in ("checked", "saved", "done") if isinstance(e.get(k), int)), None)
            if got is not None:
                done, total = min(got, e["total"]), e["total"]
        if stage and total is not None:
            break
    try:
        c = Case.open(job.slug)
        label, pull = c.details()["label"], bool(c.meta("media_since"))
    except LookupError:  # the case was deleted while its job ran
        label, pull = job.slug, False
    return {"id": job.id, "slug": job.slug, "kind": job.kind, "label": label, "state": job.state,
            "stage": stage or "Starting", "done": done, "total": total, "pull": pull}


async def running(req: Request):
    jobs = [j for j in req.app.state.jobs.values() if j.slug and not j.finished]  # "" = setup downloads, not a case's work
    return JSONResponse({"jobs": [summary(j) for j in jobs]}, headers={"cache-control": "no-store"})


ROUTES = [Route("/api/jobs/running", running)]
