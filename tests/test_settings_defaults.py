"""Offline check: the "How Hunt investigates" switches in Settings (hunt/report.py FLAGS) set how a NEW case starts.
Each is copied into the case when it is made (app.py create_case), so a case that exists keeps its own, and a case's
own switch wins over the default. Fictional names only. Run: python test_settings_defaults.py
"""

import os
import tempfile
import warnings

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)

warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server, search  # noqa: E402
from hunt.case import Case  # noqa: E402

TOKEN, PORT = "test-token", 8141
BASE = f"http://127.0.0.1:{PORT}"
JSON = {"origin": BASE, "content-type": "application/json"}
c = TestClient(server.make_app(TOKEN, PORT), base_url=BASE, follow_redirects=False).__enter__()
assert c.get(f"/login?t={TOKEN}").status_code in (302, 303, 307)


def new(label, **body):
    r = c.post("/api/cases", json={"label": label, "seeds": [], **body}, headers=JSON)
    assert r.status_code == 201, r.text
    return Case.open(r.json()["slug"])


# As installed: every step on, the normal time budget
s = c.get("/api/settings").json()
assert all(s[k] for k in ("records_always", "faces_always", "archives_always", "variants_always", "emails_always")), s
assert s["pixelate_children"] is False  # blurring children's faces is off unless she turns it on
assert s["deep_always"] is False
STEPS = ("variants", "emails", "archives")


def state(case):  # what the search will do for this case
    return (search.records_on(case), case.meta("face_basis") != "off", *(search.step_on(case, k) for k in STEPS), search.budget(case))


first = new("Test Person One")
assert state(first) == (True, True, True, True, True, search.BUDGET_S), state(first)

# Flipped: the next case starts without those steps, and digs twice as long
flipped = {"records_always": False, "faces_always": False, "archives_always": False, "variants_always": False, "emails_always": False, "deep_always": True}
r = c.post("/api/settings", json=flipped, headers=JSON)
assert r.status_code == 200 and r.json()["records_always"] is False and r.json()["deep_always"] is True, r.text
second = new("Test Person Two")
assert state(second) == (False, False, False, False, False, search.BUDGET_S * 2), state(second)

# One at a time: each switch moves only its own step
c.post("/api/settings", json={k: not v for k, v in flipped.items()}, headers=JSON)
for flag, i in (("archives_always", 4), ("variants_always", 2), ("emails_always", 3)):
    c.post("/api/settings", json={flag: False}, headers=JSON)
    got = state(new(f"Test Person {flag}"))
    assert [n for n, on in enumerate(got[:5]) if not on] == [i], (flag, got)
    c.post("/api/settings", json={flag: True}, headers=JSON)

# The case that already existed is untouched, and a case's own switch wins over the default
assert state(Case.open(first.name)) == (True, True, True, True, True, search.BUDGET_S)
c.post("/api/settings", json={"records_always": False}, headers=JSON)
assert search.records_on(new("Test Person Three", records=True))
assert c.post("/api/settings", json={"records_always": "yes"}, headers=JSON).status_code == 400  # a switch is true or false
print("ok: settings defaults reach new cases only")
