"""Self-check for the PIN front door (hunt/door.py, hunt/api2/pin.py). Run: uv run python test_door.py"""

import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
os.environ["HUNT_PUBLIC_HOST"] = "door.test"
os.environ["HUNT_PIN"] = "4821"

from starlette.testclient import TestClient  # noqa: E402

from hunt import app, door  # noqa: E402

PORT = 8799
out = TestClient(app.make_app("tok", PORT), base_url="https://door.test", follow_redirects=False)
FORM = {"origin": "https://door.test", "content-type": "application/x-www-form-urlencoded"}
knock = lambda pin, ip: out.post("/hunt/pin", content=f"pin={pin}", headers=FORM | {"x-forwarded-for": ip})  # noqa: E731

# from outside: only the PIN page exists until the right PIN is typed
assert out.get("/hunt").status_code == 200 and "Enter your PIN" in out.get("/hunt").text
for path in ("/v2/", "/api/cases", "/login?t=tok", "/"):
    assert out.get(path).status_code == 404, path
assert knock("0000", "9.9.9.1").status_code == 403 and "isn’t right" in knock("0001", "9.9.9.1").text
assert out.post("/hunt/pin", content="pin=4821", headers=FORM | {"origin": "https://evil.test"}).status_code == 403  # another site's form
# five wrong tries lock that address, even for the right PIN; another address is not locked
for i in range(3):
    knock(f"000{i + 2}", "9.9.9.1")
r = knock("4821", "9.9.9.1")
assert r.status_code == 429 and "Too many wrong tries" in r.text and "disabled" in r.text, r.text[-300:]
assert out.get("/hunt", headers={"x-forwarded-for": "9.9.9.1"}).status_code == 429
r = knock("4821", "9.9.9.2")
assert r.status_code == 303 and r.headers["location"] == "/v2/" and "hunt_door=" in r.headers["set-cookie"], r.headers
assert "HttpOnly" in r.headers["set-cookie"] and "Secure" in r.headers["set-cookie"] and "Max-Age=2592000" in r.headers["set-cookie"]
cookie = {"cookie": r.headers["set-cookie"].split(";")[0]}
assert out.get("/api/cases", headers=cookie).status_code == 200 and out.get("/v2/", headers=cookie).status_code == 200
assert out.get("/hunt", headers=cookie).status_code == 303  # already in: straight to the app
assert out.post("/api/cases", json={"label": "Rae Okafor"}, headers=cookie | {"origin": "https://door.test"}).status_code in (200, 201)
assert out.get("/api/cases", headers={"cookie": "hunt_door=9999999999.deadbeef"}).status_code == 404  # a made-up cookie
# changing the PIN signs every browser out
os.environ["HUNT_PIN"] = "1357"
assert out.get("/api/cases", headers=cookie).status_code == 404
os.environ["HUNT_PIN"] = "4821"
# thirty wrong tries from anywhere lock the door for everyone
door._wrong.clear()
for i in range(door.ALL):
    knock("0000", f"8.8.{i}.1")
assert knock("4821", "7.7.7.7").status_code == 429
door._wrong.clear()

# on this computer nothing changed: the sign-in link, and the door cookie means nothing here
local = TestClient(app.make_app("tok", PORT), base_url=f"http://127.0.0.1:{PORT}", follow_redirects=False)
assert local.get("/api/cases").status_code == 403 and local.get("/api/cases", headers=cookie).status_code == 403
assert local.get("/login?t=tok").status_code == 303 and local.get("/api/cases").status_code == 200
print("ok")
