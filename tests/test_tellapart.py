"""Self-check for hunt/tellapart.py: which fact tells look-alike accounts apart, and the one question for the investigator.
No model, no network. All people fictional."""

import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # leave no temp case data behind

from hunt import circle, detective, tellapart  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402

A, B, C = "https://www.facebook.com/dorian.quill.1", "https://www.facebook.com/dorian.quill.2", "https://www.instagram.com/dq_x/"


def cand(url, name, where, tier="maybe", **attrs):
    return {"url": url, "site": "Facebook", "kind": "account", "tier": tier, "probability": 0.4, "decision": None, "ties": [],
            "attrs": {"fullname": name, "location": where, **attrs}}


# 1. two same-name, same-city accounts; the file's birthday settles it, and one already shows its birthday
case = Case.create("Tell apart one")
case.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
case.set_details(subject_dob="1990-03-14")
report = {"candidates": [cand(A, "Dorian Quill", "Ocala, FL", bio="bday 3/14"), cand(B, "Dorian Quill", "Ocala, FL"),
                         cand(C, "Dorian Quill", "Ocala, FL", tier="no"),  # not a possible account: left out
                         cand("https://x.com/dq", "Mark Quill", "Ocala, FL")]}  # another first name: left out
g = tellapart.gaps(case, report)
assert len(g) == 1 and g[0]["accounts"] == [A, B], g
assert g[0]["share"] == ["name Dorian Quill", "place Ocala, FL"], g
bday = g[0]["would_settle"][0]
assert bday == {"fact": "birthday", "in_file": True, "seen_on": [A], "move": {"tool": "open", "value": B}}, bday
assert [x["fact"] for x in g[0]["would_settle"] if x["in_file"]] == ["birthday", "age"], g
assert next(x for x in g[0]["would_settle"] if x["fact"] == "relative")["move"] is None  # not in the file: hers to give
assert tellapart.question(case, report) is None  # the file can still settle it: no question yet
assert tellapart.gaps(case, {"candidates": [cand(A, "Dorian Quill", "Ocala, FL")]}) == []  # one alone: nothing to tell apart

# 2. no relatives (and no date of birth) in the file, the accounts already opened: ask for the relatives
case2 = Case.create("Tell apart two")
case2.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
report2 = {"candidates": [cand(A, "Dorian Quill", "Ocala, FL", read="read"), cand(B, "Dorian Quill", "Ocala, FL", read="read")]}
q = tellapart.question(case2, report2)
assert q and q["kind"] == "relative" and q["id"] == "relative" and q["about"] == [A, B], q
assert q["text"] == "Who are Dorian Quill's close relatives, and which city does each live in?", q

# 3. her answer becomes people she knows; the same question is never asked again
got = tellapart.answer(case2, q["id"], "Mira Quill (sister), Tampa FL; Otto Quill (father)")
assert got["status"] == "answered" and got["added"] == ["person: Mira Quill", "person: Otto Quill"], got
assert [p["name"] for p in circle.known(circle.typed(case2))] == ["Mira Quill", "Otto Quill"]
assert detective.case_subject(case2)["relatives"], "the next pass sees the relatives"
q2 = tellapart.question(case2, report2)
assert q2 is None or q2["id"] != "relative", q2  # with relatives now in the file, the circle runs first: no question
assert tellapart.answer(case2, "birthday", "")["status"] == "dismissed"
assert "birthday" in tellapart.asked(case2) and tellapart.asked(case2)["birthday"]["status"] == "dismissed"

# a dismissed question isn't asked again either; the next one in her order comes instead
case3 = Case.create("Tell apart three")
case3.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
r3 = {"candidates": [cand(A, "Dorian Quill", "Ocala, FL", read="read"), cand(B, "Dorian Quill", "Ocala, FL", read="read")]}
assert tellapart.question(case3, r3)["kind"] == "relative"
tellapart.answer(case3, "relative", None)
assert tellapart.question(case3, r3)["kind"] == "birthday"
assert tellapart.answer(case3, "birthday", "March 14, 1990")["added"] == ["dob: 1990-03-14"]
assert detective.case_subject(case3)["md"] == (3, 14)

# a nickname and a city: the look-alikes go by "Dori" in two towns the file doesn't hold
case4 = Case.create("Tell apart four")
case4.add_seeds([Seed("name", "Dorian Quill")])
r4 = {"candidates": [cand(A, "Dori Quill", "Denver, CO", read="read"), cand(B, "Dori Quill", "Denver, CO", read="read"),
                     cand(C, "Dorian Quill", "Tampa, FL", read="read"), cand(C + "2", "Dorian Quill", "Tampa, FL", read="read")]}
q4 = tellapart.question(case4, r4)
assert q4["kind"] == "nickname" and q4["text"] == "Does Dorian Quill go by Dori?" and q4["about"] == [A, B], q4
assert tellapart.answer(case4, q4["id"], "yes")["added"] == ["name: Dori Quill"]
q5 = tellapart.question(case4, r4)
assert q5["kind"] == "city" and q5["text"] == "Has Dorian Quill lived in Denver, CO or Tampa, FL?", q5
assert tellapart.answer(case4, q5["id"], "tampa")["added"] == ["location: Tampa, FL"]  # the place as offered
try:
    tellapart.answer(case4, "nonsense", "x")
    raise AssertionError("an unknown kind is refused")
except ValueError:
    pass

# 4. every question obeys the wording rules and never says an account is theirs
for c_, r_ in ((case2, report2), (case3, r3), (case4, r4)):
    for q_ in filter(None, [tellapart.question(c_, r_)]):
        assert not detective.forbidden(q_["text"]) and "account" not in q_["text"].lower(), q_
for t in ("Does Dorian Quill go by Dori?", "Has Dorian Quill lived in Denver, CO or Tampa, FL?",
          "What is Dorian Quill's date of birth?", "Where has Dorian Quill worked in the last ten years?",
          "Do you have a photo of Dorian Quill?", "Who are Dorian Quill's close relatives, and which city does each live in?"):
    assert not detective.forbidden(t), t

# the routes are registered (any api2 file with ROUTES)
from hunt.api2 import askher  # noqa: E402
assert {r.path for r in askher.ROUTES} == {"/api/cases/{slug}/question"}
print("ok")

# a city question carries its places as options, and a bare "Yes" to two places adds no made-up location
from types import SimpleNamespace as _NS  # noqa: E402
class _Case(_NS):
    def meta(self, k): return self.m.get(k)
    def add_seeds(self, seeds, typed=False): self.added += seeds
    def audit(self, *a): pass
    def seeds(self): return []
    def details(self): return {}
    def rows(self, *a): return []
_c = _Case(m={}, added=[], db=_NS(execute=lambda *a: _c.m.__setitem__(a[1][0], a[1][1]), commit=lambda: None))
assert tellapart.answer(_c, "city:Denver, CO|Ocala, FL", "Yes")["added"] == [] and _c.added == []
assert tellapart.answer(_c, "city:Denver, CO|Ocala, FL", "Ocala, FL")["added"] == ["location: Ocala, FL"]
print("ok city answers")

# undo on a real throwaway case: the seed her answer added is removed, the answer leaves the list, a seed she already had stays
u = Case.create("Tell apart undo")
u.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")], typed=True)
got = tellapart.answer(u, "nickname:dori", "Yes", "Does Dorian Quill go by Dori?")
assert got["added"] == ["name: Dori Quill"] and any(x.value == "Dori Quill" for x in u.seeds())
assert tellapart.answered(u)[0] == {"id": "nickname:dori", "text": "Does Dorian Quill go by Dori?", "answer": "Yes",
                                    "added": ["name: Dori Quill"], "status": "answered"}
tellapart.answer(u, "city:Denver, CO|Ocala, FL", "Ocala, FL")  # a place she had already typed: not hers to lose on undo
assert tellapart.undo(u, "nickname:dori") == {"id": "nickname:dori", "status": "undone", "removed": ["name: Dori Quill"]}
tellapart.undo(u, "city:Denver, CO|Ocala, FL")
assert [(x.kind, x.value) for x in u.seeds()] == [("name", "Dorian Quill"), ("location", "Ocala, FL")] and tellapart.answered(u) == []
tellapart.answer(u, "relative", "Ines Quill (mother), Bartow FL")
assert "Ines Quill" in u.meta("known_people") and tellapart.undo(u, "relative")["status"] == "undone" and not (u.meta("known_people") or "")
print("ok undo")

# the demo case carries one open question offline (two fictional look-alikes in different places, no address in the file)
os.environ["HUNT_OFFLINE"] = "1"
from hunt import demo, search  # noqa: E402
_d = demo.build(reset=True)
_q = tellapart.question(_d, search.build(_d))
assert _q and _q["kind"] == "city" and _q["options"] == ["Mesa, AZ", "Tucson, AZ"] and len(_q["about"]) == 2, _q
print("ok demo question:", _q["text"])
