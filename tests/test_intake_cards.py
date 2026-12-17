"""Licences and police reports from her case file (lena-answers §1: "A police report or a driver's license in the file
helps a lot"), field by field: three made-up cards in the layouts US states print (AAMVA's numbered fields, and the
lettered kind) and two made-up reports (a crash report and an incident report), as OCR gives their lines. Everyone in
them is invented. Then: saved on a case, the card's photo becomes a reference photo, the claimant's vehicle reaches the
footage scan's look-for, and a second document adds to the TLO's subject file instead of wiping it.
Run: python test_intake_cards.py (prints the score table; fails under 100%)
"""

import asyncio
import base64
import io
import os
import sys
import tempfile
import types

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
tempfile.tempdir = os.environ["HUNT_HOME"]
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)

from PIL import Image  # noqa: E402

from hunt import intake, vlm  # noqa: E402


async def no_model(*a, **k):
    raise ConnectionError("model off for this check")
vlm.chat = vlm._chat = no_model

CARDS = {
    "Florida licence (numbered)": ("""FLORIDA
DRIVER LICENSE
4d DLN V410-555-88-134-0
3 DOB 05/14/1988
4b EXP 05/14/2030
4a ISS 05/14/2022
1 VELL
2 DORIAN JAMES
8 4410 E EXAMPLE ST
TAMPA, FL 33602
15 SEX M 16 HGT 5'-11" 18 EYES BRN
""", {"name": "Dorian James Vell", "dob": "1988-05-14", "address": "4410 E Example St", "city": "Tampa", "state": "FL",
      "license_number": "V410-555-88-134-0", "expires": "2030-05-14", "height": "5'-11\"", "eyes": "BRN", "license_state": "FL"}),
    "California licence (lettered)": ("""California USA DRIVER LICENSE
DL I8829001
EXP 08/31/2029
LN MARQUEZ
FN ROSA ELENA
2210 LAKE ST APT 4
SACRAMENTO, CA 95814
DOB 08/31/1991
SEX F HGT 5'-04" WGT 128 lb EYES HAZ HAIR BRN
ISS 09/02/2024
""", {"name": "Rosa Elena Marquez", "dob": "1991-08-31", "address": "2210 Lake St Apt 4", "city": "Sacramento", "state": "CA",
      "license_number": "I8829001", "expires": "2029-08-31", "height": "5'-04\"", "eyes": "HAZ", "license_state": "CA"}),
    "Texas ID card": ("""TEXAS
IDENTIFICATION CARD
4d IDN 31234567
3 DOB 11/02/1979
4b Exp 11/02/2031
1 O'NEIL
2 JAMES PATRICK
8 3100 BAYSHORE BLVD
HOUSTON, TX 77002
16 Hgt 6-01 18 Eyes BLU 15 Sex M
""", {"name": "James Patrick O'Neil", "dob": "1979-11-02", "address": "3100 Bayshore Blvd", "city": "Houston", "state": "TX",
      "license_number": "31234567", "expires": "2031-11-02", "height": "6-01", "eyes": "BLU", "license_state": "TX"}),
}

REPORTS = {
    "crash report": ("""STATE OF FLORIDA LONG FORM TRAFFIC CRASH REPORT (FICTIONAL)
Crash Date: 02/14/2026   Time of Crash: 3:42 PM
Location: SR-50 at N Alafaya Trl, Orlando, Orange County, FL
VEHICLE 1
2019 FORD TRANSIT   Color: WHITE   Tag #: QXV 4417   State: FL
Driver: VELL, DORIAN JAMES   DOB: 05/14/1988
Address: 4410 E Example St, Tampa, FL 33602   Phone: (813) 555-0102
Passenger: VELL, MARISOL   Phone: (813) 555-0188
VEHICLE 2
2021 TOYOTA CAMRY   Color: SILVER   Tag #: LMN2290   State: FL
Driver: PRICE, ANDREA L   DOB: 01/22/1975
Address: 77 Oak Ln, Orlando, FL 32801   Phone: 407-555-0166
WITNESSES
Witness: TOMAS REYES, 12 Pine St, Orlando, FL 32803, 407-555-0190
Officer: Cpl. J. Example #4411
""", {"incident_date": "2026-02-14", "incident_time": "3:42 PM", "incident_place": "SR-50 at N Alafaya Trl, Orlando, Orange County, FL",
      "people": [("Dorian James Vell", "driver", "+18135550102"), ("Marisol Vell", "passenger", "+18135550188"),
                 ("Andrea L Price", "driver", "+14075550166"), ("Tomas Reyes", "witness", "+14075550190")],
      "vehicles": [(2019, "Ford", "Transit", "white", "QXV4417", "FL", "Dorian James Vell"),
                   (2021, "Toyota", "Camry", "silver", "LMN2290", "FL", "Andrea L Price")]}),
    "incident report": ("""CITY OF MESA POLICE DEPARTMENT (FICTIONAL)
INCIDENT REPORT
Incident #: 26-004417
Date Occurred: 07/03/2026   Time Occurred: 21:15
Location of Occurrence: 1200 W Main St, Mesa, AZ 85201
Offense: Hit and run - property damage
INVOLVED PERSONS
Victim: HALE, MARCUS T   DOB: 11/03/1992   Phone: 480-555-0147   Address: 88 Birchwood Ln, Mesa, AZ 85201
Suspect: UNKNOWN
Witness: GRANT, ALYSSA   Phone: (480) 555-0143
VEHICLES
2017 HONDA CIVIC, BLUE, AZ plate CKZ1234, owner HALE, MARCUS T
""", {"incident_date": "2026-07-03", "incident_time": "21:15", "incident_place": "1200 W Main St, Mesa, AZ 85201",
      "people": [("Marcus T Hale", "victim", "+14805550147"), ("Alyssa Grant", "witness", "+14805550143")],
      "vehicles": [(2017, "Honda", "Civic", "blue", "CKZ1234", "AZ", "Marcus T Hale")]}),
}


def norm(v):
    return " ".join(str(v or "").lower().replace(".", "").replace(",", " ").split())


def ocr_of(text):  # the picture's words, as OCR gives them (a stand-in, so this runs without OCR installed)
    mod = types.ModuleType("hunt.extract.docs")
    mod.ocr = lambda data: text.splitlines()
    sys.modules.setdefault("hunt.extract", types.ModuleType("hunt.extract"))
    sys.modules["hunt.extract.docs"] = mod


PHOTO = io.BytesIO()
Image.new("RGB", (1012, 638), (200, 210, 230)).save(PHOTO, "JPEG")  # the card as photographed (no real face in it)
right = total = 0
misses = []
for name, (text, want) in CARDS.items():
    ocr_of(text)
    got = asyncio.run(intake.read(PHOTO.getvalue(), "licence.jpg"))
    flat = {**got, **(got.get("license") or {}), "license_number": (got.get("license") or {}).get("number"),
            "license_state": (got.get("license") or {}).get("state"), "address": (got.get("address") or "").split(",")[0]}
    ok = {f: norm(flat.get(f)) == norm(w) for f, w in want.items()}
    ok["kind"] = got["kind"] == "license"
    ok["portrait"] = bool(got.get("portrait"))
    right, total = right + sum(ok.values()), total + len(ok)
    misses += [f"{name}: {f} (got {flat.get(f)!r})" for f, v in ok.items() if not v]
    print(f"{name:32} {sum(ok.values())}/{len(ok)}")
for name, (text, want) in REPORTS.items():
    got = asyncio.run(intake.read(text=text))
    ok = {f: norm((got.get("incident") or {}).get(f)) == norm(want[f]) for f in ("incident_date", "incident_time", "incident_place")}
    ok["kind"] = got["kind"] == "police"
    have = {norm(p["name"]): p for p in got.get("involved") or []}
    for n, role, phone in want["people"]:
        p = have.get(norm(n)) or {}
        ok[f"{n} role"], ok[f"{n} phone"] = p.get("role") == role, p.get("phone") == phone
    vs = {(v["year"], v["make"], v["model"]): v for v in got.get("vehicles") or []}
    for y, mk, md, col, plate, st, drv in want["vehicles"]:
        v = vs.get((y, mk, md)) or {}
        ok[f"{y} {mk} {md}"] = (v.get("colour"), v.get("plate"), v.get("plate_state"), norm(v.get("driver"))) == (col, plate, st, norm(drv))
    ok["no extra people"] = len(have) == len(want["people"])
    right, total = right + sum(ok.values()), total + len(ok)
    misses += [f"{name}: {f} (got {[(p['name'], p['role'], p['phone']) for p in got.get('involved') or []] if 'role' in f or 'phone' in f or 'people' in f else got.get('vehicles') if f[:2] in ('19', '20') else (got.get('incident') or {}).get(f)!r})"
               for f, v in ok.items() if not v]
    print(f"{name:32} {sum(ok.values())}/{len(ok)}")
print(f"{'all':32} {right}/{total}")
for m in misses:
    print("  miss:", m)
assert right == total, f"{right}/{total}"

# saved on a case: the photo is a reference photo, the claimant's vehicle (not the other driver's) reaches the footage
# scan's look-for, the TLO's subject file is added to, never wiped
from hunt import face, similar  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402
c = Case("cards-check", "intake check (fictional)")
c.add_seeds([Seed("name", "Dorian James Vell")])
intake.save_subject_file(c, {"source": "PDF text (TLO report)", "employers": [{"name": "Vell Moving"}], "phones": ["+18135550100"]})
ocr_of(CARDS["Florida licence (numbered)"][0])
lic = asyncio.run(intake.read(PHOTO.getvalue(), "licence.jpg"))
kept = intake.save_subject_file(c, lic)
assert len(face.references(c)) == 1 and face.references(c)[0].is_file(), face.references(c)
assert kept["employers"] == [{"name": "Vell Moving"}] and kept["licenses"][0]["number"] == "V410-555-88-134-0", kept
assert kept["physical"]["eyes"] == "BRN", kept["physical"]
intake.save_subject_file(c, asyncio.run(intake.read(text=REPORTS["crash report"][0])))
cars = similar.of_case(c)
assert [(v["make"], v["model"], v.get("plate")) for v in cars] == [("Ford", "Transit", "QXV4417")], cars  # not the Camry
assert "+18135550100" in intake.subject_file(c)["phones"] and intake.subject_file(c)["incident"]["incident_date"] == "2026-02-14"
assert base64.b64decode(lic["portrait"])[:3] == b"\xff\xd8\xff"  # a JPEG
print("ok: the card's photo is a reference photo, the claimant's vehicle is looked for, the TLO's file is kept")
