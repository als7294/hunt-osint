"""Aliases: every other name her documents give for the subject is read
into the case's names and searched for. A made-up assignment sheet with three (AKA, maiden name, née), a TLO with an
"Also Known As" list, a police report with an AKA on the claimant's line (and one on another person, kept apart), then
the other intake fixtures, which name no alias, gain none. Everyone in them is invented.
Run: python test_intake_aliases.py
"""

import asyncio
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
tempfile.tempdir = os.environ["HUNT_HOME"]
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)

from hunt import intake, vlm  # noqa: E402


async def no_model(*a, **k):
    raise ConnectionError("model off for this check")
vlm.chat = vlm._chat = no_model
read = lambda text: asyncio.run(intake.read(text=text))  # noqa: E731

SHEET = """ASSIGNMENT SHEET (FICTIONAL)
Claimant: Rosa Elena Marquez
AKA: Rosie Marquez; Rosa Velloso
Maiden Name: Delgado
DOB: 08/31/1991
Address: 2210 Lake St Apt 4, Sacramento, CA 95814
Claim #: WC-26-55102
Date of Loss: 02/14/2026
Notes: claimant (a/k/a Rosa E. Marquez-Delgado) reports a lower back injury.
"""
WANT = ["Rosie Marquez", "Rosa Velloso", "Rosa Delgado", "Rosa E. Marquez-Delgado"]
TLO = """TLOxp Comprehensive Report (FICTIONAL)
Subject Information
Name: QUILLON RAY BRASKETT
DOB: 03/09/1984
Also Known As
QUILL BRASKETT
QUILLON R BRASKETT
Q R BRASKETT
J K ROWAN
Possible Relatives
ZINNIA M BRASKETT
"""
POLICE = """CITY OF MESA POLICE DEPARTMENT (FICTIONAL)
INCIDENT REPORT
Incident #: 26-004418
Date Occurred: 07/03/2026   Time Occurred: 21:15
Location of Occurrence: 1200 W Main St, Mesa, AZ 85201
INVOLVED PERSONS
Victim: HALE, MARCUS T AKA MARK HALE   DOB: 11/03/1992   Phone: 480-555-0147
Witness: GRANT, ALYSSA A/K/A ALY GRANT   Phone: (480) 555-0143
"""

score = []
s = read(SHEET)
score += [(f"sheet: {a}", a in s["aliases"] and f"name:{a}" in s["seeds"]) for a in WANT]
score.append(("sheet: nothing extra", len(s["aliases"]) == len(WANT)))
score.append(("sheet: the name itself", s["name"] == "Rosa Elena Marquez"))
t = read(TLO)
score += [(f"TLO: {a}", a in t["aliases"]) for a in ("Quill Braskett", "Quillon R Braskett", "Q R Braskett")]
score.append(("TLO: initials with another surname aren't taken", not any("Rowan" in a for a in t["aliases"])))
score.append(("TLO: a relative isn't an alias", "Zinnia M Braskett" not in t["aliases"]))
p = read(POLICE)
people = {x["name"]: x for x in p["involved"]}
score.append(("police: the name stops at AKA", "Marcus T Hale" in people and "Alyssa Grant" in people))
score.append(("police: Mark Hale", people.get("Marcus T Hale", {}).get("aliases") == ["Mark Hale"]))
score.append(("police: Aly Grant stays hers", people.get("Alyssa Grant", {}).get("aliases") == ["Aly Grant"]))
for name, ok in score:
    print(f"{'ok ' if ok else 'MISS'} {name}")
print(f"aliases: {sum(ok for _, ok in score)}/{len(score)}")
assert all(ok for _, ok in score)

# saved on a case: the claimant's AKAs (not the witness's) join the case's names, which the search reads as name seeds
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402
c = Case("aka-check", "alias check (fictional)")
c.add_seeds([Seed("name", "Marcus T Hale")])
intake.save_subject_file(c, p)
names = {x.value for x in c.seeds() if x.kind == "name"}
assert "Mark Hale" in names and "Aly Grant" not in names, names
assert intake.subject_file(c)["aliases"] == ["Mark Hale"], intake.subject_file(c)
intake.save_subject_file(c, s)  # a second document adds to them
assert set(WANT) <= {x.value for x in c.seeds() if x.kind == "name"}

# the other fixtures name no alias: none appears (no false aliases from a relative, a role or a label)
import re  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402
here = Path(__file__).parent  # its sibling tests
for f in ("test_intake_sheets.py", "test_intake_cards.py"):
    for block in re.findall(r'"""((?:(?!""").)*?(?:Claimant|Driver|DRIVER|LICENSE|TLO|Subject)(?:(?!""").)*?)"""', (here / f).read_text(), re.S):
        if re.search(r"(?i)\baka\b|a/k/a|also known|maiden|\bn[ée]e\b|alias|other names", block):
            continue  # a fixture that does name others is scored by its own file
        got = read(block)
        assert not (got.get("aliases") or []) or got.get("kind") == "tlo", (f, got.get("aliases"))
print("ok: aliases from a sheet, a TLO and a police report are searched for; the other fixtures gain none")
