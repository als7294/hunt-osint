"""Self-check for hunt/sources/majors.py: Instagram through insite.profile, free. Run: uv run python test_majors.py
(offline; the accounts are fictional)"""

import asyncio
import atexit
import os
import shutil
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)

from hunt import insite  # noqa: E402
from hunt.seed import Seed  # noqa: E402
from hunt.sources import majors  # noqa: E402

asked = []


async def fake_profile(url):
    asked.append(url)
    return {"fullname": "K Vane", "bio": "runs", "private": False, "image": "https://cdn.test/k.jpg"} if "kvane" in url else None
insite.profile = fake_profile
found, checked, note = asyncio.run(majors.search(Seed("username", "@KVane")))
assert [f.url for f in found] == ["https://www.instagram.com/kvane/"] and found[0].attrs["fullname"] == "K Vane", found
assert checked == 1 and note.startswith("kvane: a public profile on Instagram"), note
assert asyncio.run(majors.search(Seed("username", "nobody_here")))[0] == []
assert asyncio.run(majors.search(Seed("username", "x")))[2].endswith("can't be an Instagram username")

# a page insite couldn't read ("blocked" on every exit) is unknown: no account, no "no public profile"; and followup keeps
# the marker on the finding and leaves the page to be read again next pass
async def walled(url):
    return {"platform": "instagram", "handle": "kvane", "url": url, "read": "blocked", "how": "429 on every exit"}
insite.profile = walled
found, checked, note = asyncio.run(majors.search(Seed("username", "kvane")))
assert found == [] and "couldn't be read" in note and "no public profile" not in note, note
from hunt import followup  # noqa: E402
assert asyncio.run(followup._insite("https://www.instagram.com/kvane/")) == {"read": "blocked", "read_how": "429 on every exit"}

# HUNT_SKIP=instagram: no Instagram read at all while the exits recover, said plainly; other sites untouched
os.environ["HUNT_SKIP"] = "instagram"
asked.clear()
insite.profile = fake_profile
found, checked, note = asyncio.run(majors.search(Seed("username", "kvane")))
assert (found, checked, asked) == ([], 0, []) and "Instagram reads are off" in note, note
from hunt.sources import _api  # noqa: E402
assert _api.off("https://www.instagram.com/kvane/") and not _api.off("https://www.tiktok.com/@kvane")
assert not _api.off("https://example.com/?q=instagram.com")
os.environ.pop("HUNT_SKIP")

# followup.read_profile: a rate-limited GitHub API (403) or a missing name falls back to the public page; an unread
# Instagram/TikTok page from insite still tries TikTok's plain page
import httpx  # noqa: E402
import json as _json  # noqa: E402
TT = {"__DEFAULT_SCOPE__": {"webapp.user-detail": {"userInfo": {"user": {"nickname": "K Vane", "signature": "runs"}}}}}
def web(request):
    u = str(request.url)
    if "api.github.com" in u:
        return httpx.Response(403, json={"message": "API rate limit exceeded"})
    if "github.com/kvane" in u:
        return httpx.Response(200, text='<span class="p-name vcard-fullname" itemprop="name">\n  K Vane\n</span>')
    if "tiktok.com" in u:
        return httpx.Response(200, text=f'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">{_json.dumps(TT)}</script>')
    return httpx.Response(404)
async def profiles():
    async with httpx.AsyncClient(transport=httpx.MockTransport(web)) as http:
        gh = await followup.read_profile(http, {"url": "https://github.com/kvane"}, None)
        tt = await followup.read_profile(http, {"url": "https://www.tiktok.com/@kvane"}, None)
    return gh, tt
insite.profile = walled  # insite can't read the TikTok page
gh, tt = asyncio.run(profiles())
assert gh.get("fullname") == "K Vane" and tt.get("fullname") == "K Vane", (gh, tt)

# _api.boxed: a round of checks keeps what answered in time; a slow or broken one becomes `late`, the round never stalls
async def quick():
    return "ok"
async def slow():
    await asyncio.sleep(5)
async def broken():
    raise ValueError("bad page")
t0 = __import__("time").monotonic()
assert asyncio.run(_api.boxed([quick(), slow(), broken()], 0.2, "late")) == ["ok", "late", "late"]
assert __import__("time").monotonic() - t0 < 2 and asyncio.run(_api.boxed([], 1, "late")) == []
print("ok")
