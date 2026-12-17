"""Self-check for the new frontend's shell and Ask screen . Run: uv run python test_v2_shell_ask.py

Offline; every person is fictional.
"""

import os
import re
import atexit
import shutil
import tempfile
import warnings
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)  # the Mac's disk is small: leave nothing behind
warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server  # noqa: E402
from hunt.case import Case  # noqa: E402

V2 = Path(__file__).parent.parent / "hunt" / "static" / "v2"
BASE = "http://127.0.0.1:8124"
JSON = {"origin": BASE, "content-type": "application/json"}
c = TestClient(server.make_app("tok", 8124), base_url=BASE, follow_redirects=False).__enter__()
assert c.get("/api/v2/shell").status_code == 403  # signed in only
c.get("/login?t=tok")

# --- The shell: the Vault count and initials are real, and every icon is on this origin ----------------------------
assert c.get("/api/v2/shell").json() == {"initials": "", "vault": 0}
kase = Case.create("Quell check", "Insurer XYZ claim 9 (fictional)", kind="insurance")
kase.db.execute("insert or replace into meta values ('vault', ?)", ('[{"url": "https://example.test/a", "saved": "2026-01-01"}]',))
assert c.get("/api/v2/shell").json()["vault"] == 1
for f in (*V2.glob("icons/*.svg"), *V2.glob("icons/brand/*.svg")):
    assert not re.search(r"<script|\bon\w+=|href=|<foreignObject", f.read_text(), re.I), f
    assert c.get(f"/v2/{f.relative_to(V2)}").headers["content-type"].startswith("image/svg"), f
index = (V2 / "icons" / "index.js").read_text()
assert set(re.search(r"BRANDS = new Set\(\[(.*?)\]\)", index)[1].replace("'", "").split(",")) == {f.stem for f in V2.glob("icons/brand/*.svg")}
shell = (V2 / "shell.js").read_text()
for name in ("check", "settings", "arrow-left"):
    assert f"'{name}'" in shell and (V2 / "icons" / f"{name}.svg").exists(), name
for f in (V2 / "shell.js", V2 / "tokens.css", V2 / "icons" / "index.js"):
    assert not re.search(r"https?://(?!www\.w3\.org)|unpkg|simpleicons", f.read_text()), f  # the CSP: nothing off this origin
    assert not re.search(r"\son[a-z]+=[\"']", f.read_text()), f  # no inline handlers

# --- Ask: the description becomes clues; nothing is stored until Investigate ------------------------------------------
from hunt.api2 import ask  # noqa: E402

def read(text, **kw):
    r = c.post("/api/v2/ask/read", json={"text": text, **kw}, headers=JSON)
    assert r.status_code == 200, r.text
    return r.json()

def slots(text):
    return [(x["k"], x["v"], x["seed"]) for x in read(text)["clues"]]

before = c.get("/api/cases").json()
assert slots("Dorian Quell, born 1987, Tucson, AZ, posts on Strava as @dq_lifts, dq@example.test, (520) 555-0143") == [
    ("City", "Tucson, AZ", "location:Tucson, AZ"), ("Name", "Dorian Quell", "name:Dorian Quell"),
    ("Born", "1987", f"age:{__import__('datetime').date.today().year - 1987}"),  # a bare year in dob would read as a wrong date
    ("Online", "@dq_lifts", "username:dq_lifts"), ("Online", "Strava", None),  # a platform named narrows nothing
    ("Email", "dq@example.test", "email:dq@example.test"), ("Phone", "+15205550143", "phone:+15205550143")]
assert c.get("/api/cases").json() == before  # reading stores nothing
assert read("")["clues"] == [] and slots("kestrel_vane88") == [("Online", "@kestrel_vane88", "username:kestrel_vane88")]
assert slots("dorian quell, tucson arizona")[-1] == ("Name", "Dorian Quell", "name:Dorian Quell")  # as a friend would type it
assert ("Name", "Jack Tern", "name:Jack Tern") in slots("San Diego, Jack Tern") and not any(k == "Name" and "March" in v for k, v, _ in slots("Sam Hill in March"))
assert ("Work", "Acme Tile", "employer:Acme Tile") in slots("Dana Quell works at Acme Tile")
az = next(x for x in read("Dana Quell, Tucson, AZ")["clues"] if x["k"] == "City")
assert az["res"] == "US-AZ" and "abroad" not in az
# as a friend would type it: a bare age, a town and state with no comma, and a name before a state is still a name
kv = lambda text: {(x["k"], x["v"]) for x in read(text)["clues"]}
assert {("Name", "Dorian Vell"), ("Born", "Age 41"), ("City", "Mesa, AZ")} <= kv("Dorian Vell, 41, Mesa AZ"), kv("Dorian Vell, 41, Mesa AZ")
assert ("City", "Tampa, FL") in kv("dorian vell, lives in tampa fl") and not any(k == "Born" for k, _ in kv("Dorian Vell, 2 kids, 503-555-0142"))
assert kv("Sam Lee, Florida") == {("Name", "Sam Lee"), ("City", "Florida")}, kv("Sam Lee, Florida")
assert {("Name", "Dana Quell"), ("City", "Tucson, AZ"), ("Born", "Age 35")} == kv("dana quell tucson az 35"), kv("dana quell tucson az 35")  # no commas at all
assert {("Name", "Dana Quell"), ("City", "Tucson, AZ"), ("Born", "Age 35"), ("Online", "@kestrelvane")} <= kv("dana quell tucson az 35, goes by kestrelvane")
assert ("Online", "@kestrelvane") in kv("Dana Quell, goes by kestrelvane") and ("Online", "@kvane") in kv("Dana Quell, IG: kvane, Tucson")
assert kv("kestrelvane") == {("Online", "@kestrelvane")} and kv("Tampa") == set() and not any(k == "Online" for k, _ in kv("Dana Quell, 30s, Tampa"))
assert ("Born", "1985-03-14") in kv("Dana Quell, DOB 3/14/1985") and ("City", "St. Petersburg, FL") in kv("Dana Quell, lives in St. Petersburg, Florida")
# an email's own name is a username people reuse: its own chip, hers to remove. Not a shared mailbox, not a bare first name
assert ("Online", "@kestrelvane") in kv("Dana Quell kestrelvane@example.org") and not any(k == "Online" for k, _ in kv("info@quelltile.example, dana@example.org"))
uk = next(x for x in read("Mara Vell, from England")["clues"] if x["v"] == "England")
assert uk["res"] == "GB" and "abroad" not in uk  # a residence, nothing more

async def model(body):
    assert "looking for" in body["messages"][0]["content"] and "describes themselves" not in body["messages"][0]["content"]
    return {"names": ["Dorian Quell", "Invented Person"], "places": [], "employers": ["Made Up Inc"], "emails": []}

saved, ask.vlm._chat = ask.vlm._chat, model
r = read("Dorian Quell the plumber", deep=True)
assert r["read_by"].startswith("rules and ") and [x["v"] for x in r["clues"]] == ["Dorian Quell"], r  # grounded: only what the text says
assert read("Dorian Quell")["read_by"] == "rules"  # not while she types

async def gone(body):
    raise ask.vlm.VLMUnavailable("no Ollama")

ask.vlm._chat = gone
assert read("Dorian Quell", deep=True)["model"] is False
ask.vlm._chat = saved

# The Who screen: plain words, no purpose or legal fields, nothing off this origin, Enter submits, one app (no Classic)
js = (V2 / "screens" / "who.js").read_text()
assert not re.search(r"https?://|\son[a-z]+=[\"']", js), "off-origin URL or inline handler"
for gone in ("purpose", "basis", "abroad", "permissible", "Classic"):
    assert gone not in js, gone
for label in ("Names", "First and last name", "Emails", "Phone numbers", "Addresses", "Known usernames", "Date of birth", "Date of injury", "People they know", "Anything else", "AI Investigator", "Upload", "their report or assignment sheet", "subjectFile", "known_people",
              "Clean a document"):
    assert label in js, label
for gone in ("Check a username", "Start from a profile"):  # Dorian, 2026-12-04: the main search box does both; Trail Cam replaced them
    assert gone not in js, gone
assert "e.key === 'Enter' && !e.shiftKey" in js and "A.search(slug, { ...query(f)" in js
for f in V2.rglob("*.js"):
    assert "Classic" not in f.read_text() and "href=\"/\"" not in f.read_text(), f  # one app: nothing links to the old one
r = c.post("/api/cases", json={"label": "Quell", "seeds": ["phone:+15205550143"], "kind": "background", "tool": "person", "reference": None,
                               "purpose": "Employee misconduct: HR at Sample Co (fictional)", "subject_residence": "unknown"}, headers=JSON)
assert r.status_code == 201 and Case.open(r.json()["slug"]).details()["kind"] == "background", r.text  # the body the screen sends is accepted

c.__exit__(None, None, None)
print("ok")
