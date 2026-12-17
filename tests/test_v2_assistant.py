"""Self-check for the assistant (hunt/api2/assistant.py). Run: uv run python test_v2_assistant.py

Offline: no model computer is set and this Mac's model is pointed at nothing, so only the patterns answer. Fictional people.
"""

import os
import atexit
import shutil
import tempfile
import warnings

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)  # the Mac's disk is small: leave nothing behind
os.environ.pop("HUNT_CHAT_HOST", None)
warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server, vlm  # noqa: E402
from hunt.api2 import assistant as a  # noqa: E402
from hunt.case import Case  # noqa: E402

vlm.URL = "http://127.0.0.1:9/api/chat"  # nothing listens: the model is "unavailable"
BASE = "http://127.0.0.1:8125"
JSON = {"origin": BASE, "content-type": "application/json"}
c = TestClient(server.make_app("tok", 8125), base_url=BASE, follow_redirects=False).__enter__()
assert c.post("/api2/assistant", headers=JSON, json={"text": "hi"}).status_code == 403  # signed in only
c.get("/login?t=tok")
kase = Case.create("Jordan Ellis", "Insurer XYZ claim 9 (fictional)", kind="insurance")
cases = [(kase.name, "Jordan Ellis")]

# --- the patterns: show a part of the open case, open a case by name ----------------------------------------------
assert a.quick("pull up the photos", True, cases) == {"intent": "show", "show": "photos", "say": a.SAID["photos"]}
assert a.quick("show me their accounts", True, cases)["show"] == "accounts"
assert a.quick("open the report", True, cases)["show"] == "report"
assert a.quick("pull up the photos", False, cases) is None  # nothing is open
assert a.quick("Open Jordan Ellis.", False, cases)["slug"] == kase.name
assert a.quick("pull up the case on jordan ellis", False, cases)["slug"] == kase.name
assert a.quick("open Someone Else", False, cases) is None
assert a.QUESTION.search("where does he work") and not a.QUESTION.search("Jordan Ellis, 34, Portland")

# --- the route: with no model, words are a description when no case is open; it never starts a search --------------
r = c.post("/api2/assistant", headers=JSON, json={"text": "Jordan Ellis, 34, Portland Oregon"}).json()
assert r["intent"] == "search" and r["description"] == "Jordan Ellis, 34, Portland Oregon" and "go" in r["say"]
assert c.post("/api2/assistant", headers=JSON, json={"text": "show me the records", "slug": kase.name}).json()["show"] == "records"
assert c.post("/api2/assistant", headers=JSON, json={"text": ""}).status_code == 400
assert c.post("/api2/assistant", headers=JSON, json={"text": "hi", "slug": "no-such"}).status_code == 404
# a question on an empty case is answered without a model: there is nothing to read
r = c.post("/api2/assistant", headers=JSON, json={"text": "where do they live?", "slug": kase.name}).json()
assert r["intent"] == "ask" and "nothing has been found" in r["say"], r

# --- voice lives on the model computer: without one there is none, and it says so ----------------------------------
assert c.get("/api2/assistant").json() == {"voice": False}
assert c.post("/api2/assistant/speak", headers=JSON, json={"text": "hello"}).status_code == 503
assert c.post("/api2/assistant/listen", headers=JSON, json={"wav": "AAAA"}).status_code == 503
assert c.post("/api2/assistant/listen", headers=JSON, json={"wav": "not base64!"}).status_code == 400
print("ok")
