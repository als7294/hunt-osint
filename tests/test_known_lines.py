"""Self-check: GET /profile-lines gives the "What we know" tab the profile report's own sentences. Offline, made-up case.
Run: uv run python test_known_lines.py"""
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it

from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server, posts as _posts  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

TT = "https://www.tiktok.com/@maya.builds"
case = Case.create("Known lines")
case.add_seeds([Seed("name", "Maya Penn")], typed=True)
case.add_finding(Finding("t", Seed("name", "Maya Penn"), "TikTok", TT, {"fullname": "Maya Penn"}))
case.decide(TT, "him")
facts = [{"kind": "employer", "value": "Summit Ridge Builders", "current": True, "by": "model:x", "about": "subject",
          "quote": "I work as a project manager at Summit Ridge Builders."},
         {"kind": "vehicle", "value": {"make": "Subaru", "model": "Outback", "year": 2021}, "by": "model:x", "about": "subject",
          "quote": "I finally bought my first car, a 2021 Subaru Outback."}]
case.db.executescript(_posts.SCHEMA + _posts.EXTRA)
cur = case.db.execute("insert into posts (source, account_url, url, posted_at, text) values ('t', ?, ?, ?, ?)",
                      (TT, f"{TT}/video/1", "2026-03-03", "storytime"))
case.db.execute("insert into post_extra values (?, ?)", (cur.lastrowid, json.dumps({"facts": facts})))
case.db.commit()

c = TestClient(server.make_app("test-token", 8126), base_url="http://127.0.0.1:8126", follow_redirects=False).__enter__()
assert c.get("/login?t=test-token").status_code == 303
r = c.get(f"/api/cases/{case.name}/profile-lines").json()
assert set(r) == {"work", "school", "vehicles", "hometown", "area", "rejected"}, r
assert r["work"] and r["work"][0]["text"].startswith("A video posted March 3, 2026 says") and r["work"][0]["text"].endswith(f"({TT}/video/1)."), r["work"]
assert any("2021 Subaru Outback" in v["text"] for v in r["vehicles"]) and r["school"] == [] and r["hometown"] == [], r
print("ok")

# her call on a line: not right leaves it out of the tab and the report, kept for undo; right is marked; null takes it back
work, car = r["work"][0], r["vehicles"][0]
assert work["decision"] is None and work["id"].startswith("work:"), work
P = lambda body: c.post(f"/api/cases/{case.name}/profile-lines", json=body, headers={"origin": "http://127.0.0.1:8126"})
got = P({"id": work["id"], "decision": "not right"}).json()  # plus job, once the investigator's after_fact_call is in
assert {k: got[k] for k in ("id", "decision")} == {"id": work["id"], "decision": "not right"}, got
r = c.get(f"/api/cases/{case.name}/profile-lines").json()
assert r["work"] == [] and [x["id"] for x in r["rejected"]] == [work["id"]] and r["rejected"][0]["text"] == work["text"], r
assert "Summit Ridge Builders" not in c.get(f"/api/cases/{case.name}/report.html?view=1").text
assert P({"id": car["id"], "decision": "right"}).status_code == 200
r = c.get(f"/api/cases/{case.name}/profile-lines").json()
assert r["vehicles"][0]["decision"] == "right" and r["vehicles"][0]["id"] == car["id"], r
assert P({"id": work["id"], "decision": None}).json()["decision"] is None
r = c.get(f"/api/cases/{case.name}/profile-lines").json()
assert r["work"][0]["id"] == work["id"] and r["rejected"] == [], r
assert P({"id": "work:nope", "decision": "right"}).status_code == 400 and P({"id": car["id"], "decision": "maybe"}).status_code == 400
print("ok: calls")
