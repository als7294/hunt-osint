"""How clues are taken in: each counted once, seen at once, and shown on the card (the 2026-12-05 intake audit)."""
import atexit
import os
import shutil
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)

from hunt import detective, search  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

URL = "https://instagram.example/kestrel.vane/"
c = Case.create("Clue intake")
name = Seed("name", "Kestrel Vane")
c.add_seeds([name], typed=True)
for source in ("maigret", "majors"):  # two sources found the same account: two finding rows at one url
    c.add_finding(Finding(source, name, "Instagram", URL, {"fullname": "Kestrel Vane", "bio": "Ocala."}))
before = search.build(c)
assert not next(x for x in before["candidates"] if x["url"] == URL)["attrs"].get("clues")

clue = {"type": "post_birthday", "weight": 8.3, "url": URL + "p/1/", "quote": "turning 40 today", "say": "A post dated March 14, 2026 says \"turning 40 today\"."}
assert detective.add_clue(c, URL, clue)
after = next(x for x in search.build(c)["candidates"] if x["url"] == URL)  # no other table changed: the cache must still see it
clues = after["attrs"].get("clues") or []
assert len(clues) == 1, f"one clue written into two rows must count once, got {len(clues)}"
assert any(t.get("kind") == "birthday" and t["for"] for t in after["ties"]), after["ties"]  # and it shows on the card

assert search._channel("post_birthday", "", 8.3) == ("birthday", True)
assert search._channel("learned_family", "", 4.9) == ("circle", True) and search._channel("post_town", "", -4.0) == ("place", True)
assert search._channel("learned_nickname", "", 2.6) == ("name", False) and search._channel("breach", "", 1.0) == ("email", False)
print("ok clue intake")
