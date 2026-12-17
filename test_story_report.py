"""A creator's own videos, as extract.life_story read them, show where Lena looks: possible relatives, the possible
hometown, the possible current area, and the profile's work, school and vehicles. Offline: made-up case, the facts as
creator mode stores them (post_extra.facts), US towns placed from this machine's GeoNames."""
import asyncio
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)

from hunt import posts as _posts, report, search  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

TT = "https://www.tiktok.com/@maya.builds"
case = Case.create("Story report test")
case.add_seeds([Seed("name", "Maya Penn"), Seed("location", "Denver, CO")], typed=True)
case.add_finding(Finding("t", Seed("name", "Maya Penn"), "TikTok", TT, {"fullname": "Maya Penn", "bio": "builder"}))
case.decide(TT, "him")
by = "model:gemma-4-26b-a4b"
facts = [  # as extract.life_story gives them, quoted from the post
    {"kind": "place", "value": {"place": "Wichita, KS", "city": "Wichita", "state": "KS", "role": "from", "when": "hometown"},
     "quote": "I grew up in Wichita, Kansas, like the middle of nowhere.", "by": by, "about": "subject"},
    {"kind": "place", "value": {"place": "Denver, CO", "city": "Denver", "state": "CO", "role": "lives", "when": "current"},
     "quote": "I moved to Denver in 2019 for a job and I've lived here ever since.", "by": by, "about": "subject"},
    {"kind": "relative", "value": {"name": "Theo", "relation": "brother"}, "quote": "My little brother Theo is flying in.",
     "by": by, "about": "other"},
    {"kind": "employer", "value": "Summit Ridge Builders", "current": True, "by": by, "about": "subject",
     "quote": "I work as a project manager at Summit Ridge Builders, it's a construction company here in Denver."},
    {"kind": "school", "value": {"name": "Wichita State", "level": "college"}, "by": by, "about": "subject",
     "quote": "I studied business at Wichita State, graduated in 2019, best decision ever."},
    {"kind": "vehicle", "value": {"make": "Subaru", "model": "Outback", "year": 2021}, "by": by, "about": "subject",
     "quote": "I finally bought my first car, a 2021 Subaru Outback, green obviously."},
    {"kind": "relative", "value": {"relation": "mother"}, "quote": "My mom was a nurse.", "by": by, "about": "other"},  # no name: no card
    # written on her page by someone else: Internet Mining only
    {"kind": "employer", "value": "Copper Kettle Cafe", "current": True, "by": by, "about": "subject", "written_by": "Rae Penn",
     "possible": True, "medium": "post", "quote": "So proud of my daughter, she just got hired at Copper Kettle Cafe!"},
    {"kind": "relative", "value": {"name": "Rae Penn", "relation": "parent"}, "by": by, "about": "other", "written_by": "Rae Penn",
     "possible": True, "medium": "post", "quote": "So proud of my daughter, she just got hired at Copper Kettle Cafe!"},
]
case.db.executescript(_posts.SCHEMA + _posts.EXTRA)
cur = case.db.execute("insert into posts (source, account_url, url, posted_at, text) values ('t', ?, ?, ?, ?)",
                      (TT, f"{TT}/video/1", "2026-03-03", "storytime"))
case.db.execute("insert into post_extra values (?, ?)", (cur.lastrowid, json.dumps({"facts": facts})))
case.db.commit()

places = asyncio.run(search.geocode(case, audit=False))
assert places.get("Wichita, KS") and places.get("Denver, CO"), sorted(places)  # their own videos' towns get placed
rep = search.build(case, places)

rel = {r["name"]: r for r in rep["possible_relatives"]}
assert rel["Theo"]["relation"] == "brother" and rel["Theo"]["decision"] != "her", rel  # possible until she confirms
assert rel["Theo"]["reasons"][0]["text"] == "A video posted March 3, 2026 says: “My little brother Theo is flying in.”"
assert rel["Theo"]["reasons"][0]["url"] == f"{TT}/video/1"
assert "mother" not in {r["relation"] for r in rep["possible_relatives"]}  # "my mom", no name: nothing to show as a card

home = rep["hometown"]
assert home and "Wichita" in home["place"] and any("I grew up in Wichita" in p["text"] for p in home["pieces"]), home
area = rep["area"]
assert area and "Denver" in area["place"] and any("A video posted March 3, 2026" in str(p.get("said")) for p in area["pieces"]), area

people = [c for c in rep["candidates"] if c["url"] == TT]
lines = report.profile_lines(case, people, {"area": area}, [], {}, lambda c: c["url"], {}, {})
assert any("Summit Ridge Builders" in w and w.startswith("A video posted March 3, 2026 says") and w.endswith(f"({TT}/video/1).")
           for w in lines["work"]), lines["work"]
assert any("Wichita State" in s for s in lines["school"]) and any("2021 Subaru Outback" in v for v in lines["vehicles"]), lines
V = f"({TT}/video/1)"
assert report.area_sentence(area) == f"Denver, CO: A video posted March 3, 2026 says: “I moved to Denver in 2019 for a job and I've lived here ever since.” {V}.", report.area_sentence(area)
assert report.hometown_sentence(home) == ("A possible hometown, Wichita, Kansas: A video posted March 3, 2026 says: “I grew up in Wichita, "
                                          f"Kansas, like the middle of nowhere.” {V}."), report.hometown_sentence(home)
assert min(report._cited_dates([report.area_sentence(area)] + report._story_lines(case, people))) == "2026-03-03"  # the stated window
her = report.to_html(case, report.compose(case, rep, [], [], case.verify(), labels={}), layout="investigator")
assert "Posts from March 3, 2026 onward were reviewed (the earliest post quoted in this report)." in her and "html{background:#fff;color-scheme:light}" in her
prof = her.split("<h2>PROFILE</h2>")[1].split("<h2>")[0]
assert "Summit Ridge Builders" in prof and "Wichita State" in prof and "2021 Subaru Outback" in prof, prof
assert "Denver, CO: A video posted" in prof and "A possible hometown, Wichita, Kansas: " in prof, prof
assert "Rae Penn" not in rel and not any("Copper Kettle" in w for w in lines["work"]) and "Copper Kettle" not in her and "Rae Penn" not in her
report.set_report_kind(case, "mining")  # the Internet Mining Search: posts others wrote count there
rep_m = search.build(case, places)
assert {r["name"]: r["relation"] for r in rep_m["possible_relatives"]}.get("Rae Penn") == "parent"
lines_m = report.profile_lines(case, people, {"area": rep_m["area"]}, [], {}, lambda c: c["url"], {}, {})
assert any(w.startswith("A post by Rae Penn dated March 3, 2026 says:") for w in lines_m["work"]), lines_m["work"]
report.set_report_kind(case, "social")
print("ok")
