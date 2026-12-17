"""Settings sign-ins: each needed
account opens the site's own sign-in page in the live panel, Google included (its EmbeddedSetup page, as GHunt's
extension uses), and GHunt's sign-in is built from that session; Settings never asks for a password or a paste.
Offline: fake cookies, no browser."""
import asyncio
import base64
import json
import os
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-signin-")
from hunt import lookups, vault  # noqa: E402

assert vault.LOGIN["google"] == "https://accounts.google.com/EmbeddedSetup" and vault.SITES["google"][0] == "Google"

cookies = [{"name": "oauth_token", "value": "oauth2_4/made-up", "domain": "accounts.google.com"},
           {"name": "SID", "value": "sid-1", "domain": ".google.com"}, {"name": "HSID", "value": "h-1", "domain": ".google.com"},
           {"name": "sessionid", "value": "ig", "domain": ".instagram.com"}]
got = json.loads(base64.b64decode(vault.ghunt_export(cookies)))
assert got == {"oauth_token": "oauth2_4/made-up", "cookies": {"SID": "sid-1", "HSID": "h-1"}}, got  # Google's only
assert vault.ghunt_export(cookies[1:]) is None, "no oauth_token yet: she hasn't finished signing in"

# the route's work: the session's export goes to GHunt's login, nothing else; no token in the answer
seen = []


async def fake_call(fn, *a):
    return cookies


async def fake_connect(encoded):
    seen.append(encoded)
    return {"connected": True, "message": None}
real = vault.browser.call, lookups.google_connect
vault.browser.call, lookups.google_connect = fake_call, fake_connect
try:
    r = asyncio.run(vault.google_ghunt())
    assert r == {"connected": True, "message": None} and len(seen) == 1 and "oauth2_4" not in json.dumps(r)

    async def no_token(fn, *a):
        return cookies[1:]
    vault.browser.call = no_token
    r = asyncio.run(vault.google_ghunt())
    assert not r["connected"] and "Sign in with Google" in r["message"] and len(seen) == 1
finally:
    vault.browser.call, lookups.google_connect = real

# Settings: one button per needed account, no password field, no username box; Google is the one paste box (Google
# refuses sign-in in Hunt's panel), its code goes to GHunt's own login and the box clears before the answer comes back
src = Path("hunt/static/v2/screens/settings.js").read_text(encoding="utf-8")
assert "type=\"password\"" not in src and "name=\"password\"" not in src and "A.connect(" not in src
assert "A.googleIn(v)" in src and "f.encoded.value = ''; if (!v.trim())" in src and 'id="set-google-paste"' in src
assert "const NEED = ['instagram', 'google']" in src and "Sign in with ${NAME(k)}" in src and "<summary>More</summary>" in src
assert "/api/accounts/google/ghunt" not in src and "data-act=\"set-google\"" not in src and "/api/instagram/status" in src
# typing in the live panel goes through a real text box (on-screen keyboards, paste, password managers send input
# events a picture never gets: "i cant type within the signing browsers"); special keys go as key presses
lp = Path("hunt/static/v2/parts/livepanel.js").read_text(encoding="utf-8")
assert 'class="live-keys"' in lp and "keys.addEventListener('input'" in lp and "keys.addEventListener('keydown'" in lp
assert "Control+${e.key.toLowerCase()}" in lp and "'Backspace'" in lp and "'Tab'" in lp and "deleteContentBackward" in lp
assert "frame.addEventListener('keydown'" not in lp, "keys never depend on the picture having focus"
# typing feels instant through the reverse proxy: text goes in one message per screen refresh, keys flush it first (order kept), and
# the server keeps two pictures in flight so a letter's picture never waits a round trip for the last one's ack
assert "requestAnimationFrame(sendTyped)" in lp and "if (flush) { cancelAnimationFrame(flush); sendTyped(); }" in lp
br = Path("hunt/api2/browser.py").read_text(encoding="utf-8")
assert "INFLIGHT = 2" in br and "asyncio.Semaphore(INFLIGHT)" in br and "drawn._value < INFLIGHT" in br
print("ok")
