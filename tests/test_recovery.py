"""Self-check for hunt/recovery.py: the mask matcher and hint-as-clue rule. Offline; no recovery flow is enabled,
so nothing is ever fetched or sent. All values fictional."""

import asyncio
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # leave no temp case data behind

from hunt import recovery  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

# the hard rule: no site shows a hint before sending, so none is enabled
assert not any(s.get("silent") for s in recovery.SITES.values())

# mask matcher: length-preserving, visible chars must agree
assert recovery.mask_matches("a•••••h@g••••.com", "dorianvl@gmail.com") is False  # local length differs
assert recovery.mask_matches("d••••@g••••.com", "dylan@gmail.com")
assert recovery.mask_matches("d••••@g••••.com", "brian@gmail.com") is False  # first char
assert recovery.mask_matches("d••••@y••••.com", "dylan@gmail.com") is False  # domain
assert recovery.mask_matches("•••-•••-0134", "(352) 555-0134")
assert recovery.mask_matches("•••-•••-0134", "(352) 555-9999") is False

# a hint is a clue only when it fits something the case already holds
case = Case.create("recovery")
case.add_seeds([Seed("email", "dylan@gmail.com")])
good = recovery.hint_clue(case, "d••••@g••••.com", "https://example.test/")
assert good and good["type"] == "email" and "gmail" not in good["quote"] and "•" in good["quote"], good  # the hit is re-masked
assert recovery.hint_clue(case, "z••••@g••••.com", "https://example.test/") is None  # fits nothing known

# a hint also fits a phone/email on a confirmed account, not just a seed
case.add_finding(Finding("x", Seed("username", "dq"), "X", "https://x.com/dq", {"phone": "+1 (352) 555-0134"}))
case.decide("https://x.com/dq", "him")
case.db.commit()
assert recovery.hint_clue(case, "•••-•••-0134", "https://example.test/")["type"] == "phone"

# run(): nothing enabled → no hints, no network, a plain log
logs = []
out = asyncio.run(recovery.run(case, logs.append))
assert out == [] and any("no site is enabled" in e.get("message", "") for e in logs), (out, logs)
print("ok")
