"""Self-check for assignment-sheet intake (hunt/intake.py): three fictional sheets in different layouts, offline.
The model step is replaced by a stub so the test needs no model server. Run: python test_intake.py
"""

import asyncio
import io
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
tempfile.tempdir = os.environ["HUNT_HOME"]  # every temp folder this test makes goes inside it...
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)  # ...and is removed at the end

from PIL import Image  # noqa: E402

from hunt import intake, vlm  # noqa: E402

# 1. An email pasted in: "Label: value" lines, a restrictions paragraph, a spouse
EMAIL = """From: claims@fictional-mutual.example
Subject: New assignment - social media canvass

Please complete a social media investigation on the claimant below.

Carrier: Fictional Mutual Insurance Co.
Adjuster: Pat Q. Example
Claim #: FM-2026-004417
Claimant: VELL, DORIAN J.
DOB: 05/14/1988
Date of Loss: 03/02/2026
Address: 1200 W Example Rd, Apt 4
Mesa, AZ 85201
Phone: (480) 555-0143
Email: dorian.vell@example.com
Spouse: Mara Vell

Restrictions: No lifting over 10 lbs, no repetitive bending.
Claimant reports lower back strain while moving furniture.

Thanks,
Pat
"""
r = asyncio.run(intake.read(text=EMAIL))
assert r["name"] == "Dorian J. Vell" and r["dob"] == "1988-05-14" and r["injury_date"] == "2026-03-02", r
assert r["claim_no"] == "FM-2026-004417" and r["client"] == "Fictional Mutual Insurance Co." and r["adjuster"] == "Pat Q. Example", r
assert r["city"] == "Mesa" and r["state"] == "AZ" and "1200 W Example Rd" in r["address"], r
assert r["phones"] == ["+14805550143"] and r["emails"][-1] == "dorian.vell@example.com", r
assert {"name": "Mara Vell", "relation": "spouse"} in r["people"] and r["limits"].startswith("No lifting over 10 lbs"), r
assert r["confidence"]["name"] == intake.REGEX and r["source"] == "pasted text"

# 2. A form with columns ("Label    value", two pairs per line), as a PDF with a real text layer
FORM = ["SOCIAL MEDIA INVESTIGATION REQUEST",
        "Client:        Example Casualty Group      Requested by:   Jordan Sample",
        "Claims Examiner:   Lee Placeholder",
        "Claim Number:  WC-88-1932",
        "Injured Worker:   Riley Testcase",
        "Date of Birth:   July 4, 1979",
        "Date of Injury:   January 15, 2026",
        "Home Address:   77 Sample Street, Tucson, AZ 85701",
        "Work Status:   Off work; sedentary only",
        "Emergency Contact:   Sam Testcase"]


def text_pdf(lines: list[str]) -> bytes:
    """A one-page PDF with Helvetica text: enough for pdfium to read a text layer."""
    esc = lambda s: s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = "BT /F1 10 Tf 50 760 Td 14 TL " + " ".join(f"({esc(line)}) Tj T*" for line in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    return out + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


asked = []


async def stub_chat(body):  # the model's answer for whatever the labels missed
    asked.append(body["messages"][0]["content"])
    return {"name": "", "client": "", "limits": ""}, "stub"
vlm.chat = stub_chat
r = asyncio.run(intake.read(text_pdf(FORM), "assignment.pdf"))
assert r["source"] == "PDF text", r
assert r["client"] == "Example Casualty Group" and r["adjuster"] == "Lee Placeholder" and r["claim_no"] == "WC-88-1932", r
assert r["name"] == "Riley Testcase" and r["dob"] == "1979-07-04" and r["injury_date"] == "2026-01-15", r
assert r["city"] == "Tucson" and r["state"] == "AZ" and r["limits"] == "Off work; sedentary only", r
assert {"name": "Sam Testcase", "relation": "emergency contact"} in r["people"], r
assert not asked or "Sheet:" in asked[0]  # only asked about what the labels missed, if anything

# 3. A scan (a picture, no text): the vision model reads it; its fields get the lower confidence
pic = io.BytesIO()
Image.new("RGB", (850, 1100), "white").save(pic, "PNG")
seen = []


async def stub_vision(body, url=vlm.URL):
    seen.append(len(body["messages"][0].get("images", [])))
    return {"name": "Casey Fictional", "dob": "02/29/1984", "injury_date": "2026-06-01", "claim_no": "GL-555-0001",
            "client": "Placeholder Indemnity", "adjuster": "", "address": "9 Nowhere Ln, Flagstaff, AZ", "city": "Flagstaff",
            "state": "AZ", "limits": "No running", "people": [{"name": "Jamie Fictional", "relation": "brother"}],
            "phones": ["+19285550100"], "emails": []}
vlm._chat, vlm.CHAT_HOST = stub_vision, ""
r = asyncio.run(intake.read(pic.getvalue(), "scan.png"))
assert seen == [1] and r["source"] == "picture" and r["notes"], r
assert r["name"] == "Casey Fictional" and r["dob"] == "1984-02-29" and r["claim_no"] == "GL-555-0001" and r["adjuster"] is None, r
assert r["confidence"]["name"] == intake.MODEL and "adjuster" not in r["confidence"], r
assert r["people"] == [{"name": "Jamie Fictional", "relation": "brother"}] and r["phones"] == ["+19285550100"], r

# A model that's off: the labelled fields still come back, with a note
async def down(body):
    raise vlm.VLMUnavailable("off")
vlm.chat = down
r = asyncio.run(intake.read(text="Claimant: Alex Example\nSome sheet with little else"))
assert r["name"] == "Alex Example" and any("didn't answer" in n for n in r["notes"]), r
assert intake.iso("3/2/26") == "2026-03-02" and intake.iso("Feb 3, 1990") == "1990-02-03" and intake.iso("soon") is None

print("ok")
