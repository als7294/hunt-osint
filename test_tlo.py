"""Self-check for reading a TLO people report (hunt/intake.py parse_tlo, read): a made-up report in the TLOxp layout,
fictional person throughout, as text and as a PDF. The SSN line in it is fake and must never come out. Offline.
Run: python test_tlo.py
"""

import asyncio
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
tempfile.tempdir = os.environ["HUNT_HOME"]  # every temp folder this test makes goes inside it...
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)  # ...and is removed at the end

from hunt import intake, vlm  # noqa: E402

REPORT = """TLOxp Comprehensive Report
Date: 12/04/2026   Reference: DEMO-TLO-1   Permissible purpose: insurance claim
Subject Information
Name: DORIAN JAMES VELL
DOB: 05/14/1988 (Age 38)
Sex: Male   Race: White   Height: 5'11"   Weight: 190 lbs   Eyes: Brown
SSN: 123-45-6789 issued in Arizona between 2001 and 2002
Names Associated with Subject
VELL, DORIAN J
VELL, DORIAN JAMES
VELLE, DORIAN
Address Summary
1200 W EXAMPLE RD APT 4, MESA, AZ 85201 (MARICOPA COUNTY)
   05/2021 - 11/2026
88 SAMPLE AVE, TEMPE, AZ 85281 (MARICOPA COUNTY)
   02/2016 - 04/2021
PO BOX 77, CHANDLER, AZ 85224
Phones
(480) 555-0143 - Mobile - Verizon   07/2019 - 11/2026
(602) 555-0177 - Landline
Email Addresses
dorian.vell@example.com
dvell88@example.net
movingmandv@example.org
Possible Relatives
1. MARA ELLEN VELL  Age 36
   Relationship: Spouse
   1200 W EXAMPLE RD APT 4, MESA, AZ 85201
   (480) 555-0144
2. THADDEUS VELL  Age 64
   Relationship: Father
   4410 E QUAIL RUN, FLAGSTAFF, AZ 86004
3. ZINNIA VELL-ORTEGA  Age 33
   Sister
   19 CANYON VIEW DR, BOISE, ID 83702
   zinnia.vo@example.com
Possible Associates
1. KESTREL AMARO  Age 41
   305 N PLACEHOLDER ST, MESA, AZ 85203
Possible Employers
VELL MOVING & HAULING LLC
   1200 W EXAMPLE RD, MESA, AZ 85201
   Dates: 03/2017 - 11/2026
DESERT FREIGHT SOLUTIONS
   MESA, AZ 85210
   06/2012 - 02/2017
Business Affiliations
VELL MOVING & HAULING LLC - MANAGING MEMBER
   MESA, AZ 85201
Vehicles
2019 FORD TRANSIT 250 - WHITE - AZ PLATE DEMO123
Year: 2014  Make: HONDA  Model: CIVIC  Color: BLUE  State: AZ
"""


def pdf(lines: list[str]) -> bytes:
    """A multi-page PDF with Helvetica text (40 lines a page): a report saved from the browser has a text layer like this."""
    esc = lambda s: s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    pages = [lines[i:i + 40] for i in range(0, len(lines), 40)]
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for pg in pages:
        stream = "BT /F1 10 Tf 50 760 Td 14 TL " + " ".join(f"({esc(l)}) Tj T*" for l in pg) + " ET"
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {len(objs)} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    return out + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


async def no_model(body, url=None):  # the layout is read without the model
    raise AssertionError("the model was asked")
vlm.chat = vlm._chat = no_model

for r in (asyncio.run(intake.read(text=REPORT)), asyncio.run(intake.read(pdf(REPORT.splitlines()), "tlo.pdf"))):
    dump = json.dumps(r)
    assert "123-45" not in dump and "6789" not in dump and "SSN" not in dump.upper().replace("ASSN", ""), "the SSN leaked"
    assert r["kind"] == "tlo" and "TLO" in r["source"], r["source"]
    assert r["name"] == "Dorian James Vell" and r["dob"] == "1988-05-14", (r["name"], r["dob"])
    assert r["aliases"] == ["Dorian J Vell", "Dorian Velle"], r["aliases"]
    assert [a["city"] for a in r["addresses"]] == ["Mesa", "Tempe", "Chandler"], r["addresses"]
    assert r["addresses"][0]["from"] == "05/2021" and r["city"] == "Mesa" and r["state"] == "AZ", r["addresses"][0]
    assert r["phones"] == ["+14805550143", "+16025550177"], r["phones"]  # the subject's, not the spouse's
    assert r["emails"] == ["dorian.vell@example.com", "dvell88@example.net", "movingmandv@example.org"], r["emails"]
    rel = {p["name"]: p for p in r["relatives"]}
    assert set(rel) == {"Mara Ellen Vell", "Thaddeus Vell", "Zinnia Vell-Ortega", "Kestrel Amaro"}, set(rel)
    assert (rel["Zinnia Vell-Ortega"]["relation"], rel["Zinnia Vell-Ortega"]["age"], rel["Zinnia Vell-Ortega"]["city"],
            rel["Zinnia Vell-Ortega"]["state"]) == ("sister", 33, "Boise", "ID"), rel["Zinnia Vell-Ortega"]
    assert rel["Thaddeus Vell"]["city"] == "Flagstaff" and rel["Mara Ellen Vell"]["relation"] == "spouse"
    assert rel["Mara Ellen Vell"]["phones"] == ["+14805550144"] and rel["Zinnia Vell-Ortega"]["emails"] == ["zinnia.vo@example.com"]
    assert rel["Kestrel Amaro"]["kind"] == "associate" and rel["Kestrel Amaro"]["relation"] == "associate"
    emp = [(e["name"], e["city"], e["state"], e["from"], e["to"], e["kind"]) for e in r["employers"]]
    assert emp == [("VELL MOVING & HAULING LLC", "Mesa", "AZ", "03/2017", "11/2026", "employer"),
                   ("DESERT FREIGHT SOLUTIONS", "Mesa", "AZ", "06/2012", "02/2017", "employer"),
                   ("VELL MOVING & HAULING LLC - MANAGING MEMBER", "Mesa", "AZ", None, None, "business")], emp
    assert r["vehicles"] == [{"year": 2019, "make": "Ford", "model": "Transit 250", "colour": "white", "plate_state": "AZ", "plate": "DEMO123"},
                             {"year": 2014, "make": "Honda", "model": "Civic", "colour": "blue", "plate_state": "AZ", "plate": None}], r["vehicles"]
    assert r["physical"] == {"race": "White", "sex": "Male", "height": "5'11\"", "weight": "190 lbs", "eyes": "Brown", "hair": None}, r["physical"]
    assert r["name_parts"] == {"full": "Dorian James Vell", "first": "Dorian", "middle": "James", "last": "Vell", "second_surname": None}
    assert r["middle_names"] == ["James", "J"] and r["birthday"] == "05-14", (r["middle_names"], r["birthday"])
    assert r["cities"] == [{"city": "Mesa", "state": "AZ"}, {"city": "Tempe", "state": "AZ"}, {"city": "Chandler", "state": "AZ"}]
    assert "email:dvell88@example.net" in r["seeds"] and "phone:+16025550177" in r["seeds"] and "name:Dorian Velle" in r["seeds"]
    assert "address:88 Sample Ave, Tempe, AZ 85281" in r["seeds"], r["seeds"]
    assert "Zinnia Vell-Ortega (sister, 33, Boise ID)" in r["known_people"].splitlines(), r["known_people"]
    assert {"name": "Zinnia Vell-Ortega", "relation": "sister", "age": 33, "city": "Boise", "state": "ID"} in r["people"]

# Two surnames: the "LAST LAST2, FIRST MIDDLE" form settles which words are surnames
HISPANIC = """TLOxp Comprehensive Report
Subject Information
Name: MARIA ELENA GARCIA LOPEZ
DOB: 11/02/1990
Names Associated with Subject
GARCIA LOPEZ, MARIA ELENA
GARCIA, MARIA E
Possible Relatives
1. ROSALBA LOPEZ  Age 61
   Mother
   7 PLAZA DEL SOL, LAREDO, TX 78040
"""
h = asyncio.run(intake.read(text=HISPANIC))
assert h["name_parts"] == {"full": "Maria Elena Garcia Lopez", "first": "Maria", "middle": "Elena", "last": "Garcia",
                           "second_surname": "Lopez"}, h["name_parts"]
assert h["middle_names"] == ["Elena", "E"] and h["birthday"] == "11-02" and h["relatives"][0]["city"] == "Laredo", h
assert intake.name_parts("Ana Maria Ruiz")["middle"] == "Maria" and intake.name_parts("Cher")["last"] is None

# Kept on the case for search, footage and the circle; nothing else (and no SSN) goes in
from hunt.case import Case  # noqa: E402
case = Case("TLO case", "fictional")
r = asyncio.run(intake.read(text=REPORT))
kept = intake.save_subject_file(case, r)
got = intake.subject_file(case)
assert got == kept and set(got) - {"source", "saved"} <= set(intake.SUBJECT_FILE) and got["vehicles"][0]["plate"] == "DEMO123"
assert "123-45" not in json.dumps(got) and got["employers"][1]["name"] == "DESERT FREIGHT SOLUTIONS"
assert intake.subject_file(Case("empty", "fictional")) == {}

# The circle reads "People they know" as she'd type it
from hunt import circle  # noqa: E402
people = circle.known(asyncio.run(intake.read(text=REPORT))["known_people"])
assert [p["name"] for p in people][:3] == ["Mara Ellen Vell", "Thaddeus Vell", "Zinnia Vell-Ortega"] and people[2]["relation"] == "sibling", people

# An ordinary assignment sheet loses its SSN too, and isn't taken for a TLO report
r = asyncio.run(intake.read(text="Claimant: Alex Example\nSSN: 987-65-4321\nClaim No: AB-1234"))
assert r["kind"] == "sheet" and "987-65" not in json.dumps(r) and r["name"] == "Alex Example", r

# A TLOxp Comprehensive Report shaped like hers (every person, place and number made up): headings "X (n Found)", the
# subject's phones with type and confidence, then one block per relative, associate and neighbour
XP = """Table of Contents
Subject Information ........................................ 2
Possible Criminal Records (1 Found)........................ 3
Possible Employers (2 Found) ............................... 3
FOR INSURANCE PURPOSES ONLY FICTIONAL USER 0000-Xx-Xx-000000000000
Comprehensive Report
Subject Information
(Best Information for Subject)
Name: QUILLON R BRASKETT (01/01/2010
to 12/01/2026)
Date of Birth: 03/14/1985 (90%) , Age 41
years old
Other Names Associated with Subject
QUILLON BRASKETT(01/01/2012 to
06/01/2020)
QUILLON RAY BRASKETT(05/01/2015)
Other Dates Associated with Subject
None found
Possible Phones Associated with Subject:
(555) 010-0144 (FL) (LandLine) (70%)
(555) 010-0143 (FL) (Mobile) (95%)
Page 2 of 9 12/04/2026
Summary
Bankruptcies: No
Email Addresses Associated with
Subject
qbraskett1985@example.com (88%)
Gender: Male
SSN or ITIN: 999-00-1234 issued in FL
in 2001
FOR INSURANCE PURPOSES ONLY FICTIONAL USER 0000-Xx-Xx-000000000000
(555) 010-0145 (FL) (Mobile) (40%)
Possible Criminal Records (1 Found)
D - Subject to the terms of Criminal data use - Data is not verified and may not belong to Subject.
Name: QUILLON R BRASKETT
Address: 12 SAMPLE LN, FICTIONVILLE, FL 32000-0000
(EXAMPLE COUNTY)
Source Name: EXAMPLE COUNTY - TRAFFIC
Source State: FL
Offense Details - 05/02/2019 - TRAFFIC
Case Number: TR-0000-0001
Classification: INFRACTION
OffenseCode: SPEEDING 10-14 OVER
Court: EXAMPLE COUNTY COURT
Disposition: PAID
Fines: 100.00
Court Details - 06/01/2019
Court Costs: 50.00
Possible Employers (2 Found)
Business Name: SAMPLE HAULING LLC (01/01/2018 to 02/01/2021)
Phone: (555) 010-0170 (FL) Main Office
Address: 400 MAKEBELIEVE AVE, FICTIONVILLE, FL 32000 (EXAMPLE COUNTY)
Business Name: PRETEND MART (03/01/2021) [ Possible Business Record ]
Address Summary (2 Found)
12 SAMPLE LN, FICTIONVILLE, FL 32000-0000 (EXAMPLE COUNTY) (01/01/2021 to 12/01/2026)
9 OTHER RD APT 2, MADEUP CITY, FL 32001-0000 (PLACEHOLDER COUNTY) (02/01/2015 to 12/01/2020)
Driver's License Information (1 Found)
QUILLON R BRASKETT
12 SAMPLE LN, FICTIONVILLE, FL 32000-0000 (EXAMPLE COUNTY)
DL#: B000000000000
DL State: FL
Reported Date: 01/01/2024
ID Type: DL
Voter Registrations (1 Found)
Name: QUILLON BRASKETT
Address: 12 SAMPLE LN, FICTIONVILLE, FL 32000 (EXAMPLE COUNTY)
Date of Registration: 10/01/2004
Party: No Party
Possible Relatives - Summary (2 Found)
> ZINNIA BRASKETT 1960 Age: 66
>> ORSOLYA KEMPTHORNE 1988 Age: 38 Died at (35)
Possible Relatives - Details (2 Found)
View Person Record [ Back to Summary ]
Names:
> ZINNIA BRASKETT
ZINNIA M BRASKETT
SSN or ITIN:
999-00-XXXX Issued in FL In 1975-1977
Date of Birth:
1960, Age 66 years old
Other Phones:
(555) 010-0180 (FL)
Email Addresses:
zinnia@example.com
Addresses:
Page 5 of 9 12/04/2026
FOR INSURANCE PURPOSES ONLY FICTIONAL USER 0000-Xx-Xx-000000000000
77 ELSEWHERE CT, OTHERTOWN, GA 30000-0000 (FAUX COUNTY) (01/01/2019 to 12/01/2026)
Current landline phones at address:
(555) 010-0181 (GA) BRASKETT, ZINNIA
12 SAMPLE LN, FICTIONVILLE, FL 32000-0000 (EXAMPLE COUNTY) (01/01/2001 to 12/01/2018)
View Person Record [ Back to Summary ]
Names:
> ORSOLYA KEMPTHORNE
Date of Birth:
1988, Age 38 years old
Addresses:
5 NOWHERE WAY, MADEUP CITY, FL 32001-0000 (PLACEHOLDER COUNTY) (01/01/2020 to 06/01/2023)
Likely Associates - Summary (1 Found)
TEMPERANCE VOSKUIJLEN 1990 Age: 36
Likely Associates - Details (1 Found)
View Person Record [ Back to Summary ]
Names:
TEMPERANCE VOSKUIJLEN
TEMPERANCE A VOSKUIJLEN-BRASKETT
Other Phones:
(555) 010-0190
Addresses:
12 SAMPLE LN, FICTIONVILLE, FL 32000-0000 (EXAMPLE COUNTY) (01/01/2021 to 12/01/2026)
Possible Associates - Summary (0 Found)
Neighbor Phones (1 Found)
Neighbors' Phones for 12 SAMPLE LN, FICTIONVILLE, FL 32000-0000 (EXAMPLE COUNTY)( 01/01/2021 to 12/01/2026)
14 SAMPLE LN, FICTIONVILLE, FL 32000-0000 (EXAMPLE COUNTY)
(555) 010-0199 (FL)- NEIGHBOUR, FICTIONAL
FICTIONAL NEIGHBOUR [ View Person Record ]
Index
BRASKETT, QUILLON, 2
"""
x = intake.parse_tlo(XP.replace("\n", "\r\n"))  # pdfium's text layer has Windows line ends
assert x["layout"] == "TLOxp" and x["name"] == "Quillon R Braskett" and x["dob"] == "1985-03-14", x
assert x["aliases"] == ["Quillon Braskett", "Quillon Ray Braskett"], x["aliases"]
assert x["phones"] == ["+15550100143", "+15550100145", "+15550100144"] and x["emails"] == ["qbraskett1985@example.com"], x
assert [(a["city"], a["county"], a["from"], a["to"]) for a in x["addresses"]] == [
    ("Fictionville", "Example", "01/01/2021", "12/01/2026"), ("Madeup City", "Placeholder", "02/01/2015", "12/01/2020")], x["addresses"]
assert [(e["name"], e["kind"], e["phone"], e["city"]) for e in x["employers"]] == [
    ("SAMPLE HAULING LLC", "employer", "+15550100170", "Fictionville"), ("PRETEND MART", "business", None, None)], x["employers"]
ev = x["criminal"][0]["events"]
assert len(x["criminal"]) == 1 and x["criminal"][0]["source"] == "EXAMPLE COUNTY - TRAFFIC" and [e["kind"] for e in ev] == ["Offense", "Court"]
assert ev[0]["case_number"] == "TR-0000-0001" and ev[0]["disposition"] == "PAID" and ev[1]["court_costs"] == "50.00", ev
assert x["licenses"] == [{"state": "FL", "number": "B000000000000", "reported": "01/01/2024", "type": "DL"}], x["licenses"]
assert x["voter"][0]["registered"] == "10/01/2004" and x["voter"][0]["party"] == "No Party"
people = {p["name"]: p for p in x["relatives"]}
z, o, t = people["Zinnia Braskett"], people["Orsolya Kempthorne"], people["Temperance Voskuijlen"]
assert (z["relation"], z["degree"], z["age"], z["city"], z["state"]) == ("relative", 1, 66, "Othertown", "GA"), z
assert z["phones"] == ["+15550100180"] and z["emails"] == ["zinnia@example.com"] and z["aliases"] == ["Zinnia M Braskett"], z
assert (o["relation"], o["deceased"], o["city"]) == ("relative (second degree)", True, "Madeup City"), o
assert (t["kind"], t["degree"], t["phones"]) == ("likely associate", None, ["+15550100190"]), t
assert x["neighbors"] == [{"name": "Fictional Neighbour", "address": "14 Sample Ln, Fictionville, FL 32000", "phone": "+15550100199"}], x["neighbors"]
assert x["found"]["Possible Relatives - Summary"] == 2 and x["found"]["Possible Associates - Summary"] == 0
assert "999-00" not in json.dumps(x), "the SSN never survives"

print("ok")
