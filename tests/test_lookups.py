"""Self-check for hunt/lookups.py (GHunt and twscrape), offline: a stand-in GHunt program and stand-in twscrape objects.
All people fictional; no network, no real sign-in."""

import asyncio
import base64
import json
import os
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # leave no temp data behind

# a stand-in for the GHunt program: `login` (menu choice 2 + the export on stdin) writes its session file under HOME;
# `email <addr> --json <path>` writes GHunt's JSON for dana@example.com and nothing for anyone else
FAKE = Path(os.environ["HUNT_HOME"]) / "fake_ghunt.py"
FAKE.write_text('''import base64, json, os, sys
from pathlib import Path
creds = Path(os.environ["HOME"]) / ".malfrats" / "ghunt" / "creds.m"
a = sys.argv[1:]
if a[:2] == ["login", "--clean"]:
    creds.unlink(missing_ok=True)
elif a[:1] == ["login"]:
    choice, blob = sys.stdin.readline().strip(), sys.stdin.readline().strip()
    if choice == "2" and json.loads(base64.b64decode(blob)).get("oauth_token"):
        creds.parent.mkdir(parents=True, exist_ok=True)
        creds.write_text("session")
        print("[+] Got OAuth2 token => " + json.loads(base64.b64decode(blob))["oauth_token"])
        print("\\n[Connected account]\\nName : Dana Example\\nEmail : dana@example.com")
elif a[:1] == ["email"] and a[1] == "work@example.com":
    print("[+] Authenticated !\\nTraceback (most recent call last):\\nKeyError: 'container'"); sys.exit(1)
elif a[:1] == ["email"] and a[1] == "broken@example.com":
    print("Traceback: session expired"); sys.exit(1)
elif a[:1] == ["email"] and a[1] != "dana@example.com":
    print("[-] The target wasn't found."); sys.exit(1)
elif a[:1] == ["email"] and a[1] == "dana@example.com":
    Path(a[3]).write_text(json.dumps({"PROFILE_CONTAINER": {
        "profile": {"personId": "1234567890", "names": {"PROFILE": {"fullname": "Dana Example"}},
                    "profilePhotos": {"PROFILE": {"url": "https://lh3.example/photo.jpg", "isDefault": False}},
                    "inAppReachability": {"PROFILE": {"apps": ["YouTube", "Maps"]}}},
        "play_games": None, "maps": {"photos": None, "reviews": None, "stats": {"Reviews": 12, "Photos": 3, "Ratings": 0}},
        "calendar": None}}))
''')
os.environ["HUNT_GHUNT"] = f"{sys.executable} {FAKE}"

from hunt import lookups  # noqa: E402
from hunt.sources import google_account, x_signedin  # noqa: E402
from hunt.seed import Seed  # noqa: E402

# --- Google ---------------------------------------------------------------------------------------------------------
assert lookups.google_status() == {"installed": True, "connected": False, "account": None, "message": lookups.NEED_GOOGLE}
import logging  # noqa: E402
logged = []
logging.getLogger().addHandler(type("H", (logging.Handler,), {"emit": lambda self, r: logged.append(r.getMessage())})())
logging.getLogger().setLevel(logging.DEBUG)
found, checked, note = asyncio.run(google_account.search(Seed("email", "dana@example.com")))
assert found == [] and note == lookups.NEED_GOOGLE  # no sign-in: it says so plainly

bad = asyncio.run(lookups.google_connect("not an export"))
assert not bad["connected"] and "extension" in bad["message"]
export = base64.b64encode(json.dumps({"oauth_token": "oauth2_4/SECRET-TOKEN"}).encode()).decode()
ok = asyncio.run(lookups.google_connect(export))
assert ok == {"connected": True, "message": None}, ok
assert "SECRET-TOKEN" not in json.dumps(ok)  # the token never comes back
assert lookups.google_status()["account"] == "Dana Example"  # Settings says who is signed in
assert not any("SECRET-TOKEN" in m or export in m for m in logged), "the pasted blob reached a log"
assert "SECRET-TOKEN" not in lookups.GHUNT_ACCOUNT.read_text()  # only the name is kept beside GHunt's own file
assert (lookups.GHUNT_HOME / ".malfrats" / "ghunt" / "creds.m").exists()  # GHunt's session lives in Hunt's vault

found, checked, note = asyncio.run(google_account.search(Seed("email", "Dana@Example.com")))
assert len(found) == 1 and checked == 1, (found, note)
f = found[0]
assert f.url == "https://www.google.com/maps/contrib/1234567890/reviews" and f.site == "Google"
assert f.attrs["fullname"] == "Dana Example" and f.attrs["email"] == "dana@example.com" and f.attrs["gaia_id"] == "1234567890"
assert f.attrs["image"] == "https://lh3.example/photo.jpg"
assert f.attrs["facts"][0] == "The Google Maps profile shows 12 reviews, 3 photos.", f.attrs["facts"]
assert any("YouTube" in x for x in f.attrs["facts"])
assert asyncio.run(google_account.search(Seed("email", "nobody@example.com")))[0] == []  # no public account: nothing
found, checked, note = asyncio.run(google_account.search(Seed("email", "broken@example.com")))
assert found == [] and "sign-in" in note, note  # GHunt failing is said, never passed off as "no account"
# a Workspace account read whole (GHunt main + scripts/ghunt_patch.py): an ID and picture, its name hidden
ws = lookups.google_facts({"PROFILE_CONTAINER": {"profile": {"personId": "99", "names": {},
                          "profilePhotos": {"PROFILE": {"url": "https://lh3.example/w.jpg", "isDefault": False}}},
                          "maps": {"stats": {}}, "calendar": None}}, "dv@vellforge.example")
assert ws["gaia_id"] == "99" and ws["fullname"] is None and ws["image"] == "https://lh3.example/w.jpg", ws
assert ws["facts"] == ["The account shows no name (a Google Workspace admin can hide it)."], ws
w = asyncio.run(lookups.google_email("work@example.com"))  # GHunt can't read a Workspace profile: the account is there
assert w["exists_only"] and w["gaia_id"] is None, w
found, checked, note = asyncio.run(google_account.search(Seed("email", "work@example.com")))
assert found == [] and "exists" in note, note  # no candidate without a profile to show
asyncio.run(lookups.google_disconnect())
assert not lookups.google_status()["connected"] and not lookups.GHUNT_ACCOUNT.exists()

# --- X ----------------------------------------------------------------------------------------------------------------
assert not lookups.x_add("burner", "ct0=abc")["ok"]  # both cookies are needed
got = lookups.x_add("@burner_1", "guest_id=v1; auth_token=TOKEN123; ct0=CSRF456; lang=en")
assert got == {"ok": True, "name": "burner_1"}, got
assert stat.S_IMODE(os.stat(lookups.X_FILE).st_mode) == 0o600
assert lookups.x_accounts() == [{"name": "burner_1", "cookies": "auth_token=TOKEN123; ct0=CSRF456"}]  # only what's needed
lookups.x_remove("burner_1")
assert lookups.x_accounts() == []

# no X session or no twscrape: the search says so and finds nothing
found, checked, note = asyncio.run(x_signedin.search(Seed("username", "dana_ex")))
assert found == [] and ("X" in note or "twscrape" in note), note

# twscrape's objects → Hunt's shapes
user = NS(id=99, username="dana_ex", displayname="Dana Example", rawDescription="Ocala | boats", location="Ocala, FL",
          followersCount=120, friendsCount=80, statusesCount=300, created=datetime(2015, 6, 1, tzinfo=timezone.utc),
          profileImageUrl="https://pbs.example/p.jpg", descriptionLinks=[NS(url="https://dana.example")], protected=False)
attrs = lookups._user_attrs(user)
assert attrs["fullname"] == "Dana Example" and attrs["links"] == ["https://dana.example"] and attrs["private"] is False
tweet = NS(url="https://x.com/dana_ex/status/1", id_str="1", date=datetime(2026, 3, 14, 18, 5, tzinfo=timezone.utc),
           rawContent="Out on the boat", user=user, likeCount=4, replyCount=1, retweetCount=0, viewCount=50, retweetedTweetId=None,
           media=NS(photos=[NS(url="https://pbs.example/1.jpg")],
                    videos=[NS(thumbnailUrl="t.jpg", variants=[NS(bitrate=1, url="low.mp4"), NS(bitrate=9, url="high.mp4")])],
                    animated=[]))
p = lookups._post(tweet)
assert p["url"] == "https://x.com/dana_ex/status/1" and p["posted_at"].startswith("2026-03-14T18:05")
assert p["media"] == [("image", "https://pbs.example/1.jpg"), ("video", "high.mp4")]
assert p["extra"]["date_confidence"] == "exact" and p["extra"]["collector"] == "twscrape"

# --- the Settings routes never return a secret -------------------------------------------------------------------------
from starlette.testclient import TestClient  # noqa: E402
from hunt import app as server  # noqa: E402
c = TestClient(server.make_app("t", 8131), base_url="http://127.0.0.1:8131", follow_redirects=False,
               headers={"Origin": "http://127.0.0.1:8131"}).__enter__()
c.get("/login?t=t")
assert c.post("/api/lookups/x", json={"name": "b2", "cookies": "auth_token=TOK; ct0=CS"}).json() == {"ok": True, "name": "b2"}
s = c.get("/api/lookups").json()
assert s["x"]["accounts"] == ["b2"] and "TOK" not in json.dumps(s) and set(s["google"]) == {"installed", "connected", "account", "message"}
assert c.post("/api/lookups/google", json={"encoded": export}).json()["connected"] is True
st = c.get("/api/lookups").text
assert "SECRET-TOKEN" not in st and export not in st and json.loads(st)["google"]["account"] == "Dana Example"
assert not any("SECRET-TOKEN" in m or export in m for m in logged), "the pasted blob reached a log"
assert c.post("/api/lookups/x/b2/remove", json={}).json() == {"accounts": []}
assert c.post("/api/lookups/google/disconnect", json={}).json() == {"connected": False}
print("ok")
