"""Self-check for hunt/evidence.py: captions and comments of possible accounts read against the file.
No model, no network: the asker is a stand-in. All people fictional."""

import asyncio
import json
import os
import re
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # leave no temp case data behind
os.environ.pop("HUNT_CHAT_HOST", None)

from hunt import circle, detective, evidence, posts  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

case = Case.create("Evidence test")
case.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL"), Seed("employer", "Brightline Roofing")])
case.set_details(subject_dob="1986-03-14")
circle.set_known(case, "Ines Quill (mother)")
seed = Seed("name", "Dorian Quill")
IG, FB, NO = "https://www.instagram.com/dq_boats/", "https://www.facebook.com/dorian.quill.co", "https://www.tiktok.com/@dquill"
for site, url in (("instagram", IG), ("facebook", FB), ("tiktok", NO)):
    case.add_finding(Finding(site, seed, site.title(), url, {"fullname": "Dorian Quill"}))
case.db.commit()
posts.add_posts(case, [
    {"source": "Instagram", "account_url": IG, "url": f"{IG}p/1/", "posted_at": "2026-03-14", "text": "turning 40 today 🎉"},
    {"source": "Instagram", "account_url": IG, "url": f"{IG}p/2/", "posted_at": "2026-02-01", "text": "Sunday dinner",
     "visible_comments": [{"handle": "dq_boats", "text": "happy birthday mom @ines.q", "posted_at": "2026-02-03T10:00:00"}]},
    {"source": "Instagram", "account_url": IG, "url": f"{IG}p/3/", "posted_at": "2025-06-01", "text": "10 years at Brightline Roofing"},
    {"source": "Instagram", "account_url": IG, "url": f"{IG}p/4/", "posted_at": "2024-09-09", "text": "moved back to Ocala this week"},
    {"source": "Facebook", "account_url": FB, "url": f"{FB}/posts/9", "posted_at": "2026-07-02", "text": "bday 7/2 🎂 thanks all"},
    {"source": "TikTok", "account_url": NO, "url": f"{NO}/video/5", "posted_at": "2026-01-01", "text": "turning 41 today"},
])

seen = []


async def fake(payload, budget_s):  # what a model might copy: real quotes, and one it made up
    seen.append(payload)
    by = {p["caption"].split(">")[1].split("<")[0]: p["post"] for p in payload}
    if "bday 7/2 🎂 thanks all" in by:
        return [{"post": by["bday 7/2 🎂 thanks all"], "kind": "birthday", "quote": "bday 7/2"}]
    return [{"post": by["turning 40 today 🎉"], "kind": "age", "quote": "turning 40 today"},
            {"post": by["turning 40 today 🎉"], "kind": "age", "quote": "I am 52 years old"},  # invented: not in the post
            {"post": by["Sunday dinner"], "kind": "relative", "quote": "happy birthday mom @ines.q"},
            {"post": by["10 years at Brightline Roofing"], "kind": "employer", "quote": "10 years at Brightline Roofing"},
            {"post": by["moved back to Ocala this week"], "kind": "town", "quote": "moved back to Ocala"},
            {"post": 99, "kind": "name", "quote": "Dorian Quill"}]  # no such post

cands = [{"url": IG, "kind": "account", "decision": None, "attrs": {}},
         {"url": FB, "kind": "account", "decision": None, "attrs": {}},
         {"url": NO, "kind": "account", "decision": "not him", "attrs": {}}]  # decided: not read
n = asyncio.run(evidence.read(case, cands, asker=fake))
assert len(seen) == 2, len(seen)
assert not any(x in json.dumps(seen) for x in ("1986", "Ines Quill", "Ocala, FL")), "the file's facts never reach the model"
assert all(c.startswith("<untrusted>") for p in seen[0] for c in [p["caption"], *p["comments"]])

clues = {r["url"]: json.loads(r["attrs"]).get("clues", []) for r in case.rows("select url, attrs from findings")}
ig, fb = {c["type"]: c for c in clues[IG]}, {c["type"]: c for c in clues[FB]}
assert n == 5 and len(clues[IG]) == 4 and not clues[NO], (n, clues)
assert not any("52" in c["quote"] for c in clues[IG]), "an invented quote is dropped"
age = ig["post_age"]  # 2026-03-14 minus 40 years is 1986-03-14: the file's date of birth, day and year
assert age["weight"] > 8 and "March 14, 1986" in age["say"] and age["url"] == f"{IG}p/1/", age
assert fb["post_birthday"]["weight"] == -4.0 and "July 2, 2026" in fb["post_birthday"]["say"], fb
rel = ig["post_relative"]
assert rel["weight"] > 0 and "Ines Quill" in rel["say"], rel
assert rel["say"].startswith("A comment dated February 3, 2026 by @dq_boats on a post dated February 1, 2026 says"), rel  # both dates
assert (rel["fact"], rel["on"], rel["by"], rel["date"], rel["comment_date"]) == ("relative", "comment", "dq_boats", "2026-02-01", "2026-02-03"), rel
assert ig["post_employer"]["weight"] > 0 and ig["post_town"]["weight"] > 0
for c in clues[IG] + clues[FB]:
    assert not detective.forbidden(c["say"]) and re.search(r"\b20\d\d\b", c["say"]), c["say"]
assert float(case.meta("detective_model_s")) >= 0

# helpers on their own: a stated age far from the file is against, a late "turning 40" a day off still counts
from datetime import date  # noqa: E402
assert evidence._born("40 years old", date(2026, 6, 1), date(1995, 3, 14), (3, 14))[0] == -4.0
assert evidence._born("turning 40 today", date(2026, 3, 15), date(1986, 3, 14), (3, 14))[0] > 8
assert evidence._born("turning 40 next week", date(2026, 3, 7), date(1986, 3, 14), (3, 14)) is None  # not on the day: an age a year off says nothing
assert evidence._town("moving to Denver, Colorado", ["Ocala, FL"], {"FL"})[0] == -4.0

# the per-case model cap: spent, nothing more is asked
case.db.execute("insert or replace into meta values ('detective_model_s', ?)", (str(detective.MODEL_S),))
seen.clear()
assert asyncio.run(evidence.read(case, cands, asker=fake)) == 0 and not seen
print("ok")
