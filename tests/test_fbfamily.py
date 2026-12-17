"""Family from a Facebook account, logged out (hunt/fbfamily.py): offline fixtures only, every Facebook read stubbed.
All people fictional."""

import asyncio
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
os.environ["HUNT_OFFLINE"] = "1"
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)

from hunt import circle, collect, detective, fbfamily, fbfree, search  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

case = Case.create("Facebook family test")
case.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
FB = "https://www.facebook.com/dorian.quill.co"
MARA = "https://www.facebook.com/mara.quill.77"
case.add_finding(Finding("facebook", Seed("name", "Dorian Quill"), "Facebook", FB,
                         {"fullname": "Dorian Quill", "location": "Ocala, Florida", "hometown": "Gainesville, Florida"}))
case.add_finding(Finding("instagram", Seed("name", "Dorian Quill"), "Instagram", "https://www.instagram.com/dq_reels/",
                         {"fullname": "Dorian Quill"}))
case.add_finding(Finding("facebook", Seed("name", "Dorian Quill"), "Facebook", MARA,  # same surname, same town; her friends hold his Instagram
                         {"fullname": "Mara Quill", "location": "Ocala, FL", "friends": [{"url": "https://www.instagram.com/dq_reels/"}]}))
case.add_finding(Finding("facebook", Seed("name", "Dorian Quill"), "Facebook", "https://www.facebook.com/tom.quill.9",
                         {"fullname": "Tom Quill", "location": "Seattle, WA"}))  # same surname, another town: not a lead
case.decide(FB, "him")
case.db.commit()

# 1. the About tabs: the embedded JSON's items, and the page's own lines when there is no JSON
FAMILY = """<html><body><script type="application/json">{"require": [{"items": [
 {"title": {"text": "Rhea Quill"}, "subtitle_text": {"text": "Mother"}, "link": {"url": "https://www.facebook.com/rhea.quill?ref=about"}},
 {"title": {"text": "Juno Quill"}, "subtitle_text": {"text": "Daughter"}},
 {"title": {"text": "Sam Ortiz"}, "subtitle_text": {"text": "Brother-in-law"}},
 {"title": {"text": "Pat Lee"}, "subtitle_text": {"text": "Friend"}}]}]}</script></body></html>"""
EDU = "<html><body><div>Studied at Santa Fe College</div><div>Went to Buchholz High School</div></body></html>"
LINES = "<html><body><div>Kai Quill</div><div>Brother</div><div>Ocala</div></body></html>"
assert [(p["name"], p["relation"], p["minor"]) for p in fbfamily.about_people(FAMILY)] == \
    [("Rhea Quill", "mother", False), ("Juno Quill", "daughter", True), ("Sam Ortiz", "brother-in-law", False)]
assert fbfamily.about_people(FAMILY)[0]["url"] == "https://www.facebook.com/rhea.quill"
assert [(p["name"], p["relation"]) for p in fbfamily.about_people(LINES)] == [("Kai Quill", "brother")]
assert fbfamily.about_schools(EDU) == ["Santa Fe College", "Buchholz High School"]
assert fbfamily.about_url("https://www.facebook.com/profile.php?id=42", "about_education") == \
    "https://www.facebook.com/profile.php?id=42&sk=about_education"
pages = {fbfamily.about_url(FB, "about_family_and_relationships"): FAMILY, fbfamily.about_url(FB, "about_education"): EDU}
fetched = []


async def fake_fetch(u):
    fetched.append(u)
    return pages.get(u)


# 2. its posts, one tagging a brother; 3. the comments: a parent with the surname, a stranger's "bro", his own "happy bday sis"
POSTS = [{"url": f"{FB}/posts/1", "posted_at": "2026-03-03T18:00:00", "text": "Lake day with my brother Kai Quill", "media": [],
          "id": "1", "tagged": [{"name": "Kai Quill", "url": "https://www.facebook.com/kai.quill"}]},
         {"url": f"{FB}/posts/2", "posted_at": "2025-11-02T12:00:00", "text": "New truck", "media": [], "id": "2",
          "tagged": ["Lena Park"]}]


async def fake_posts(url, since=None, limit=200, uid=None):
    return POSTS, "2 posts"


async def fake_comments_for(case_, platform, url, emit, **kw):
    assert kw.get("logged_out") is True  # never her signed-in session
    from hunt import posts
    posts._ensure_comments(case_)
    pid = case_.rows("select id from posts where url = ?", f"{FB}/posts/2")[0]["id"]
    posts._comments(case_, pid, {"visible_comments": [
        {"author": "Rhea Quill", "handle": "rhea.quill", "text": "So proud of you son", "posted_at": "2025-11-02T14:00:00"},
        {"author": "Vic Mendez", "handle": "vicm", "text": "love you bro", "posted_at": "2025-11-02T15:00:00"},
        {"author": "Nia Quill", "handle": "nia.q", "text": "nice ride", "posted_at": "2025-11-02T16:00:00"},
        {"author": "Dorian Quill", "handle": "dorian.quill.co", "text": "happy bday sis love you", "reply_to": "nia.q",
         "posted_at": "2025-11-03T09:00:00"}]}, None)
    case_.db.commit()
    return {"read": 4}
fbfamily.fetch, fbfree.posts, collect.comments_for = fake_fetch, fake_posts, fake_comments_for  # noqa: E305

got = asyncio.run(fbfamily.dig(case, FB))
by = {p["name"]: p for p in got["people"]}
assert {"Rhea Quill", "Juno Quill", "Sam Ortiz", "Kai Quill", "Nia Quill", "Mara Quill"} <= set(by), sorted(by)
assert "Vic Mendez" not in by and "Pat Lee" not in by and "Lena Park" not in by and "Tom Quill" not in by, sorted(by)  # slang, friend, no tie, other town
assert by["Kai Quill"]["said"] == 'tagged in their Facebook post of March 3, 2026: "Lake day with my brother Kai Quill"', by["Kai Quill"]
assert by["Kai Quill"]["relation"] == "brother" and by["Kai Quill"]["source_url"] == f"{FB}/posts/1"
assert by["Nia Quill"]["relation"] == "sibling" and by["Nia Quill"]["said"].startswith("their own reply of November 3, 2025"), by["Nia Quill"]  # his own words
assert "Rhea Quill" in by and by["Juno Quill"]["minor"]
assert by["Mara Quill"]["said"] == "Mara Quill shares the surname Quill and the town Ocala with their Facebook account"
for p in got["people"]:  # describe-only, with a link
    assert p["source_url"] and not any(w in p["said"].lower() for w in ("is his", "is her", "confirmed", "proves")), p
# the dig facts: each relative to search, a daughter of unknown age too; the schools and the hometown
facts = {(f["kind"], f["value"]) for f in got["facts"]}
assert ("relative", "Kai Quill") in facts and ("relative", "Juno Quill") in facts, facts
assert ("school", "Santa Fe College") in facts and ("hometown", "Gainesville, Florida") in facts, facts
from hunt.recordsmap import lockin  # noqa: E402
assert "Gainesville, Florida" in lockin.hometowns(case)
# 5. Mara's friends hold his Instagram: a strong tie on it
ig = next(c for c in search.build(case)["candidates"] if c["url"] == "https://www.instagram.com/dq_reels/")
assert any(k["type"] == "relative" and k["url"] == MARA for k in ig["attrs"].get("clues", [])), ig["attrs"].get("clues")
assert got["read"]["ties"] == 1
# the circle keeps them, and the relatives list reads their own lines
assert {p["name"] for p in circle.load(case)["people"]} >= {"Kai Quill", "Rhea Quill"}
rows = {r["name"]: r for r in search.possible_relatives(case, search.build(case)["candidates"])}
assert rows["Kai Quill"]["reasons"][0]["text"].startswith("tagged in their Facebook post of March 3, 2026"), rows["Kai Quill"]
assert rows["Juno Quill"]["said"].endswith("(possible minor)"), rows["Juno Quill"]
# a walled About tab is noted, never an error
pages.clear()
again = asyncio.run(fbfamily.dig(case, FB))
assert again["read"]["about_family_and_relationships"] == "walled"
# in the dig: a Facebook source runs it first, and its relatives lead the moves with their own line
dug = []


async def rec(case_, f, emit):
    dug.append((f["kind"], f["value"], detective._reason(f)))
    return []


async def none(case_, name, emit, learned):
    return "nothing (test)"
detective._run_strategy = none  # noqa: E305
pages.update({fbfamily.about_url(FB, "about_family_and_relationships"): FAMILY})
out = asyncio.run(detective.dig(case, FB, dig_one=rec))
assert out["log"][0]["strategy"] == "facebook_family" and out["log"][0]["paid"], out["log"][:2]
assert dug[0][0] == "relative" and dug[0][2], dug[:3]
# Hunt's own logged-out reads keep who a post tags (with_tags), so fbfamily sees tags without a capture
from pathlib import Path  # noqa: E402
from hunt import facebook  # noqa: E402
answer = [json.loads(x) for x in (Path(__file__).parent.parent / "fixtures/facebook/timeline_with_tags.json").read_text().splitlines() if x.strip()]
items = [fbfree.item(st, "dorian.quill.co") for st in facebook.stories_in(answer)]
tags = {i["url"]: i["tagged"] for i in items}
assert tags["https://www.facebook.com/dorian.quill.co/posts/pfbid0901"] == [
    {"name": "Kai Quill", "url": "https://www.facebook.com/kai.quill"},
    {"name": "Lena Park", "url": "https://www.facebook.com/profile.php?id=100090003"}], tags
assert tags["https://www.facebook.com/dorian.quill.co/posts/pfbid0902"] is None and tags["https://www.facebook.com/dorian.quill.co/posts/pfbid0903"] is None, tags
case2 = Case.create("Facebook tags test")
case2.add_seeds([Seed("name", "Dorian Quill")])
case2.add_finding(Finding("facebook", Seed("name", "Dorian Quill"), "Facebook", FB, {"fullname": "Dorian Quill"}))
case2.db.commit()


async def real_shape_posts(url, since=None, limit=200, uid=None):
    return items, "3 posts"


async def no_comments(*a, **k):
    return {"read": 0}
fbfree.posts, collect.comments_for, fbfamily.fetch = real_shape_posts, no_comments, (lambda u: asyncio.sleep(0, None))  # noqa: E305
fam = asyncio.run(fbfamily.dig(case2, FB))
row = case2.rows("select e.extra from posts p join post_extra e on e.post_id = p.id where p.url like '%pfbid0901'")[0]
assert json.loads(row["extra"])["tagged"][0] == {"name": "Kai Quill", "url": "https://www.facebook.com/kai.quill"}  # in post_extra
kai = next(p for p in fam["people"] if p["name"] == "Kai Quill")
# "my brother" with two people tagged says neither is the brother: the surname is the tie, said as such
assert kai["relation"] == "relative" and kai["post_accounts"] == ["https://www.facebook.com/kai.quill"], kai
assert kai["said"] == 'tagged in their Facebook post of March 3, 2026: "Lake day with my brother" (shares the surname Quill)', kai
assert not any(p["name"] == "Lena Park" for p in fam["people"])  # tagged, no family word, another surname
# an account two people share under the surname: one account, each person a possible relative
case3 = Case.create("Shared account test")
case3.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
for site, url, attrs in [("Facebook", "https://www.facebook.com/jimandrebecca.q", {"fullname": "Jim & Rebecca Quill", "location": "Ocala, FL",
                                                                                   "bio": "Proud parents of three. Married 31 years."}),
                         ("Facebook", "https://www.facebook.com/thequills", {"fullname": "The Quills"}),
                         ("Instagram", "https://www.instagram.com/tomannaquill/", {"fullname": ""}),
                         ("Facebook", "https://www.facebook.com/jo.reyes", {"fullname": "Jo & Ana Reyes"})]:  # another surname: no lead
    case3.add_finding(Finding(site.lower(), Seed("name", "Dorian Quill"), site, url, attrs))
case3.db.commit()
shared = {p["name"]: p for p in fbfamily.joint_people(case3, search.build(case3))}
assert set(shared) == {"Jim Quill", "Rebecca Quill", "The Quills (shared account)", "Tom Quill", "Anna Quill"}, sorted(shared)
assert shared["Jim Quill"]["relation"] == "possible parents" and shared["Tom Quill"]["relation"] == "possible relatives", shared["Jim Quill"]
assert shared["Rebecca Quill"]["said"] == "Jim & Rebecca Quill (Facebook account): a shared account named for two people with their surname"
assert shared["Jim Quill"]["source_url"] == shared["Rebecca Quill"]["source_url"] == "https://www.facebook.com/jimandrebecca.q"  # one account
assert {f["value"] for f in fbfamily.as_facts(list(shared.values()))} == {"Jim Quill", "Rebecca Quill", "Tom Quill", "Anna Quill"}
# a relative's name fits the shared account: two first names never fail it
subj = detective.subject(["Dorian Quill"], relatives=[{"name": "Becky Quill"}])
j = detective.judge(subj, {"url": "u", "name": "Dorian Quill", "friends": ["f"]}, {"f": {"url": "f", "name": "Jim & Rebecca Quill"}})
assert any(t["kind"] == "relative" for t in j["ties"]), j
print("ok")
