"""the investigator's exhibit rules (interview, 2026-12-05), offline on a made-up case: only posts the claimant is in, or that show or
allege an activity or a place, each with its keep reason; never a sunset or a meme; insurance or claim talk from the date
of loss on, in the report's words with no screenshot, and never before; the narrative "On <date> … posted a photo at
<place> with the caption '<caption>'."."""
import json
import os
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)

from hunt import keep, report  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.search import build  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

IG = "https://www.instagram.com/rowan.tal/"
case = Case.create("Keep rules", "made-up claim", kind="insurance", reference="CLM-9", injury_date="2026-03-01",
                   look_for=["sport"], tool="person", client="Fictional Mutual")
case.add_seeds([Seed("name", "Rowan Tal")], typed=True)
case.add_finding(Finding("t", Seed("name", "Rowan Tal"), "Instagram", IG, {"fullname": "Rowan Tal"}))
case.decide(IG, "him")
case.db.executescript("create table if not exists scanned (media_id int, category text, primary key (media_id, category));")
for m in (11, 12, 13, 14, 15):
    case.db.execute("insert into scanned values (?, 'sport')", (m,))
case.db.execute("insert or replace into meta values ('kept_accounts', ?)", (json.dumps([{"url": IG}]),))
case.db.commit()
pic = lambda i: [{"id": i, "kind": "image", "file": f"evidence/{i}.jpg"}]  # noqa: E731
P = lambda i, day, text, **x: {"id": i, "source": "Instagram", "account_url": IG, "url": f"{IG}p/{i}", "posted_at": f"{day}T12:00:00+00:00",  # noqa: E731
                               "text": text, "origin": "fetched", "media": pic(10 + i), "extra": x or {}}
posts = [P(1, "2026-03-05", "Golden hour never misses"),                            # a sunset: nobody, nothing, nowhere
         P(2, "2026-03-06", "Leg day"),                                            # the scan saw their face
         P(3, "2026-03-07", "Saturday hike with the crew"),                         # the caption says what they did
         P(4, "2026-03-08", "mood", location={"name": "Clearwater Beach"}),        # a location tag
         P(5, "2026-03-09", "when the meme hits different"),                       # a meme
         {**P(6, "2026-03-10", "My insurance is screwing me. Still no check."), "media": []},  # claim talk, text only
         {**P(7, "2026-02-10", "Called my insurance about the car"), "media": []}]           # before the date of loss
hits = [{"id": 1, "post_id": 2, "media_id": 12, "category": "face", "who": "unknown", "status": "new", "verdict": "likely",
         "posted_at": "2026-03-06T12:00:00+00:00", "source": "Instagram", "url": f"{IG}p/2", "what": "a person in a gym"}]

assert [keep.reason(p, [h for h in hits if h["post_id"] == p["id"]]) for p in posts[:5]] == \
    [None, "subject_in_frame", "activity", "place", None]
rep = report.compose(case, build(case), posts, hits, case.verify(), labels={})
got = {f["posted_at"][:10]: f for f in rep["findings"]}
assert sorted(got) == ["2026-03-06", "2026-03-07", "2026-03-08"], sorted(got)  # no sunset, no meme, no words-only post, nothing before
assert got["2026-03-06"]["keep_reason"] == "subject_in_frame" and got["2026-03-07"]["keep_reason"] == "activity"
assert got["2026-03-08"]["keep_reason"] == "place"
# her narrative: the full date, the place the post is tagged at, the caption copied
assert got["2026-03-08"]["sentence"].startswith("On March 8, 2026, ") and \
    "posted a photo at Clearwater Beach with the caption 'mood'." in got["2026-03-08"]["sentence"], got["2026-03-08"]["sentence"]
assert "posted a photo with the caption 'Saturday hike with the crew'." in got["2026-03-07"]["sentence"]  # no tag: no place made up
# insurance talk: from the date of loss on, words only
cm = rep["claim_mentions"]
assert [m["date"] for m in cm] == ["2026-03-10"] and cm[0]["screenshot"] is False, cm
assert cm[0]["sentence"] == f"On March 10, 2026, one possible Instagram account posted the words “My insurance is screwing me.” ({IG}p/6).", cm
her = report.to_html(case, rep, layout="investigator")
assert cm[0]["sentence"].replace("“", "&#x201c;") in her or "My insurance is screwing me." in her
assert "Called my insurance" not in her  # never before the date of loss

# the investigator's "nothing found" wording, word for word, when no account was selected 
import html as _html  # noqa: E402
import re as _re  # noqa: E402
paras = list(report.NOTHING_FOUND)
none = Case.create("Nothing found", "made-up claim", kind="insurance", reference="CLM-10", injury_date="2026-03-01", tool="person")
none.add_seeds([Seed("name", "Rowan Tal")], typed=True)
none.add_finding(Finding("t", Seed("name", "Rowan Tal"), "Instagram", IG, {"fullname": "Rowan Tal"}))
rn = report.compose(none, build(none), [], [], none.verify(), labels={})
assert rn["none_selected"] is True and rep["none_selected"] is False
R = lambda n, acc: {"name": n, "label": "Possible relative", "how": "Listed in the subject file provided for this case.",  # noqa: E731
                    "url": None, "accounts": acc, "minor": False, "searched": "2026-03-20", "looked_up": True}
rels = [R("Mara Tal", ["https://www.facebook.com/mara.tal"]), R("Joel Tal", []), R("Ivy Tal", [])]
syn = lambda page: _html.unescape(page)  # noqa: E731
one = syn(report.to_html(none, {**rn, "relatives": rels}, layout="investigator"))
assert paras[0] in one and "The analyst also searched for the subject's relatives, Mara Tal, Joel Tal and Ivy Tal. A profile was " \
    "located for Mara Tal, but no information about the subject was present. Generic profiles under" in one, one
two = syn(report.to_html(none, {**rn, "relatives": rels[1:]}, layout="investigator"))  # no relative profile: that sentence goes
assert "relatives, Joel Tal and Ivy Tal. Generic profiles under the subject's name" in two and "A profile was located" not in two, two
three = syn(report.to_html(none, {**rn, "relatives": []}, layout="investigator"))  # no relatives searched: both sentences go
assert "subject's relatives" not in three and "A profile was located" not in three and paras[1].split("present. ")[1] in three
assert "(listed here)" not in one + two + three
print("ok")
