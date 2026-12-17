# That's them while the search runs: once it ends, the choice's deep follow (search.second_pass) runs for that account,
# once, before the detective; a choice made before the search started is not followed again (app.start_search).
import asyncio
import os
import tempfile
import time

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
os.environ["HUNT_OFFLINE"] = "1"

from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server, search  # noqa: E402
from hunt.case import Case  # noqa: E402

BASE = "http://127.0.0.1:8199"
H = {"origin": BASE, "content-type": "application/json"}
OLD, NEW = "https://instagram.com/before_x", "https://instagram.com/during_x"
followed, order = [], []


async def fake_run(case, seeds, emit, capture=True, pause=None):
    case.decide(NEW, "him")  # she answers while it searches
    await asyncio.sleep(0)
    return {}


async def fake_second(case, url, emit):
    followed.append(url)
    order.append("second")
    return []


async def fake_detective(c, emit, url=None, pause=None):
    order.append("detective")

search.run, search.second_pass, server._detective = fake_run, fake_second, fake_detective
c = TestClient(server.make_app("t1", 8199), base_url=BASE, follow_redirects=False).__enter__()
c.get("/login?t=t1")
slug = c.post("/api/cases", headers=H, json={"label": "choice", "fields": {"name": "Sam Ridley", "city": "Orlando", "state": "FL"}}).json()["slug"]
Case.open(slug).decide(OLD, "him")  # chosen before: its follow already ran
c.post(f"/api/cases/{slug}/search", headers=H, json={}).raise_for_status()
end = time.monotonic() + 20
while time.monotonic() < end and "detective" not in order:
    time.sleep(0.1)
assert followed == [NEW], followed
assert order == ["second", "detective"], order
print("ok")

# Any other steer while a job runs (Not them, a relative, a new name): it waits for that job and starts when it ends
from hunt import detective  # noqa: E402
steered = []


async def fake_steer(case, emit, what, pause=None):
    steered.append(what)

detective.after_steer = fake_steer
gate = asyncio.Event()


async def slow_run(case, seeds, emit, capture=True, pause=None):
    while not gate.is_set():
        await asyncio.sleep(0.05)
    return {}
search.run = slow_run
order.clear()
c.post(f"/api/cases/{slug}/seeds", headers=H, json={"seeds": [{"kind": "username", "value": "sam_r_x"}]})
c.post(f"/api/cases/{slug}/search", headers=H, json={}).raise_for_status()
r = c.post(f"/api/cases/{slug}/decisions", headers=H, json={"url": "https://instagram.com/someone_else", "decision": "not him"}).json()
assert r.get("job"), r  # the running search's id to follow, not None
c.portal.call(gate.set)
end = time.monotonic() + 20
while time.monotonic() < end and not steered:
    time.sleep(0.1)
assert steered and "someone_else" in steered[0], steered
print("ok")
# the waiting steer's job is announced on the finished job ({"type": "next", "job": id}) and audited
k = Case.open(slug)
assert any(a["action"] == "steer started" for a in k.rows("select action from audit")), "no steer audit line"
print("ok")
