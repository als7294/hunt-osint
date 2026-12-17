"""Self-check for "Clean a document" (hunt/sanitize.py): a made-up past report, as text and as a Word file, comes back with
every personal detail a numbered placeholder, the same one throughout, and the SSN gone. Offline; the local model is
stubbed. Run: python test_sanitize.py
"""

import asyncio
import io
import os
import re
import tempfile
import zipfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
tempfile.tempdir = os.environ["HUNT_HOME"]  # every temp folder this test makes goes inside it...
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)  # ...and is removed at the end

from hunt import intake, sanitize, vlm  # noqa: E402

DOC = """SOCIAL MEDIA INVESTIGATION REPORT
Client: Fictional Mutual Insurance      Adjuster: Pat Q. Example
Claim No: FM-2026-004417
Claimant: Dorian J. Vell
DOB: 05/14/1988   SSN: 123-45-6789
Address: 1200 W Example Rd, Apt 4, Mesa, AZ 85201
Phone: (480) 555-0143   Email: dorian.vell@example.com
Date of loss: 03/02/2026

SYNOPSIS
On 04/18/2026 the claimant, Dorian Vell, posted a video carrying a sofa. Mr. Vell's spouse, Mara Vell, commented on it.
Vell's Instagram account https://www.instagram.com/dorianvell/ is public. Vell, Dorian J was confirmed through his sister.
"""


async def local_model(body):  # the host's model, as llama-swap answers on localhost
    return {"names": ["Dorian J. Vell", "Mara Vell", "Pat Q. Example", "Someone Not In It"]}, "stub"
vlm.chat, vlm.CHAT_HOST = local_model, "http://127.0.0.1:8090"

r = asyncio.run(sanitize.clean(DOC.encode(), "past case.txt"))
out = r["data"].decode()
assert r["name"] == "past case-clean.txt", r["name"]
for leak in ("Dorian", "Vell", "Mara", "Pat Q", "123-45", "6789", "555-0143", "dorian.vell@", "1200 W Example", "FM-2026",
             "05/14/1988", "instagram.com/dorianvell", "SSN"):
    assert leak.lower() not in out.lower(), (leak, out)
names = re.findall(r"\[NAME \d+\]", out)
dorian = re.search(r"Claimant: (\[NAME \d+\])", out)[1]
assert len(set(names)) == 3 and out.count(dorian) == 3, out  # Dorian, Mara and Pat; Dorian in every form
assert f"{dorian}, posted" in out and "Mr. [SURNAME 1]'s" in out and "[SURNAME 1]'s Instagram" in out, out  # Vell alone: shared
assert f"{dorian} was confirmed" in out and "Adjuster: [NAME" in out and "Mara" not in out, out
assert "DOB: [DOB]" in out and "Claim No: [CLAIM NO]" in out and "[PHONE 1]" in out and "[EMAIL 1]" in out and "[ADDRESS 1]" in out
assert "Date of loss: [DATE 1]" in out and "On [DATE 2] the claimant" in out and "[LINK 1]" in out, out
assert "SOCIAL MEDIA INVESTIGATION REPORT" in out and "SYNOPSIS" in out and "Fictional Mutual Insurance" in out  # the layout stays
assert r["counts"]["SSN removed"] == 1 and r["counts"]["NAME"] == 5 and r["counts"]["SURNAME"] == 2 and not r["notes"], r["counts"]

# Without a model on this computer: names by their labels only, and it says so
vlm.CHAT_HOST = "http://192.0.2.10:8090"
r = asyncio.run(sanitize.clean(DOC.encode(), "x.txt"))
assert r["notes"] and "labels only" in r["notes"][0] and "Dorian" not in r["data"].decode() and "Pat Q" not in r["data"].decode()
vlm.CHAT_HOST = "http://127.0.0.1:8090"


def docx(paragraphs: list[list[str]]) -> bytes:
    """A minimal Word file; each paragraph is a list of runs (a name can be split across runs, as Word does)."""
    body = "".join("<w:p><w:pPr><w:pStyle w:val=\"Normal\"/></w:pPr>" + "".join(f"<w:r><w:t>{t}</w:t></w:r>" for t in runs) + "</w:p>"
                   for runs in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<w:document xmlns:w="w"><w:body>{body}</w:body></w:document>')
        z.writestr("docProps/core.xml", "<cp:coreProperties><dc:creator>Lena Example</dc:creator></cp:coreProperties>")
    return buf.getvalue()


src = docx([["SOCIAL MEDIA REPORT"], ["Claimant: Dor", "ian J. Vell"], ["SSN: 123-45-6789 on file"], ["Call (480) 555-0143."]])
r = asyncio.run(sanitize.clean(src, "template.docx"))
z = zipfile.ZipFile(io.BytesIO(r["data"]))
xml = z.read("word/document.xml").decode()
text = " ".join(sanitize._docx_paragraphs(r["data"]))
assert r["name"] == "template-clean.docx" and "Dorian" not in xml and "Dor<" not in xml and "123-45" not in xml, xml
assert "Claimant: [NAME 1]" in text and "on file" in text and "[PHONE 1]" in text and "SOCIAL MEDIA REPORT" in text, text
assert "Lena" not in z.read("docProps/core.xml").decode() and xml.count("<w:pStyle") == 4

for bad in ((b"\x89PNG....", "photo.png"),):
    try:
        asyncio.run(sanitize.clean(*bad))
        raise AssertionError("took a picture")
    except ValueError:
        pass
assert intake.strip_ssn_inline("Her SSN: 123-45-6789 is on file") == "Her  is on file"
r = asyncio.run(sanitize.clean(b"Call 555-201-3344 or (555) 201 3345 after 5. Claim No: AB-1234. Born 05/14/1988.", "x.txt"))
out = r["data"].decode()
assert "3344" not in out and "3345" not in out and "[PHONE 2]" in out and "Claim No: [CLAIM NO]" in out and "Born [DOB]" in out, out

# The leaks found in her real documents (all fictional here): licence numbers, City/State/Zip, counties, sex, race, party,
# long numbers; the last sweep refuses to hand back a copy with a long number or an email left
REAL = """SUBJECT INFORMATION
Name: Dorian J. Vell
Address: 1200 W Example Rd
City/State/Zip: Mesa, AZ 85201
Sex: Male   Race: White   Height: 5'11"
Driver's license number 123456789 issued in Arizona; vehicle registration number AZ7788123; VIN 1FTBW2CM5KKA12345.
The subject's ten-year address history, developed from various sources, is as follows:
1200 W Example Rd   MARICOPA   05/2021 - 11/2026
88 Sample Ave   Pima   02/2016 - 04/2021
The subject lived in Maricopa County and later in Pima County, Arizona, near 85281.
VOTER REGISTRATION: Registered Republican in Maricopa County. Policy 44-100-2231. Case No. CV2026-00981.
Mobile 4805550143, office 480.555.0177 ext 2, landline (602)5550199, account 00123456789.
"""
r = asyncio.run(sanitize.clean(REAL.encode(), "real.txt"))
out = r["data"].decode()
for leak in ("123456789", "AZ7788123", "1FTBW2CM5KKA12345", "Mesa", "85201", "85281", "Maricopa", "MARICOPA", "Pima", "Male",
             "White", "5'11", "Republican", "44-100-2231", "CV2026", "4805550143", "555-0177", "5550199", "00123456789"):
    assert leak not in out, (leak, out)
assert "City/State/Zip: [CITY 1], [STATE] [ZIP]" in out and "Sex: [REDACTED]" in out and "[COUNTY" in out and "[ID " in out, out
assert "SUBJECT INFORMATION" in out and "ten-year address history" in out  # her wording stays
try:
    sanitize.check("COVER\fPHONES\nMobile 12345678 and a@b.com")
    raise AssertionError("a leak was handed over")
except ValueError as e:
    msg = str(e)
    assert "number of 7 or more digits on page 2, under \u201cPHONES\u201d, after \u201cMobile\u201d" in msg and "email" in msg, msg
    assert not re.search(r"\d{3}", msg.replace("7 or more", "")) and "a@b.com" not in msg, msg  # no data in the message
# the cleaner mops up what used to stop it: digits split across a line, next to letters, after an unknown label
r = asyncio.run(sanitize.clean(b"Ref code AB1234567CD\nAccount 4401 2233\n556 7788 then 12 34 56 78 9", "odd.txt"))
assert not re.search(r"\d(?:\D?\d){6,}", r["data"].decode()) and "[NUMBER" in r["data"].decode(), r["data"].decode()
# Places listed before a full state name go, even when they are ordinary words; the state becomes [STATE]
r = asyncio.run(sanitize.clean(b"A records search in Orange Grove and Pine Hill, Florida found nothing. Also Birch, Maple and "
                               b"Long Meadow, North Carolina.", "places.txt"))["data"].decode()
for leak in ("Orange", "Grove", "Pine", "Hill", "Florida", "Birch", "Maple", "Meadow", "Carolina"):
    assert leak not in r, (leak, r)
assert r.startswith("A records search in [PLACE") and "[STATE]" in r, r
r = asyncio.run(sanitize.clean(b"The most recent license is a West Virginia license; she later moved to Ohio.", "st.txt"))["data"].decode()
assert r == "The most recent license is a [STATE] license; she later moved to [STATE].", r
# Her claim table: the client's company and the insured go whole (she blanks the full value); her stock words stay
r = asyncio.run(sanitize.clean(b"Company: Placeholder Claims and Management, LLC   Client File #: AB-1234\nInsured: Unfurnished\n"
                               b"Carrier: Example Mutual Insurance Co.\nInsured: Pat Q. Sample\nType of Claim: Auto Liability\n"
                               b"Alleged Injury: lower back strain", "table.txt"))["data"].decode()
for leak in ("Placeholder", "Claims and Management", "Example Mutual", "Pat Q", "Unfurnished", "Auto Liability", "back strain"):
    assert leak not in r, (leak, r)
assert "Company: [COMPANY 1]" in r and "Carrier: [COMPANY 2]" in r and "Type of Claim: [CLAIM TYPE]" in r, r
assert "Alleged Injury: [INJURY]" in r, r
# two columns read as one line, the company name wrapped onto the next: the whole name goes, the next label stays
r = asyncio.run(sanitize.clean(b"Company: Placeholder Claims and Client File #: AB-1234\nManagement, LLC\nClient: someone", "cols.txt"))["data"].decode()
assert "Claims" not in r and "Management" not in r and "Client File #:" in r, r
# A TLO report without the model: its relatives and associates are names too, and Idaho's "ID" isn't an ID number
vlm.CHAT_HOST = ""
tlo_text = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_tlo.py")).read().split('REPORT = """')[1].split('"""')[0]
out = asyncio.run(sanitize.clean(tlo_text.encode(), "tlo.txt"))["data"].decode()
for leak in ("Mara", "Thaddeus", "Zinnia", "Kestrel", "Amaro", "Velle", "Vell", "83702", "DEMO123", "123-45"):
    assert leak.lower() not in out.lower(), (leak, out)
assert "Subject Information" in out and "Possible Relatives" in out
assert "DESERT FREIGHT" not in out and "[CAPS NAME" in out, out  # businesses and names printed in capitals
caps = tlo_text + "\nRELATIVES\nQUILLON BRASK-ODELL\nQUILLON R BRASK\nASSOCIATES\nTEMPERANCE VOSKUIJLEN\n"
out = asyncio.run(sanitize.clean(caps.encode(), "tlo.txt"))["data"].decode()
for leak in ("QUILLON", "BRASK", "ODELL", "TEMPERANCE", "VOSKUIJLEN"):
    assert leak not in out, (leak, out)
try:  # the backstop: a capital name line that got past the cleaner stops it, saying only the page and how many
    sanitize.check("FOR INSURANCE PURPOSES ONLY\nRELATIVES\nORSOLYA KEMPTHORNE\n", True)
    raise AssertionError("a capital name line passed")
except ValueError as e:
    assert "1 line in capitals" in str(e) and "page 1" in str(e) and "ORSOLYA" not in str(e), e
vlm.CHAT_HOST = "http://127.0.0.1:8090"
pic = docx([["SOCIAL MEDIA REPORT"], ["Claimant: Dorian J. Vell"]])
zbuf = io.BytesIO()
with zipfile.ZipFile(io.BytesIO(pic)) as zin, zipfile.ZipFile(zbuf, "w") as zout:
    for item in zin.infolist():
        zout.writestr(item, zin.read(item.filename))
    from PIL import Image
    face = io.BytesIO()
    Image.new("RGB", (300, 300), "red").save(face, "PNG")
    zout.writestr("word/media/image1.png", face.getvalue())
r = asyncio.run(sanitize.clean(zbuf.getvalue(), "with-picture.docx"))
blank = zipfile.ZipFile(io.BytesIO(r["data"])).read("word/media/image1.png")
assert Image.open(io.BytesIO(blank)).size == (1, 1) and r["counts"]["pictures removed"] == 1 and any("Pictures removed" in n for n in r["notes"])

print("ok")

# A PDF keeps its layout: only the private words become grey boxes; headings, fonts and pages stay; pictures and links go
try:
    import pymupdf
except ImportError:
    pymupdf = None
if pymupdf:
    src = pymupdf.open()
    pg = src.new_page()
    pg.insert_text((72, 72), "FINAL REPORT", fontname="tibo", fontsize=16)
    pg.insert_text((72, 110), "Claimant: Dorian Vell", fontsize=11)
    pg.insert_text((72, 130), "Phone: (602) 555-0144   Email: dv@example.com", fontsize=11)
    pg.insert_text((72, 150), "POSSIBLE RELATIVES", fontsize=11)
    pg.insert_text((72, 170), "QUILLON BRASK-ODELL", fontsize=11)
    pg.insert_text((72, 190), "Dorian was seen at the gym.", fontsize=11)
    pg.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 200, 200, 215), "uri": "https://instagram.com/dvell"})
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), 0)
    pix.set_rect(pix.irect, (200, 50, 50))
    pg.insert_image(pymupdf.Rect(300, 300, 400, 400), pixmap=pix)
    src.set_metadata({"author": "Dorian Vell", "title": "Vell report"})
    r = asyncio.run(sanitize.clean(src.tobytes(), "case.pdf"))
    assert r["mime"] == "application/pdf" and r["name"].endswith(".pdf"), r["name"]
    out = pymupdf.open(stream=r["data"], filetype="pdf")
    txt = out[0].get_text()
    for leak in ("Dorian", "Vell", "555-0144", "602", "dv@example.com", "QUILLON", "BRASK"):
        assert leak not in txt, (leak, txt)
    assert "FINAL REPORT" in txt and "POSSIBLE RELATIVES" in txt and "was seen at the gym" in txt, txt
    assert "[NAME 1]" in txt and "[PHONE 1]" in txt, txt  # the placeholder sits where the detail was
    assert not out[0].get_images() and not out[0].get_links(), "pictures and links are gone"
    assert not (out.metadata.get("author") or out.metadata.get("title")), out.metadata
    fonts = {s["font"] for b in out[0].get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"] if "FINAL" in s["text"]}
    assert any("Bold" in f or "tibo" in f.lower() for f in fonts), fonts  # the heading keeps its own font
    assert len(out) == 1
