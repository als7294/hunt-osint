"""Intake accuracy, field by field, on five made-up sheets in the shapes Lena gets (the project notes 1-2, research
docs): a two-column carrier form, a referral email in sentences, a pasted table, and two TLO people reports in different
layouts. Everyone in them is invented. The model is switched off, so this scores what the labels and patterns read alone.
Run: python test_intake_sheets.py (prints the score table; fails under the floor below)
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

SHEETS = {
    "carrier form": ("""SUNCOAST MUTUAL (FICTIONAL) - SURVEILLANCE / SOCIAL MEDIA REFERRAL
Insured: Bright Path Logistics LLC          Claim No.: WC-26-118842
Claimant Name: Rosa M. Delgado-Rios         Date of Birth: 07/22/1979
Date of Injury: 1/9/26                      Type of Claim: Workers' Compensation
Nature of Injury: Lumbar strain, lifting boxes
Home Address: 4417 Palmetto Grove Dr
Kissimmee, FL 34741
Phone: (407) 555-0182
Spouse: Hector Rios
Adjuster: Dana K. Example
Restrictions: No lifting over 15 lbs. No bending or twisting.
""", {"name": "Rosa M. Delgado-Rios", "dob": "1979-07-22", "injury_date": "2026-01-09", "claim_no": "WC-26-118842",
      "address": "4417 Palmetto Grove Dr", "city": "Kissimmee", "state": "FL", "phones": ["+14075550182"],
      "people": [("Hector Rios", "spouse")], "alleged_injury": "Lumbar strain, lifting boxes",
      "claim_type": "Workers' Compensation", "insured": "Bright Path Logistics LLC", "adjuster": "Dana K. Example"}),

    "referral email": ("""From: adjuster@fictional-casualty.example
Subject: New social media assignment

Hi Lena, new one for you. The claimant is Marcus T. Hale (DOB 11-03-1992), claim 2026-GL-55102. He slipped at a
grocery store on September 14, 2026 and reports a right knee injury. He lives at 88 Birchwood Ln, Ocala, FL 34470.
Cell 352.555.0147. His mother, Denise Hale, posts about him a lot.

Thanks,
Pat Example
Fictional Casualty Co.
""", {"name": "Marcus T. Hale", "dob": "1992-11-03", "injury_date": "2026-09-14", "claim_no": "2026-GL-55102",
      "address": "88 Birchwood Ln", "city": "Ocala", "state": "FL", "phones": ["+13525550147"],
      "people": [("Denise Hale", "mother")], "alleged_injury": "right knee injury"}),

    "pasted table": ("""| Field | Value |
|---|---|
| Insured | Harbor Fresh Foods Inc |
| Claimant | TRAN, KEVIN |
| DOB | 1990-02-28 |
| DOL | 06/30/2026 |
| Claim # | 7731-44A |
| Injury | Left shoulder, fell from ladder |
| Address | 2210 Lake Ivanhoe Blvd, Orlando, FL 32804 |
| Cell | 407-555-0119 |
| Emergency Contact | Linh Tran (sister) |
""", {"name": "Kevin Tran", "dob": "1990-02-28", "injury_date": "2026-06-30", "claim_no": "7731-44A",
      "address": "2210 Lake Ivanhoe Blvd", "city": "Orlando", "state": "FL", "phones": ["+14075550119"],
      "people": [("Linh Tran", "sister")], "alleged_injury": "Left shoulder, fell from ladder",
      "insured": "Harbor Fresh Foods Inc"}),

    "TLO report A": ("""TLOxp Comprehensive Report
Date: 12/05/2026   Reference: FICT-2   Permissible purpose: insurance claim
Subject Information
Name: ANGELA LUCIA PARDO
DOB: 04/02/1985 (Age 41)
Names Associated with Subject
PARDO, ANGELA L
GOMEZ, ANGELA L
Address Summary
1 of 2  805 SW 9TH ST, MIAMI, FL 33130  Dade County  03/2021 - 11/2026
2 of 2  12 CORAL WAY, HIALEAH, FL 33012  Miami-Dade County  01/2015 - 02/2021
Phone Summary
(305) 555-0176  Mobile
Email Addresses
angie.pardo.fict@example.com
Possible Relatives
GOMEZ, ROBERTO A  Age: 66  HIALEAH, FL
PARDO, LUIS M  Age: 39  DORAL, FL
""", {"name": "Angela Lucia Pardo", "dob": "1985-04-02", "address": "805 SW 9TH ST", "city": "Miami", "state": "FL",
      "phones": ["+13055550176"], "people": [("Roberto A Gomez", None), ("Luis M Pardo", None)]}),

    "TLO report B": ("""COMPREHENSIVE REPORT (FICTIONAL)
Subject Summary
Name: O'NEIL, JAMES PATRICK JR
Date of Birth: 12/30/1990
Possible Addresses Associated with Subject
3100 BAYSHORE BLVD APT 12, TAMPA, FL 33629   06/2019 - present
Possible Phones
813-555-0133
Relatives and Associates
1. JAMES P O'NEIL SR (Father) - 61 - BRANDON, FL
2. MAUREEN O'NEIL (Mother) - 59 - BRANDON, FL
3. KELLY O'NEIL RUIZ (Sister) - 33 - RIVERVIEW, FL
""", {"name": "James Patrick O'Neil Jr", "dob": "1990-12-30", "address": "3100 BAYSHORE BLVD APT 12", "city": "Tampa",
      "state": "FL", "phones": ["+18135550133"],
      "people": [("James P O'Neil Sr", "father"), ("Maureen O'Neil", "mother"), ("Kelly O'Neil Ruiz", "sister")]}),
}


def norm(v):
    return " ".join(str(v or "").lower().replace(".", "").replace(",", " ").split())


def score(got: dict, want: dict) -> dict:
    """field → True/False: names and text case-insensitively, the address by its street line, people by name and relation."""
    out = {}
    for f, w in want.items():
        g = got.get(f)
        if f == "address":
            g = (g or "").split(",")[0] if g else (got.get("addresses") or [{}])[0].get("address")
            out[f] = norm(w) in norm(g)
        elif f == "phones":
            out[f] = set(w) <= set(got.get("phones") or [])
        elif f == "people":
            have = {norm(p.get("name")): (p.get("relation") or "").lower() for p in (got.get("people") or [])}
            out[f] = all(norm(n) in have and (r is None or have[norm(n)] == r) for n, r in w)
        elif f in ("city",):
            out[f] = norm(w) == norm(g) or norm(w) == norm((got.get("addresses") or [{}])[0].get("city"))
        else:
            out[f] = norm(w) == norm(g)
    return out


async def main():
    total = right = 0
    misses = []
    for name, (text, want) in SHEETS.items():
        got = await intake.read(text=text)
        s = score(got, want)
        total, right = total + len(s), right + sum(s.values())
        misses += [f"{name}: {f} (got {got.get(f) if f != 'people' else [(p['name'], p.get('relation')) for p in got.get('people') or []]!r})"
                   for f, ok in s.items() if not ok]
        print(f"{name:15} {sum(s.values())}/{len(s)}")
    print(f"{'all':15} {right}/{total}")
    for m in misses:
        print("  miss:", m)
    return right, total

right, total = asyncio.run(main())
FLOOR = 1.0  # every field of every sheet: raise a miss here, don't lower this
assert right / total >= FLOOR, f"{right}/{total}"
print("ok: intake reads every field of the five sheets")

# saved on a case: the header fields reach her report, and a TLO's relatives become "People they know" for the family search
from hunt import circle  # noqa: E402
from hunt.case import Case  # noqa: E402
c = Case("sheets-check", "intake check (fictional)")
intake.save_subject_file(c, asyncio.run(intake.read(text=SHEETS["carrier form"][0])))
assert (c.meta("alleged_injury"), c.meta("claim_type"), c.meta("insured")) == \
       ("Lumbar strain, lifting boxes", "Workers' Compensation", "Bright Path Logistics LLC"), c.meta("insured")
t = asyncio.run(intake.read(text=SHEETS["TLO report B"][0]))
intake.save_subject_file(c, t)
assert "Maureen O'Neil (mother, 59, Brandon FL)" in circle.typed(c), circle.typed(c)
c2 = Case("sheets-check-2", "intake check (fictional)")  # the form already sent its people: nothing doubled
c2.db.execute("insert or replace into meta values ('people', ?)", ('["Ann Example"]',))
intake.save_subject_file(c2, t)
assert "Maureen" not in circle.typed(c2), circle.typed(c2)
print("ok: header fields saved; TLO relatives in People they know")

# a scan or photo of a sheet: its words are read by OCR (hunt/extract) before any model, then the labels work as on a PDF.
# A stand-in for the OCR here, so this runs without it installed; a copy without hunt/extract skips to the vision model.
import io, sys, types  # noqa: E401,E402
from PIL import Image  # noqa: E402
fake = types.ModuleType("hunt.extract.docs")
fake.ocr = lambda data: SHEETS["carrier form"][0].splitlines()
sys.modules.setdefault("hunt.extract", types.ModuleType("hunt.extract"))
sys.modules["hunt.extract.docs"] = fake
buf = io.BytesIO(); Image.new("RGB", (40, 40), "white").save(buf, "JPEG")
got = asyncio.run(intake.read(buf.getvalue(), "sheet.jpg"))
assert got["source"] == "picture, read by OCR" and got["name"] == "Rosa M. Delgado-Rios" and got["claim_no"] == "WC-26-118842", got
assert any("OCR" in n for n in got["notes"]), got["notes"]
fake.ocr = lambda data: []  # OCR reads nothing: the picture still goes to the vision model (off here), never an error
assert asyncio.run(intake.read(buf.getvalue(), "sheet.jpg"))["source"] == "picture"
print("ok: a scanned sheet is read by OCR first")
