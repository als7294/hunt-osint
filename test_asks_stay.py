"""Self-check: a clue confirm waits for her
interacts and wait on that confirm"). Run: uv run python test_asks_stay.py

Offline; every person and account is fictional. An ask (a possible relative) that a later build would no longer work
out is still in the payload until she answers it, or the account it rests on leaves the case.
"""

import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it

from hunt import match, search  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

URL = "https://tiktok.example/@dorianvell"
case = Case.create("Asks stay")
case.add_seeds([Seed("name", "Dorian Vell")])
case.add_finding(Finding("x", Seed("name", "Dorian Vell"), "TikTok", URL, {match.BIO_KEYS[0]: "married to Mira Quellan"}))
case.decide(URL, "him")

ids = lambda: [(a["id"], a["answer"]) for a in search.asks(search.build(case))]
assert ids() == [("relative:miraquellan", None)], ids()

# the scores change under it: the account that named her is no longer chosen, so the list worked out afresh is empty
case.decide(URL, "unsure")
report = search.build(case)
assert not search.possible_relatives(case, report["candidates"]), "the fresh list should have dropped her: the test proves nothing otherwise"
assert ids() == [("relative:miraquellan", None)], ids()  # still asked
assert ids() == [("relative:miraquellan", None)], ids()  # and on the build after that

# she answers: her decision is what lists it from now on, and an undo asks again
entry = next(r for r in report["possible_relatives"] if r["key"] == "miraquellan")
search.decide_relative(case, entry, "not her")
assert ("relative:miraquellan", None) not in ids(), ids()
search.decide_relative(case, entry, None)

# the account it rests on leaves the case: nothing left to ask about
case.decide(URL, "him")
assert ids() == [("relative:miraquellan", None)], ids()
case.db.execute("delete from findings")
case.db.commit()
assert ids() == [], ids()

print("ok: an open ask stays through a rebuild until she answers or its account is gone")
