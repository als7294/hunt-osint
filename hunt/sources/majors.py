"""The big platforms: a username → does a public Instagram profile by that name exist, and what does it show?

Free and logged out, through the collect session's insite.profile (Instagram's own page data), a few at once. Threads
and Facebook have their own free sources (threads, facebook-free). Only what the platform shows everyone is kept: the
name, the picture, the bio, private or not. X answers "not found" for every name and LinkedIn answers HTTP 999 to a
logged-out read, so neither gives an answer here: their addresses are given in the note for her to open herself.
"""

import asyncio

from . import _api
from ..seed import Finding
from ._page import handle

NAME = "majors"
KINDS = {"username"}
HEALTH_NOTE = "Instagram profiles read free through insite.profile"
DEADLINE = 45  # seconds (search.fan_out reads this)
AT_ONCE = asyncio.Semaphore(4)  # insite.profile is safe four at once (collect, 2026-12-04)
BY_HAND = "open x.com/{0} and linkedin.com/in/{0} yourself: neither answers a logged-out check"


async def profile(url: str) -> dict:
    """insite.profile(url) as attrs, {} when there is no public profile or the reader isn't here."""
    try:
        from .. import insite
        async with AT_ONCE:
            r = await insite.profile(url)
    except Exception:  # not merged here, or Instagram walled the read: no answer for this handle
        return {}
    if not r:
        return {}
    if r.get("read"):  # the page couldn't be read: whether the account exists is unknown, not "no public profile"
        return {"read": r["read"], "read_how": r.get("how")}
    return {k: v for k, v in {"fullname": r.get("fullname"), "bio": r.get("bio"), "image": r.get("image"),
                              "private": r.get("private"), "followers": r.get("followers"),
                              "links": r.get("links")}.items() if v not in (None, "", [])}


async def search(seed):
    h = (handle(seed.value) or "").lower()  # Instagram treats a name's case as the same name
    if not h or len(h) < 3 or len(h) > 30:
        return [], 0, f"'{seed.value}' can't be an Instagram username"
    url = f"https://www.instagram.com/{h}/"
    if _api.off("instagram"):
        return [], 0, "not run: Instagram reads are off for now (HUNT_SKIP)"
    attrs = await profile(url)
    found = [Finding(NAME, seed, "Instagram", url, attrs)] if attrs and not attrs.get("read") else []
    note = f"{h}: " + ("Instagram's page couldn't be read, so whether it exists is unknown" if attrs.get("read") else
                       "a public profile on Instagram" if found else "no public profile on Instagram")
    return found, 1, "; ".join([note, BY_HAND.format(h)])
