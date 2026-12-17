"""Self-check for the report session's routes: the one-zip download, an edited sentence, intake, what's new, key dates and
feedback. Offline, on the fictional demo case; the PDF printer is stubbed (Chromium isn't needed). Run: python test_report_routes.py
"""

import io
import json
import os
import tempfile
import warnings
import zipfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
tempfile.tempdir = os.environ["HUNT_HOME"]  # every temp folder this test makes goes inside it...
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)  # ...and is removed at the end

warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server, demo, report  # noqa: E402


PRINTED = []  # the pages handed to the printer, last last


async def fake_pdf(page_html, rep=None):
    PRINTED.append(page_html)
    assert "Exhibit 1" in page_html and ("Social Media and Online Activity Investigation" in page_html or "PROFILE REPORT" in page_html)
    return b"%PDF-1.4 stub"
report.to_pdf = fake_pdf
demo.build()
TOKEN, PORT = "test-token", 8135
BASE = f"http://127.0.0.1:{PORT}"
JSON = {"origin": BASE, "content-type": "application/json"}
c = TestClient(server.make_app(TOKEN, PORT), base_url=BASE, follow_redirects=False).__enter__()
assert c.get(f"/login?t={TOKEN}").status_code == 303
case = f"/api/cases/{demo.SLUG}"

# Her own sentence for a kept item, with the wording check; then the download carries it
r = c.post(f"{case}/hits/3/sentence", json={"text": "He clearly lifts a box into a van"}, headers=JSON)
assert r.status_code == 200 and r.json()["wording"][0]["word"] == "clearly", r.text
assert c.post(f"{case}/hits/999/sentence", json={"text": "x"}, headers=JSON).status_code == 404
rep = c.get(f"{case}/report").json()
assert any(f["sentence"].startswith("He clearly") for f in rep["findings"]) and rep["wording"], rep["wording"]
assert rep["observations"] and rep["timeline"] and any(t["kind"] == "deleted" for t in rep["timeline"]), rep["timeline"]

r = c.get(f"{case}/download.zip")
assert r.status_code == 200 and r.headers["content-type"] == "application/zip", r.text[:300]
z = zipfile.ZipFile(io.BytesIO(r.content))
names = z.namelist()
assert names[0] == "Report.pdf" and z.read("Report.pdf").startswith(b"%PDF"), names
media = [n for n in names if n.startswith("Media/")]
_kinds = c.get(f"{case}/report-kind").json()
assert {"id": "profile", "title": "Profile report"} in _kinds["kinds"], _kinds
assert c.post(f"{case}/report-kind", json={"kind": "profile"}, headers=JSON).json()["kind"] == "profile"
assert c.get(f"{case}/download.zip").status_code == 200 and "<h1>PROFILE REPORT</h1>" in PRINTED[-1]  # her pick sets the layout
c.post(f"{case}/report-kind", json={"kind": "social"}, headers=JSON)
assert c.get(f"{case}/download.zip?layout=profile").status_code == 200  # the export picker's "Profile report"
assert "<h1>PROFILE REPORT</h1>" in PRINTED[-1] and "PROFILE REPORT" not in PRINTED[0], "the profile report opens the PDF"
assert len(media) == int(r.headers["x-files"]) and not any(n.endswith(".mp4") for n in media)  # photos only, by default
opts = c.post(f"{case}/report-options", json={"preserve_videos": True}, headers=JSON).json()
assert opts["preserve_videos"] is True and opts["kind"] == "social" and "line" in opts["videos"], opts
assert any(n.startswith("Media/instagram_dorianvell/") and n.endswith(".mp4")
           for n in zipfile.ZipFile(io.BytesIO(c.get(f"{case}/download.zip").content)).namelist())
assert c.post(f"{case}/report-options", json={"preserve_videos": "yes"}, headers=JSON).status_code == 400
c.post(f"{case}/report-options", json={"preserve_videos": False}, headers=JSON)
assert c.post(f"{case}/report-options", json={"person_word": "the claimant"}, headers=JSON).json()["person_word"] == "the claimant"
assert "the claimant posted" not in json.dumps(c.get(f"{case}/report").json()["findings"]) and "(one possible account) posted" in json.dumps(c.get(f"{case}/report").json()["findings"])
assert c.post(f"{case}/report-options", json={"person_word": "the fraudster"}, headers=JSON).status_code == 400
c.post(f"{case}/report-options", json={"person_word": ""}, headers=JSON)
accts = c.get(f"{case}/keep-account").json()["accounts"]
bs = next(a for a in accts if "bsky" in a["url"])
assert bs["posts"] >= 4 and bs["keep"] is False, accts
before = len(c.get(f"{case}/report").json()["exhibits"])
kr = c.post(f"{case}/keep-account", json={"url": bs["url"], "keep": True}, headers=JSON).json()
assert kr["from"] == "2026-03-02" and 0 < kr["kept"] < bs["posts"], kr  # default: from the date of loss, not the 2025 hike
after = c.get(f"{case}/report").json()
assert len(after["exhibits"]) > before and any(f["id"].startswith("E-p") for f in after["findings"]), after["findings"]
dates = [f["posted_at"] for f in after["findings"] if f["posted_at"]]
assert dates == sorted(dates), dates  # date order, exhibits the same
c.post(f"{case}/keep-account", json={"url": bs["url"], "keep": False}, headers=JSON)
assert len(c.get(f"{case}/report").json()["exhibits"]) == before
# "Keep all from …": a date of her own, nothing before it; the default is the date of loss
assert c.get(f"{case}/keep-account").json()["from_default"] == "2026-03-02"
kr = c.post(f"{case}/keep-account", json={"url": bs["url"], "keep": True, "from": "2026-05-01"}, headers=JSON).json()
assert kr["from"] == "2026-05-01" and 0 < kr["kept"] < bs["posts"], kr
late = c.get(f"{case}/report").json()["findings"]
assert all(f["posted_at"][:10] >= "2026-05-01" for f in late if f["id"].startswith("E-p")) and any(f["id"].startswith("E-p") for f in late)
assert c.get(f"{case}/keep-account").json()["accounts"][0]["from"] in ("2026-05-01", None)
assert c.post(f"{case}/keep-account", json={"url": bs["url"], "keep": True, "from": "soon"}, headers=JSON).status_code == 400
whole = c.post(f"{case}/keep-account", json={"url": bs["url"], "keep": True, "from": "all"}, headers=JSON).json()
assert whole["from"] == "all" and whole["kept"] == bs["posts"], whole
assert any(f["posted_at"][:4] == "2025" for f in c.get(f"{case}/report").json()["findings"] if f["id"].startswith("E-p"))
c.post(f"{case}/keep-account", json={"url": bs["url"], "keep": False}, headers=JSON)
assert sum(n.startswith("Exhibits/") for n in names) == len(rep["exhibits"]), (names, len(rep["exhibits"]))
sums = z.read("SHA256SUMS").decode().splitlines()
assert len(sums) == len(media) and all(line.split("  ", 1)[1] in names for line in sums)
assert {"README.txt", "manifest.csv", "search-log.csv", "audit-log.csv", "notes.csv"} <= set(names)
made = c.get(f"{case}/downloads/{r.headers['content-disposition'].split('filename=')[1].strip(chr(34))}")
assert made.status_code == 200 and made.content == r.content
assert c.get(f"{case}/downloads/..%2Fcase.db").status_code == 404

# Intake: pasted text and a base64 file
r = c.post("/api/intake", json={"text": "Claimant: Alex Example\nDOB: 1/2/1990\nClaim No: AB-1234\nCarrier: Example Mutual"},
           headers=JSON)
assert r.status_code == 200 and r.json()["name"] == "Alex Example" and r.json()["claim_no"] == "AB-1234", r.text
assert c.post("/api/intake", json={"file": "%%%"}, headers=JSON).status_code == 400

# The subject file from a TLO report, kept on the case and shown in the report's identifiers
sf = {"aliases": ["Dorian Velle"], "employers": [{"name": "DESERT FREIGHT SOLUTIONS", "city": "Mesa", "state": "AZ", "from": "06/2012",
      "to": "02/2017", "kind": "employer"}], "vehicles": [{"year": 2019, "make": "Ford", "model": "Transit", "colour": "white",
      "plate_state": "AZ", "plate": None}], "physical": {"race": "White", "height": "5'11\"", "note": "SSN 123-45-6789"}, "ssn": "x"}
kept = c.post(f"{case}/subject-file", json=sf, headers=JSON).json()
assert "ssn" not in kept and "123-45" not in json.dumps(kept) and c.get(f"{case}/subject-file").json() == kept, kept
ids = c.get(f"{case}/report").json()["identifiers"]["supplied"]
assert {"kind": "alias", "value": "Dorian Velle"} in ids and any(x["kind"] == "vehicle" and "Ford" in x["value"] for x in ids), ids

# What's new since the last look, and key dates
first = c.get(f"{case}/whats-new").json()
assert first["since"] is None and first["new"] and first["gone"], first  # the demo's re-check found a deleted post
assert c.post(f"{case}/whats-new", headers=JSON).json()["new"] and c.get(f"{case}/whats-new").json()["new"] == []
assert c.post(f"{case}/key-dates", json={"key_dates": [{"label": "IME", "date": "2027-01-15"}]}, headers=JSON).json() == \
    {"key_dates": [{"label": "IME", "date": "2027-01-15"}]}
assert c.post(f"{case}/key-dates", json={"key_dates": [{"label": "IME", "date": "soon"}]}, headers=JSON).status_code == 400

# Report kind, her template, and Clean a document
assert c.get(f"{case}/report-kind").json()["kind"] == "social"
assert c.post(f"{case}/report-kind", json={"kind": "mining"}, headers=JSON).json()["kind"] == "mining"
assert c.get(f"{case}/report").json()["header"]["title"] == "Internet Mining Search"
assert c.post(f"{case}/report-kind", json={"kind": "x"}, headers=JSON).status_code == 400
c.post(f"{case}/report-kind", json={"kind": "social"}, headers=JSON)
assert c.post("/api/report-templates/social", json={"title": "Her Report"}, headers=JSON).json() == {"title": "Her Report", "found": {}}
assert c.get(f"{case}/report").json()["header"]["title"] == "Her Report" and c.get("/api/report-templates/mining").json() == {"found": {}}
import base64  # noqa: E402
r = c.post("/api/sanitize", json={"file": base64.b64encode(b"Claimant: Alex Example\nSSN: 123-45-6789\nCall 480-555-0143").decode(),
                                  "filename": "case.txt"}, headers=JSON).json()
cleaned = c.get(r["url"]).text
assert "Alex" not in cleaned and "123-45" not in cleaned and "[PHONE 1]" in cleaned, (cleaned, r)
assert r["by_kind"] == {"SSN": 1, "PHONE": 1, "NAME": 1} and r["removed"] == 3 and r["name"] == "case-clean.txt", r
assert c.get("/api/sanitize/AAAAAAAAAAAAAAAAAAAA/case-clean.txt").status_code == 404
assert c.post("/api/sanitize", json={"file": base64.b64encode(b"x").decode(), "filename": "old.doc"}, headers=JSON).status_code == 400
assert c.post("/api/sanitize", json={"file": "!!"}, headers=JSON).status_code == 400
# A cleaned past report kept as her template, in one step
past = ("SOCIAL MEDIA CANVASS REPORT\nClaimant: Alex Example\nSYNOPSIS\nOn [DATE 1], one possible profile was located on Facebook. "
        "It was last updated on [DATE 2].\nFINDINGS\nNothing further.").encode()
r = c.post("/api/sanitize", json={"file": base64.b64encode(past).decode(), "filename": "past.txt"}, headers=JSON).json()
t = c.post(r["url"] + "/template", json={"kind": "social"}, headers=JSON).json()
assert t["headings"] == ["SOCIAL MEDIA CANVASS REPORT", "SYNOPSIS", "FINDINGS"] and t["title"] == "Social Media Canvass Report", t
assert t["synopsis_sample"].startswith("On [DATE 1], one possible profile was located on Facebook"), t
assert os.path.isfile(os.path.join(t["folder"], t["file"])) and "Alex" not in open(os.path.join(t["folder"], t["file"])).read()
got = c.get("/api/report-templates/social").json()
assert got["found"]["headings"] == t["headings"] and got["title"] == "Her Report"  # a title she set already wins
assert c.post(r["url"] + "/template", json={"kind": "other"}, headers=JSON).status_code == 400
r2 = c.post("/api/sanitize", json={"file": base64.b64encode(b"MINING REPORT\nSUMMARY\nA page names [NAME 1].").decode(),
                                   "filename": "mining.txt"}, headers=JSON).json()
t2 = c.post("/api/report-templates/social", json={"from_clean": r2["url"]}, headers=JSON).json()
assert [f["file"] for f in t2["found"]["files"]] == ["past-clean.txt", "mining-clean.txt"] and t2["title"] == "Her Report", t2
assert c.post("/api/report-templates/social", json={"from_clean": "/api/sanitize/../../keys.env"}, headers=JSON).status_code == 404

# Monitoring: an update since a date, the cases due a check, and the accounts summary
printed = []


async def any_pdf(page_html, rep=None):
    printed.append(page_html)
    return b"%PDF-1.4 stub"
report.to_pdf, real_pdf = any_pdf, report.to_pdf


def finish(job_id):  # wait for a job and hand back its "ready" event
    import time
    job = c.app.app.state.jobs[job_id]
    for _ in range(600):
        if job.finished:
            break
        time.sleep(0.05)
    ready = [e for e in (json.loads(x) for _, x in job.events) if e.get("stage") == "ready"]
    assert ready, job.events
    return ready[-1]


from hunt.case import Case  # noqa: E402
assert Case.open(demo.SLUG).blocked()  # closed: she closes a case, then exports it; the export job still runs
assert finish(c.post(f"{case}/download", json={}, headers=JSON).json()["job"])["url"]
Case.open(demo.SLUG).reopen()  # the demo is built closed (read-only); reads and reviews need it open
up = c.get(f"{case}/update?since=2026-01-01").json()
assert up["since"] == "2026-01-01" and up["title"].startswith("Update: ") and "since January 1, 2026" in up["title"], up
assert up["new_posts"] >= 1, up
from hunt import watch as _watch  # noqa: E402  what the monitoring checks found leads the update
_c = Case.open(demo.SLUG)
_c.db.executescript(_watch.SCHEMA)
_c.db.execute("insert into alerts values (null, '2026-06-01T00:00:00+00:00', 'profile changed', 'the Bluesky account''s bio changed', 0, 0)")
ready = finish(c.post(f"{case}/update?since=2026-01-01", json={}, headers=JSON).json()["job"])
assert "This update covers what was posted, or first found, since January 1, 2026" in printed[-1] and not report.forbidden(printed[-1])
assert "Since January 1, 2026, the monitoring checks found: the Bluesky account&#x27;s bio changed." in printed[-1], printed[-1][-3000:]
z = zipfile.ZipFile(io.BytesIO(c.get(ready["url"]).content))
assert "Report.pdf" in z.namelist() and all(not n.startswith("Media/") or n for n in z.namelist())
assert c.get(f"{case}/update").json()["since"] >= "2026-01-01"  # her last report (the zips above) now sets the start
assert c.post(f"{case}/watch", json={"on": True, "every_days": 30}, headers=JSON).status_code == 200
due = c.get("/api/watch/due").json()
assert any(x["slug"] == demo.SLUG and x["every"] == "every month" for x in due["cases"]) and "count" in due, due
ready = finish(c.post(f"{case}/accounts-summary", json={}, headers=JSON).json()["job"])
assert ready["file"].endswith(".pdf") and c.get(ready["url"]).content == b"%PDF-1.4 stub", ready
assert "ACCOUNTS SUMMARY" in printed[-1] and "Exhibit 1" not in printed[-1].split("possible")[0]
c.post(f"{case}/watch", json={"on": False}, headers=JSON)
report.to_pdf = real_pdf

# Feedback: appended, listed newest first
for note in ("The PDF button is hard to find", "Love the timeline"):
    assert c.post("/api/feedback", json={"screen": "report", "note": note, "case": demo.SLUG}, headers=JSON).json()["ok"]
assert c.post("/api/feedback", json={"screen": "report", "note": ""}, headers=JSON).status_code == 400
got = c.get("/api/feedback").json()["feedback"]
assert [g["note"] for g in got] == ["Love the timeline", "The PDF button is hard to find"] and got[0]["id"] == 2, got
assert len(open(os.path.join(os.environ["HUNT_HOME"], "feedback.jsonl")).read().splitlines()) == 2
json.loads(open(os.path.join(os.environ["HUNT_HOME"], "feedback.jsonl")).readline())


# dated aerial photographs of an address (research's hunt/aerial.py, stubbed: no network here), kept as evidence and
# printed in her PROFILE with the date each was taken and its source
import sys as _sys, types as _types  # noqa: E402
_png = io.BytesIO()
__import__("PIL.Image", fromlist=["Image"]).new("RGB", (60, 60), (90, 120, 80)).save(_png, "PNG")
_fake = _types.ModuleType("hunt.aerial")
async def _geo(address): return (28.54, -81.38)  # noqa: E704
async def _hist(lat, lon, around=None): return [  # noqa: E704
    {"date": "2023-01-12", "year": 2023, "gsd_m": 0.3, "url": "https://example.test/a.png", "item": "a",
     "source": "USDA NAIP aerial photograph (public domain), via Microsoft Planetary Computer",
     "quote": "An aerial photograph taken January 12, 2023 shows the area within 60 meters of this point."},
    {"date": "2025-03-03", "year": 2025, "gsd_m": 0.3, "url": "https://example.test/b.png", "item": "b",
     "source": "USDA NAIP aerial photograph (public domain), via Microsoft Planetary Computer",
     "quote": "An aerial photograph taken March 3, 2025 shows the area within 60 meters of this point."}]
async def _img(shot): return _png.getvalue()  # noqa: E704
_fake.geocode, _fake.history, _fake.image = _geo, _hist, _img
_sys.modules["hunt.aerial"] = _fake
_ac = Case.create("Aerial check (fictional)", "", kind="insurance", injury_date="2025-03-01")
r = c.post(f"/api/cases/{_ac.name}/aerial", json={"address": "400 S Orange Ave, Orlando, FL 32801"}, headers=JSON)
assert r.status_code == 200 and r.json()["kept"] == 2, r.text
_arep = report.compose(_ac, __import__("hunt.search", fromlist=["build"]).build(_ac), [], [], _ac.verify())
assert _arep["aerial_line"] == ("Aerial photographs of 400 S Orange Ave, Orlando, FL 32801 taken January 12, 2023 (Exhibit 1) and March 3, 2025 "
                                "(Exhibit 2) were reviewed (USDA NAIP aerial photograph (public domain), via Microsoft Planetary Computer)."), _arep["aerial_line"]
_ahtml = report.to_html(_ac, _arep, pdf=True, layout="investigator")
assert "Taken January 12, 2023" in _ahtml and "Aerial photographs of 400 S Orange Ave" in _ahtml and _ahtml.count("data:image/") >= 2
assert _ahtml.count("shows the area within 60 meters") == 2  # each picture's line once
assert c.get(f"/api/cases/{_ac.name}/aerial").json()["views"][0]["file"].startswith("evidence/")
del _sys.modules["hunt.aerial"]
import hunt as _hunt_pkg  # noqa: E402
if hasattr(_hunt_pkg, "aerial"):
    delattr(_hunt_pkg, "aerial")
if not os.path.exists(os.path.join(os.path.dirname(_hunt_pkg.__file__), "aerial.py")):
    assert c.get(f"/api/cases/{_ac.name}/aerial").status_code == 501  # not installed: the screen hides its button

print("ok")
