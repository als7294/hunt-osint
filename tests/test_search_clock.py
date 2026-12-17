"""The steps after her first results get their real time and start with her first results (the 2026-12-05 self-test: an
account found at 17 s was never opened, because every later step was left 3 s behind the slow sources)."""
import asyncio
import atexit
import os
import shutil
import tempfile
import time

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
os.environ["HUNT_OFFLINE"] = "1"
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)

from hunt import followup, search  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402

c = Case.create("Search clock")
t0, log, began = time.monotonic(), {}, {}


async def slow(seconds, what=None):
    await asyncio.sleep(seconds)
    if what:
        began[what + " done"] = time.monotonic() - t0


async def fan_out(case, seeds, emit, soft=None, only=None):
    return asyncio.ensure_future(slow(4, "slow sources")) if soft else None  # the slow sources: still running after her first results


async def deadline(work, what, emit, seconds=45):
    log.setdefault(what, seconds)
    began.setdefault(what, time.monotonic() - t0)
    return await work


async def nothing(*a, **k):
    return None

search.BUDGET_S = 0.2  # the whole-search budget is long spent by the second phase: the old clock left each step 3 s
search.fan_out, search._deadline = fan_out, deadline
search._circle = lambda: type("circle", (), {"name_search": staticmethod(lambda case, emit: slow(5, "name search"))})  # the slow name search
for name in ("geocode", "avatars", "same_posts", "giveaways", "sidedoor_captions", "compare_faces", "gallery_faces", "linkedin_faces",
             "old_handles", "search_found_emails", "papers"):
    setattr(search, name, nothing)
search.enrich.run = search.people_index.feed = search.emails.collect = nothing
followup.mine_first = followup.read_candidates = followup.try_variants = nothing
followup.run = lambda *a, **k: slow(0)
asyncio.run(search.run(c, [Seed("name", "Kestrel Vane")], lambda e: None, capture=False))

assert log["reading profiles"] == 30 and log["trying handle forms"] == 40, log  # each step its own cap, not the 3 s floor
assert log["following their accounts"] >= 150 and log["comparing faces"] == 30, log
# opened with her first results: before the slow sources and the name search have finished, not after them
assert began["reading profiles"] < began["slow sources done"] < began["name search done"], began
assert search.FIRST_S + search.FINDING_S <= 300 and search.FIRST_S + search.FINDING_S + search.FACES_S <= 420  # the plan for 10 minutes
print("ok search clock:", {k: (round(began[k], 2), v) for k, v in log.items() if k in ("reading profiles", "following their accounts", "comparing faces")})

# a handle that is a form of their name is read first, and one that also shows something from the file is followed
# before she decides; the name alone is never enough
import importlib  # noqa: E402
from types import SimpleNamespace as NS  # noqa: E402
fu = importlib.reload(followup)
cs = NS(seeds=lambda: [Seed("name", "Kestrel Vane"), Seed("location", "Ocala, FL")], derived=lambda: set())
names = fu.name_forms(cs)
assert names == {"kestrelvane", "vanekestrel"} and fu.name_form("https://www.instagram.com/kestrelvane_media/", names)
assert not fu.name_form("https://www.instagram.com/kvane88/", names)
acct = lambda url, tier, **a: {"url": url, "site": "Instagram", "kind": "account", "decision": None, "tier": tier, "probability": 0.3,  # noqa: E731
                               "seed": {"kind": "name", "value": "Kestrel Vane"}, "attrs": a}
report = {"candidates": [acct("https://www.instagram.com/kvane88/", "maybe"), acct("https://www.instagram.com/kestrelvane_media/", "maybe"),
                         acct("https://www.instagram.com/kestrel.vane.art/", "no"), acct("https://www.instagram.com/kestrelvane_priv/", "maybe", private=True)]}
# a private account's bio, link and handles are public: it is followed like any other (it was skipped whole)
assert [x["url"] for x in fu.anchors(report, cs)] == ["https://www.instagram.com/kestrelvane_media/",
                                                       "https://www.instagram.com/kestrelvane_priv/"], fu.anchors(report, cs)
print("ok name forms first, and followed when the profile shows more than the name")
