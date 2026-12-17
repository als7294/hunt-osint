"""Name (+ town) → the Facebook profiles Facebook's own people search lists with exactly that name, logged out (fbfree,
through every exit). Only exact-name profiles are kept, each with its picture, so a profile picture that matches one of
the person's other accounts can tie it (match.py's photo clue).

Why this route: a Facebook address is often a number Facebook made up (dorian.vell.572383), which no search engine
returns for a name and nothing else of the person links to. Facebook's logged-out search does list it, deep: measured
2026-12-05, "Dorian Vell Orlando" gives 200 results in 13 s, 7 with exactly that name, the subject's own the 7th (149th of
200), and his Facebook picture is the same photo as his Instagram one (dhash 6/64). The search pages through DEPTH
results; a shallower list misses him. Not every time: in a third run he wasn't in the first 200 (Facebook's order varies).
Cost: ~13 s and a dozen of Facebook's search pages per case; six deep searches in ten minutes walled one line.

Run on its own: python -m hunt.sources.facebook_people selftest
"""

import asyncio
from urllib.parse import quote_plus

from ..seed import Finding
from . import _api

NAME = "facebook_people"
PLUG = True  # joins search through sources._plugged() 
KINDS = {"name"}
NARROWS = {"location"}
HEALTH_NOTE = "Facebook's logged-out search, through fbfree"
DEPTH = 200  # results read per search: the subject's own came 149th for name + town (2026-12-05)


def same_name(shown: str, name: str) -> bool:
    """Every word of the name on the profile, first and last in place: 'Dorian M Vell' is Dorian Vell, 'Dorian Vellers' isn't."""
    from ..pivot import _words
    a, b = _words(shown or ""), _words(name)
    return len(b) >= 2 and len(a) >= 2 and a[0] == b[0] and a[-1] == b[-1] and set(b) <= set(a)


async def search(seed, narrowing=(), find=None):  # find: fbfree.search, swapped in the selftest
    from .. import fbfree
    if len(seed.value.split()) < 2:
        return [], 0, "Facebook's people search needs a first and a last name"
    town = next((s.value.split(",")[0].strip() for s in narrowing if s.kind == "location" and s.value.strip()), "")
    text = f"{seed.value} {town}".strip()
    if _api.off("facebook"):
        return [], 0, "Facebook is switched off (HUNT_SKIP)"
    try:
        rows = await (find or fbfree.search)(text, "profile", DEPTH)
    except Exception as e:  # noqa: BLE001  walled on every exit, or Facebook changed: no answer, never "nobody"
        return [], 0, f"Facebook's people search didn't answer ({type(e).__name__}): not checked"
    listing = f"https://www.facebook.com/search/people/?q={quote_plus(text)}"
    keep = [r for r in rows if r.get("url") and same_name(r.get("name"), seed.value)]
    found = [Finding(NAME, seed, "Facebook", r["url"], _api.tidy({
        "fullname": r.get("name"), "image": r.get("picture"), "uid": r.get("uid"),
        "clues": [{"type": "site_search", "url": listing,
                   "quote": f"Facebook's own people search for '{text}' lists it ({i + 1} of {len(rows)})"}]}))
        for i, r in enumerate(rows) if r in keep]
    return found, len(rows), (f"Facebook's people search for '{text}', logged out: {len(rows)} listed, "
                              f"{len(found)} with exactly the name kept (the others are other names)")


def _selftest():
    from ..seed import Seed
    rows = [{"url": "https://www.facebook.com/dorian.vellers.1", "name": "Dorian Vellers", "uid": "1", "picture": "p1"},
            {"url": "https://www.facebook.com/people/Dorian-Vell/2", "name": "Dorian Vell", "uid": "2", "picture": "p2"},
            {"url": "https://www.facebook.com/dorian.q", "name": "Dorian Quell", "uid": "3", "picture": "p3"},
            {"url": "https://www.facebook.com/dorian.vell.572383", "name": "Dorian M. Vell", "uid": "4", "picture": "p4"}]
    asked = []

    async def find(text, kind, limit):
        asked.append((text, kind, limit))
        return rows

    found, checked, note = asyncio.run(search(Seed("name", "Dorian Vell"), [Seed("location", "Orlando, FL")], find))
    assert asked == [("Dorian Vell Orlando", "profile", DEPTH)], asked
    assert [f.attrs["uid"] for f in found] == ["2", "4"] and checked == 4, (found, note)
    assert found[1].attrs["image"] == "p4" and "4 of 4" in found[1].attrs["clues"][0]["quote"], found[1].attrs
    assert asyncio.run(search(Seed("name", "Cher"), [], find))[1] == 0

    async def walled(*a):
        raise RuntimeError("facebook is refusing every exit")
    assert "not checked" in asyncio.run(search(Seed("name", "Dorian Vell"), [], walled))[2]
    print("ok", note)


if __name__ == "__main__":
    _selftest()
