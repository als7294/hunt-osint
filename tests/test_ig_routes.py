"""Offline self-check for Instagram's extra routes (igfree): the Wayback Machine's copy of a profile page, Meta's Graph API
Business Discovery, and the merged "what we have" answer when the web route is walled. Fixtures only, no network."""
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-igroutes-")
os.environ.pop("HUNT_IG_GRAPH_TOKEN", None)
import asyncio  # noqa: E402

from hunt import exits, igfree  # noqa: E402

# 1. An archived profile page: the same embedded JSON the live page has
user = {"pk": "4242", "id": "x", "username": "someone", "full_name": "Some One", "biography": "hi", "is_private": False,
        "follower_count": 10, "polaris_ordered_timeline_connection": {"edges": [
            {"node": {"code": "AAA", "pk": "3500000000000000000", "caption": {"text": "first"}, "display_uri": "https://i/1.jpg"}},
            {"node": {"code": "BBB", "pk": "3400000000000000000", "caption": None, "media_type": 2}}]}}
blob = {"require": [["x", {"__bbox": {"result": {"data": {"xig_user_by_username": user}}}}]]}
html = f'<html><script type="application/json" data-sjs>{json.dumps(blob)}</script></html>'
node, page_user = igfree.page_user_from(html)
assert node["username"] == "someone" and str(node["id"]) == "4242" and page_user["pk"] == "4242", node
assert igfree.page_user_from("<html>login</html>") is None
snap = {"at": "2026-10-22T01:13:08+00:00", "node": node, "user": page_user}
posts = igfree.wayback_posts(snap, "someone")
assert [p["url"] for p in posts] == ["https://www.instagram.com/p/AAA/", "https://www.instagram.com/p/BBB/"], posts
assert posts[0]["text"] == "first" and posts[0]["posted_at"][:4] == "2024" and posts[1]["media"] == [], posts
assert posts[0]["seen_in"] == "Wayback Machine capture of 2026-10-22"

# 2. Business Discovery: answers, errors, paging
bd = {"name": "Brand", "followers_count": 5, "media_count": 3, "id": "17841", "media": {
    "data": [{"id": "1", "caption": "new", "timestamp": "2026-11-30T15:20:11+0000", "media_type": "CAROUSEL_ALBUM",
              "permalink": "https://www.instagram.com/p/CCC/", "like_count": 4, "comments_count": 2,
              "children": {"data": [{"media_type": "IMAGE", "media_url": "https://i/a.jpg"},
                                    {"media_type": "VIDEO", "media_url": "https://v/b.mp4"}]}},
             {"id": "2", "caption": "reel", "timestamp": "2026-11-01T00:00:00+0000", "media_type": "VIDEO",
              "permalink": "https://www.instagram.com/reel/DDD/", "media_url": "https://v/d.mp4"}],
    "paging": {"cursors": {"after": "CUR"}, "next": "https://graph…"}}}
assert igfree.graph_answer(200, {"business_discovery": bd}) is bd
for code, kind in ((4, igfree.Blocked), (190, igfree.Blocked), (110, igfree.NotBusiness), (100, igfree.NotBusiness)):
    try:
        igfree.graph_answer(400, {"error": {"code": code, "message": "m"}})
        raise AssertionError(code)
    except kind:
        pass
p = igfree.graph_post(bd["media"]["data"][0], "brand")
assert p["url"] == "https://www.instagram.com/p/CCC/" and p["posted_at"] == "2026-11-30T15:20:11+00:00", p
assert p["media"] == [("image", "https://i/a.jpg"), ("video", "https://v/b.mp4")] and p["likes"] == 4 and p["comments"] == 2
assert igfree.graph_post(bd["media"]["data"][1], "brand")["url"] == "https://www.instagram.com/p/DDD/"
assert igfree.graph_attrs(bd)["followers"] == 5

assert igfree._graph("brand", None, 10) is None  # not set up: no call
os.environ["HUNT_IG_GRAPH_TOKEN"], os.environ["HUNT_IG_GRAPH_ID"] = "t", "1"
calls = []
page2 = {"media": {"data": [{"id": "3", "timestamp": "2026-10-01T00:00:00+0000", "permalink": "https://www.instagram.com/p/EEE/"}],
                   "paging": {"cursors": {"after": "END"}}}}
igfree._graph_get = lambda h, after=None: (calls.append(after), bd if after is None else page2)[1]
attrs, got, complete = igfree._graph("brand", None, 10)
assert calls == [None, "CUR"] and [x["url"][-4:] for x in got] == ["CCC/", "DDD/", "EEE/"] and complete, (calls, got)
calls.clear()
_, got, _ = igfree._graph("brand", "2026-11-15", 10)  # stops at the window, one call
assert calls == [None] and len(got) == 1, (calls, got)


def personal(h, after=None):
    raise igfree.NotBusiness("not a business account")


igfree._graph_get = personal
assert igfree._graph("person", None, 10) is None
igfree._graph_get = lambda h, after=None: (_ for _ in ()).throw(AssertionError("asked again"))
assert igfree._graph("person", None, 10) is None  # remembered: no second call this week
del os.environ["HUNT_IG_GRAPH_TOKEN"]

# 3. Walled everywhere: what the other routes have, newest first, never nothing
igfree._cache_file("walled").parent.mkdir(parents=True, exist_ok=True)
igfree._save("walled", posts=[{"url": "https://www.instagram.com/p/OLD/", "posted_at": "2026-06-01T00:00:00+00:00"}], day="2026-06-02")


def wall(*a, **k):
    raise igfree.Blocked("Instagram refused the logged-out page (Redirected to login page.)")


igfree._posts = wall
igfree._page = wall
igfree._embed = lambda h: {"username": h, "graphql_media": [{"shortcode_media": {
    "shortcode": "NEW", "id": "1", "taken_at_timestamp": 1785000000, "display_url": "https://i/n.jpg"}}]}
igfree._wayback = lambda h: snap
got, complete = asyncio.run(igfree.posts("https://www.instagram.com/walled/"))
assert [p["url"].split("/")[-2] for p in got] == ["NEW", "OLD", "AAA", "BBB"] and complete is False, got
igfree._embed = wall
got, complete = asyncio.run(igfree.posts("walled"))
assert [p["url"].split("/")[-2] for p in got] == ["OLD", "AAA", "BBB"] and not complete, got
igfree._embed = lambda h: None  # the embed says there is no such account
try:
    asyncio.run(igfree.posts("gone"))
    raise AssertionError("expected no account")
except ValueError:
    pass

# profile: page walled, embed walled: the last page read, then the archive
igfree._embed = wall
igfree._save("walled", node={"full_name": "Old Name", "edge_followed_by": {"count": 3}})
a = asyncio.run(igfree.profile("walled"))
assert a["fullname"] == "Old Name" and a["partial"] and "2026-06-02" in a["how"], a
a = asyncio.run(igfree.profile("archived"))
assert a["fullname"] == "Some One" and "Wayback" in a["how"], a
igfree._wayback = lambda h: None
try:
    asyncio.run(igfree.profile("nothing"))
    raise AssertionError("expected Blocked")
except igfree.Blocked:
    pass
assert exits.GAPS["wayback"] >= 4 and "instagram_graph" in exits.BUDGET

# 4. A search never waits on Instagram: with no line free, posts(wait=False) answers from what is quick at once, and
# collect fills the whole list in the background, into the case
import importlib  # noqa: E402

igfree = importlib.reload(igfree)
from hunt import collect  # noqa: E402
from hunt.case import Case  # noqa: E402

igfree._fallback_posts = lambda h, embed=True: [{"url": "https://www.instagram.com/p/QUICK/", "posted_at": "2026-11-01T00:00:00+00:00",
                                                 "text": "", "media": []}]
exits.ready = lambda site: False


def must_not_wait(*a, **k):
    raise AssertionError("waited on Instagram")


igfree._posts = must_not_wait
got, complete = asyncio.run(igfree.posts("busy", wait=False))
assert [p["url"][-6:] for p in got] == ["QUICK/"] and complete is False, got

case = Case("ig fill test", purpose="self-check with made-up accounts")
collect._ensure(case)
full = [{"url": f"https://www.instagram.com/p/F{i}/", "posted_at": f"2026-10-0{i}T00:00:00+00:00", "text": "x", "media": [],
         "handle": "busy"} for i in range(1, 4)]
tries = []


async def later(url, since=None, limit=400, wait=True):
    tries.append(wait)
    if len(tries) == 1:
        raise igfree.Blocked("every line rests")
    return full, True


igfree.posts, collect.FILL_WAIT = later, 0
events = []
url = "https://www.instagram.com/busy/"
new = asyncio.run(collect._fill(case, url, events.append))
assert new == 3 and tries == [True, True], (new, tries)
st = collect._state(case, url)
assert st["filling"] is False and st["complete"] and st["count"] == 3, st
assert events[-1]["found"] == 3 and "background" in events[-1]["note"], events
print("ok")
