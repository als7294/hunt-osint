"""Self-check for the top bar's running-jobs list (hunt/api2/jobs.py) and cancel. Run: uv run python test_jobs.py
Offline: search is stubbed; the subjects are fictional."""

import asyncio
import json
import os
import tempfile
import time
import warnings

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server  # noqa: E402

TOKEN, PORT = "test-token", 8124
BASE = f"http://127.0.0.1:{PORT}"
JSON = {"origin": BASE, "content-type": "application/json"}
c = TestClient(server.make_app(TOKEN, PORT), base_url=BASE, follow_redirects=False).__enter__()
assert c.get(f"/login?t={TOKEN}").status_code == 303
assert c.get("/api/jobs/running").json() == {"jobs": []}  # idle: nothing to show

closed = []


class Browser:  # stands in for a browser a job opens: cancel must close it
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        closed.append(True)


async def slow_search(case, seeds, emit, capture=True, pause=None):
    async with Browser():
        emit({"type": "stage", "stage": "scanning"})
        emit({"type": "scan", "checked": 3, "total": 12, "photos": 0, "videos": 0, "found": 0, "eta_s": None})
        await asyncio.sleep(30)

server.search.run = slow_search
jobs = {}
for label in ("Juniper Ashdown claim", "Corwin Vale claim"):
    slug = c.post("/api/cases", content=json.dumps({"label": label, "seeds": ["quillmoth_77"]}), headers=JSON).json()["slug"]
    jobs[slug] = c.post(f"/api/cases/{slug}/search", content="{}", headers=JSON).json()["job"]
time.sleep(0.2)

got = c.get("/api/jobs/running").json()["jobs"]
assert {j["id"] for j in got} == set(jobs.values()), got
one = next(j for j in got if j["slug"] == "juniper-ashdown-claim")
assert one == {"id": jobs["juniper-ashdown-claim"], "slug": "juniper-ashdown-claim", "kind": "search", "label": "Juniper Ashdown claim",
               "state": "running", "stage": "Reviewing footage", "done": 3, "total": 12, "pull": False}, one

assert c.post(f"/api/jobs/{one['id']}/cancel", content="{}", headers=JSON).json() == {"state": "cancelled"}
for _ in range(100):
    if c.app.app.state.jobs[one["id"]].finished:
        break
    time.sleep(0.05)
assert c.app.app.state.jobs[one["id"]].finished and closed == [True]  # the task ended and its browser closed
assert [j["slug"] for j in c.get("/api/jobs/running").json()["jobs"]] == ["corwin-vale-claim"]
c.post(f"/api/jobs/{jobs['corwin-vale-claim']}/cancel", content="{}", headers=JSON)
print("ok test_jobs")

# Nobody watching: a fake clock, no waiting.
slug = c.post("/api/cases", content=json.dumps({"label": "Idle claim", "seeds": ["quillmoth_77"]}), headers=JSON).json()["slug"]
jid = c.post(f"/api/cases/{slug}/search", content="{}", headers=JSON).json()["job"]
time.sleep(0.2)
job = c.app.app.state.jobs[jid]
assert open(os.path.join(os.environ["HUNT_HOME"], "running.txt")).read() == "1"  # counted live, not added up
t0 = job.unwatched
job.saved_at = lambda: t0 + 300  # still saving 5 min in
assert not job.stop_if_idle(t0 + 700)  # unwatched 11.6 min, but saved 6.6 min ago: keeps going
job.watchers = 1
assert not job.stop_if_idle(t0 + 2000)  # someone on the page: keeps going
job.watchers = 0
assert job.stop_if_idle(t0 + 901)  # unwatched and nothing saved for 10 min: stopped like her Cancel
for _ in range(100):
    if job.finished:
        break
    time.sleep(0.05)
assert job.finished and job.state == "cancelled"
from hunt.case import Case  # noqa: E402
assert [r[0] for r in Case.open(slug).db.execute("select action from audit where action = 'stopped: nobody watching'")] \
    == ["stopped: nobody watching"]
assert open(os.path.join(os.environ["HUNT_HOME"], "running.txt")).read() == "0"
print("ok test_jobs idle stop")
