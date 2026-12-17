"""Self-check for the case report (hunt/report.py). Run: uv run python test_report.py

Offline; all subjects here are fictional.
"""

import re
import asyncio
import base64
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
tempfile.tempdir = os.environ["HUNT_HOME"]  # every temp folder this test makes goes inside it...
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)  # ...and is removed at the end

from PIL import Image

from hunt import bundle, report
report.DEFAULT_LAYOUT = "detailed"  # most checks below read Hunt's detailed layout; her own is checked near the end
from hunt.case import Case
from hunt.search import build
from hunt.seed import Finding, Seed

case = Case.create("Vance claim", "Insurer XYZ claim 123: disputed injury, permissible purpose on file", kind="insurance",
                   reference="CLM-123", injury_date="2026-03-01", look_for=["sport", "injury"], tool="person",
                   client="Fictional Mutual", adjuster="A. Adjuster", assignment_date="2026-03-20",
                   subject_dob="1990-05-05", limits="No lifting over 5 kg; no running")
case.audit("case details", {"client": "Fictional Mutual"})
handle = Seed("username", "kestrel_vane88")
case.add_seeds([handle, Seed("name", "Robert Vance"), Seed("phone", "+15205550143"), Seed("employer", "Example Health")])
case.add_run("maigret", handle, "found", 2, 600, "")
case.add_run("-", Seed("phone", "+15205550143"), "skipped", 0, 0, "no source searches this kind yet")
case.add_run("whatsmyname", handle, "failed", 0, 0, "ReadTimeout")
case.add_finding(Finding("maigret", handle, "Bluesky", "https://bsky.app/profile/kestrel_vane88",
                         {"fullname": "Bob Vance"}, body="<html>profile</html>"))
case.add_finding(Finding("maigret", handle, "Instagram", "https://instagram.com/kestrel_vane88", {"fullname": "Bob Vance"}))
img_sha, img = case._store(b"\xff\xd8\xff fake jpeg", "jpg")
posts = [{"id": 1, "source": "Bluesky", "account_url": "https://bsky.app/profile/kestrel_vane88", "url": "https://bsky.app/p/1",
          "posted_at": "2026-04-11T15:00:00+00:00", "origin": "fetched", "media": []}]
hits = [
    {"id": 1, "post_id": 1, "category": "sport", "what": "finishing a 10k <race>", "verdict": "almost certain",
     "status": "in report", "posted_at": "2026-04-11", "timing": "after", "days_after": 41, "source": "Bluesky", "file": img},
    {"id": 2, "category": "injury", "what": "a post about the knee injury", "verdict": "likely", "status": "in report",
     "posted_at": "2026-03-02", "timing": "after", "days_after": 1, "source": "Bluesky", "file": None},
    {"id": 3, "category": "sport", "what": "a gym selfie", "verdict": "likely", "status": "not relevant",
     "posted_at": None, "source": "Instagram", "file": None},
]
labels = {"sport": "sport and gym", "injury": "mentions of the injury"}


def compose(screening=False, hs=None):
    return report.compose(case, build(case), posts, hs or hits, case.verify(), screening=screening, labels=labels)


def text(rep):
    return " ".join(s["text"] for s in rep["sentences"])


# Settings: saved per investigator, validated; a logo must be a real PNG or JPEG
assert report.settings()["firm"] == "" and report.settings()["confidentiality"] == report.CONFIDENTIAL
for bad in ({"timezone": "Mars/Olympus"}, {"colour": "red"}, {"firm": 7}):
    try:
        report.save_settings(**bad)
        raise AssertionError(f"accepted {bad}")
    except ValueError:
        pass
prefs = report.save_settings(firm="Example Investigations", investigator="Jo Example", licence="PI-000000",
                             timezone="America/New_York", contact="jo@example.com")
assert prefs["firm"] == "Example Investigations" and prefs["timezone"] == "America/New_York" and not prefs["logo"]
for bad in (b"<svg onload=alert(1)>", b"not an image"):
    try:
        report.save_logo(bad)
        raise AssertionError("accepted a bad logo")
    except ValueError:
        pass
png = io.BytesIO()
Image.new("RGB", (60, 20), "navy").save(png, "PNG")
report.save_logo(png.getvalue())
assert report.settings()["logo"] and report.logo_path().suffix == ".png"

# Before the investigator confirms: neutral wording, machine readings no stronger than "likely"
rep = compose()
assert [x["id"] for x in rep["sections"]] == ["summary", "scope", "identifiers", "presence", "records", "identity", "people",
                                             "found", "faces", "mentions", "timeline", "noted", "surveillance", "conclusion",
                                             "couldnt_see", "method", "disclaimers"]
assert all(s["cites"] for s in rep["sentences"]) and rep["checks"]["every_sentence_cited"], rep["sentences"]
assert len(rep["couldnt_see"]) == len(rep["couldnt_see_cites"]) and all(rep["couldnt_see_cites"])
assert not any(x["section"] == "couldnt_see" for x in rep["sentences"])  # the app shows them as bullets, once
t = text(rep)
assert "a person matching the details supplied" in t and "Robert Vance's" not in t
assert "almost certain" not in t and "very likely" not in t, t
assert rep["evidence"][0]["verdict"] == "likely", rep["evidence"]
assert not __import__("re").search(r"[+-]\d+\.\d\b|\bbits\b", t), t  # never weights
assert any(c.startswith("A-") for s in rep["sentences"] if s["section"] == "identity" for c in s["cites"])
assert any(c.startswith("M-") for s in rep["sentences"] if s["section"] == "method" for c in s["cites"])
assert "Fictional Mutual" in t and "claim CLM-123" in t and "No lifting over 5 kg" in t, t
assert re.search(r" on [A-Z][a-z]+ \d{1,2}, \d{4}", t) and not re.search(r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d{4}-\d\d-\d\d", t), t  # one date style, written out; the zone itself is checked in test_report_plain.py (any day: the test runs on the clock)
assert "Jo Example ran the searches" in t and "with Hunt " not in t, t  # who collected; never the software
gaps = " ".join(rep["couldnt_see"])
assert "phone details" in gaps and "One search for 'kestrel_vane88' did not complete." in gaps and "whatsmyname" not in gaps and "ReadTimeout" not in gaps and "Posts on Instagram weren't read" in gaps, gaps
assert "signed-in viewers" in gaps and "Bluesky weren't read" not in gaps and "ruled not relevant" in gaps, gaps
assert "no date" in gaps and "Court and other public records" in gaps, gaps
# Posts from the retired paid path: never named, and the account isn't listed as unread
posts.append({"id": 3, "source": "Instagram", "account_url": "https://instagram.com/kestrel_vane88", "url": "https://instagram.com/p/x",
              "posted_at": "2026-04-01T10:00:00+00:00", "origin": "vendor", "media": [], "extra": None, "text": "hello"})
vend = compose()
assert "Apify" not in text(vend) and "vendor" not in text(vend)
assert "Posts on Instagram weren't read" not in " ".join(vend["couldnt_see"]), vend["couldnt_see"]
posts.pop()
disclaim = " ".join(s["text"] for s in rep["sentences"] if s["section"] == "disclaimers")
assert "No account was created, no pretext was used, and no one was contacted" in disclaim and "Hunt" not in disclaim and "SHA-256" in disclaim and report.CONFIDENTIAL in disclaim, disclaim
assert report.NOT_CONSUMER in disclaim and report.FCRA not in disclaim, disclaim  # a claim, not employment screening
assert all(x.get("platform") == "Bluesky" for x in rep["sentences"] if x["section"] == "found"), rep["sentences"]

# Header block, presence table, exhibits
h = rep["header"]
assert (h["client"], h["adjuster"], h["reference"], h["subject"], h["subject_dob"], h["investigator"], h["licence"]) == \
       ("Fictional Mutual", "A. Adjuster", "CLM-123", "Robert Vance", "1990-05-05", "Jo Example", "PI-000000"), h
assert h["title"] == "Social Media and Online Activity Investigation" and rep["checks"]["missing"] == [], rep["checks"]
rows = {p["platform"]: p for p in rep["presence"]}
assert set(rows) == {"Bluesky", "Instagram"} and rows["Bluesky"]["username"] == "kestrel_vane88", rows
assert rows["Bluesky"]["last_activity"].startswith("2026-04-11") and rows["Bluesky"]["relevant"] == "yes", rows
assert rows["Instagram"]["visibility"] == "public" and rows["Instagram"]["relevant"] == "not reviewed", rows
assert [x["id"] for x in rep["exhibits"]] == ["E-1", "E-2"], rep["exhibits"]  # page order: the account's posts, then posts with no account
filed = {"id": 5, "category": "sport", "what": "a bike ride", "verdict": "likely", "status": "kept", "posted_at": None,
         "source": "Bluesky", "file": None}  # "Keep" is the only step: a kept item is printed
side = compose(hs=[*hits, filed, {**filed, "id": 6, "status": "new"}])
assert "E-5" in {e["id"] for e in side["evidence"]} and "E-6" not in {e["id"] for e in side["evidence"]}, side["evidence"]
assert compose(hs=[*hits, {**filed, "id": 6, "status": "new"}])["couldnt_see"] == compose()["couldnt_see"]  # unseen: not counted
assert {e["id"] for e in rep["evidence"]} == {"E-1", "E-2"}  # kept or in report only
found = " ".join(s["text"] for s in rep["sentences"] if s["section"] == "found")
assert "Exhibit 1: On April 11, 2026, the Bluesky account @kestrel_vane88 (one possible account) posted a photo. The photo shows finishing a 10k <race>." in found, found
assert not report.forbidden(report.to_html(case, rep)), report.forbidden(report.to_html(case, rep))  # her rules, whole export
# an undescribed pick never shows its category as if it said what the picture shows; it says so plainly
pick = {"posted_at": "2026-04-11", "source": "TikTok", "file": "x.mp4", "category": "lifting",
        "what": "Picked by the picture search for \u201clifting or carrying\u201d, not yet described"}
said = report.describe(pick, handle="someone")
assert re.search(r"What the \w+ shows has not been described yet\.$", said), said
assert "lifting" not in said and "Picked" not in said, said
assert report.undescribed(pick) and not report.undescribed({"what": "A person lifting a box"})
# a stored description gets the scan's cleaning again at export (scan.plain_what): no guessed weight, no "heavy", no interpreting
assert report.describe({"posted_at": "2026-05-02", "source": "TikTok", "media_kind": "image",
                        "what": "A man lifts a heavy barbell, about 100 kg"}, handle="x").endswith("The photo shows a man lifts a barbell.")
assert report.describe({"posted_at": "2026-05-02", "source": "TikTok", "media_kind": "image",
                        "what": "A man appears able to lift"}, handle="x").endswith("What the photo shows has not been described yet.")
from hunt import leads as _leads
assert _leads._shows(_leads._plain("A man lifts a heavy barbell")) == "appears to show a man lifts a barbell"
assert _leads._shows(_leads._plain("Picked by the picture search for \u201clifting\u201d, not yet described")) == "has not been described yet"
# possible relatives from the family search (circle.json): each "a possible …", with how and where, never stated as fact
from hunt import circle as _circle
_circle._save(case, {"people": _circle.people_view([
    {"name": "Ann Example", "relation": "spouse", "source": "household record", "source_url": "https://records.example/h/1", "accounts": []},
    {"name": "Bo Example", "relation": "possible relative", "source": "typed", "accounts": [{"url": "https://instagram.example/bo/"}]},
    {"name": "Cy Example", "relation": "possible relative", "source": "friends", "reason": "Same surname, tagged in 4 posts 2024-2026", "accounts": []}])})
_rels = report.possible_relatives(case)
assert [r["name"] for r in _rels] == ["Ann Example", "Bo Example", "Cy Example"] and \
    _rels[2]["how"] == "Same surname, tagged in 4 posts 2024-2026" and _rels[1]["how"].startswith("Listed in the subject file"), _rels
case.db.execute("insert or replace into meta values ('relative_decisions', ?)", (__import__("json").dumps(
    {"cy": {"decision": "not her", "name": "Cy Example", "relation": "relative"}}),))
case.db.commit()
assert [r["name"] for r in report.possible_relatives(case)] == ["Ann Example", "Bo Example"]  # her "no" never prints
case.db.execute("delete from meta where key = 'relative_decisions'")
case.db.commit()
page_ = report.to_html(case, rep | {"relatives": _rels}, layout="investigator")
assert "Ann Example</b>, a possible spouse. A public record puts them at the subject&#x27;s address. Source: https://records.example/h/1." in page_, page_[page_.find('Ann Example'):][:300]
assert "One possible account: https://instagram.example/bo/." in page_ and not report.forbidden(page_)
(case.dir / "circle.json").unlink()
# a face match is the reviewer's observation, never "the same person", "confirmed" or a machine's finding (face.py's tie, read by _ties)
_pro, _ = report._ties({"ties": [{"kind": "face", "for": True, "strong": True,
                                  "text": "3 of 5 posts on this account show the same face as the confirmed @kv"}]})
assert _pro[0]["text"] == ("in 3 of the 5 posts looked at on this account, a face compared side by side with the account @kv "
                           "the investigator selected appears similar to it"), _pro
_pro, _ = report._ties({"ties": [{"kind": "face", "for": True, "text": "x", "matched": 2, "looked": 7, "whose": "the reference photo"}]})
assert "in 2 of the 7 posts looked at on this account, a face compared side by side with the reference photo appears similar" in _pro[0]["text"], _pro
_pro, _ = report._ties({"ties": [{"kind": "face", "for": True, "strong": False, "text": "a similar face to the reference photo",
                                  "matched": 1, "looked": 1, "whose": "the reference photo", "score": 0.4}]})
assert _pro[0]["text"] == "in the one post looked at on this account, a face compared side by side with the reference photo appears similar to it", _pro
# a quick scan (links she gave): the synopsis says the profiles were provided, never that Hunt searched for them
page_ = report.to_html(case, rep | {"quickscan": True}, layout="investigator")
assert "reviewed the public posts of the" in page_ and "provided for the subject" in page_ and "conducted searches" not in page_
# a moment found by its caption quotes the caption and adds no "not described" line
assert report.describe({"posted_at": "2026-04-18", "source": "Bluesky", "media_kind": "image", "what": "Caption: “Carried the sofa”"},
                       caption="Carried the sofa", handle="x").endswith("with the caption 'Carried the sofa'.")
# a public license or ID (the ids session's case meta public_id): described only, never "the subject holds"
assert report.public_sentence({"identifier": "RN 1234567", "type": "license", "issuer": "the Florida Board of Nursing",
                               "name": "Dana Mercer", "city": "Tampa", "issued": "2019-03-03", "url": "https://records.example/rn"}) == \
    ("A public record from the Florida Board of Nursing lists license RN 1234567, issued to Dana Mercer of Tampa on March 3, 2019. "
     "Source: https://records.example/rn.")
case.db.execute("insert or replace into meta values ('public_id', ?)", (json.dumps({"identifier": "PE 99", "issuer": "the Arizona ROC",
                                                                                 "name": "Robert Vance", "url": "https://records.example/pe"}),))
assert [r["identifier"] for r in report.public_ids(case)] == ["PE 99"]
case.db.execute("delete from meta where key = 'public_id'")
# the ids session's locked-in ID (meta locked_id): its own quote as is, the url, what agrees (not "name" or her own call)
_lock = {"identifier": "RN444", "url": "https://records.example/tmb/rn444", "agreed": ["name", "middle name", "town", "her own call"],
         "quote": "A public record (Texas Medical Board licence) lists Dorian A Quill with licence number RN444 (Registered nurse) "
                  "at Ocala, FL, issued March 2, 2019, expires March 31, 2027."}
case.db.execute("insert or replace into meta values ('public_id', '{}')")  # nothing locked in its new shape: the older one is read
case.db.execute("insert or replace into meta values ('locked_id', ?)", (json.dumps(_lock),))
_r = report.public_ids(case)[0]
assert report.public_sentence(_r) == _lock["quote"] + " Source: https://records.example/tmb/rn444." and \
    report._agreed(_r) == "Agrees with the subject on: middle name, town.", report._agreed(_r)
_pg = report.to_html(case, rep | {"public_ids": [_r | {"sentence": report.public_sentence(_r), "agrees": report._agreed(_r)}]}, layout="investigator")
assert "<h2>POSSIBLE IDENTIFIER</h2>" in _pg and "Agrees with the subject on: middle name, town." in _pg and not report.forbidden(_pg)
case.db.execute("insert or replace into meta values ('locked_id', 'null')")
assert report.public_ids(case) == []  # nothing locked: nothing printed, no "no ID found" line
case.db.execute("insert or replace into meta values ('public_id', ?)", (json.dumps({"identifier": "RN444", "issuer": "the Texas Medical Board",
                                                                                  "name": "QUILL, DORIAN A", "url": "https://records.example/rn"}),))
assert "lists RN444, issued to QUILL, DORIAN A." in report.public_sentence(report.public_ids(case)[0])  # the name as the record writes it
case.db.execute("delete from meta where key in ('public_id', 'locked_id')")
# a friends list, as rank reads it (friends_list): described only; "not read" says nothing
assert report._friends_line({"friends_list": "private"}) == "No visible friends list is available, which may be due to privacy settings."
assert report._friends_line({"friends_list": "not listed"}) == "The account is public but lists no friends."
assert report._friends_line({"friends_list": "listed", "ties": [{"kind": "circle", "text": "Its friends or followers include Luis Mercer (spouse)."},
                                                                 {"kind": "circle", "text": "A comment by Luis Mercer mentions a follow-up visit."},
                                                                 {"kind": "name", "text": "same name"}]}) == \
    "Its friends list was read. Its friends or followers include Luis Mercer (spouse)."  # rank's openings only, not a comment tie
assert report._friends_line({"friends_list": "not read"}) is None and report._friends_line(None) is None
# her Google Maps line: only for an address she opened (places_viewed), with her own words when she typed some
assert "Google Maps search" not in report.to_html(case, rep, layout="investigator")
case.db.execute("insert or replace into meta values ('places_viewed', ?)", (json.dumps([
    {"address": "1 Example St, Tucson, AZ", "opened_at": "2026-12-05T14:00:00+00:00", "her_words": "A house with on-street parking."},
    {"address": "2 Other Rd, Mesa, AZ", "opened_at": "2026-12-05T14:01:00+00:00", "her_words": ""}]),))
page_ = report.to_html(case, rep, layout="investigator")
assert "a Google Maps search of the subject's provided address, 1 Example St, Tucson, AZ, was conducted on December 5, 2026. " \
       "A house with on-street parking." in page_, page_
assert "2 Other Rd, Mesa, AZ, was conducted on December 5, 2026.</p>" in page_ and not report.forbidden(page_)
case.db.execute("delete from meta where key = 'places_viewed'")
assert "one search did not complete" in t and "whatsmyname" not in t and "Purpose on record: Insurer XYZ claim 123: disputed injury, permissible purpose on file." in t, t
assert "possibly belonging to a person matching" in t and "supplied's" not in t, t

# An uncited sentence can't be written
try:
    report._Doc(False).say("summary", "Trust me.", [])
    raise AssertionError("an uncited sentence must be refused")
except AssertionError as e:
    assert "uncited" in str(e)

# A source run again shows once, citing every run
case.add_run("maigret", handle, "found", 2, 610, "")
again = [x for x in compose()["sentences"] if x["section"] == "method" and "were checked for the username" in x["text"]]
assert len(again) == 1 and len(again[0]["cites"]) >= 2 and again[0]["text"].startswith("610 sites"), again  # the latest run's count, every run cited

# Confirmed: the subject is named, the account's capture becomes Exhibit 1, the decision is dated
shot = io.BytesIO()
Image.new("RGB", (40, 30), "white").save(shot, "PNG")
bsky_id = case.rows("select id from findings where site = 'Bluesky'")[0]["id"]
case.add_capture(bsky_id, shot.getvalue(), "<html>rendered</html>")
case.decide("", "him")
case.decide("https://bsky.app/profile/kestrel_vane88", "him")
case.set_details(recommendations="Re-check the Bluesky account monthly.")
case.audit("case details", {"recommendations": "Re-check the Bluesky account monthly."})
rep = compose()
t = text(rep)
assert "possibly belonging to Robert Vance" in t and "a person matching" not in t and not report.forbidden(t), t
assert [x["id"] for x in rep["exhibits"]][:1] == [f"A-{bsky_id}"] and rep["exhibits"][0]["kind"] == "account screenshot"
assert rep["exhibits"][0]["page_source"].endswith(".html") and "_rendered-page_" in rep["exhibits"][0]["page_source"]
assert "personally conducted or supervised" in rep["certification"]["text"]
marked = next(x for x in rep["sentences"] if x["text"].startswith("The investigator selected the Bluesky account as one possible account"))
assert len([c for c in marked["cites"] if c.startswith("M-a")]) == 2 and re.search(r" on \w+ \d{1,2}, 2026\.", marked["text"]), marked
assert "investigator confirmed this account" not in t, t
assert "The investigator recommends: Re-check the Bluesky account monthly." in t, t
assert rows["Bluesky"]["exhibit"] is None and {p["platform"]: p for p in rep["presence"]}["Bluesky"]["exhibit"] == 1

# A pattern in the kept items becomes a recommendation, cited to those items
saturdays = [{**hits[0], "id": 10 + i, "posted_at": d, "file": None} for i, d in
             enumerate(("2026-04-04", "2026-04-11", "2026-04-18", "2026-04-15"))]
conc = " ".join(s["text"] for s in compose(hs=saturdays)["sentences"] if s["section"] == "conclusion")
assert "3 of the 4 dated items were posted on Saturdays" in conc, conc

# Exhibit file names are the evidence bundle's, so the report and the bundle agree
made = bundle.make(case, Path(tempfile.mkdtemp()))
in_zip = {Path(n).name for n in zipfile.ZipFile(made["path"]).namelist() if n.startswith("exhibits/")}
names = {x["name"] for x in rep["exhibits"] if x["name"]}
assert names and names <= in_zip, (names, in_zip)

# Screening: protected traits, the date of birth, the injury and screenshots all stay out
rep = compose(screening=True)
t = " ".join(x["text"] for x in rep["sentences"] if "screening version" not in x["text"])  # that one names the categories
assert report.PROTECTED.search(t) is None, report.PROTECTED.search(t)
assert "2026-03-01" not in t and "1990-05-05" not in t and {e["id"] for e in rep["evidence"]} == {"E-1"}, rep["evidence"]
assert "Assigned March 20, 2026 by Fictional Mutual (adjuster: A. Adjuster)." in t and "Purpose on record" not in t, t
assert rep["header"]["subject_dob"] is None and rep["header"]["injury_date"] is None
assert all(x["screenshot"] is None for x in rep["accounts"]) and all(x["kind"] != "account screenshot" for x in rep["exhibits"])
assert all(s["cites"] for s in rep["sentences"])
page = report.to_html(case, rep)
assert "Screening version" in page and "1990-05-05" not in page and "account screenshot" not in page

# Public records are records, not accounts; screening leaves out political and health ones entirely
name = Seed("name", "Robert Vance")
for src, n in (("fec", 3), ("npi", 1), ("edgar", 1), ("courtlistener", 2)):
    case.add_run(src, name, "found", n, 1, "")
case.add_run("courtlistener", Seed("name", "Bob Vance"), "nothing found", 0, 0,
             "not run: CourtListener needs a free account token in HUNT_COURTLISTENER_TOKEN")
records = [("fec", "FEC contributions", "https://www.fec.gov/data/receipts/individual-contributions/?contributor_name=vance",
            {"fullname": "Robert Vance", "contributions": 3, "total_usd": 450, "first_date": "2024-02-01",
             "last_date": "2024-10-01", "recipients": ["Committee To Elect Example"], "occupation": "Engineer",
             "employer": "Example Health"}),
           ("npi", "NPI Registry", "https://npiregistry.cms.hhs.gov/provider-view/1234567890",
            {"fullname": "Robert Vance", "npi": "1234567890", "credential": "RN", "specialty": "Registered Nurse",
             "organization": "Example Health Clinic"}),
           ("edgar", "SEC EDGAR (filer)", "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001234567",
            {"fullname": "Robert Vance", "cik": 1234567, "filings": 2, "company": "Example Health Inc"}),
           ("courtlistener", "CourtListener (RECAP)", "https://www.courtlistener.com/docket/1/vance-v-example-health-plan/",
            {"case": "Vance v. Example Health Plan", "nature_of_suit": "ERISA", "court": "azd"}),
           ("courtlistener", "CourtListener (RECAP)", "https://www.courtlistener.com/docket/2/vance-v-example-builders/",
            {"case": "Vance v. Example Builders", "nature_of_suit": "Contract: Other", "court": "azd"})]
for src, site, url, attrs in records:
    case.add_finding(Finding(src, name, site, url, attrs))
rep = compose()
t, gaps = text(rep), " ".join(rep["couldnt_see"])
assert {r["source"] for r in rep["records"]} == {"fec", "npi", "edgar"}, rep["records"]  # dockets carry no name to match
assert "[Rec. 1]" in report.to_html(case, rep)  # record citations read as table rows
assert not {"FEC contributions", "NPI Registry"} & {p["platform"] for p in rep["presence"]}, rep["presence"]
assert "3 itemized contributions totalling $450" in t and "NPI 1234567890, RN, Registered Nurse" in t, t
assert "2 other records under the same name were judged unlikely" in t and "SEC filer CIK 1234567" in t, t
assert "Public records were limited to FEC itemized political contributions" in gaps, gaps
assert "Posts on FEC" not in gaps and "Posts on NPI" not in gaps and "1 item was reviewed and ruled" in gaps, gaps
assert "courtlistener was not available for this search." in gaps and "token" not in gaps, gaps  # never a lookup handed to her
assert not any("courtlistener" in x["text"] and "Bob Vance" in x["text"] for x in rep["sentences"]), rep["sentences"]
assert all(x["cites"] for x in rep["sentences"])
rep = compose(screening=True)
everything = " ".join([text(rep), *rep["couldnt_see"], str(rep["records"]), str(rep["presence"]), str(rep["exhibits"]),
                       str(rep["log"]), report.to_html(case, rep)])
for leak in ("FEC", "fec ", "itemized", "Committee To Elect", "NPI", "npi ", "Nurse", "Health Plan", "ERISA"):
    assert leak not in everything, leak
assert {r["source"] for r in rep["records"]} == {"edgar"} and "1 other record under the same name was judged" in text(rep)
assert "This screening version leaves out protected characteristics" in text(rep)  # its own words name them; it stays
assert report.PROTECTED.search(" ".join(x["text"] for x in rep["sentences"] if "screening version" not in x["text"])) is None
# Licences, business registries and FMCSA carriers are records too (hunt/sources), never accounts
case.add_run("licences", name, "found", 1, 1, "")
case.add_finding(Finding("licences", name, "Texas TDLR licence", "https://data.texas.gov/resource/7358-krk7.json?license_number=TX-1",
                         {"fullname": "Robert Vance", "licence": "Electrician", "licence_number": "TX-1", "expires": "2027-01-01",
                          "employer": "Example Health"}))
rep = compose()
lic = next(r for r in rep["records"] if r["source"] == "licences")
assert lic["summary"] == "Electrician, licence TX-1, expires 2027-01-01", lic
assert "Texas TDLR licence" not in {p["platform"] for p in rep["presence"]}, rep["presence"]
assert all(x["cites"] for x in rep["sentences"])
# Court open data and powerlifting results are records too; meets after the injury are named, never in screening
for src in ("courts", "activity"):
    case.add_run(src, name, "found", 1, 1, "")
case.add_finding(Finding("courts", name, "Ohio Court of Claims", "https://data.ohio.gov/example/2026-00001",
                         {"fullname": "Robert Vance", "roles": ["plaintiff"], "court": "Ohio Court of Claims",
                          "docket_number": "2026-00001", "case_type": "Personal injury", "filed": "2026-02-01", "employer": "Example Health"}))
case.add_finding(Finding("activity", name, "OpenPowerlifting", "https://www.openpowerlifting.org/u/robertvance",
                         {"fullname": "Robert Vance", "meet_count": 2, "first_date": "2025-06-01", "last_date": "2026-04-12",
                          "federations": ["USAPL"], "best_total_kg": 480.0, "location": "Arizona, USA", "birth_year": 1990,
                          "meets": [{"date": "2025-06-01", "meet": "Desert Open", "total_kg": 450.0},
                                    {"date": "2026-04-12", "meet": "Arizona State", "total_kg": 480.0}]}))
assert "activity" not in {r["source"] for r in compose()["records"]}  # race results are web mentions: Internet Mining only
report.set_report_kind(case, "mining")
rep = compose()
assert rep["kind"] == "mining" and rep["header"]["title"] == "Internet Mining Search"
assert next(x["title"] for x in rep["sections"] if x["id"] == "records") == "Mentions on the web and public records"
by = {r["source"]: r["summary"] for r in rep["records"]}
assert by["courts"] == "Personal injury, as plaintiff, Ohio Court of Claims, docket 2026-00001, filed 2026-02-01, employer Example Health", by
assert by["activity"] == ("2 powerlifting meets from 2025-06-01 to 2026-04-12, USAPL, best total 480 kg, home Arizona, USA, "
                          "1 meet after the date of injury: 2026-04-12, Arizona State, total 480 kg"), by
assert "court records published as open data" in text(rep) and "published powerlifting results" in text(rep)
report.set_report_kind(case, "social")
rep = compose(screening=True)
assert "courts" not in {r["source"] for r in rep["records"]}, rep["records"]  # a personal-injury case: protected
assert all("after the date of injury" not in r["summary"] for r in rep["records"]), rep["records"]
log_ids = {x["audit_log_id"] for x in compose()["log"] if x["audit_log_id"]}
assert log_ids and all(isinstance(i, int) for i in log_ids)  # matches audit-log.csv in the evidence bundle

# The case's life: re-checks, watching, legal hold and closing are reported, each cited to its log entry
case.audit("recheck", {"accounts": 1, "new_posts": 2, "changes": 1, "captured": 1})
case.audit("watch on", {"every_days": 3, "next": "2026-05-01"})
case.audit("watch off", {"why": "the case is closed"})
case.set_hold(True, "litigation expected")
case.close("Claim settled")
t = text(compose())
assert "looked at again 1 time" in t and "2 new posts, 1 change" in t and "watched every 3 days" in t, t
assert "Watching stopped on" in t and "The case was closed on" in t and "Claim settled." in t and "legal hold since" in t, t
case.reopen()
case.set_hold(False)
assert "The case was closed" not in text(compose()) and "legal hold since" not in text(compose())

# Exports: escaped HTML with images inlined, a running header and page numbers when printed
rep = compose()
page = report.to_html(case, rep)
assert "finishing a 10k &lt;race&gt;" in page and "<race>" not in page
assert page.count("data:image/png;base64,") == 2 and "data:image/jpeg;base64," in page  # logo + capture, kept photo
assert '@bottom-right{content:"Page " counter(page) " of " counter(pages)' in page and "File vance-claim" in page
assert "Appendix A: Exhibits" in page and "Appendix B: Search log" in page and "PI-000000" in page
assert "[Ex. 1" in page and "Log 1" in page, page[:2000]  # citations read as exhibits and log lines
assert "<h3>Bluesky</h3>" in page and "Page source" in page and "Z)</td>" in page  # platform heads; UTC in exhibits
assert "@bottom-right" not in report.to_html(case, rep, pdf=True)  # Chromium prints the PDF's own
data = report.to_json(case, rep)
assert all(m["ok"] for m in data["manifest"]) and any(m["exhibit_name"] for m in data["manifest"])
# A picture that may show a child goes into the export blurred, never as the original (K7, A5)
buf = io.BytesIO()
Image.radial_gradient("L").convert("RGB").save(buf, "JPEG")
_, kid = case._store(buf.getvalue(), "jpg")
kid_hit = {"id": 9, "post_id": 1, "category": "sport", "what": "a bike ride", "verdict": "likely", "status": "in report",
           "posted_at": "2026-04-12", "source": "Bluesky", "file": kid, "blur": True}
report.save_settings(pixelate_children=True)  # with "blur children's faces in reports" turned on (off by default)
page = report.to_html(case, compose(hs=[*hits, kid_hit]))
report.save_settings(pixelate_children=False)
assert base64.b64encode(buf.getvalue()).decode() not in page and "so the picture is blurred here" in page
assert page.count("data:image/jpeg;base64,") == 2  # the fake capture's original, and the blurred copy
(case.dir / img).write_bytes(b"swapped")
rep = compose()
assert rep["checks"]["tampered"] == [img], rep["checks"]
assert not next(m for m in report.to_json(case, rep)["manifest"] if m["file"] == img)["ok"]
assert "Changed since saved" in report.to_html(case, rep)

# A note on a reported item is printed with it, cited to the note; screening drops one in protected words
from hunt import notes  # noqa: E402
shown = next(h for h in hits if h["status"] in ("kept", "in report"))
case.db.executescript(notes.SCHEMA)  # this file's hits are fixtures, not rows notes.add could check against
for words in ("The backpack looks heavy; the trail is steep.", "She mentioned her disability in the caption."):
    case.db.execute("insert into notes values (null, '2026-04-02T10:00:00+00:00', 'hit', ?, ?, null)", (str(shown["id"]), words))
n1, n2 = notes.list_notes(case, "hit", str(shown["id"]))[-2:]
rep = compose()
said = [x for x in rep["sentences"] if x["cites"] in ([n1["cite"]], [n2["cite"]])]
assert len(said) == 2 and "The backpack looks heavy" in said[0]["text"], said
assert f"[Note {n1['id']}]" in report.to_html(case, rep) or f"Note {n1['id']}" in report.to_html(case, rep)
assert not any(n2["cite"] in x["cites"] for x in compose(screening=True)["sentences"])

# No "claim and evidence": setting posts against the restrictions is the client's interpretation, never the report's
assert not any(x["section"] == "claim" for x in compose()["sentences"] + compose(screening=True)["sentences"])
assert not report.forbidden(report.to_html(case, compose()))

one = compose(hs=[h for h in hits if h["status"] in ("kept", "in report")][:1])  # singular: "was", "Exhibit"
assert "1 post was kept for this report (Exhibit " in text(one), text(one)

# Where the subject lives changes nothing: no lawful-basis or Washington wording, nothing missing, nothing dropped
for where in ("GB", "US-WA"):
    case.set_details(subject_residence=where)
    rep, t = compose(), text(compose())
    assert rep["checks"]["missing"] == [] and "Lawful basis" not in t and "My Health My Data" not in t, t
    assert "E-2" in {e["id"] for e in rep["evidence"]} and "knee" in t and "Washington" not in t, t
case.set_details(subject_residence="")

# A post from a page that isn't the subject's: printed like any other once she keeps it, no note needed
posts.append({"id": 7, "source": "Bluesky", "account_url": "https://bsky.app/profile/a_friend", "url": "https://bsky.app/p/7",
              "posted_at": "2026-04-15T10:00:00+00:00", "origin": "captured", "media": [], "extra": {"not_subject": True}})
theirs = {"id": 7, "post_id": 7, "category": "sport", "what": "a group hike", "verdict": "likely", "status": "in report",
          "posted_at": "2026-04-15", "source": "Bluesky", "file": None}
rep = compose(hs=[*hits, theirs])
assert "E-7" in {e["id"] for e in rep["evidence"]} and not any("aren't the subject's" in x for x in rep["couldnt_see"]), rep["couldnt_see"]
posts.pop()

# Shown to a restricted audience: printed, saying who it was shown to; no approval step
posts[0]["extra"] = {"audience": "Friends"}
rep = compose()
assert "E-1" in {e["id"] for e in rep["evidence"]} and not any("restricted audience" in x for x in rep["couldnt_see"])
assert "It was shown to Friends, not the public." in text(rep) and "counsel" not in text(rep), text(rep)
posts[0]["extra"] = None

# People around the subject: as observed and cited, never a relationship label; a minor named as written;
# none in the screening version; "Not relevant" leaves them out
from hunt import graph  # noqa: E402
posts.append({"id": 2, "source": "Bluesky", "account_url": "https://bsky.app/profile/kestrel_vane88", "url": "https://bsky.app/p/2",
              "posted_at": "2026-04-20T10:00:00+00:00", "origin": "fetched", "media": [], "extra": None,
              "text": "Lake day with my brother Dan Okafor. Proud of my son Leo, 9 years old!"})
said = [x for x in compose()["sentences"] if x["section"] == "people"]
words = " ".join(x["text"] for x in said)
assert said[0]["text"].startswith("The possible accounts' own posts, bios and public records name 2 other people"), said
assert "Dan Okafor: a post of" in words and "my brother Dan Okafor" in words and "Brother" not in words, words
assert "Leo: a post of" in words and "name withheld" not in words, words
assert all(x["cites"] == [f"A-{bsky_id}"] for x in said[1:]), said  # the post isn't kept: cited to the account that posted it
dan = next(x for x in graph.associates(posts, build(case)["candidates"], case.seeds())["people"] if x["name"] == "Dan Okafor")
case.db.execute("insert or replace into meta values ('people_hidden', ?)", (json.dumps([dan["id"]]),))
assert "Dan Okafor" not in " ".join(x["text"] for x in compose()["sentences"])  # "Not relevant"
assert [x["text"] for x in compose(screening=True)["sentences"] if x["section"] == "people"] == \
    ["This screening version leaves out the people around the subject."]
posts.pop()

# A child's name prints as written; a picture where a child may be visible is blurred in the export while
# pixelate_children is on, and goes in as it is when it's off (the default since 2026-12-05). The evidence file is never altered.
posts.append({"id": 8, "source": "Bluesky", "account_url": "https://bsky.app/profile/kestrel_vane88", "url": "https://bsky.app/p/8",
              "posted_at": "2026-04-20T10:00:00+00:00", "origin": "fetched", "media": [], "extra": None,
              "text": "Park day with my son Leo"})
buf = io.BytesIO()
Image.new("RGB", (40, 30), (200, 30, 30)).save(buf, "PNG")
_, swing = case._store(buf.getvalue(), "png")
kid = {"id": 8, "post_id": 8, "category": "sport", "what": "a man pushing Leo on a swing", "caption": "Park day with my son Leo",
       "verdict": "likely", "status": "in report", "posted_at": "2026-04-20", "source": "Bluesky", "file": swing, "child_visible": True}
assert report.settings()["pixelate_children"] is False  # off by default
assert not next(x for x in compose(hs=[*hits, kid])["exhibits"] if x["id"] == "E-8")["blurred"]
report.save_settings(pixelate_children=True)
rep = compose(hs=[*hits, kid])
page = report.to_html(case, rep)
original = base64.b64encode(buf.getvalue()).decode()
assert "E-8" in {e["id"] for e in rep["evidence"]} and "Leo" in page and "[name withheld]" not in page
assert next(x for x in rep["exhibits"] if x["id"] == "E-8")["blurred"] and original not in page and "data:image/jpeg" in page
report.save_settings(pixelate_children=False)
rep = compose(hs=[*hits, kid])
assert not next(x for x in rep["exhibits"] if x["id"] == "E-8")["blurred"] and original in report.to_html(case, rep)
assert (case.dir / swing).read_bytes() == buf.getvalue()  # the original is never altered
try:
    report.save_settings(pixelate_children="no")
    raise AssertionError("pixelate_children takes true or false")
except ValueError:
    pass
posts.pop()

# A case known only by a username: no "the subject, the subject", the header names the case, and accounts she
# ruled out are cited to her decisions (they're in no table, so an account id couldn't be looked up)
handle = Case.create("example handle", "Test: a public organisation's handle", kind="diligence", tool="person")
seed = Seed("username", "examplehandle")
handle.add_seeds([seed])
for site, url in (("GitHub", "https://github.com/examplehandle"), ("Mastodon", "https://mastodon.example/@examplehandle")):
    handle.add_finding(Finding("maigret", seed, site, url, {}))
handle.decide("https://mastodon.example/@examplehandle", "not him")
rep2 = report.compose(handle, build(handle), [], [], handle.verify(), screening=False, labels={})
assert "the subject, the subject" not in text(rep2) and rep2["header"]["subject"] == "example handle", rep2["header"]
out = [x for x in rep2["sentences"] if "ruled out" in x["text"] and "other account" in x["text"]]
assert out and all(c.startswith("M-a") for c in out[0]["cites"]), out

# A background (employment) case gets the full report like any other (with the FCRA notice); the screening version is
# hers to ask for, and then relationship words, protected traits and co-parties' names don't print
bg = Case.create("Quill check", "Employer XYZ: pre-employment check, consent on file", kind="background", tool="person")
bseed, bname = Seed("username", "rquill_example"), Seed("name", "Rob Quill")
bg.add_seeds([bseed, bname])
mine, other = "https://bsky.app/profile/rquill_example", "https://staging.bsky.app/profile/rquill_example"
for url in (mine, other):
    bg.add_finding(Finding("maigret", bseed, "Bluesky", url, {"fullname": "Rob Quill"}))
bg.add_run("courts", bname, "found", 1, 1, "")
court = "https://data.ohio.gov/example/2025-00002"
bg.add_finding(Finding("courts", bname, "Ohio Court of Claims", court, {"fullname": "Rob Quill", "roles": ["plaintiff"],
                       "case": "Quill v. Dana Mercer", "court": "Ohio Court of Claims", "docket_number": "2025-00002"}))
rep = report.compose(bg, build(bg), [], [], bg.verify(), labels={})
assert rep["screening"] is False and len(rep["presence"]) == 2, rep["presence"]  # nothing confirmed, nothing held back
assert report.FCRA in [x["text"] for x in rep["sentences"] if x["section"] == "disclaimers"]
bg.decide(mine, "him")
bg.decide(court, "him")
recent = (__import__("datetime").date.today() - __import__("datetime").timedelta(days=30)).isoformat()  # inside six months
bposts = [{"id": i, "source": "Bluesky", "account_url": acct, "url": f"{acct}/post/{i}", "posted_at": f"{recent}T10:00:00+00:00",
           "origin": "fetched", "media": [], "extra": None, "text": t}
          for i, acct, t in ((1, mine, "Dinner with my wife Ines"), (2, mine, "Waiting on my mom's surgery"),
                             (3, mine, "Gym at six"), (4, other, "Trail run with friends"))]
bhits = [{"id": i, "post_id": i, "category": "sport", "what": what, "caption": cap, "verdict": "likely", "status": "in report",
          "posted_at": recent, "source": "Bluesky", "file": None}
         for i, what, cap in ((1, "two people at dinner", "Dinner with my wife Ines"), (2, "a hospital corridor", "Waiting on my mom's surgery"),
                              (3, "a gym selfie", "Gym at six"), (4, "a trail run", "Trail run with friends"))]
from hunt import notes  # noqa: E402
bg.db.execute("create table hits (id integer primary key)")  # the note's target; the hits themselves are passed in
bg.db.execute("insert into hits values (3)")
notes.add(bg, "his mom took this one", about="hit", ref=3)
rep = report.compose(bg, build(bg), bposts, bhits, bg.verify(), labels={})
assert [e["id"] for e in rep["evidence"]] == ["E-1", "E-2", "E-3", "E-4"] and "Ines" in report.to_html(bg, rep), rep["evidence"]
rep = report.compose(bg, build(bg), bposts, bhits, bg.verify(), screening=True, labels={})
page = report.to_html(bg, rep)
assert rep["screening"] and "E-3" in [e["id"] for e in rep["evidence"]], rep["evidence"]
assert not any(report.RELATION.search(x["text"]) for x in rep["sentences"] if "screening version" not in x["text"]), rep["sentences"]
for leak in ("Ines", "surgery", "Dana Mercer", "his mom"):
    assert leak not in page, leak
assert rep["records"][0]["summary"] == "Ohio Court of Claims, docket 2025-00002", rep["records"]
assert report.RELATION.search("with my bro") and not report.RELATION.search("Pittsburgh, PA and Boston, MA")

# Record sources are records, not accounts; the local zone is always a name ZoneInfo knows (Windows has no /etc/localtime)
assert {"parcels", "ucc", "discipline", "registries", "boards", "opencorporates", "athlinks", "ultrasignup", "usapl",
        "crossfit", "utr", "knot"} <= set(report.RECORDS)
real_path = report.os.path.realpath
report.os.path.realpath = lambda p: "C:\\Windows"
from zoneinfo import ZoneInfo  # noqa: E402
assert ZoneInfo(report._local_zone())
report.os.path.realpath = real_path

# The brief's pieces: wording check, her own sentence, key observations, child faces pixelated only in their boxes, the zip
assert [w["word"] for w in report.check_wording("This clearly proves fraud, 85% sure")] == ["clearly", "proves", "fraud", "85%"]
assert not report.check_wording("Hunt 0.1.0 found a person lifting a box")
case.db.execute("create table if not exists hits (id integer primary key)")
case.db.execute("insert or ignore into hits values (1)")
assert report.set_sentence(case, 1, "He is clearly lifting")["wording"][0]["word"] == "clearly"
rep = compose()
f1 = next(f for f in rep["findings"] if f["hit"] == 1)
assert f1["sentence"] == "He is clearly lifting" and f1["edited"] and any(w["word"] == "clearly" for w in rep["wording"])
assert rep["observations"] and rep["result"].startswith("2 posts worth noting are described below, from March 1, 2026") and rep["timeline"][0]["date"] <= "2026-03-01"
assert any(t["kind"] == "loss" for t in rep["timeline"]) and rep["no_account"], rep["no_account"]
report.set_sentence(case, 1, "")
assert compose()["findings"][0]["sentence"] != "He is clearly lifting"
pic = Image.new("RGB", (100, 100), "white")
for x in range(100):
    pic.putpixel((x, 10), (0, 0, 0))  # a line inside the face box and one outside
    pic.putpixel((x, 80), (0, 0, 0))
raw = io.BytesIO()
pic.save(raw, "PNG")
out, _ = report._hide_children(raw.getvalue(), [[0.0, 0.0, 1.0, 0.3]], False)
done = Image.open(io.BytesIO(out)).convert("L")
assert done.getpixel((50, 80)) < 60 and done.getpixel((50, 10)) > 60  # outside untouched, inside smeared
made = bundle.download(case, Path(tempfile.mkdtemp()), b"%PDF-1.4 fake", compose())
names = zipfile.ZipFile(made["path"]).namelist()
assert names[0] == "Report.pdf" and any(n.startswith("Media/bluesky_kestrel_vane88/") for n in names), names
assert {"README.txt", "manifest.csv", "SHA256SUMS", "search-log.csv", "audit-log.csv"} <= set(names)
assert any(n.startswith("Exhibits/01_") for n in names) and made["files"] == len([n for n in names if n.startswith("Media/")])

# Identity in the investigator's terms: search's ties per account, strongest first, against-ties said, namesake noise left out
snap = build(case)
bs = next(c for c in snap["candidates"] if "bsky" in c["url"])
bs["ties"] = [{"kind": "name", "for": True, "strong": False, "text": "Shows the name searched for, as every namesake does", "to": None, "url": bs["url"]},
              {"kind": "relative", "for": True, "strong": True, "text": "Friends include their mother and brother", "to": None, "url": bs["url"]},
              {"kind": "birthday", "for": True, "strong": True, "text": "Birthday posts on May 5, their date of birth", "to": None, "url": bs["url"]},
              {"kind": "place", "for": False, "strong": False, "text": "Lists a city they never lived in", "to": None, "url": bs["url"]}]
rep = report.compose(case, snap, posts, hits, case.verify(), labels=labels)
t = next(x for x in rep["ties"] if x["url"] == bs["url"])
assert [x["text"] for x in t["for"]] == ["Friends include their mother and brother", "Birthday posts on May 5, their date of birth"], t
assert [x["text"] for x in t["against"]] == ["Lists a city they never lived in"]
said = [x["text"] for x in rep["sentences"] if x["section"] == "identity"]
assert any("is one possible account: Friends include their mother and brother; Birthday posts on May 5" in x for x in said), said
assert "Against it: Lists a city they never lived in." in said and not any("every namesake" in x for x in said)
page = report.to_html(case, rep)
assert "<b>Friends include their mother and brother</b>" in page and "Against: Lists a city" in page
other = next(x for x in rep["ties"] if x["url"] != bs["url"])
# search now sends ties for every candidate; today's reasons are the fallback only for one that has none
assert isinstance(other["fallback"], list) and not ((other["for"] or other["against"]) and other["fallback"]), other

# Group posts go only in the Internet Mining report; private accounts are theirs and private; her template's words
gpost = {"id": 9, "source": "Facebook", "account_url": "https://www.facebook.com/groups/desertrunners", "origin": "captured",
         "url": "https://www.facebook.com/groups/desertrunners/posts/1", "posted_at": "2026-04-20T10:00:00+00:00", "media": []}
ghit = {**hits[0], "id": 9, "post_id": 9, "what": "a group post naming them as a finisher", "source": "Facebook", "file": None}
social = report.compose(case, build(case), posts + [gpost], hits + [ghit], case.verify(), labels=labels)
assert "E-9" not in {e["id"] for e in social["evidence"]}
report.set_keep_account(case, gpost["account_url"], True, "all")  # kept whole: its group posts still stay out of the social report
social = report.compose(case, build(case), posts + [gpost], hits, case.verify(), labels=labels)
assert not any(f["id"] == "E-p9" for f in social["findings"]), [f["id"] for f in social["findings"]]
report.set_report_kind(case, "mining")
assert any(f["id"] == "E-p9" for f in report.compose(case, build(case), posts + [gpost], hits, case.verify(), labels=labels)["findings"])
report.set_keep_account(case, gpost["account_url"], False)
mined = report.compose(case, build(case), posts + [gpost], hits + [ghit], case.verify(), labels=labels)
assert "E-9" in {e["id"] for e in mined["evidence"]}
report.set_report_kind(case, "social")
try:
    report.set_report_kind(case, "other")
    raise AssertionError("took an unknown kind")
except ValueError:
    pass
snap = build(case)
for c_ in snap["candidates"]:
    c_["attrs"]["is_private"] = True
rep = report.compose(case, snap, [], [], case.verify(), labels=labels)
assert rep["private"] and all(p_["how"] for p_ in rep["private"]), rep["private"]
assert rep["result"].startswith("On every possible account found (2 accounts), no visible content is available, which may be due to privacy settings"), rep["result"]
assert any(x["text"].endswith("No visible content is available, which may be due to privacy settings.") for x in rep["sentences"] if x["section"] == "identity")
report.save_template("social", {"title": "Social Media Canvass", "sections": {"summary": "Summary of Findings"},
                                "synopsis": "Per the request of {client}, a social media canvass was conducted on {claimant}."})
rep = compose()
assert rep["header"]["title"] == "Social Media Canvass" and rep["sections"][0]["title"] == "Summary of Findings"
assert rep["sentences"][0]["text"] == "Per the request of Fictional Mutual, a social media canvass was conducted on Robert Vance.", rep["sentences"][0]
assert "Summary of Findings" in report.to_html(case, rep)
for bad in ({"colour": "red"}, {"sections": {"nope": "x"}}):
    try:
        report.save_template("social", bad)
        raise AssertionError(f"took {bad}")
    except ValueError:
        pass
(report.templates_dir() / "social.json").unlink()

# the investigator's rules (AGENTS.md "What Hunt may say"): describe only, never definitive, full dates, her window, no stories
assert report.forbidden("The claimant is able to lift; this contradicts the claim and violates restrictions") == \
    ["is able to", "contradicts", "violates"]
assert report.forbidden("This is the claimant's account, confirmed and verified") == ["the claimant's account", "confirmed", "verified"]
assert not report.forbidden("A video on Instagram, posted May 10, 2026, shows a person lifting a box into a van.")
# what a video is about is the client's call: never said for them (an export said "the subject speaking about the injury")
assert report.forbidden("5 videos show the subject speaking about the injury or the claim") and \
    report.forbidden("5 videos show a man speaking about the injury") == ["speaking about the injury"]
assert report.forbidden("he talks about his accident; she is discussing the claim") == ["talks about his accident", "discussing the claim"]
assert not report.forbidden("In a video posted March 3, 2026, a man says “my back hurts after work.”")
assert report.describe({"media_kind": "video", "source": "Instagram", "posted_at": "2026-05-10T15:00:00+00:00",
                        "what": "A person lifting a box into a van"}, caption="Moving day", handle="example_user") == \
    "On May 10, 2026, the Instagram account @example_user (one possible account) posted a video with the caption 'Moving day'. The video shows a person lifting a box into a van."
assert report.describe({"media_kind": "video", "source": "TikTok", "posted_at": "2026-02-03T15:00:00+00:00",
                        "what": "Said in the video: “my back has been killing me since the fall”"}, person="the claimant",
                       caption="storytime pt 2") == ("On February 3, 2026, one possible TikTok account posted a video with the caption "
                                                     "'storytime pt 2'. In the video the claimant states, 'my back has been killing me since the fall'.")
assert report._long("2026-03-03") == "March 3, 2026"
wposts = [{"id": 31, "source": "Instagram", "account_url": "https://instagram.com/kestrel_vane88", "url": "https://instagram.com/stories/kestrel_vane88/1",
           "posted_at": "2026-04-01T10:00:00+00:00", "media": []},
          {"id": 32, "source": "Instagram", "account_url": "https://instagram.com/kestrel_vane88",
           "url": "https://instagram.com/stories/highlights/2", "posted_at": "2026-04-02T10:00:00+00:00", "media": []},
          {"id": 33, "source": "Bluesky", "account_url": "https://bsky.app/profile/kestrel_vane88", "url": "https://bsky.app/p/33",
           "posted_at": "2025-12-01T10:00:00+00:00", "media": []},
          {"id": 34, "source": "Bluesky", "account_url": "https://bsky.app/profile/kestrel_vane88", "url": "https://bsky.app/p/34",
           "posted_at": "2026-04-05T10:00:00+00:00", "text": "Back at it", "media": [],
           "visible_comments": [{"author": "amy", "text": "Happy birthday!!"}, {"author": "dan", "text": "Saw you carry that couch up the stairs"}]}]
whits = [{"id": 30 + i, "post_id": 30 + i, "category": cat, "what": what, "verdict": "likely", "status": "kept",
          "posted_at": p_["posted_at"], "source": p_["source"], "file": None, "media_kind": "image"}
         for i, (p_, cat, what) in enumerate(zip(wposts, ["sport", "sport", "sport", "clear_face"],
                                                  ["a gym", "a person on a jet ski", "a ski slope", "a face, smiling"]), 1)]
rep = report.compose(case, build(case), posts + wposts, hits + whits, case.verify(), labels=labels)
ids = {e["id"] for e in rep["evidence"]}
assert "E-31" not in ids and "E-32" in ids and "E-33" not in ids and "E-34" in ids, ids  # story out, highlight in, before loss out
assert [f["hit"] for f in rep["faces"]] == [34] and 34 not in [f["hit"] for f in rep["findings"] if not f["face"]]
x34 = next(x for x in rep["exhibits"] if x["id"] == "E-34")
assert x34["username"] == "kestrel_vane88" and x34["caption"] == "Back at it" and x34["comments"] == ["@dan: Saw you carry that couch up the stairs"]
# collect's own pick of comments and its username win when it stored them
case.db.executescript("create table if not exists comments (id integer primary key, post_id int, author text, handle text, "
                      "account_url text, text text, posted_at text, reply_to text, likes int, url text, evidence text, seen_at text)")
case.db.execute("insert into comments (post_id, handle, text, posted_at) values (34, 'kestrel_vane88', 'Back still sore, gym anyway', '2026-04-05')")
wposts[3]["extra"] = {"handle": "kv88", "comments_read": {"total": 13, "kept": 1}, "date_how": "decoded from the post's ID"}
rep = report.compose(case, build(case), posts + wposts, hits + whits, case.verify(), labels=labels)
x34 = next(x for x in rep["exhibits"] if x["id"] == "E-34")
assert x34["username"] == "kv88" and x34["comments"] == ["@kestrel_vane88, April 5, 2026: Back still sore, gym anyway", "12 other comments not shown"], x34
assert x34["date_how"] == "decoded from the post's ID" and "How the date was found" in report.to_html(case, rep)
page = report.to_html(case, rep)
assert "Pictures where a face is clearly visible" in page and "April 5, 2026" in page and "one possible account" in page
assert not report.forbidden(page), report.forbidden(page)
bsky_prof = next(p_ for p_ in rep["profiles"] if p_["platform"] == "Bluesky")
assert bsky_prof["last_updated"] and [x["exhibit"] for x in bsky_prof["posts"]] == sorted(x["exhibit"] for x in bsky_prof["posts"]), bsky_prof
assert rep["videos"]["preserve"] is False and rep["videos"]["line"] is None
vh = [{**hits[0], "id": 50 + i, "media_id": 50 + i, "media_kind": "video", "status": "kept", "file": None} for i in range(6)]
assert report.compose(case, build(case), posts, hits + vh, case.verify(), labels=labels)["videos"]["line"] == "6 videos may be worth preserving."
vh[0]["category"] = vh[1]["category"] = "about_case"  # her recommendation, in her synopsis: what the videos show, nothing more
rv = report.compose(case, build(case), posts, hits + vh, case.verify(), labels=labels)
assert rv["videos"]["recommend"] == ("Additionally, 6 videos were located that show a person speaking "
                                     "and physical activity. It is recommended that these videos be preserved."), rv["videos"]
assert rv["videos"]["recommend"] in report.to_html(case, rv, layout="investigator") and not report.forbidden(rv["videos"]["recommend"])
report.set_preserve_videos(case, True)
assert "These videos have been preserved and are included with this report." in \
    report.compose(case, build(case), posts, hits + vh, case.verify(), labels=labels)["videos"]["recommend"]
assert report.compose(case, build(case), posts, hits, case.verify(), labels=labels)["videos"]["preserve"] is True
report.set_preserve_videos(case, False)
from hunt import collect as _collect  # noqa: E402  one window everywhere: the report, the Reel and paid collection share collect.window_start
assert report.default_keep_from(case) == _collect.window_start(case.details()["injury_date"])
assert report._window_start(None) == _collect.window_start(None)

# Internet Mining: circle's tied web mentions, described only, never a yearless date; speech quoted with its second
import types, sys as _sys  # noqa: E401,E402
fake = types.ModuleType("hunt.detective")
fake.load_mentions = lambda c: {"mentions": [
    {"category": "results", "where": "athlinks.com", "date": "2026-04-12", "text": "Robert Vance, 42, Tucson AZ, 10K, 52:10",
     "url": "https://athlinks.com/r/1", "ties": [{"kind": "city", "value": "Tucson"}], "keep": True,
     "read": {"status": "read"}, "quote": "Robert Vance, 42, Tucson AZ, 10K, 52:10", "tie_quote": "Hometown: Tucson"},
    {"category": "group", "where": "facebook.com", "date": None, "text": "Congrats to Robert Vance", "url": "https://facebook.com/groups/x/1",
     "ties": [], "keep": True, "read": {"status": "failed", "why": "a sign-in wall"}},
    {"category": "news", "where": "news.example", "date": "2026-05-01", "text": "Robert Vance wins", "url": "https://news.example/1",
     "ties": [], "keep": None}]}
real_det, _sys.modules["hunt.detective"] = _sys.modules.get("hunt.detective"), fake
__import__("hunt").detective = fake
report.set_report_kind(case, "mining")
rep_m = compose()
assert [m["url"] for m in rep_m["mentions"]] == ["https://athlinks.com/r/1", "https://facebook.com/groups/x/1", "https://news.example/1"], rep_m["mentions"]
assert rep_m["mentions"][0]["text"] == ("A page on athlinks.com dated April 12, 2026 names Robert Vance alongside Tucson: "
                                       "'Robert Vance, 42, Tucson AZ, 10K, 52:10'. The page also reads: 'Hometown: Tucson'.")
assert rep_m["mentions"][1]["text"].endswith("(search excerpt; the page could not be opened)") and " dated " not in rep_m["mentions"][1]["text"]
assert not report.forbidden(report.to_html(case, rep_m))  # tied mentions are in unless she skipped one
# the circle's leads join them: a post by someone else naming them (OTHER RESULTS), a dated side-job page (SEARCH ENGINE)
(case.dir / "circle.json").write_text(json.dumps({
    "by_others": [{"url": "https://www.instagram.com/p/OTHER1/", "posted_at": "2026-06-01T10:00:00", "text": "Race day with Robert",
                   "posted_by": "sister_v", "why": "names Robert Vance"}],
    "side_jobs": [{"what": "Thumbtack", "url": "https://thumbtack.com/rv", "date": "2026-07-02", "quote": "Robert V. handyman, Tucson",
                   "source": "web search"}]}))
rep_c = compose()
other = next(m for m in rep_c["mentions"] if m["url"] == "https://www.instagram.com/p/OTHER1/")
assert other["text"] == "A post on Instagram (@sister_v) dated June 1, 2026 names Robert Vance, with the caption 'Race day with Robert'.", other
assert report._mention_group(other) == "OTHER RESULTS" and report._mention_kind(other) == "SOCIAL NETWORKING"
side = next(m for m in rep_c["mentions"] if m["url"] == "https://thumbtack.com/rv")
assert report._mention_group(side) == "SEARCH ENGINE RESULTS" and side["exhibit"], side
assert all(next(x for x in rep_c["exhibits"] if x["id"] == m["id"]) for m in rep_c["mentions"])  # each gets a screenshot slot
# her records paragraphs: what the records map searched, by county; "no records" only where a search ran
case.db.execute("insert or replace into meta values ('records_searched', ?)", (json.dumps([
    {"state": "FL", "county": "Marion", "type": "official_records", "name": "Marion County Clerk official records",
     "results": {"rows": [{"doc_type": "JUDGMENT", "date": "2025-03-04"}, {"doc_type": "LIEN", "date": "11/02/2024 10:31:00 AM"}]}},
    {"state": "FL", "county": "Marion", "type": "property", "name": "Marion County Property Appraiser", "results": {"rows": []}},
    {"state": "FL", "county": "", "type": "sex_offender", "name": "FDLE sexual offender search", "results": {"needs_human": "x"}}]),))
page_r = __import__("html").unescape(report.to_html(case, compose(), layout="investigator"))
assert ("A search of Marion County Clerk official records (Marion County, FL) returned 2 records under the subject's name: "
        "JUDGMENT recorded March 4, 2025; LIEN recorded November 2, 2024.") in page_r, page_r[page_r.find("LIENS"):][:600]
assert "A search of Marion County Property Appraiser (Marion County, FL) found no records for the subject." in page_r
assert "FDLE sexual offender search (FL) was not available for this search." in page_r and "human check" not in page_r
assert "No search of voter registration was run for this report." in page_r and "No search of driver's license information" in page_r
case.db.execute("delete from meta where key = 'records_searched'")
(case.dir / "circle.json").unlink()
report.set_report_kind(case, "social")
assert compose()["mentions"] == []  # the social media report leaves them out
if real_det:
    _sys.modules["hunt.detective"] = real_det
    __import__("hunt").detective = real_det
assert report.describe({"media_kind": "video", "source": "TikTok", "posted_at": "2026-02-03", "t0": 42,
                        "what": "Said in the video: “it still hurts to bend”"}).endswith("states, 'it still hurts to bend' (at 0:42).")
# a carousel says how many items and of what, from the post's own media (Instagram's dots)
assert report.describe({"media_kind": "image", "source": "Instagram", "posted_at": "2026-11-15", "what": "two people at a concert"},
                       caption="Favorite place", items=["image"] * 6) == (
    "On November 15, 2026, one possible Instagram account posted 6 photos with the caption 'Favorite place'. "
    "The photo in the post shows two people at a concert.")
assert "posted 4 items (3 photos and 1 video)" in report.describe({"media_kind": "video", "source": "Instagram"},
                                                                       items=["image", "image", "video", "image"])
assert report.describe({"media_kind": "image", "source": "TikTok", "posted_at": "2026-02-03",
                        "what": "Picked by the picture search for “gym”, not yet described"}) == \
    "On February 3, 2026, one possible TikTok account posted a photo. What the photo shows has not been described yet."
assert report.forbidden("On May 10, 2026, the subject posted a video") == ["the subject posted"]  # never that the account is theirs

# Her own layout : her sections in her order, her sentences, her closing
report.save_settings(phone="(555) 010-0100", fax="(555) 010-0101", website="example-investigations.test", office="Tampa",
                     closing="Closed, pending further instructions.")
report.set_report_kind(case, "mining")
rep = report.compose(case, build(case), posts, hits, case.verify(), labels=labels)
page = report.to_html(case, rep, layout="investigator")
order = ["FINAL REPORT", "SUBJECT INFORMATION", "INSTRUCTIONS / OBJECTIVE", "SYNOPSIS", "REPORT FINDINGS", "SOCIAL MEDIA RESULTS",
         "Appendix A: Exhibits", "Appendix B: How the search was done"]
at = [page.find(x) for x in order]
assert all(i > 0 for i in at) and at == sorted(at), dict(zip(order, at))
full = ["FINAL REPORT", "SUBJECT INFORMATION", "INSTRUCTIONS / OBJECTIVE", "SYNOPSIS", "PROFILE", "COUNTY COURT", "FEDERAL COURT RECORDS",
        "LIENS AND JUDGMENTS", "NATIONAL SEX OFFENDER REGISTRY", "PROPERTY RECORDS", "DRIVER'S LICENSE INFORMATION",
        "VEHICLE REGISTRATION RECORDS", "PROFESSIONAL LICENSING", "UNIFORM COMMERCIAL CODE FILINGS",
        "US CORPORATE/BUSINESS AFFILIATIONS", "VOTER REGISTRATION", "REPORT FINDINGS", "SOCIAL MEDIA RESULTS"]
hp = __import__("html").unescape(page)
at = [hp.find(x) for x in full]
assert all(i > 0 for i in at) and at == sorted(at), dict(zip(full, at))  # her whole order (lena-answers "Her real report")
assert "Example Investigations received authorization to conduct a Background Check and Internet Mining Search on Robert Vance." in page
assert "During the course of the Internet Mining Search, Example Investigations conducted searches of multiple social media sites" in page
assert "one possible account was discovered for the subject" in page and "<td class=k>Website:</td><td class=name>Bluesky</td>" in page
assert "FEDERAL COURT RECORDS" in page and "PROFESSIONAL LICENSING" in page and "No search of liens and judgments was run for this report." in page
assert "CASE STATUS" in page and "<b>*Disclaimer:</b>" in page and "Client File #:</td><td>CLM-123" in page and "please feel free to contact our Tampa offices at (555) 010-0100." in page
assert not report.forbidden(page), report.forbidden(page)
# a kept post filed under an account the table doesn't list (Instagram's display-name URL) is still shown, never a numbered gap
listed = {report.norm_url(p_["url"]) for p_ in rep["presence"] if p_.get("id")}
stray = next(f for f in rep["findings"] if f["id"] in {x_["id"] for x_ in rep["exhibits"]} and report.norm_url(f.get("account") or "") in listed)
moved = {**rep, "findings": [{**f, "account": "https://www.instagram.com/Someone Else/"} if f is stray else f for f in rep["findings"]]}
before = page.count("<div class=entry>")
page_s = report.to_html(case, moved, layout="investigator")
assert page_s.count("<div class=entry>") == before + 1 and "https://www.instagram.com/Someone Else/" in __import__("html").unescape(page_s)
report.set_report_kind(case, "social")
social = report.to_html(case, report.compose(case, build(case), posts, hits, case.verify(), labels=labels), layout="investigator")
assert "FEDERAL COURT RECORDS" not in social and "META SEARCH" not in social and "Social Media Investigation on Robert Vance" in social
report.save_settings(phone="", fax="", website="", office="", closing="")
import pypdfium2 as pdfium  # noqa: E402  her first page has no footer band: page 1 comes from a second print


def _pdf(sizes):
    d, buf = pdfium.PdfDocument.new(), io.BytesIO()
    for w in sizes:
        d.new_page(w, 792)
    d.save(buf)
    return buf.getvalue()
swapped = pdfium.PdfDocument(report._swap_first(_pdf([612, 612, 612]), _pdf([600])))
assert [round(swapped[i].get_size()[0]) for i in range(len(swapped))] == [600, 612, 612]

# Their own words about the accident (footage's about_case): every line word for word, its time, a translation marked
h_ac = {"media_kind": "video", "source": "TikTok", "posted_at": "2026-02-03", "category": "about_case", "said": None, "lang": "es",
        "what": "Said in the video: “me duele la espalda”", "t0": 12,
        "quotes": [{"t": 12, "text": "me duele la espalda desde el accidente", "translation": "my back has hurt since the accident"},
                   {"t": 75.4, "text": "el abogado dice que espere"}]}
said_ = report.describe(h_ac, caption="parte 2")
assert ("In the video the subject states, 'me duele la espalda desde el accidente' (at 0:12). (English translation from es: "
        "'my back has hurt since the accident')") in said_ and "At 1:15 the subject states, 'el abogado dice que espere'." in said_, said_
assert report.describe({**h_ac, "said": "me duele la espalda desde el accidente, de verdad", "said_at": 11}).count("states") == 2

# A "scan these links" case: no people search, no date of birth or loss; the links she gave are its accounts
lk = Case.create("Links only", "fictional: accounts given by link", kind="insurance", tool="links")
lk.add_seeds([Seed("url", "https://www.tiktok.com/@example_fictional"), Seed("url", "https://www.instagram.com/example_fictional/")])
lpost = [{"id": 1, "source": "TikTok", "account_url": "https://www.tiktok.com/@example_fictional", "origin": "fetched",
          "url": "https://www.tiktok.com/@example_fictional/video/1", "posted_at": "2026-04-11T15:00:00+00:00", "media": [], "extra": None}]
lhit = [{"id": 1, "post_id": 1, "category": "sport", "what": "a person on a bike", "verdict": "likely", "status": "kept",
         "posted_at": "2026-04-11T15:00:00+00:00", "timing": None, "days_after": None, "source": "TikTok", "file": None}]
for lp, lh in (([], []), (lpost, lhit)):
    rep = report.compose(lk, build(lk), lp, lh, lk.verify(), labels={})
    assert [(p["platform"], p["status"]) for p in rep["presence"]] == [("TikTok", "given by the client"), ("Instagram", "given by the client")]
    assert "2 accounts given by the client" in rep["result"] or rep["findings"], rep["result"]
    assert not rep["no_account"] and "Date of loss" not in [t["what"] for t in rep["timeline"]]
    page = report.to_html(lk, rep, pdf=True)
    names = zipfile.ZipFile(bundle.download(lk, Path(tempfile.mkdtemp()), b"%PDF stub", rep)["path"]).namelist()
    assert "TikTok" in page and names[0] == "Report.pdf" and "SHA256SUMS" in names

if os.environ.get("HUNT_TEST_PDF"):  # needs Chromium: uv run playwright install chromium
    assert asyncio.run(report.to_pdf(report.to_html(case, rep, pdf=True), rep)).startswith(b"%PDF")

print("ok")

# every clue type the search, circle and detective write has plain words: no raw type ("ai_link") reaches a report
for t_ in ("link", "ai_link", "identifier", "circle", "web", "employer", "photo", "face", "username"):
    assert t_ in report.CLUE_WORDS and "ai" not in report.CLUE_WORDS[t_].lower().split(), t_
assert report.forbidden("Capable of lifting while injured; suspicious activity while claiming benefits") == \
    ["Capable of", "while injured", "suspicious", "while claiming"]
assert report._caption("Biggest project. Designed the mats, shot/edited the video,...\nBiggest project. Designed the mats, shot/edited the video, designed the box.") == \
    "Biggest project. Designed the mats, shot/edited the video, designed the box."
assert report._caption("Day in my life\n#videographer") == "Day in my life\n#videographer"  # two real lines stay
# one exhibit per picture: two kept moments on the same photo (same post, file, frame and date) print once (demo case, 2026-12-04)
twice = [hits[0], {**hits[0], "id": 99, "what": "the same photo, a second reading"}]
assert [x["id"] for x in compose(hs=twice)["exhibits"] if x["id"].startswith("E-")] == ["E-1"]
# The accounts summary (her layout): each chosen account by handle, "one possible account" and the date it was found; its
# Appendix B is why each was considered, not the whole search log
summ = report.compose(case, build(case), posts, hits, case.verify(), labels=labels, accounts_only=True)
assert summ["accounts_only"] and not summ["findings"] and all(p_.get("found") for p_ in summ["presence"] if p_.get("status") == "possible account"), summ["presence"]
page_a = __import__("html").unescape(report.to_html(case, summ, layout="investigator"))
assert re.search(r"@kestrel_vane88: one possible account, found [A-Z][a-z]+ \d{1,2}, \d{4}\.", page_a), page_a[page_a.find("SOCIAL MEDIA"):][:800]
assert "Why each possible account was considered" in page_a and "What was reviewed, by day" not in page_a and not report.forbidden(page_a)
assert "What was reviewed, by day" in report.to_html(case, rep, layout="investigator")  # the full report keeps it
assert "@dorian" not in report.to_html(case, {**summ, "presence": [{**summ["presence"][0], "username": "dorian.vell@example.com"}]},
                                       layout="investigator").replace("@example", "")  # an email is never written as "@email"


# --- The court-rules walk: her two demo reports, a Hunt search and a quick scan,
# printed as she gets them and checked against every rule at once, so a merge that breaks one fails here.
from hunt import demo as _demo  # noqa: E402
from hunt.app import confirm_url as _confirm  # noqa: E402

MONTH_ = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
OWN_ = re.compile(r"\b(?:their|his|her|the subject's|the claimant's) (?:account|profile)s?\b|\bbelongs? to (?:the )?(?:subject|claimant)\b"
                  r"|\bthe confirmed @|\bis the same person\b|\bthe subject holds\b", re.I)


def walk(page: str, what: str, exhibits: bool = True) -> None:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<style.*?</style>|<img[^>]*>", " ", page))).replace("&#x27;", "'")
    assert not report.forbidden(text), (what, report.forbidden(text))
    assert not report.machine_words(text), (what, "reads as automated", report.machine_words(text)[:5])
    assert not OWN_.search(text), (what, OWN_.search(text)[0])
    no_year = [m[0] for m in re.finditer(rf"\b{MONTH_} \d{{1,2}}\b(?!,? \d{{4}})", text)]
    assert not no_year, (what, "a date without its year", no_year[:3])
    assert not re.search(r"\b\d+ (?:minutes?|hours?|days?|weeks?) ago\b", text), (what, "a relative date")
    assert not re.search(r"(?i)\bprivate\b", text), (what, "says private", re.search(r"(?i).{80}\bprivate\b.{40}", text))  # Lena
    assert not re.search(r"(?i)\b(?:subject|claimant|he|she|they) (?:lives|resides|currently lives|is from|are from)\b|\blocked as theirs\b", text), (what, "says where they live")
    stray = re.search(r"(?i)not yet described|has not been described yet|picked by the picture search", text)
    assert not stray, (what, "an undescribed line where every moment is described", stray and stray[0])
    heads = re.findall(r"Exhibit (\d+) ·", text)  # her exhibit lines, in page order: 1, 2, 3 …
    assert (heads or not exhibits) and [int(n) for n in heads] == list(range(1, len(heads) + 1)), (what, "exhibits out of order", heads)
    paras = [p.strip() for p in re.findall(r"(?s)<p[^>]*>(.*?)</p>", page) if len(p.strip()) > 60]
    dup = {p for p in paras if paras.count(p) > 1 and not p.startswith("<")}
    assert not dup, (what, "a paragraph printed twice", list(dup)[:1])
    for empty in re.findall(r"<h2>([^<]+)</h2>\s*(?=<h2>|<table class=find|$)", page):
        raise AssertionError((what, "an empty section", empty))


_d = _demo.build()
_area = {"place": "Orlando, Florida", "checked_at": "2026-12-05T12:00:00Z", "signals": [
    {"kind": "place tag", "what": "a check-in posted March 3, 2026", "url": "https://bsky.example/post/1", "date": "2026-03-03"},
    {"kind": "education", "what": "a school listed on a Facebook profile", "url": "https://facebook.example/dv", "date": None},
    {"kind": "record", "what": "a property record dated June 1, 2024.", "url": "https://records.example/p/1", "date": "2024-06-01"},
    {"kind": "relative", "what": "no address given"}]}
assert report.area_sentence(_area) == ("A school listed on a Facebook profile places one possible account in Orlando, Florida "
    "(https://facebook.example/dv). A property record dated June 1, 2024 places one possible account in Orlando, Florida "
    "(https://records.example/p/1). A check-in posted March 3, 2026 places one possible account in Orlando, Florida "
    "(https://bsky.example/post/1)."), report.area_sentence(_area)
assert report.area_sentence({"place": "Orlando, Orange County", "signals": [{"kind": "profile", "what": "the chosen Instagram account lists the location",
                                                                            "url": "https://instagram.example/dv/"}]}) == \
    "The chosen Instagram account lists the location Orlando, Orange County (https://instagram.example/dv/)."
assert report.area_sentence({}) is None and report.area_sentence({"place": "Orlando, Florida", "signals": [{"what": "x"}]}) is None
_d.db.execute("insert or replace into meta values ('possible_area', ?)", (__import__("json").dumps(_area),))
_d.db.commit()
# every kind of link a search makes, as her report says it: described, with the exact link and the date with its year
_bs = _d.rows("select id, attrs from findings where url like '%bsky.example%'")[0]
_attrs = __import__("json").loads(_bs["attrs"] or "{}")
_attrs["clues"] = (_attrs.get("clues") or []) + [
    {"type": "photo", "weight": 4, "url": "https://instagram.example/dorianvell/", "quote": "Same profile photo as https://instagram.example/dorianvell/, found by a photo hash"},
    {"type": "face", "weight": 4, "url": "https://bsky.example/post/7", "quote": "a face like the reference pictures", "date": "2026-04-18T09:40:00Z"},
    {"type": "record_address", "weight": 4, "url": "https://records.example/lic/1", "quote": "DEMO licence board lists 4410 E Example St; the account names the same street"},
    {"type": "record_employer", "weight": 3, "url": "https://records.example/lic/1", "quote": "DEMO licence board lists Vell Moving; the account names it too"},
    {"type": "record_town", "weight": 1, "url": "https://records.example/lic/1", "quote": "DEMO licence board lists Tampa, FL; the account names the same town"},
    {"kind": "circle", "type": "circle", "weight": 1.5, "url": "https://facebook.example/luis/posts/1",
     "quote": "Dana Mercer commented on 2 of Luis Mercer's (spouse) Facebook posts; one, posted 2025-01-01, reads 'Proud of you'"},
    {"kind": "circle", "type": "circle", "weight": 3, "url": "https://bsky.example/profile/dorianvell/follows", "quote": "Its friends or followers include Luis Mercer (spouse)"},
    {"type": "circle", "weight": 1, "url": "https://bsky.example/post/9", "quote": "moving day with @dorianvell", "date": "2026-02-01"},
    {"type": "photo", "weight": -2, "url": "https://x.example/other", "quote": "against: not printed"}]
_d.db.execute("update findings set attrs = ? where id = ?", (__import__("json").dumps(_attrs), _bs["id"]))
_d.db.commit()
_clue_page = re.sub(r"\s+", " ", report.to_html(_d, _demo.compose(_d), pdf=True, layout="investigator")).replace("&#x27;", "'")
for _want in ("The same photograph appears as the profile picture of https://instagram.example/dorianvell/ and on this profile (https://bsky.example/profile/dorianvell).",
              "A face in a post dated April 18, 2026 (https://bsky.example/post/7) was compared with the reference photographs; the faces appear similar.",
              "DEMO licence board lists 4410 E Example St; the account names the same street (https://records.example/lic/1).",
              "DEMO licence board lists Vell Moving; the account names it too (https://records.example/lic/1).",
              "DEMO licence board lists Tampa, FL; the account names the same town (https://records.example/lic/1).",
              "An account named Dana Mercer commented 'Proud of you' on a post by Luis Mercer dated January 1, 2025 (https://facebook.example/luis/posts/1), and on 1 more of Luis Mercer's posts.",
              "Its friends or followers include Luis Mercer (named as spouse in the case file) (https://bsky.example/profile/dorianvell/follows).",
              "A post (https://bsky.example/post/9) dated February 1, 2026 reads 'moving day with @dorianvell'."):
    assert _want in _clue_page, _want
assert "2025-01-01" not in _clue_page, "an ISO date in her report"
_first = report.to_html(_d, _demo.compose(_d), pdf=True, layout="investigator")
walk(_first, "the demo Hunt case")
assert "The email address in the case file is registered on this site; no public profile was seen." in _first  # Strava: no empty entry
_q = Case.create("Quick review: dorianvell (DEMO)", "", kind="insurance", tool="person", look_for=["lifting", "sport"], injury_date="2026-03-02")
_q.db.execute("insert or replace into meta values ('quickscan', 'on')")
for _u in (_demo.BSKY, _demo.IG):
    _confirm(_q, _u)
_demo._scan(_q, _demo._posts(_q))
_qp = report.to_html(_q, _demo.compose(_q), pdf=True, layout="investigator")
walk(_qp, "the demo quick review")
# a post someone else made that tags a possible account (collect's post_extra by_others): her court style, the poster's
# username on the exhibit, filed with the account it tags, a dated comment with its commenter, and the walk still clean
_tp = _d.rows("select p.id, p.url from posts p join hits h on h.post_id = p.id where p.url like '%bsky%' order by p.posted_at desc")[0]
_d.db.execute("create table if not exists post_extra (post_id integer primary key, extra text)")
_d.db.execute("insert or replace into post_extra values (?, ?)", (_tp["id"], __import__("json").dumps(
    {"by_others": True, "posted_by": "mia_lifts", "tagged": ["dorianvell", "gymfriend22"], "handle": "mia_lifts"})))
_d.db.execute("create table if not exists comments (id integer primary key, post_id int, author text, handle text, text text, posted_at text)")
_d.db.execute("insert into comments (post_id, handle, text, posted_at) values (?, 'gymfriend22', 'You two moved that whole truck', '2026-05-03')", (_tp["id"],))
_d.db.commit()
_trep = _demo.compose(_d)
_tx = next(x for x in _trep["exhibits"] if x.get("url") == _tp["url"])
assert _tx["username"] == "mia_lifts" and "bsky.example/profile/dorianvell" in (_tx["account"] or ""), _tx
assert _tx["description"].startswith("A photo posted by the Bluesky account @mia_lifts on May 2, 2026 tags one possible account, @dorianvell and @gymfriend22."), _tx["description"]
assert "the subject" not in _tx["description"] and "(one possible account) posted" not in _tx["description"], _tx["description"]
assert "@gymfriend22, May 3, 2026: You two moved that whole truck" in _tx["comments"], _tx["comments"]
_tpage = report.to_html(_d, _trep, pdf=True, layout="investigator")
walk(_tpage, "the demo Hunt case with a tagged post")
assert "tags one possible account, @dorianvell" in _tpage.replace("&#x27;", "'")
assert report.describe({"source": "Instagram", "posted_at": "2026-03-03"}, tag={"by": "jane.doe", "tags": ["dorianvell"], "others": [],
                       "tagged": False}).startswith("A post by the Instagram account @jane.doe on March 3, 2026 names one possible account, @dorianvell.")
# rank's possible relatives and the judge's checked quotes, in her court style (made-up people)
from hunt import search as _search  # noqa: E402
_kin = [{"key": "rheavell", "name": "Rhea Vell", "relation": "mother", "decision": "her", "accounts": ["https://instagram.example/rhea.vell/"],
         "reasons": [{"text": "the chosen Bluesky account calls @rhea.vell 'mom'", "url": "https://bsky.example/post/3"}]},
        {"key": "omarvell", "name": "Omar Vell", "relation": "brother", "decision": None, "accounts": [],
         "reasons": [{"text": "Omar Vell shares the surname Vell; it is in the friends or followers of a possible account", "url": "https://bsky.example/omar"},
                     {"text": "a comment posted 2025-12-25 reads 'merry xmas bro'", "url": "https://bsky.example/post/4"}]},
        {"key": "ivyvell", "name": "Ivy Vell", "relation": "sister", "decision": "not her", "reasons": [{"text": "x", "url": "https://x.example"}]},
        {"key": "kitvell", "name": "Kit Vell", "relation": "son", "possible_minor": True,
         "reasons": [{"text": "the chosen Bluesky account calls Kit Vell 'my boy'", "url": "https://bsky.example/post/5"}]},
        {"key": "nolink", "name": "No Link", "relation": "cousin", "reasons": [{"text": "no address", "url": ""}]}]
assert report.kin_sentence(_kin[0]) == ("Rhea Vell, named by the investigator as the subject's mother; one possible account: @rhea.vell. "
                                        "The chosen Bluesky account calls @rhea.vell 'mom' (https://bsky.example/post/3)."), report.kin_sentence(_kin[0])
assert report.kin_sentence(_kin[1]).startswith("Omar Vell, a possible brother. Omar Vell shares the surname Vell") and \
    "posted December 25, 2025 reads 'merry xmas bro' (https://bsky.example/post/4)." in report.kin_sentence(_kin[1])
assert [report.kin_sentence(k) for k in (_kin[2], _kin[4])] == [None, None]  # rejected, no link
assert report.kin_sentence(_kin[3]) == ("Kit Vell, a possible son (possible minor). The chosen Bluesky account calls "
                                        "Kit Vell 'my boy' (https://bsky.example/post/5).")  # Dorian: "these need to be included"
assert report.quote_sentence({"type": "post_relative", "weight": 5, "url": "https://x.example/p/1", "quote": "happy birthday mom",
                              "on": "comment", "by": "dq_boats", "date": "2026-02-01", "comment_date": "2026-02-03"}) == \
    "A comment dated February 3, 2026 by @dq_boats on a post dated February 1, 2026 reads 'happy birthday mom' (https://x.example/p/1)."
_bs2 = _d.rows("select id, attrs from findings where url like '%bsky.example%'")[0]
_a2 = __import__("json").loads(_bs2["attrs"] or "{}")
_a2["clues"] = (_a2.get("clues") or []) + [
    {"type": "post_age", "weight": 4.0, "url": "https://bsky.example/post/40", "quote": "happy 40th big guy", "fact": "age", "on": "comment",
     "by": "mia_lifts", "date": "2026-03-03", "say": "x"},
    {"type": "post_town", "weight": 1.0, "url": "https://bsky.example/post/41", "quote": "back home in Tampa", "fact": "town", "on": "caption", "by": None, "date": "2026-01-10"},
    {"type": "post_birthday", "weight": -3.0, "url": "https://bsky.example/post/42", "quote": "a tie against", "on": "caption", "date": "2026-01-11"}]
_d.db.execute("update findings set attrs = ? where id = ?", (__import__("json").dumps(_a2), _bs2["id"]))
_d.db.commit()
_d.audit("clues added (test)", {})  # search.build's cache moves on a new row, not on an update in place
_real_build = _search.build
_search.build = lambda case, *a, **k: {**_real_build(case, *a, **k), "possible_relatives": _kin}
try:
    _krep = _demo.compose(_d)
    _kpage = report.to_html(_d, _krep, pdf=True, layout="investigator").replace("&#x27;", "'")
    _kdet = report.to_html(_d, _krep, pdf=True, layout="detailed").replace("&#x27;", "'")
finally:
    _search.build = _real_build
for _p in (_kpage, _kdet):
    assert "Rhea Vell, named by the investigator as the subject's mother; one possible account: @rhea.vell." in _p
    assert "Omar Vell, a possible brother." in _p and "Ivy Vell" not in _p and "Kit Vell, a possible son (possible minor)." in _p and "No Link" not in _p
    assert "The caption of a post dated January 10, 2026 reads 'back home in Tampa' (https://bsky.example/post/41)." in _p
    assert "A comment by @mia_lifts on a post dated March 3, 2026 reads 'happy 40th big guy' (https://bsky.example/post/40)." in _p
    assert "reads 'a tie against'" not in _p  # a quote against the account isn't an identifier
walk(report.to_html(_d, _krep, pdf=True, layout="investigator"), "the demo Hunt case with relatives and quotes")
# rank's follower overlap (candidate["overlap"]) and possible second account (a second_account clue), made-up handles
_alt = {"url": "https://instagram.example/dv.lifts/"}
assert report.overlap_sentence({"of": "https://instagram.example/dorianvell/", "via": "chosen", "mutual": True, "count": 2,
                                "shared": [{"handle": "@pal0", "url": "https://instagram.example/pal0/"},
                                           {"handle": "@pal1", "url": "https://instagram.example/pal1/"}]}, _alt) == (
    "The possible account @dv.lifts and one possible account, @dorianvell, are both followed by two accounts, including @pal0 "
    "(https://instagram.example/pal0/) and @pal1 (https://instagram.example/pal1/). The two accounts follow each other.")
assert report.overlap_sentence({"of": "https://instagram.example/rhea.vell/", "via": "family", "count": 3, "person": "Rhea Vell",
                                "relation": "possible mother, confirmed by the investigator",
                                "shared": [{"handle": "@pal0", "url": "https://instagram.example/pal0/"}]}, _alt).startswith(
    "The possible account @dv.lifts and an account of Rhea Vell (possible mother, confirmed by the investigator), @rhea.vell, are both "
    "followed by three accounts, including @pal0")
assert report.second_sentence({"type": "second_account", "weight": 3, "url": "https://instagram.example/dorianvell/",
                               "quote": "Possible second account: in the lists of the chosen Instagram account; it shows the name 'D. Vell'; it is private"},
                              _alt) == ("A second possible account, @dv.lifts: in the lists of the chosen Instagram account; it shows the "
                                        "name 'D. Vell'; no visible content is available on it, which may be due to privacy settings (https://instagram.example/dorianvell/).")
assert report.forbidden("a burner account") == ["burner"]
assert report._face_said("The face matches: 'a face'") == "The profile picture was compared with the reference photographs; the faces appear similar"
assert report._face_said("The same picture as the file's: 'Same profile photo as https://ig.example/dv/, found by a photo hash'") == \
    "The same photograph appears as the profile picture of https://ig.example/dv/ and on this account"
assert report.machine_words("Exhibit composed by Hunt; an automated scan flagged it") == ["Hunt", "automated", "scan", "flagged"]
assert report.machine_words("Needs you: check this board yourself; search by hand with the first name") == ["Needs you", "yourself", "search by hand"]
assert not report.machine_words("The investigator added 2 files by hand.")  # what she did, not a to-do
assert report.machine_words("+10.0 bits: 1,024 times likelier for the subject; the odds") == ["+10.0 bits", "likelier", "odds"]
assert report.kin_sentence({"key": "k", "name": "Kit Vell", "relation": "son", "decision": "no",
                            "reasons": [{"text": "x", "url": "https://x.example"}]}) is None  # a kept "no" never prints
assert not report.machine_words("A photo posted May 3, 2026 shows a man using a rowing machine. The caption reads 'new tool day' "
                                "and a comment by @kv reads \u201cthat model is fast\u201d.")  # quotes and descriptions are hers to keep
assert report.machine_words("The investigator's review used the scan; 'a quote'") == ["scan"]
assert report._face_said("Links to a profile") == "Links to a profile"
# the people seen on and around the possible accounts' posts (ai's collect.people_seen, stubbed until it merges)
_seen = [{"handle": "mom.doe", "name": "Mary Doe", "platform": "instagram", "comments": 7, "tagged": 0, "mentions": 1, "tagged_them": 2,
          "posts": 6, "first": "2025-03-01", "last": "2026-11-20"},
         {"handle": "jane.doe", "name": None, "platform": "facebook", "comments": 0, "tagged": 1, "mentions": 0, "tagged_them": 0,
          "posts": 1, "first": "2026-02-02", "last": "2026-02-02"},
         {"handle": "once.only", "name": None, "platform": "instagram", "comments": 1, "tagged": 0, "mentions": 0, "tagged_them": 0,
          "posts": 1, "first": "2026-01-01", "last": "2026-01-01"}]
assert report.seen_sentence(_seen[0]) == ("@mom.doe (Mary Doe, https://www.instagram.com/mom.doe/) appears on 6 posts between March 1, 2025 "
                                          "and November 20, 2026: 7 comments on the possible accounts' posts, tagged in 2 of them, and "
                                          "@-named in 1 of their captions."), report.seen_sentence(_seen[0])
assert report.seen_sentence(_seen[1]) == "@jane.doe appears on 1 post on February 2, 2026: 1 post of their own that names one possible account."
from hunt import collect as _collect  # noqa: E402
_had = getattr(_collect, "people_seen", None)
_collect.people_seen = lambda case: _seen
try:
    _srep = _demo.compose(_d)
finally:
    if _had is None:
        del _collect.people_seen
    else:
        _collect.people_seen = _had
assert [t[:10] for t in _srep["seen"]] == ["@mom.doe (", "@jane.doe "], _srep["seen"]  # once.only, on one post, isn't listed
_spage = report.to_html(_d, _srep, pdf=True, layout="investigator")
assert "PEOPLE SEEN ON THE POSSIBLE ACCOUNTS" in _spage and "@mom.doe (Mary Doe" in _spage
walk(_spage, "the demo Hunt case with people seen")
# the possible hometown, its own line beside the current area (rank's build shapes, made-up places)
_home = {"place": "Athens, PA", "read": "Athens, Pennsylvania", "pieces": [
    {"text": "one possible account lists Athens Area High School", "url": "https://facebook.example/dv/about", "date": "2026-11-02"},
    {"text": "no link", "url": ""}]}
assert report.hometown_sentence(_home) == ("A possible hometown, Athens, Pennsylvania: one possible account lists Athens "
                                           "Area High School, dated November 2, 2026 (https://facebook.example/dv/about)."), report.hometown_sentence(_home)
_rank_area = {"place": "Boise, ID", "read": "Boise, Idaho", "pieces": [
    {"place": "Boise, Idaho", "said": "the Instagram account she chose says lives in", "url": "https://instagram.example/dv/", "date": "2026-11-20", "agrees": True},
    {"place": "Tulsa, Oklahoma", "said": "the record locked as theirs", "url": "https://records.example/1", "date": "", "agrees": False}]}
_ar = report.area_sentence(_rank_area)
assert _ar == "The Instagram account she chose lists the location Boise, Idaho, dated November 20, 2026 (https://instagram.example/dv/).", _ar
from hunt import search as _search2  # noqa: E402
_rb = _search2.build
_search2.build = lambda case, *a, **k: {**_rb(case, *a, **k), "hometown": _home}
try:
    _hrep = _demo.compose(_d)
finally:
    _search2.build = _rb
for _lay in ("investigator", "detailed"):
    _hp = report.to_html(_d, _hrep, pdf=True, layout=_lay)
    assert "A possible hometown, Athens, Pennsylvania" in _hp and "places one possible account in Orlando, Florida" in _hp, _lay
walk(report.to_html(_d, _hrep, pdf=True, layout="investigator"), "the demo Hunt case with a hometown")
# tattoos and hair the scan saw in kept pictures (ai's hit_extra.looks), cited to the exhibit
_kept_ids = [int(x["id"][2:]) for x in _demo.compose(_d)["exhibits"] if str(x["id"]).startswith("E-") and x.get("kind") == "photo"]
_lh = [{"id": _kept_ids[0]}]
_old = _d.rows("select extra from hit_extra where hit_id = ?", _lh[0]["id"])
_lx = __import__("json").loads(_old[0]["extra"] or "{}") if _old else {}
_d.db.execute("insert or replace into hit_extra values (?, ?)", (_lh[0]["id"], __import__("json").dumps(
    {**_lx, "looks": [{"kind": "tattoo", "what": "a rose tattoo on the right calf", "t": None}, {"kind": "mood", "what": "seems happy"}]})))
_d.db.commit()
_d.audit("looks added (test)", {})
_lrep = _demo.compose(_d)
_look = [l for l in _lrep["looks"] if "rose tattoo" in l]
assert _look and re.match(r"A photo posted \w+ \d{1,2}, 2026 shows a rose tattoo on the right calf \(Exhibit \d+\)\.$", _look[0]), _lrep["looks"]
assert not any("seems happy" in l for l in _lrep["looks"])  # only tattoos and hair, never a reading of mood
assert _look[0] in report.to_html(_d, _lrep, pdf=True, layout="investigator").replace("&#x27;", "'")
walk(report.to_html(_d, _lrep, pdf=True, layout="investigator"), "the demo Hunt case with a tattoo seen")
# booking-record coverage county by county (the ids session's meta mugshot_coverage), only "searched" said as searched
_d.db.execute("insert or replace into meta values ('mugshot_coverage', ?)", (__import__("json").dumps(
    {"Orange County, FL": "searched", "Polk County, FL": "free source", "Pima County, AZ": "no free source",
     "Cook County, IL": "searched", "FL (county unknown)": "no online roster"}),))
_d.db.commit()
_d.audit("coverage (test)", {})
_mug = report.mugshot_sentences(_d)
assert _mug[:3] == ["Booking records were searched in Cook County, IL and Orange County, FL.",
                    "A free booking source exists for Polk County, FL (not searched).", "No free booking source was found for Pima County, AZ."], _mug
_mpage = report.to_html(_d, _demo.compose(_d), pdf=True, layout="investigator")
assert "Booking records were searched in Cook County, IL and Orange County, FL." in _mpage
walk(_mpage, "the demo Hunt case with booking coverage")
# two namesakes on one site (the common real case): each paragraph names its handle, none is printed twice
_two = _demo.compose(_d)
_p0 = next(p for p in _two["profiles"] if p["platform"] == "Bluesky")
_two["profiles"].append({**_p0, "id": "A-99", "username": "dorian.vell2", "url": "https://bsky.example/profile/dorian.vell2", "posts": []})
_tp2 = report.to_html(_d, _two, pdf=True, layout="investigator")
assert "On Bluesky, one possible account, @dorianvell, was discovered" in _tp2 and "On Bluesky, one possible account, @dorian.vell2, was discovered" in _tp2
walk(_tp2, "two possible accounts on one site")
from hunt import intake as _intake  # noqa: E402
_intake.save_subject_file(_d, {"source": "pasted text", "aliases": ["DJ Vell", "Dorian Velloso"]})
_al_page = report.to_html(_d, _demo.compose(_d), pdf=True, layout="investigator")
assert "places one possible account in Orlando, Florida" in _al_page
assert "Names on record for the subject: DJ Vell and Dorian Velloso." in _al_page
_det = report.to_html(_d, _demo.compose(_d), pdf=True, layout="detailed").replace("&#x27;", "'")
assert "places one possible account in Orlando, Florida" in _det and "DJ Vell" in _det  # the detailed layout too
walk(_al_page, "the demo Hunt case with aliases")
assert "conducted searches" not in _qp and "Quick review:" not in _qp.split("SYNOPSIS")[0].split("SUBJECT INFORMATION")[-1], "a quick scan's label as a name"
_dp = report.to_html(_d, _demo.compose(_d), pdf=True, layout="investigator")
for _bad, _why in ((_dp.replace("(one possible account)", "(their account)", 1), "ownership"),
                   (re.sub(r"May 10, 2026", "May 10", _dp, count=1), "no year"),
                   (_dp.replace(">Exhibit 2</a>", ">Exhibit 9</a>", 1), "order"),
                   (_dp.replace("places one possible account in", "shows the subject lives in", 1), "where they live"),
                   (_dp.replace("places one possible account in", "shows the subject is from", 1), "where they're from"),
                   (_dp.replace("The video shows", "What the video shows has not been described yet. The video shows", 1), "undescribed")):
    try:
        walk(_bad, _why)
    except AssertionError:
        continue
    raise AssertionError(f"the walk missed a broken report: {_why}")

# the profile report: every section from the demo plus made-up fixtures
_intake.save_subject_file(_d, {"source": "pasted text", "employers": [{"name": "Vell Moving & Hauling", "city": "Tampa", "from": "2019"}],
                               "vehicles": [{"year": 2019, "colour": "white", "make": "Ford", "model": "Transit", "plate_state": "FL"}]})
_bs3 = _d.rows("select id, attrs from findings where url like '%bsky.example%'")[0]
_a3 = __import__("json").loads(_bs3["attrs"] or "{}")
_a3["clues"] = (_a3.get("clues") or []) + [{"type": "observation", "weight": 1, "url": "https://bsky.example/post/12", "date": "2026-02-10",
                                           "quote": "Posts show a white van (2 posts, 2026)"}]
_d.db.execute("update findings set attrs = ? where id = ?", (__import__("json").dumps(_a3), _bs3["id"]))
_d.db.commit()
_d.audit("profile fixtures (test)", {})
_rb2 = _search.build
_search.build = lambda case, *a, **k: {**_rb2(case, *a, **k), "possible_relatives": _kin, "hometown": _home, "area": _rank_area}
try:
    _prep = _demo.compose(_d)
finally:
    _search.build = _rb2
_pp = report.to_html(_d, _prep, pdf=True, layout="profile").replace("&#x27;", "'").replace("&amp;", "&")
for _want in ("PROFILE REPORT", "WHO THE PERSON IS", "Names on record for the subject: DJ Vell and Dorian Velloso (case file).",
              "The case file gives a date of birth of May 14, 1988; that is age", "POSSIBLE ACCOUNTS",
              "One possible Bluesky account, @dorianvell (https://bsky.example/profile/dorianvell)",
              "One possible Strava account registered to dorian.vell@example.com", "FAMILY AND PARTNER",
              "Rhea Vell, named by the investigator as the subject's mother", "Kit Vell, a possible son (possible minor).",
              "A possible hometown, Athens, Pennsylvania", "The Instagram account she chose lists the location Boise, Idaho",
              "The case file lists the employer Vell Moving & Hauling, Tampa (2019) (case file).",
              "The case file lists a 2019 white Ford Transit registered in FL (case file).",
              "Posts show a white van (2 posts, 2026) (https://bsky.example/post/12).",
              "QUOTES FROM POSTS AND COMMENTS", "FINAL REPORT"):  # Fetch ran on the demo: her investigator report follows
    assert _want in _pp, _want
assert "Ivy Vell" not in _pp
_parts = report.to_html(_d, _prep, pdf=True, layout="profile").split("<div style='break-before:page'></div>")
assert len(_parts) == 2
walk(_parts[0], "the profile report (before her report)", exhibits=False)  # cites exhibits; her report shows them
walk(_parts[1], "her report after the profile")
_solo = {**_prep, "findings": []}  # a hunt that never went to Fetch: the profile alone, its pictures once, in order
_sp = report.to_html(_d, _solo, pdf=True, layout="profile")
assert "EXHIBITS" in _sp and "FINAL REPORT" not in _sp
walk(_sp, "the profile report alone")
print("ok: the profile report: every section, described and linked, alone or before her report")
print("ok: both demo reports pass every court rule, and the walk catches each kind of break")

# children's faces in the zip (the walk's last rule): with "blur children's faces in reports" on, a picture where a child's
# face was boxed goes in as a pixelated copy (manifest: the original's SHA-256 and the copy's), a video with one is left
# out with a note, and the PDF says the original is kept by the investigator; off, the originals go in as they are
import hashlib as _hl, io as _io, json as _json, tempfile as _tf, zipfile as _zf  # noqa: E402
from hunt import bundle as _bundle, exhibit as _exhibit  # noqa: E402
_hits = _d.rows("select h.id, h.file, m.kind from hits h join media m on m.id = h.media_id where h.file is not null")
_photo = next(h for h in _hits if h["kind"] != "video")
_video = next((h for h in _hits if h["kind"] == "video"), None)
for _h in [_photo] + ([_video] if _video else []):
    _d.db.execute("insert or replace into hit_extra values (?, ?)", (_h["id"], _json.dumps({"children": [[0.4, 0.2, 0.2, 0.2]], "faces": 1})))
    _d.db.execute("update hits set blur = 1 where id = ?", (_h["id"],))
_d.db.commit()
_demo.PREFS["pixelate_children"] = True  # turned on: works exactly as before
_rep = _demo.compose(_d)
_demo.PREFS.pop("pixelate_children")
assert _demo.compose(_d)["pixelate_children"] is False  # off by default
_rep["videos"] = {**(_rep.get("videos") or {}), "preserve": True}  # her "Preserve videos": the video would go in
assert _rep["pixelate_children"] is True
_page = report.to_html(_d, _rep, pdf=True, layout="investigator")
walk(_page, "the demo Hunt case with a child's face")
assert "kept unchanged by the investigator" in _page and "unchanged in the download" not in _page


def _zip(rep):
    out = _bundle.download(_d, Path(_tf.mkdtemp()), b"%PDF-1.4 demo", rep)
    z = _zf.ZipFile(out["path"])
    rows = list(__import__("csv").DictReader(_io.StringIO(z.read("manifest.csv").decode())))
    return z, rows


_z, _rows = _zip(_rep)
_orig = (_d.dir / _photo["file"]).read_bytes()
_row = next(r for r in _rows if r["sha256"] == _hl.sha256(_orig).hexdigest())
assert _row["copy_sha256"] and "pixelated" in _row["note"] and "case folder on the PC" in _row["note"], _row
assert _z.read(_row["exhibit"]) != _orig and _hl.sha256(_z.read(_row["exhibit"])).hexdigest() == _row["copy_sha256"]
for _line in _z.read("SHA256SUMS").decode().splitlines():  # every file listed checks out against what's in the zip
    _sum, _name = _line.split("  ", 1)
    assert _hl.sha256(_z.read(_name)).hexdigest() == _sum, _name
assert "Children's faces" in _z.read("README.txt").decode()
if _video:
    _vfile = _d.rows("select m.file from media m join hits h on h.media_id = m.id where h.id = ?", _video["id"])[0]["file"]
    _vrow = next(r for r in _rows if r["sha256"] == Path(_vfile).stem)
    assert (_vrow["note"].startswith("left out") and _vrow["exhibit"] not in _z.namelist()) or (  # no face models here
        "every frame" in _vrow["note"] and _hl.sha256(_z.read(_vrow["exhibit"])).hexdigest() == _vrow["copy_sha256"]), _vrow
_z, _rows = _zip({**_rep, "pixelate_children": False})
assert _z.read(next(r for r in _rows if r["sha256"] == _hl.sha256(_orig).hexdigest())["exhibit"]) == _orig
assert "Children's faces" not in _z.read("README.txt").decode() and not any(r["note"] for r in _rows)

# a page screenshot is looked at itself (a hit's boxes fit the photo, not the page); a composed card is already hidden
_face = types.ModuleType("hunt.face")
_face.people = lambda refs, images, compare=True: [{"children": [[0.1, 0.1, 0.1, 0.1]], "who": "unknown", "faces": 1} for _ in images]
import hunt as _hunt  # noqa: E402
_real_face = _sys.modules.get("hunt.face"); _sys.modules["hunt.face"] = _hunt.face = _face
_xs = [dict(x) for x in _rep["exhibits"] if x.get("file")][:2]
_xs[0].update(capture="screenshot of the post's page, logged out", screenshot=True, blurred=False, children=None)
_xs[1].update(capture="composed by Hunt from the saved post", blurred=True, children=[[0.4, 0.2, 0.2, 0.2]])
_exhibit.children(_d, {"exhibits": _xs, "pixelate_children": True})
assert _xs[0]["children"] == [[0.1, 0.1, 0.1, 0.1]] and _xs[0]["blurred"] and _xs[1]["hidden"] and not _xs[1]["children"], _xs
_sys.modules["hunt.face"] = _hunt.face = _real_face
if _real_face is None:
    del _sys.modules["hunt.face"], _hunt.face
print("ok: children's faces go in pixelated copies (original and copy hashed), videos with one are left out, off gives originals")
