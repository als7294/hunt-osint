"""Offline checks for the collect session: the platforms' JSON parsers, true dates from IDs, the write guard, the
accounts vault (never a cookie value out), and collect.account's two-speed, resumable saving with the
steps mocked. No browser starts and nothing goes to the network."""

import asyncio
import json
import os
import stat
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it

import httpx  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server  # noqa: E402
from hunt import browser, collect, posts, vault  # noqa: E402
from hunt.case import Case  # noqa: E402

# True dates: Instagram IDs and shortcodes (checked against posts captioned with their dates), X snowflakes, TikTok
assert collect.id_date("instagram", "4031350056736842788") == "2026-11-16T01:59:57+00:00"  # "on November 15, 2026" (US evening)
assert collect.id_date("instagram", "DfyO4SBDOQk") == collect.id_date("instagram", "4031350056736842788")
assert collect.id_date("x", "1866126483416129936")[:10] == "2024-12-09"
assert collect.id_date("tiktok", "7674383327272520990")[:10] == "2026-08-15"
assert collect.id_date("x", "12") is None and collect.id_date("instagram", None) is None
d = collect.dating("x", {"id": "1866126483416129936", "posted_at": "2024-12-09T14:23:19+00:00", "text": "hi"})
assert d["date_confidence"] == "confirmed", d
assert collect.dating("x", {"id": "1866126483416129936", "posted_at": "2024-12-09T14:23:19+00:00", "text": "#tbt 2019"})["date_confidence"] == "throwback-suspected"
assert collect.dating("x", {"id": "1866126483416129936", "posted_at": "2023-01-01T00:00:00+00:00"})["date_confidence"] == "probable"
assert collect.dating("youtube", {"posted_at": None})["date_confidence"] == "unknown"

# Parsers: each platform's own JSON, found anywhere in a response
IG_V1 = {"data": {"xdt_api__v1__feed__user_timeline_graphql_connection": {"edges": [{"node": {
    "code": "DfyO4SBDOQk", "pk": "4031350056736842788", "taken_at": 1794797997, "caption": {"text": "ferris wheel"},
    "user": {"username": "kestrel_vane88"}, "like_count": 9, "comment_count": 2,
    "image_versions2": {"candidates": [{"url": "https://cdn/s.jpg", "width": 320, "height": 320}, {"url": "https://cdn/b.jpg", "width": 1080, "height": 1080}]},
    "carousel_media": [{"image_versions2": {"candidates": [{"url": "https://cdn/1.jpg", "width": 1080, "height": 1080}]}},
                       {"video_versions": [{"url": "https://cdn/2.mp4", "width": 720, "height": 1280}], "image_versions2": {"candidates": []}}]}}]}}}
[p] = collect.parse("instagram", json.dumps(IG_V1))
assert p["url"] == "https://www.instagram.com/p/DfyO4SBDOQk/" and p["posted_at"].startswith("2026-11-16") and p["text"] == "ferris wheel"
assert p["media"] == [("image", "https://cdn/1.jpg"), ("video", "https://cdn/2.mp4")] and p["thumb"] == "https://cdn/b.jpg" and p["handle"] == "kestrel_vane88"
POLARIS = {"polaris_ordered_timeline_connection": {"edges": [{"node": {"__typename": "XIGPolarisCarouselMedia", "pk": "3972311093091626695",
           "code": "Dcge-SZEe7H", "caption": {"text": "Hey there"}, "display_uri": "https://cdn/p.jpg", "media_type": 8,
           "user": {"username": "kestrel_vane88"}}}, {"node": {"__typename": "XIGPolarisClipsMedia", "pk": "3849917622851310042",
           "code": "DVtp64kkZHa", "caption": None, "display_uri": "https://cdn/r.jpg", "media_type": 2, "user": {"username": "k"}}}]}}
html = f'<html><script type="application/json" data-sjs>{json.dumps(POLARIS)}</script></html>'
a, b = collect.parse_page("instagram", html)
assert a["posted_at"].startswith("2026-08-26") and a["media"] == [("image", "https://cdn/p.jpg")]  # signed out: the date from the ID
assert b["media"] == [("video", "https://www.instagram.com/p/DVtp64kkZHa/")] and b["text"] == ""  # a reel: yt-dlp takes it from its page
assert collect.dating("instagram", a)["date_confidence"] == "probable"
TT = {"itemList": [{"id": "7674383327272520990", "createTime": 1786831634, "desc": "Best choice", "author": {"uniqueId": "vellm", "downloadSetting": 0},
                    "video": {"cover": "https://cdn/c.jpg"}, "stats": {"diggCount": 111, "commentCount": 5}}]}
[t] = collect.parse("tiktok", TT)
assert t["url"] == "https://www.tiktok.com/@vellm/video/7674383327272520990" and t["media"] == [("video", t["url"])] and t["likes"] == 111
X = {"data": {"user": {"result": {"timeline": {"instructions": [{"entries": [{"content": {"itemContent": {"tweet_results": {"result": {
    "__typename": "Tweet", "rest_id": "1866126483416129936", "core": {"user_results": {"result": {"core": {"screen_name": "kv88"}}}},
    "legacy": {"created_at": "Mon Dec 09 14:23:19 +0000 2024", "full_text": "out hiking", "favorite_count": 3, "extended_entities": {"media": [
        {"type": "video", "media_url_https": "https://pbs/v.jpg", "video_info": {"variants": [
            {"content_type": "video/mp4", "bitrate": 256000, "url": "https://video/lo.mp4"},
            {"content_type": "video/mp4", "bitrate": 2176000, "url": "https://video/hi.mp4"},
            {"content_type": "application/x-mpegURL", "url": "https://video/pl.m3u8"}]}},
        {"type": "photo", "media_url_https": "https://pbs/p.jpg"}]}}}}}}}, {"content": {"itemContent": {"tweet_results": {"result": {
    "__typename": "Tweet", "rest_id": "1866126483416129999", "legacy": {"created_at": "Mon Dec 09 15:00:00 +0000 2024", "full_text": "RT",
                                                                         "retweeted_status_result": {}}}}}}}]}]}}}}}
[x] = collect.parse("x", X)  # the repost is not hers
assert x["url"] == "https://x.com/kv88/status/1866126483416129936" and x["posted_at"] == "2024-12-09T14:23:19+00:00"
assert x["media"] == [("video", "https://video/hi.mp4"), ("image", "https://pbs/p.jpg?name=orig")]
FB = "\n".join(json.dumps(c) for c in ({"data": {"node": {"__typename": "Story", "post_id": "1", "url": "https://www.facebook.com/k/posts/1",
       "comet_sections": {"content": {"story": {"message": {"text": "at the lake"}, "attachments": [{"media": {"photo_image": {"uri": "https://fb/1.jpg"}}}]}},
                          "context_layout": {"story": {"creation_time": 1717000000}}}}}}, {"label": "x", "data": {}}))
[f] = collect.parse("facebook", FB)
assert f["text"] == "at the lake" and f["media"] == [("image", "https://fb/1.jpg")] and f["posted_at"].startswith("2024-05-29")

# gallery-dl's metadata dump, one post per id
msgs = [[2, {"post_shortcode": "AAA"}], [3, "https://cdn/a1.jpg", {"post_shortcode": "AAA", "post_id": "11", "date": "2025-01-02 03:04:05",
        "description": "two pics", "extension": "jpg", "username": "kv"}], [3, "https://cdn/a2.mp4", {"post_shortcode": "AAA", "post_id": "11",
        "date": "2025-01-02 03:04:05", "extension": "mp4", "username": "kv"}]]
[g] = collect.gallerydl_items("instagram", msgs)
assert g["url"] == "https://www.instagram.com/p/AAA/" and g["media"] == [("image", "https://cdn/a1.jpg"), ("video", "https://cdn/a2.mp4")]
assert g["posted_at"] == "2025-01-02T03:04:05+00:00"
try:
    collect.gallerydl_items("instagram", [[-1, {"error": "AuthRequired", "message": "login required"}]])
    raise AssertionError("an error message must skip the step")
except collect.Skip:
    pass

# Free first, her signed-in account last (Hunt is free: no paid route); LinkedIn never signed in
assert [n for n, _ in collect.CHAINS["instagram"]] == ["free", "signed"] and [n for n, _ in collect.CHAINS["linkedin"]] == ["free"]
assert collect.window_start("2026-03-04") == "2026-03-04" and collect.window_start(None) < collect.window_start("2099-01-01")
assert collect._canon("instagram", "https://www.instagram.com/kv/reel/AbC_1/?igsh=x") == "https://www.instagram.com/p/AbC_1/"

# Signed-in people search (hunt/insite.py): the platforms' own search answers, read into candidates
from hunt import insite  # noqa: E402
from hunt.seed import Seed  # noqa: E402
assert insite.ig_users({"users": [{"user": {"username": "kv88", "full_name": "K V", "is_private": True}}]}) == \
    [{"username": "kv88", "full_name": "K V", "private": True, "image": None}]
prof = insite.ig_profile({"data": {"user": {"full_name": "K V", "biography": "Tampa runner", "business_address_json": '{"city_name": "Tampa"}',
                                            "edge_followed_by": {"count": 5}, "is_private": False, "business_email": "k@example.com"}}})
assert prof["location"] == "Tampa" and prof["followers"] == 5 and prof["email"] == "k@example.com" and prof["private"] is False
fb = insite.fb_people({"data": {"serpResponse": {"results": {"edges": [{"node": {"entity": {"__typename": "User", "url": "https://www.facebook.com/kv88?__tn__=x",
      "name": "K V", "profile_picture": {"uri": "https://fb/p.jpg"}}, "snippets": [{"text": "Lives in Tampa, Florida"}, {"text": "K V"}]}},
      {"node": {"entity": {"__typename": "Page", "url": "https://www.facebook.com/somepage", "name": "A page"}}}]}}}})
assert fb == [{"url": "https://www.facebook.com/kv88", "full_name": "K V", "image": "https://fb/p.jpg", "snippet": "Lives in Tampa, Florida"}], fb
assert insite.tt_users({"user_list": [{"user_info": {"unique_id": "kv88", "nickname": "K", "signature": "Tampa", "follower_count": 3}}]})[0]["followers"] == 3
assert insite._town([Seed("location", "Tampa, FL")]) == "Tampa" and insite._town([Seed("address", "1 Main St, Tampa, FL 33601")]) == "Tampa"
assert insite._place("Tampa", "u", "runner in tampa")["type"] == "place" and insite._place("Tampa", "u", "Ohio") is None
IGPAGE = {"require": [["x", {"__bbox": {"result": {"data": {"xig_user_by_username": {"username": "kv88", "full_name": "K V",
          "biography": "Coach @ tampa\n🤳 Tiktok 30k+ @ kv_runs\nshop: kvruns.com", "follower_count": 373, "following_count": 10,
          "is_private": False, "bio_links": [{"lynx_url": "https://l.instagram.com/?u=http%3A%2F%2Fkvruns.com%2F&e=x"}], "pronouns": ["she"]}}}}}]]}
f = insite.ig_facts(insite.ig_user([IGPAGE]))
assert f["fullname"] == "K V" and f["links"] == ["http://kvruns.com/"] and "kv_runs" in f["mentions"] and f["bio_sites"] == ["kvruns.com"], f
biz = insite.ig_facts({"username": "kv_shop", "biography": "orders: kv@example.com · call 813-555-0142", "business_email": "Shop@Example.com",
                       "public_phone_country_code": "1", "business_phone_number": "8135550199",
                       "business_address_json": '{"street_address": "1 Main St", "city_name": "Tampa", "zip_code": "33601"}'})
assert biz["emails"] == ["shop@example.com", "kv@example.com"] and biz["phones"] == ["+1 8135550199", "813-555-0142"], biz
assert biz["address"] == "1 Main St, Tampa, 33601" and f["emails"] == [] and f["phones"] == []
t = insite.tt_facts({"user": {"uniqueId": "kv_runs", "nickname": "KV", "signature": "Florida", "bioLink": {"link": "kvruns.com"}},
                     "stats": {"followerCount": 30000, "videoCount": 12}})
assert t["links"] == ["kvruns.com"] and t["posts"] == 12 and "mentions" not in t and t["emails"] == [] == t["phones"]
# Birthdays and LinkedIn read logged out
for t_ in ("birthday boy :)", "Feliz cumpleaños mamá", "feliz cumple!!", "happy bday sis", "Happy 30th 🎂", "B-day dinner"):
    assert insite.is_birthday(t_), t_
for t_ in ("🎂 recipe", "cumplen 10 años de casados"):  # a cake alone, or another word, is not a birthday
    assert not insite.is_birthday(t_), t_
hits = insite.birthday_hits([{"url": "u1", "posted_at": "2022-04-24T05:39:49+00:00", "text": "birthday boy :)"},
                             {"url": "u2", "posted_at": "2022-05-01", "text": "beach day"},
                             {"url": "u3", "posted_at": "2023-04-23", "text": "Happy birthday Dorian!", "by_others": True, "handle": "mom"}], "kv")
assert [(h["url"], h["kind"], h["by"]) for h in hits] == [("u1", "post", "kv"), ("u3", "wish", "mom")], hits
assert insite.bio_birthday("Tampa 🌴 🎂 April 23") == "April 23" and insite.bio_birthday("bday 4/23") == "4/23" and insite.bio_birthday("Tampa") is None
LIPAGE = '<script type="application/ld+json">' + json.dumps({"@graph": [{"@type": "Person", "name": "K V", "jobTitle": ["Coach"],
          "address": {"addressLocality": "Tampa, Florida"}, "worksFor": [{"name": "Acme Gym"}, {"name": "Old Job LLC"}],
          "alumniOf": [{"name": "USF"}], "image": {"contentUrl": "https://media.licdn/p.jpg"}}]}) + "</script>"
li = insite.li_from_page(LIPAGE)
assert li == {"name": "K V", "headline": "Coach", "city": "Tampa, Florida", "employers": ["Acme Gym", "Old Job LLC"], "schools": ["USF"],
              "photo": "https://media.licdn/p.jpg"}, li
lr = insite.li_from_result("K V - Coach - Acme Gym | LinkedIn", "Coach at Acme Gym · Experience: Old Job LLC · Location: Tampa · 500+ connections")
assert lr == {"name": "K V", "headline": "Coach", "employers": ["Acme Gym", "Old Job LLC"], "city": "Tampa"}, lr
# Birthday and LinkedIn ties for search, in circle.tie's shape
assert insite.month_day("2002-04-23") == insite.month_day("April 23") == insite.month_day("23 Apr") == insite.month_day("4/23/2002") == (4, 23)
assert insite.month_day("hello") is None and insite._days_apart((12, 31), (1, 1)) == 1
# Spanish counts the same
for t_, own_ in (("Feliz cumpleaños hermano", False), ("feliz cumple!!", False), ("Hoy es mi cumpleaños", True), ("Hoy cumplo 30 años", True),
                 ("¡Felicidades! 🎂", False), ("cumpleañera 👑", True), ("muchas felicidades en tu día", False)):
    assert insite.is_birthday(t_) and bool(insite.FIRST_PERSON.search(t_)) is own_, t_
assert not insite.is_birthday("feliz día del padre") and not insite.is_birthday("felicidades por el trabajo")
# Portuguese, French and Haitian Creole too (Florida claimants)
for t_, own_ in (("Feliz aniversário, amiga!", False), ("Hoje é meu aniversário 🎉", True), ("Parabéns 🎂", False), ("fiz 30 anos hoje", True),
                 ("Joyeux anniversaire mon frère", False), ("C'est mon anniversaire", True), ("Bon anniv !", False),
                 ("Bòn fèt cheri", False), ("bon fet manmi", False), ("Jodi a se fèt mwen 🎂", True)):
    assert insite.is_birthday(t_) and bool(insite.FIRST_PERSON.search(t_)) is own_, t_
assert not insite.is_birthday("feliz aniversario de bodas") and not insite.is_birthday("gran fèt nan legliz la") and not insite.is_birthday("parabéns pelo trabalho")
U = "https://www.tiktok.com/@kv88"
bt = insite.birthday_ties(U, {"bio_birthday": None, "hits": [
    {"date": "2022-04-24T02:00:00+00:00", "text": "birthday boy :)", "url": "u1", "kind": "post"},
    {"date": "2023-04-23T18:00:00+00:00", "text": "Happy birthday!!", "url": "u2", "kind": "wish"},
    {"date": "2023-07-02T18:00:00+00:00", "text": "happy birthday mom", "url": "u3", "kind": "post"}]}, (4, 23))
assert len(bt) == 1 and bt[0]["for"] and bt[0]["strong"] and bt[0]["kind"] == "birthday" and bt[0]["weight"] >= 3 and bt[0]["to"] == U, bt
assert "2022, 2023" in bt[0]["text"] and "their account" not in bt[0]["text"]
own = insite.birthday_ties(U, {"hits": [{"date": "2022-04-24T05:39:49+00:00", "text": "birthday boy :)", "url": "u1", "kind": "post"}]}, (4, 23))
assert own[0]["for"] and own[0]["strong"] and own[0]["weight"] >= 3  # the account itself, on the day: strong even once
one_wish = insite.birthday_ties(U, {"hits": [{"date": "2023-04-23", "text": "Happy birthday!!", "url": "u2", "kind": "wish"}]}, (4, 23))
assert one_wish[0]["for"] and not one_wish[0]["strong"]  # one wish from someone else: weak
against = insite.birthday_ties(U, {"hits": [{"date": "2021-03-03", "text": "my birthday dinner", "url": "u4", "kind": "post"}]}, (4, 23))
assert len(against) == 1 and not against[0]["for"] and not against[0]["strong"] and against[0]["weight"] < 0 and "March 3" in against[0]["text"]
bio = insite.birthday_ties(U, {"about_birthday": "April 23", "hits": []}, (4, 23))
assert bio[0]["for"] and bio[0]["strong"] and "About section" in bio[0]["text"]
assert insite.same_employer("Acme Gym LLC", "ACME GYM") and insite.same_employer("vellforge shop", "Vell Forge") and not insite.same_employer("Desk", "Vell Forge")
li_t = insite.linkedin_ties("https://www.linkedin.com/in/kv/", {"employers": ["Acme Gym"], "city": "Tampa, Florida", "walled": True},
                            ["Acme Gym LLC"], ["Tampa"])
assert li_t[0]["for"] and li_t[0]["strong"] and li_t[0]["kind"] == "linkedin" and "search result" in li_t[0]["text"]
assert insite.linkedin_ties("u", {"employers": ["Acme Gym"], "city": "Ohio"}, ["Acme Gym"], ["Tampa"])[0]["strong"] is False
assert insite.linkedin_ties("u", {"employers": ["Other Co"], "city": "Tampa"}, ["Acme Gym"], ["Tampa"]) == []  # a city alone proves nothing
assert "tiktok" in collect.SIGNED_OUT_ONLY and "linkedin" in collect.SIGNED_OUT_ONLY  # profile opens that show the viewer

# The write guard: likes, follows, comments, messages, Story views never leave the Hunt Browser; reads do
for url in ("https://www.instagram.com/api/v1/web/likes/1/like/", "https://www.instagram.com/api/v1/friendships/create/1/",
            "https://www.instagram.com/api/v1/stories/reel/seen", "https://x.com/i/api/graphql/abc/FavoriteTweet",
            "https://www.tiktok.com/api/commit/follow/user/", "https://www.facebook.com/ajax/add_friend/action/"):
    assert browser.blocked(url), url
assert browser.blocked("https://www.facebook.com/api/graphql/", "fb_api_req_friendly_name=CometUFIFeedbackReactMutation&doc_id=1", "POST")
for url in ("https://x.com/i/api/graphql/abc/UserTweets", "https://www.instagram.com/api/graphql", "https://www.tiktok.com/api/post/item_list/"):
    assert not browser.blocked(url, "fb_api_req_friendly_name=ProfileCometTimelineFeedRefetchQuery", "POST"), url

# The accounts vault: status from the browser's cookies, never their values
SECRET = "SECRET-COOKIE-VALUE"
FAKE = [{"name": "sessionid", "value": SECRET, "domain": ".instagram.com", "path": "/", "expires": 4102444800, "secure": True},
        {"name": "c_user", "value": SECRET, "domain": ".facebook.com", "path": "/", "expires": 1000, "secure": True},  # expired
        {"name": "csrftoken", "value": SECRET, "domain": ".x.com", "path": "/", "expires": -1, "secure": True}]


async def fake_cookies():
    return list(FAKE)
vault._cookies = fake_cookies
checked = []


async def fake_live(p):
    checked.append(p)
    return p == "instagram"  # Instagram's home page asks for a password: the session lapsed
vault._live = fake_live
st = {s["platform"]: s["status"] for s in asyncio.run(vault.status())}
assert st["instagram"] == "connected" and st["facebook"] == "reconnect" and st["x"] == "not_connected" and len(st) == 9 and st["google"] == "not_connected", st
vault.mark("instagram", "reconnect")
assert {s["platform"]: s["status"] for s in asyncio.run(vault.status())}["instagram"] == "reconnect"
vault.mark("instagram", None)
full = {s["platform"]: s for s in asyncio.run(vault.status(check=True))}  # Settings' "check now"
assert set(checked) == {"instagram"} and full["instagram"]["status"] == "reconnect", full["instagram"]
assert "signed Hunt out" in full["instagram"]["message"] and "Sign in" in full["instagram"]["message"]  # plain words, never silent
assert full["x"]["message"].startswith("Not signed in") and full["facebook"]["status"] == "reconnect"
vault.mark("instagram", None)
assert asyncio.run(vault.had_session("facebook")) and not asyncio.run(vault.had_session("tiktok"))
vault.mark("instagram", "reconnect")
gone = FAKE.pop(0)  # Instagram deletes a dead session's cookie: Settings still says "signed Hunt out"
assert {s["platform"]: s["status"] for s in asyncio.run(vault.status())}["instagram"] == "reconnect"
FAKE.insert(0, gone)  # the same dead session back: still out
assert {s["platform"]: s["status"] for s in asyncio.run(vault.status())}["instagram"] == "reconnect"
FAKE.insert(0, gone | {"value": "A-NEW-SIGN-IN"})  # she signs in again in the panel: connected, no ceremony
FAKE.pop(1)
assert {s["platform"]: s["status"] for s in asyncio.run(vault.status())}["instagram"] == "connected"
assert "A-NEW-SIGN-IN" not in vault.STATE.read_text() and SECRET not in vault.STATE.read_text()
FAKE[0] = gone
path = asyncio.run(vault.export("instagram"))
assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and SECRET in open(path).read() and open(path).read().startswith("# Netscape")
assert asyncio.run(vault.export("x")) is None

TOKEN, PORT = "test-token", 8125
BASE = f"http://127.0.0.1:{PORT}"
JSON = {"origin": BASE, "content-type": "application/json"}
c = TestClient(server.make_app(TOKEN, PORT), base_url=BASE, follow_redirects=False).__enter__()
assert c.get(f"/login?t={TOKEN}").status_code == 303
r = c.get("/api/accounts")
assert r.status_code == 200 and {a["platform"] for a in r.json()} >= {"instagram", "tiktok", "snapchat", "youtube"}, r.text
assert SECRET not in r.text and "sessionid" not in r.text  # no route ever returns a cookie
cleared = []


async def fake_disconnect(p):
    cleared.append(p)
vault.disconnect = fake_disconnect
r = c.post("/api/accounts/instagram/disconnect", headers=JSON)
assert r.status_code == 200 and cleared == ["instagram"] and SECRET not in r.text
assert c.post("/api/accounts/myspace/disconnect", headers=JSON).status_code == 404
assert c.post("/api/browser/tabs", json={"platform": "myspace"}, headers=JSON).status_code == 400
assert c.post("/api/browser/tabs", json={"url": "file:///etc/passwd"}, headers=JSON).status_code == 400
assert c.get("/api/browser/nope/stream").status_code == 404

# The live panel's WebSocket keeps the guard's rules itself: sign-in cookie, own origin, allowed host
from starlette.websockets import WebSocketDisconnect  # noqa: E402
WSH = {"host": "127.0.0.1:8125", "cookie": f"hunt={TOKEN}"}  # the test client sends neither over a WebSocket by itself
for headers, code in ((WSH | {"origin": "http://evil.example"}, 4403), (WSH | {"origin": BASE, "host": "evil.example:8125"}, 4403),
                      (WSH | {"origin": BASE, "cookie": "hunt=wrong"}, 4403), (WSH | {"origin": BASE}, 4404)):
    try:
        with c.websocket_connect("/api/browser/nope/ws", headers=headers):
            raise AssertionError("must not open")
    except WebSocketDisconnect as e:
        assert e.code == code, (headers, e.code)
anon = TestClient(server.make_app(TOKEN, PORT), base_url=BASE)
try:
    with anon.websocket_connect("/api/browser/nope/ws", headers={"origin": BASE, "host": "127.0.0.1:8125"}):
        raise AssertionError("no cookie: must not open")
except WebSocketDisconnect as e:
    assert e.code == 4403

# Connect by password: the answers, the checks, and the password never coming back
seen_pw = []


async def fake_connect(platform, user, pw, wait=30):
    seen_pw.append(pw)
    return {"status": "code", "how": "the code texted to the phone ending 43", "message": "Instagram wants a code"}
vault.connect = fake_connect
r = c.post("/api/accounts/instagram/connect", json={"username": "kv88", "password": "made-up-pass"}, headers=JSON)
assert r.status_code == 200 and r.json()["status"] == "code" and "made-up-pass" not in r.text and seen_pw == ["made-up-pass"]
assert c.post("/api/accounts/instagram/connect", json={"username": "kv88"}, headers=JSON).status_code == 400
assert c.post("/api/accounts/linkedin/connect", json={"username": "a", "password": "b"}, headers=JSON).status_code == 404
assert c.post("/api/accounts/tiktok/connect/code", json={"code": "123456"}, headers=JSON).status_code == 409  # nothing waiting
for said in ("Sorry, your password was incorrect. Please double-check your password.", "The password that you've entered is incorrect.",
             "Incorrect account or password", "The email address or mobile number you entered isn't connected to an account."):
    assert vault.WRONG.search(said), said
for said in ("Enter the 6-digit code we sent to the number ending in 43", "Enter the code from your authentication app"):
    assert vault.CODE_TEXT.search(said), said
for said in ("Drag the slider to fit the puzzle", "Was this you?", "We noticed unusual activity"):
    assert vault.HUMAN.search(said), said
assert not vault.WRONG.search("Forgot password?") and not vault.HUMAN.search("Log in to Instagram")
assert vault._scrub("fill('made-up-pass') timed out", "made-up-pass") == "fill('•••') timed out"

collect.MAX_COMMENT_POSTS = 0  # comments have their own check below; nothing here goes to the network

# collect.account: listing chain, two speeds, posts after the injury first, resumable, no paid step without a key
case = Case("collect test", purpose="self-check with made-up accounts")
URL = "https://www.tiktok.com/@kestrel_vane88"
LISTED = [{"url": f"https://www.tiktok.com/@kestrel_vane88/video/{7600000000000000000 + i}", "posted_at": f"2026-0{m}-15T12:00:00+00:00",
           "text": f"post {i}", "media": [("image", f"https://cdn/{i}.jpg")], "id": str(7600000000000000000 + i), "thumb": f"https://cdn/t{i}.jpg"}
          for i, m in enumerate((1, 3, 5, 7))]
calls = []


async def free_step(case_, platform, url, emit):
    calls.append("free")
    raise collect.Skip("tool broke")


async def browser_step(case_, platform, url, emit):
    calls.append("browser")
    return LISTED, True
collect.CHAINS["tiktok"] = [("free", free_step), ("browser", browser_step)]
fetched = []


def cdn(request: httpx.Request):
    if request.url.path.startswith("/api/comment/"):  # TikTok's comment list: none on these made-up posts
        return httpx.Response(200, json={"comments": [], "has_more": 0})
    fetched.append(request.url.path)
    return httpx.Response(200, content=b"img" + request.url.path.encode(), headers={"content-type": "image/jpeg"})
real_init = httpx.AsyncClient.__init__
httpx.AsyncClient.__init__ = lambda self, **kw: real_init(self, transport=httpx.MockTransport(cdn), **kw)
events = []
out = asyncio.run(collect.account(case, URL, events.append, injury="2026-04-01", media=True))  # she asked to preserve files
# from her start date on (May, July), plus the newest post before it (March) with its metadata and cover only; January is not kept
assert out["listed"] == 3 and out["new"] == 3 and out["saved"] == 2 and out["total"] == 2 and out["via"] == ["browser"], out
assert calls == ["free", "browser"]
full = [p for p in fetched if not p.startswith("/t")]
assert set(fetched[:3]) == {"/t1.jpg", "/t2.jpg", "/t3.jpg"} and "/t0.jpg" not in fetched and "/1.jpg" not in fetched, fetched  # thumbnails first
assert full[:2] == ["/3.jpg", "/2.jpg"], full  # after the injury first, newest first
notes = [e["note"] for e in events if e.get("type") == "source" and "saved" in e.get("note", "")]
assert any("2 of 2 saved" in n for n in notes), notes
rows = {r["url"][-1]: json.loads(r["extra"]) for r in case.rows("select p.url, e.extra from posts p join post_extra e on e.post_id = p.id")}
assert sorted(rows) == ["1", "2", "3"] and rows["1"]["last_before_start"] and rows["1"]["thumbnail"].startswith("evidence/") \
    and not any(r.get("last_before_start") for k, r in rows.items() if k != "1"), rows
extra = rows["2"]
assert extra["state"] == "done" and extra["thumbnail"].startswith("evidence/") and extra["true_date"] and extra["date_confidence"] in ("confirmed", "probable")
assert len(case.rows("select 1 from media")) == 2
# a second run lists nothing again (complete within a day) and fetches nothing new
fetched.clear()
calls.clear()
out = asyncio.run(collect.account(case, URL, events.append, injury="2026-04-01", media=True))
assert calls == [] and fetched == [] and out["new"] == 0 and len(case.rows("select 1 from media")) == 2, (calls, fetched, out)
# a post added to the listing later is the only one fetched when asked afresh
LISTED.append({"url": "https://www.tiktok.com/@kestrel_vane88/video/7600000000000000099", "posted_at": "2026-08-01T00:00:00+00:00",
               "text": "new", "media": [("image", "https://cdn/99.jpg")]})
out = asyncio.run(collect.account(case, URL, events.append, injury="2026-04-01", fresh=True, media=True))
assert out["new"] == 1 and [p for p in fetched if not p.startswith("/t")] == ["/99.jpg"], fetched
# MediaPuller (media=True) reads posts and files only: no comments, sounds, tagged posts or slide text unless asked
import hunt.sounds as _snd_
ran_, saved_fns_ = [], (collect.comments_for, _snd_.fill, collect.tagged_posts, collect.slide_text)


async def _cm_(*a, **k):
    ran_.append("comments"); return {"read": 0, "posts": 0, "kept": 0, "how": ""}  # noqa: E702


async def _sd_(*a, **k):
    ran_.append("sounds"); return {}  # noqa: E702


async def _tg_(*a, **k):
    ran_.append("tagged"); return {}  # noqa: E702
collect.comments_for, _snd_.fill, collect.tagged_posts = _cm_, _sd_, _tg_
collect.slide_text = lambda *a, **k: ran_.append("slides") or {}
mp_ = asyncio.run(collect.account(Case("mediapuller skip", purpose="self-check"), URL, events.append, media=True))
assert ran_ == [] and mp_["saved"] == 5 and set(mp_["timing"]) >= {"listing", "thumbnails", "media", "total"} \
    and "comments" not in mp_["timing"], (ran_, mp_)
mp_ = asyncio.run(collect.account(Case("mediapuller extras", purpose="self-check"), URL, events.append, media=True, extras=True))
assert sorted(ran_) == ["comments", "slides", "sounds", "tagged"] and "comments" in mp_["timing"], ran_
collect.comments_for, _snd_.fill, collect.tagged_posts, collect.slide_text = saved_fns_
# by default: post details and each post's display image only, as its one media row; no video or full-size file
dcase = Case("collect details test", purpose="self-check with made-up accounts")
fetched.clear()
out = asyncio.run(collect.account(dcase, URL, events.append))
assert out["listed"] == 5 and sorted(fetched) == ["/99.jpg", "/t0.jpg", "/t1.jpg", "/t2.jpg", "/t3.jpg"], fetched  # covers, and a photo's own display image
kinds = [r["kind"] for r in dcase.rows("select kind from media")]
assert len(kinds) == out["saved"] and set(kinds) <= {"image", "cover"} and collect.pending(dcase, URL) == [], kinds
assert "no video or full-size files" in dcase.rows("select note from runs")[-1]["note"]
assert any(e.get("note") == "covers saved" and e.get("covers") == out["saved"] for e in events)  # footage starts its pass here
# Full dates, always: the ID's when the platform shows none, and how each was got
rows = {r["url"]: (r["posted_at"], json.loads(r["extra"])) for r in case.rows("select p.url, p.posted_at, e.extra from posts p join post_extra e on e.post_id = p.id")}
when, ex = rows["https://www.tiktok.com/@kestrel_vane88/video/7600000000000000099"]
assert when == "2026-08-01T00:00:00+00:00" and ex["date_how"].startswith("the platform's own timestamp") and ex["handle"] == "kestrel_vane88", ex
pid, _ = collect.save_meta(case, "instagram", "https://www.instagram.com/kv88/", {"url": "https://www.instagram.com/p/DfyO4SBDOQk/", "posted_at": None,
                           "text": "x", "media": [], "id": "4031350056736842788", "date_from_id": True}, "test")
when, ex = case.rows("select p.posted_at, e.extra from posts p join post_extra e on e.post_id = p.id where p.id = ?", pid)[0].values()
assert when == "2026-11-16T01:59:57+00:00" and "decoded from the post's ID" in json.loads(ex)["date_how"] and json.loads(ex)["handle"] == "kv88"

# a relative date ("1 day ago") is never stored: the date comes from the video's ID in its address
pid, _ = collect.save_meta(case, "tiktok", URL, {"url": "https://www.tiktok.com/@kestrel_vane88/video/7600000000000000123", "posted_at": "1 day ago",
                           "text": "y", "media": []}, "test")
when, ex = case.rows("select p.posted_at, e.extra from posts p join post_extra e on e.post_id = p.id where p.id = ?", pid)[0].values()
assert when == "2026-01-27T11:21:31+00:00" and "decoded from the post's ID" in json.loads(ex)["date_how"], (when, ex)

# real TikTok videos: with only a relative date shown ("3d ago"), the video's ID
# gives the date and time; the ID marks the upload's start, so it is within a minute before TikTok's own timestamp
from datetime import datetime as _dt  # noqa: E402
real = "https://www.tiktok.com/@vellmedia/video/7674383327272520990"
pid, _ = collect.save_meta(case, "tiktok", "https://www.tiktok.com/@vellmedia", {"url": real, "posted_at": "3d ago", "text": "", "media": []}, "test")
when, ex = case.rows("select p.posted_at, e.extra from posts p join post_extra e on e.post_id = p.id where p.id = ?", pid)[0].values()
assert when.startswith("2026-08-15") and "decoded from the post's ID" in json.loads(ex)["date_how"], when
for vid, ts in (("7674383327272520990", 1786831634), ("7570269812627180830", 1762590853)):  # TikTok's own timestamps
    gap = ts - _dt.fromisoformat(collect.id_date("tiktok", vid)).timestamp()
    assert 0 <= gap <= 90, (vid, gap)

# Comments: only the ones that matter, with a count of the rest
words = collect._relevant(["sport", "lifting"])
owner_c = {"handle": "kv88", "text": "thank you!!"}
for c_, keep in ((owner_c, True), ({"handle": "a", "text": "Happy birthday!! 🎂🎉"}, False), ({"handle": "b", "text": "😍😍"}, False),
                 ({"handle": "c", "text": "Didn't you hurt your back? How are you at the gym already"}, True),
                 ({"handle": "e", "text": "que bonita, ¿ya no te duele la espalda?"}, True), ({"handle": "f", "text": "nice deadlift 💪"}, True)):
    assert collect.keep_comment(c_, "kv88", words) is keep, c_
for text, keep in (("Happy birthday dad!! love you", True), ("feliz cumple tía", True), ("congrats on 10 years at Brightline", True),
                   ("turning 40 looks good on you", True), ("nice pic", False), ("🔥🔥", False)):
    assert collect.identity_comment({"text": text}) is keep, text  # who they are, kept beside keep_comment's own
got = collect._ytdlp_comments({"comments": [{"author": "@kv88", "text": "thanks", "timestamp": 1786831634, "parent": "root", "author_is_uploader": True},
                                            {"author": "@x", "text": "happy bday", "timestamp": 1786831700, "parent": "root"},
                                            {"author": "@y", "text": "you were lifting heavy yesterday", "timestamp": 1786831800, "parent": "7"}]}, "u")
assert [g["handle"] for g in got] == ["kv88", "x", "y"] and got[2]["reply_to"] == "7" and got[0]["posted_at"].startswith("2026-08-15")
from hunt import insite as ins2  # noqa: E402
hl = ins2.highlight_item({"pk": "3100", "taken_at": 1786831634, "image_versions2": {"candidates": [{"url": "https://cdn/h.jpg", "width": 1, "height": 1}]}},
                         "kv88", "highlight:1799", "Gym")
assert hl["url"] == "https://www.instagram.com/kv88/#highlight-1799-3100" and "/stories/" not in hl["url"] and hl["kind"] == "highlight"
assert hl["posted_at"].startswith("2026-08-15") and hl["media"] == [("image", "https://cdn/h.jpg")] and hl["text"] == "Gym"


# Facebook: About lines, comments from the page's own JSON, Apify video items
ab = insite.fb_about_text("Intro\nWorks at Acme Gym\nStudied Nursing at USF\nLives in Tampa, Florida\nFrom Miami, Florida\nMarried to Jo V\n"
                          "Birthday\nApril 23")
assert ab == {"city": "Tampa, Florida", "hometown": "Miami, Florida", "work": ["Acme Gym"], "education": ["USF"], "relationship": "Married to Jo V",
              "birthday": "April 23"}, ab
fc = insite.fb_comment_nodes({"data": {"node": {"comments": {"edges": [{"node": {"__typename": "Comment", "id": "c1", "body": {"text": "back at the gym?"},
      "author": {"name": "Jo V", "url": "https://www.facebook.com/jo.v"}, "created_time": 1786831634}}]}}}})
assert fc[0]["handle"] == "jo.v" and fc[0]["posted_at"].startswith("2026-08-15") and fc[0]["text"] == "back at the gym?"

assert collect.handle("https://www.facebook.com/people/Jo-V/100012345/") == "100012345" == collect.handle("https://www.facebook.com/profile.php?id=100012345")
assert collect.handle("https://www.tiktok.com/@kv88") == "kv88"

# The collect route: a job over the case's confirmed accounts, and its status with the Apify money
case.decide(URL, "him")
r = c.post(f"/api/cases/{case.name}/collect", json={}, headers=JSON)
assert r.status_code == 200 and "job" in r.json(), r.text
for _ in range(100):
    if any('"done"' in l for l in c.get(f"/api/jobs/{r.json()['job']}/events").text.splitlines()):
        break
s = c.get(f"/api/cases/{case.name}/collect").json()
assert "apify" not in s and "estimates" not in s and {a["account_url"]: a["posts"] for a in s["accounts"]}[URL] >= 5, s
assert c.post(f"/api/cases/{case.name}/collect", json={"accounts": ["javascript:alert(1)"]}, headers=JSON).status_code == 400
# The circle session's reads: followers (with mutuals), likers counted across recent posts, follows; never raise
from hunt import insite as _ins  # noqa: E402
IGAPI = {"/api/v1/users/web_profile_info/?username=aunt_kv": {"data": {"user": {"id": "11"}}},
         "/api/v1/users/web_profile_info/?username=cousin_b": {"data": {"user": {"id": "22"}}},
         "/api/v1/friendships/11/followers/?count=50": {"users": [{"username": "kv88", "full_name": "K V"}, {"username": "x1"}], "next_max_id": "p2"},
         "/api/v1/friendships/11/followers/?count=50&max_id=p2": {"users": [{"username": "x2", "full_name": "X Two"}]},
         "/api/v1/friendships/11/following/?count=50": {"users": [{"username": "kv88"}]},
         "/api/v1/feed/user/11/?count=12": {"items": [{"pk": "101"}, {"pk": "102"}]},
         "/api/v1/media/101/likers/": {"users": [{"username": "cousin_b", "full_name": "B"}, {"username": "x1"}]},
         "/api/v1/media/102/likers/": {"users": [{"username": "cousin_b", "full_name": "B"}]},
         "/api/v1/friendships/22/following/?count=50&query=aunt_kv": {"users": [{"username": "aunt_kv"}]},
         "/api/v1/friendships/22/following/?count=50&query=kv88": {"users": []}}
asked = []


async def fake_get(t, path, headers):
    asked.append(path)
    if path not in IGAPI:
        raise RuntimeError("HTTP 400 (a private list)")
    return IGAPI[path]


async def direct(fn, *a, **k):
    return await fn(*a, **k)


async def tab_stub(self):
    return None


async def yes(p):
    return True
_ins._get_json, _ins.browser.call, _ins.CircleReads._tab, _ins.vault.connected = fake_get, direct, tab_stub, yes
_ins.browser.pause = lambda *a: asyncio.sleep(0)
r = collect.circle_reads(case)
AUNT = "https://www.instagram.com/aunt_kv/"
f = asyncio.run(r.followers(AUNT))
assert [(p["handle"], p["follows_back"]) for p in f] == [("kv88", True), ("x1", False), ("x2", False)], f
lk = asyncio.run(r.likers(AUNT, 60))
assert lk[0]["handle"] == "cousin_b" and lk[0]["count"] == 2 and lk[0]["name"] == "B", lk
assert asyncio.run(r.follows("https://www.instagram.com/cousin_b/", AUNT)) is True
assert asyncio.run(r.follows("https://www.instagram.com/cousin_b/", "https://www.instagram.com/kv88/")) is False
assert asyncio.run(r.follows("https://www.tiktok.com/@a", AUNT)) is None
assert asyncio.run(r.followers("https://www.instagram.com/locked_one/")) == [] and r.notes  # a private list: [] and a note
# Facebook friends: signed in only (one short visit), a hidden list is "not listed", a locked profile "private"
fb_seen = []


async def fake_fb_friends(url):
    fb_seen.append(url)
    if "locked" in url:
        return [], "private"
    if "hidden" in url:
        return [], "not listed"
    return [{"handle": "kv88", "name": "K V", "url": "https://www.facebook.com/kv88", "follows_back": None, "private": None}], ""
_ins._fb_friends = fake_fb_friends
assert asyncio.run(r.followers("https://www.facebook.com/aunt.kv"))[0]["handle"] == "kv88" and r.status["https://www.facebook.com/aunt.kv"] == "listed"
assert asyncio.run(r.followers("https://www.facebook.com/locked.one")) == [] and r.status["https://www.facebook.com/locked.one"] == "private"
assert asyncio.run(r.followers("https://www.facebook.com/hidden.one")) == [] and r.status["https://www.facebook.com/hidden.one"] == "not listed"
assert asyncio.run(r.follows("https://www.facebook.com/aunt.kv", "https://www.facebook.com/kv88")) is True and fb_seen.count("https://www.facebook.com/aunt.kv") == 1
assert asyncio.run(r.follows("https://www.facebook.com/hidden.one", "https://www.facebook.com/kv88")) is None
assert insite.fb_friend_nodes({"data": {"node": {"__typename": "User", "url": "https://www.facebook.com/aunt.kv", "name": "Aunt"},
                                             "friends": [{"__typename": "User", "url": "https://www.facebook.com/kv88?x=1", "name": "K V"}]}}, "aunt.kv") == \
    [{"handle": "kv88", "name": "K V", "url": "https://www.facebook.com/kv88", "follows_back": None, "private": None}]
assert all(p.startswith("/api/v1/") and "like/" not in p for p in asked)  # reads only
assert browser.blocked("https://www.instagram.com/api/v1/media/101/like/") and not browser.blocked("https://www.instagram.com/api/v1/media/101/likers/")

# Not signed in: no free route lists followers or likers; "private" is still told from "not listed", and said
async def fake_profile(url):
    return {"private": "locked" in url}
_ins.vault.connected = lambda p: asyncio.sleep(0, result=False)
_ins.profile = fake_profile
r2 = collect.circle_reads(case)
assert asyncio.run(r2.followers("https://www.instagram.com/locked_one/")) == [] and r2.status["https://www.instagram.com/locked_one/"] == "private"
assert asyncio.run(r2.followers("https://www.instagram.com/quiet_one/")) == [] and r2.status["https://www.instagram.com/quiet_one/"] == "not listed"
assert asyncio.run(r2.follows("https://www.instagram.com/aunt_kv2/", "https://www.instagram.com/kv88/")) is None
r3 = collect.circle_reads(case)
assert asyncio.run(r3.likers("https://www.facebook.com/aunt.kv", 10)) == [] and any("reacted" in n for n in r3.notes)
assert asyncio.run(r3.followers("https://www.facebook.com/aunt.kv")) == [] and r3.status["https://www.facebook.com/aunt.kv"] == "unavailable"  # not signed in
print("ok")

# Instagram's free route: the logged-out post list's own nodes in the Post shape, the date from the media id
from hunt import igfree  # noqa: E402
ip = igfree.post({"code": "DfyO4SBDOQk", "pk": "4031350056736842788", "caption": {"text": "Still got it"}, "media_type": 8,
                  "product_type": "carousel_container", "display_uri": "https://cdn/ig.jpg", "carousel_media_count": 3}, "kv88")
assert ip["url"] == "https://www.instagram.com/p/DfyO4SBDOQk/" and ip["posted_at"] == "2026-11-16T01:59:57+00:00" and ip["media"] == [("image", "https://cdn/ig.jpg")]
# the embed route's posts (dates from the timestamp, else the id), and the daily cache: a second read asks nothing,
# the next day only what's newer than the newest post held
ep = igfree.embed_post({"shortcode_media": {"shortcode": "DfyO4SBDOQk", "id": "4031350056736842788", "is_video": False, "display_url": "https://cdn/e.jpg",
                        "edge_media_to_caption": {"edges": [{"node": {"text": "Favorite place"}}]}, "edge_liked_by": {"count": 37}}}, "kv88")
assert ep["posted_at"] == "2026-11-16T01:59:57+00:00" and ep["text"] == "Favorite place" and ep["likes"] == 37 and ep["media"] == [("image", "https://cdn/e.jpg")]
assert igfree._context('x "contextJSON":"{\\"context\\":{\\"username\\":\\"kv88\\"}}" y')["context"]["username"] == "kv88"
_ig_calls, _ig_new = [], [[{"url": "https://www.instagram.com/p/B/", "posted_at": "2026-11-02T00:00:00+00:00"},
                           {"url": "https://www.instagram.com/p/A/", "posted_at": "2026-11-01T00:00:00+00:00"}], True, False]


def _fake_exits(site, fn):
    _ig_calls.append(site)
    return ({"is_private": False}, {"id": "9", "polaris_ordered_timeline_connection": {}}) if len(_ig_calls) % 2 else tuple(_ig_new)
_saved_ig = igfree._via_exits, igfree._offline
igfree._via_exits, igfree._offline = _fake_exits, lambda: None
got, done = igfree._posts("kv_cache", None, 400)
assert len(got) == 2 and done and len(_ig_calls) == 2
assert igfree._posts("kv_cache", None, 400) == (got, True) and len(_ig_calls) == 2  # read within 6 h: nothing asked
igfree._save("kv_cache", page_at=0, posts_at=0)  # a day later: only what's newer
import time as _time  # noqa: E402
_7h = {"at": _time.time() - 7 * 3600}  # 7 hours on: the post list is read again, the profile page is still reused
assert not igfree._fresh(_7h, "at", igfree.POSTS_TTL) and igfree._fresh(_7h, "at", igfree.PROFILE_TTL)
assert not igfree._fresh({}, "at", igfree.PROFILE_TTL), "a cache from before the timestamps is stale"
_ig_new[:] = [[{"url": "https://www.instagram.com/p/C/", "posted_at": "2026-11-03T00:00:00+00:00"}], True, True]
got2, done2 = igfree._posts("kv_cache", None, 400)
assert [p["url"][-2] for p in got2] == ["C", "B", "A"] and done2 and len(_ig_calls) == 4, got2
igfree._via_exits, igfree._offline = _saved_ig
assert igfree.post({"code": "x"}, "kv88") is None and igfree._attrs({"full_name": "K V", "is_private": False, "edge_followed_by": {"count": 5}, "pk": 7})["followers"] == 5
print("ok")

# TikTok: a listing that fails on the handle ("unable to extract secondary user ID") is asked again by secUid
_tt_calls = []


async def _fake_tt_run(platform, argv, stop=None):
    _tt_calls.append(argv[-1])
    if argv[-1].startswith("tiktokuser:"):
        return [json.dumps({"url": "https://www.tiktok.com/@kv_sec/video/7674383327272520990", "channel_id": "MS4wLjABAAAAkv",
                            "id": "7674383327272520990", "timestamp": 1786831634})], "", 0  # -j: one post a line
    return [], "ERROR: [TikTok] kv_sec: Unable to extract secondary user ID", 1
_saved_tt = collect.public._run, collect._secuid
collect.public._run = _fake_tt_run
collect._secuid = lambda h: asyncio.sleep(0, result="MS4wLjABAAAAkv")
tt_items, tt_done = asyncio.run(collect._ytdlp_list("tiktok", "https://www.tiktok.com/@kv_sec", None))
assert tt_done and len(tt_items) == 1 and _tt_calls == ["https://www.tiktok.com/@kv_sec", "tiktokuser:MS4wLjABAAAAkv"], _tt_calls
# the first PAGE posts are handed on while the rest are still being listed
_pages = []
async def _fake_tt_many(platform, argv, stop=None):
    lines = [json.dumps({"url": f"https://www.tiktok.com/@kv_sec/video/76743833272725{n:05d}", "id": f"76743833272725{n:05d}"}) for n in range(30)]
    for i, line in enumerate(lines):
        assert not stop(line)
        if i == collect.PAGE - 1:
            assert len(_pages) == 1 and len(_pages[0]) == collect.PAGE  # handed on before the rest
    return lines, "", 0
collect.public._run = _fake_tt_many
many, _ = asyncio.run(collect._ytdlp_targets("tiktok", ["https://www.tiktok.com/@kv_sec"], None, _pages.append))
assert len(many) == 30 and len(_pages) == 1, (len(many), len(_pages))
# YouTube: a tab whose yt-dlp went out a dead exit prints "null" (2026-12-17): that tab is skipped, the others still list
async def _fake_yt(platform, argv, stop=None):
    if argv[-1].endswith("/videos"):
        return ["null"], "ERROR: SocksHTTPSConnection refused", 1
    return [json.dumps({"entries": [{"url": "https://www.youtube.com/shorts/abcdefghijk", "id": "abcdefghijk", "title": "hi"}]})], "", 0
collect.public._run = _fake_yt
yt_items, _ = asyncio.run(collect._ytdlp_targets("youtube", ["https://www.youtube.com/@kv/videos", "https://www.youtube.com/@kv/shorts"], None))
assert [i["url"] for i in yt_items] == ["https://www.youtube.com/shorts/abcdefghijk"], yt_items
collect.public._run, collect._secuid = _saved_tt
collect._keep_secuid("kv_sec", "MS4wLjABAAAAkv")
# Threads, logged out: the profile page's own JSON gives its latest posts with their media; another account's reply is left out
_TH = '<script type="application/json">' + json.dumps({"thread_items": [
    {"post": {"code": "DSaaaaaaaaa", "pk": "3790000000000000001", "taken_at": 1797200000, "caption": {"text": "launch day"},
              "user": {"username": "kv_th"}, "image_versions2": {"candidates": [{"url": "https://cdn/t.jpg", "width": 1080, "height": 1080}]}}},
    {"post": {"code": "DSbbbbbbbbb", "pk": "3790000000000000002", "taken_at": 1797200100, "caption": {"text": "nice"},
              "user": {"username": "someone_else"}, "image_versions2": {"candidates": [{"url": "https://cdn/o.jpg"}]}}}]}) + "</script>"
_arun0 = collect.exits.arun
collect.exits.arun = lambda site, fn: asyncio.sleep(0, result=_TH)
[th], th_done = asyncio.run(collect.free(None, "threads", "https://www.threads.com/@kv_th", lambda e: None))
collect.exits.arun = _arun0
assert th["url"] == "https://www.threads.com/@kv_th/post/DSaaaaaaaaa" and th["posted_at"][:4] == "2026" and th["text"] == "launch day", th
assert th["media"] == [("image", "https://cdn/t.jpg")] and not th_done
assert collect._secuids()["kv_sec"] == "MS4wLjABAAAAkv"
print("ok")

# Sounds: from the listing, no request
from hunt import sounds  # noqa: E402
own = sounds.tt_from_listing({"track": "original sound - vellmedia", "artists": ["Dorian Vell"]}, "vellmedia")
other = sounds.tt_from_listing({"track": "original sound - dancequeen", "artists": ["Dance Queen"]}, "vellmedia")
song = sounds.tt_from_listing({"track": "Espresso", "artists": ["Sabrina Carpenter"], "album": "Espresso"}, "vellmedia")
assert own["original"] and not own["reused"] and other["reused"] and song["reused"] and song["artist"] == "Sabrina Carpenter", (own, other, song)
assert sounds.tt_from_listing({}, "x") is None
assert collect._ytdlp_item("tiktok", {"url": "https://www.tiktok.com/@vellmedia/video/1", "id": "1", "track": "Espresso",
                                       "artists": ["Sabrina Carpenter"]})["sound"]["title"] == "Espresso"
# one Instagram account, one row: a post saved under a display-name URL goes to the handle's account, at save time and
# for cases saved before (report's PDF showed the account twice, the duplicate as an exhibit with no account row)
from hunt import posts as _posts  # noqa: E402
dup = Case.create("ig duplicate account")
collect._ensure(dup)
good = "https://www.instagram.com/dorianvell_media/"
collect.save_meta(dup, "instagram", good, {"url": "https://www.instagram.com/p/A1/", "posted_at": "2026-11-01T00:00:00+00:00",
                                            "text": "", "media": [], "handle": "dorianvell_media"}, "free")
pid, _ = collect.save_meta(dup, "instagram", "https://www.instagram.com/Dorian Vell/", {"url": "https://www.instagram.com/p/B2/",
                           "posted_at": "2026-11-02T00:00:00+00:00", "text": "", "media": [], "handle": "Dorian Vell"}, "yt-dlp")
assert {r["account_url"] for r in dup.rows("select account_url from posts")} == {good}, "saved under the handle"
assert collect._extra(dup, pid)["handle"] == "dorianvell_media", collect._extra(dup, pid)
# an older case: the row already under the display name (and %20-encoded) is moved when the posts are read
dup.db.execute("update posts set account_url = 'https://www.instagram.com/Dorian%20Smith/' where id = ?", (pid,))
dup.db.commit()
assert {p["account_url"] for p in _posts.list_posts(dup)} == {good}
assert _posts.ig_account(dup, "https://www.instagram.com/someone_else/", "x") == "https://www.instagram.com/someone_else/", "a handle stays"
assert _posts.ig_account(dup, "https://www.tiktok.com/@a b", None) == "https://www.tiktok.com/@a b", "other sites untouched"
collect.save_meta(dup, "instagram", "https://www.instagram.com/second_acct/", {"url": "https://www.instagram.com/p/C3/",
                  "posted_at": "2026-11-03T00:00:00+00:00", "text": "", "media": [], "handle": "second_acct"}, "free")
assert _posts.ig_account(dup, "https://www.instagram.com/Some Name/", None) == "https://www.instagram.com/Some Name/", \
    "two real accounts and no handle on the post: no guess"
# yt-dlp's Instagram "uploader" is the display name: posts are saved under the handle, never "instagram.com/Dorian Vell/"
assert collect._ytdlp_item("instagram", {"url": "https://www.instagram.com/p/X/", "uploader": "Dorian Vell",
                                          "channel": "dorianvell_media"})["handle"] == "dorianvell_media"
it = sounds.tt_from_item({"id": "7341", "title": "Espresso", "authorName": "Sabrina Carpenter", "original": False}, "vellmedia")
assert it["url"] == "https://www.tiktok.com/music/Espresso-7341" and it["reused"] and it["id"] == "7341"
ig = sounds.ig_sound({"clips_metadata": {"original_sound_info": {"original_audio_title": "Original audio", "audio_asset_id": 55,
                                                                 "ig_artist": {"username": "someone_else"}}}}, "kv88")
assert ig["reused"] and ig["url"] == "https://www.instagram.com/reels/audio/55/" and ig["artist"] == "someone_else"
assert sounds.ig_sound({"clips_metadata": {"original_sound_info": {"ig_artist": {"username": "kv88"}}}}, "kv88")["original"]
page = {"musicInfo": {"music": {"id": "7341", "title": "Espresso", "authorName": "Sabrina Carpenter", "original": False},
                      "stats": {"videoCount": 2400000}},
        "itemList": [{"id": "9", "desc": "gym day #fitness #deadlift", "author": {"uniqueId": "lifter"}}]}
ctx = sounds.context_from_page(page, "https://www.tiktok.com/music/Espresso-7341")
assert ctx["uses"] == 2400000 and ctx["top"][0]["tags"] == ["fitness", "deadlift"] and ctx["top"][0]["url"].endswith("/@lifter/video/9")
# fill(): one post page per distinct reused sound (not per post), the context once, written on every post using it
scase = Case("sounds test", purpose="self-check with made-up accounts")
collect._ensure(scase)
SU = "https://www.tiktok.com/@kv_snd"
for i in range(3):
    collect.save_meta(scase, "tiktok", SU, {"url": f"{SU}/video/76743833272725209{i}0", "posted_at": "2026-08-15T00:00:00+00:00", "text": "",
                                            "media": [], "sound": song}, "test")
collect.save_meta(scase, "tiktok", SU, {"url": f"{SU}/video/7674383327272520999", "posted_at": "2026-08-15T00:00:00+00:00", "text": "",
                                        "media": [], "sound": sounds.tt_from_listing({"track": "original sound - kv_snd"}, "kv_snd")}, "test")
gets = []


class _R:
    def __init__(self, scope, data):
        self.status_code, self.text, self.url = 200, '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">' + \
            json.dumps({"__DEFAULT_SCOPE__": {scope: data}}) + "</script>", "u"


async def _fake_get(url):
    gets.append(url)
    if "/music/" in url:
        return _R("webapp.music-detail", page)
    return _R("webapp.video-detail", {"itemInfo": {"itemStruct": {"music": page["musicInfo"]["music"]}}})
_saved_get, sounds._get = sounds._get, _fake_get
res = asyncio.run(sounds.fill(scase, "tiktok", SU))
assert res == {"posts": 4, "sounds": 2, "reused": 1, "read": 1, "how": None} and len(gets) == 2, (res, gets)
got = [json.loads(r["extra"])["sound"] for r in scase.rows("select extra from post_extra")]
assert sum(1 for g in got if g.get("context", {}).get("uses") == 2400000) == 3 and sum(1 for g in got if g["original"]) == 1
assert all(g["uses"] == 2400000 and g["captions"] == ["gym day #fitness #deadlift"] and g["hashtags"] == ["fitness", "deadlift"]
           for g in got if g["reused"]) and all(g["captions"] == [] and g["uses"] is None for g in got if g["original"])
gets.clear()
asyncio.run(sounds.fill(scase, "tiktok", SU))
assert gets == [], gets  # cached across cases: the sound page isn't read again
# TikTok shows logged-out visitors a check on the sound page: the first blank page stops the rest (the PC read 46 such
# pages for nothing on the owner's 194 posts, 2026-12-04); names and artists from the listing stay
wcase = Case("sounds walled", purpose="self-check with made-up accounts")
collect._ensure(wcase)
WU = "https://www.tiktok.com/@kv_walled"
for i, track in enumerate(("Song One", "Song Two", "Song Three")):
    collect.save_meta(wcase, "tiktok", WU, {"url": f"{WU}/video/7674383327272521{i}00", "posted_at": "2026-08-15T00:00:00+00:00",
                                            "text": "", "media": [], "sound": sounds.tt_from_listing({"track": track, "artists": ["Someone"]}, "kv_walled")}, "test")


async def _check_page(url):
    gets.append(url)
    if "/music/" in url:
        return _R("webapp.app-context", {})  # the check page: no music-detail at all
    n = url[-3]
    return _R("webapp.video-detail", {"itemInfo": {"itemStruct": {"music": {"id": f"99{n}", "title": f"Song {n}", "authorName": "Someone", "original": False}}}})
gets.clear()
sounds._get = _check_page
res = asyncio.run(sounds.fill(wcase, "tiktok", WU))
assert res["read"] == 0 and res["reused"] == 3 and "check" in res["how"] and len(gets) == 2, (res, gets)
assert all(json.loads(r["extra"])["sound"]["title"].startswith("Song") for r in wcase.rows("select extra from post_extra"))
sounds._get = _saved_get
print("ok")

# YouTube: the channel listing says "3 weeks ago" (nothing on Shorts); each video in the window gets its exact date from
# its own page, the ones far before the window are left alone (NASA: 597 of 642 approximate, 45 undated, 2026-12-04)
from hunt import exits as _ex  # noqa: E402
yt = {"a": {"url": "https://www.youtube.com/watch?v=AAAAAAAAAAA", "posted_at": "2026-11-20T00:00:00+00:00", "date_note": "approximate"},
      "b": {"url": "https://www.youtube.com/shorts/BBBBBBBBBBB", "posted_at": None},
      "c": {"url": "https://www.youtube.com/watch?v=CCCCCCCCCCC", "posted_at": "2019-01-01T00:00:00+00:00", "date_note": "approximate"},
      "d": {"url": "https://www.youtube.com/watch?v=DDDDDDDDDDD", "posted_at": "2026-11-01T00:00:00+00:00", "date_note": "approximate"}}
pages_yt = {"AAAAAAAAAAA": '<meta itemprop="datePublished" content="2026-11-18T09:30:00-05:00">',
            "BBBBBBBBBBB": '"publishDate":"2026-10-02T12:00:00-07:00"', "DDDDDDDDDDD": "<html>Before you continue to YouTube</html>"}
asked_yt = []


class _YTClient:
    def __init__(self, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url):
        asked_yt.append(url[-11:])
        body = pages_yt.get(url[-11:], "")

        class _S:
            async def __aenter__(s_):
                return s_

            async def __aexit__(s_, *a):
                return False

            async def aiter_text(s_):
                for i in range(0, len(body), 20):  # in pieces: the date is found across a chunk boundary
                    yield body[i:i + 20]
        return _S()
_real_ac, _saved_ex = collect.httpx.AsyncClient, _ex._exits[:]
collect.httpx.AsyncClient = _YTClient
_ex._exits[:] = [_ex.Exit(0, None)]
try:
    fixed, asked_n = asyncio.run(collect.yt_exact_dates(yt, "2026-10-15"))
finally:
    collect.httpx.AsyncClient, _ex._exits[:] = _real_ac, _saved_ex
assert (fixed, asked_n) == (2, 3) and "CCCCCCCCCCC" not in asked_yt, (fixed, asked_n, asked_yt)  # 2019: far before the window
assert yt["a"]["posted_at"] == "2026-11-18T14:30:00+00:00" and "date_note" not in yt["a"]
assert yt["b"]["posted_at"] == "2026-10-02T19:00:00+00:00", yt["b"]  # a Short, dated now
assert yt["d"]["date_note"] == "approximate", "a page without a date (a consent wall) keeps its rough date, said so"

# Instagram post page, logged out: tagged users (also per carousel picture), the first comments with authors, the place
d_ = igfree.details_from_media({"usertags": {"in": [{"user": {"username": "Cousin_B"}}]}, "like_count": 37, "comment_count": 3,
                                "carousel_media": [{"usertags": {"in": [{"user": {"username": "aunt_kv"}}, {"user": {"username": "cousin_b"}}]}}],
                                "comments": [{"user": {"username": "jo.v"}, "text": "back at the gym already?", "created_at": 1786831634},
                                             {"user": {}, "text": "no author"}],
                                "location": {"name": "Lake Eola Park", "pk": 213}}, "https://www.instagram.com/p/X/")
assert d_["tagged"] == ["cousin_b", "aunt_kv"] and d_["location"] == {"name": "Lake Eola Park", "id": "213"} and d_["likes"] == 37
assert [(c["handle"], c["posted_at"][:10]) for c in d_["comments"]] == [("jo.v", "2026-08-15")]
assert igfree.details_from_media({}, "u") == {"tagged": [], "comments": [], "location": None, "likes": None, "comments_count": None}
print("ok")

# a loop that can't start the browser (Windows selector loop) hands browser work to the browser's own thread
import threading as _th
import importlib
from hunt import browser as _br
_br = importlib.reload(_br)  # an earlier check stubs browser.call
_spawn, _br.can_spawn = _br.can_spawn, lambda: False
async def _where():
    return _th.current_thread().name
assert asyncio.run(_br.call(_where)) == "hunt-browser"
_br.can_spawn = _spawn
_br._engine["own"].call_soon_threadsafe(_br._engine["own"].stop)
assert asyncio.run(_br.call(_where)) == _th.current_thread().name, "a loop that can spawn runs it in place"

# comments, tags and people seen: made-up handles only
assert collect.mentions("love you @Aunt_KV and @jo.v! email me@x.com @jo.v") == ["aunt_kv", "jo.v"]
cm_ = collect.commenters([{"handle": "jo.v", "author": "Jo"}, {"handle": "jo.v"}, {"author": "No Handle"}, {"handle": "aunt_kv"}])
assert cm_[0] == {"handle": "jo.v", "name": "Jo", "n": 2} and len(cm_) == 3
rows_ = [{"organicResults": [
    {"url": "https://www.tiktok.com/@cousin_b/video/7300000000000000001?lang=en", "title": "cousin_b", "description": "lake day w @dana.test"},
    {"url": "https://www.tiktok.com/@dana.test/video/7300000000000000002", "title": "", "description": "me @dana.test"},
    {"url": "https://www.tiktok.com/@cousin_b/video/7300000000000000003", "title": "", "description": "no tag here, @dana.tester"},
    {"url": "https://www.instagram.com/p/ABC/", "title": "Kay (@aunt_kv) • Instagram photos", "description": "with @dana.test"}]}]
tg_ = collect.tagged_from(rows_, "tiktok", "dana.test", set())
assert [(t["url"][-4:], t["posted_by"], t["found_as"], t["by_others"]) for t in tg_] == [("0001", "cousin_b", "mention", True)], tg_
assert collect.tagged_from(rows_, "instagram", "dana.test", set())[0]["posted_by"] == "aunt_kv"
pcase = Case("people seen test", purpose="self-check with made-up accounts")
collect._ensure(pcase)
pid_, _ = collect.save_meta(pcase, "tiktok", "https://www.tiktok.com/@dana.test", {"url": "https://www.tiktok.com/@dana.test/video/7300000000000000009",
                            "text": "with @cousin_b", "media": [], "posted_at": "2026-08-01T10:00:00+00:00"}, "test")
collect._set_extra(pcase, pid_, commenters=[{"handle": "jo.v", "name": "Jo", "n": 3}, {"handle": "dana.test", "name": None, "n": 1}])
collect.save_meta(pcase, "tiktok", "https://www.tiktok.com/@cousin_b", {**tg_[0], "posted_at": "2026-09-01T10:00:00+00:00"}, "web search")
pcase.db.commit()
ps_ = {p["handle"]: p for p in collect.people_seen(pcase)}
assert "dana.test" not in ps_, "the subject is never one of the people around them"
assert ps_["jo.v"]["comments"] == 3 and ps_["jo.v"]["name"] == "Jo"
assert ps_["cousin_b"]["tagged"] == 1 and ps_["cousin_b"]["mentions"] == 1 and ps_["cousin_b"]["posts"] == 2
assert (ps_["cousin_b"]["first"], ps_["cousin_b"]["last"]) == ("2026-08-01", "2026-09-01")
pcase.decide("https://www.tiktok.com/@dana.test", "not him")
top_ = collect.undecided_top(pcase, [{"url": "https://www.tiktok.com/@dana.test", "probability": 0.9},
                                     {"url": "https://x.com/dana", "probability": 0.8},
                                     {"url": "https://www.instagram.com/dana.t/", "probability": 0.5},
                                     {"url": "https://www.youtube.com/@dana", "probability": 0.7}])
assert [c["url"] for c in top_] == ["https://www.youtube.com/@dana", "https://www.instagram.com/dana.t/"]
print("ok: comments, tags, people seen")

# her session's Tagged tab (insite.ig_tagged): one usertags page, made-up handles; the subject's own post is dropped
from hunt import insite as _ins
it_ = _ins.tagged_item({"code": "AbC1", "pk": "311_9", "taken_at": 1786831634, "user": {"username": "Cousin_B"},
                        "caption": {"text": "lake day with @dana.test"},
                        "carousel_media": [{"usertags": {"in": [{"user": {"username": "dana.test"}}]},
                                            "image_versions2": {"candidates": [{"url": "https://cdn/a.jpg", "width": 1080, "height": 1080}]}},
                                           {"usertags": {"in": [{"user": {"username": "aunt_kv"}}, {"user": {"username": "dana.test"}}]},
                                            "video_versions": [{"url": "https://cdn/b.mp4", "width": 720, "height": 1280}]}]}, "dana.test")
assert it_["url"] == "https://www.instagram.com/p/AbC1/" and it_["posted_by"] == "cousin_b" and it_["found_as"] == "tagged", it_
assert it_["tagged"] == ["dana.test", "aunt_kv"] and [k for k, _ in it_["media"]] == ["image", "video"] and it_["id"] == "311"
assert it_["posted_at"][:10] == "2026-08-15" and it_["mentions"] == ["dana.test"]
assert _ins.tagged_item({"code": "X", "user": {"username": "dana.test"}}, "dana.test") is None
tcase = Case("tagged tab test", purpose="self-check with made-up accounts")
collect._ensure(tcase)
_ready, _call = collect.ig_signed_ready, collect.browser.call
async def _yes():
    return True
async def _fake_call(fn, url):
    assert fn.__name__ == "ig_tagged"
    return [it_]
collect.ig_signed_ready, collect.browser.call = _yes, _fake_call
got_ = asyncio.run(collect.tagged_posts(tcase, "instagram", "https://www.instagram.com/dana.test/", lambda e: None))
assert got_ == {"found": 1, "how": "Instagram's Tagged tab, signed in"}, got_
x_ = json.loads(tcase.rows("select e.extra from posts p join post_extra e on e.post_id = p.id")[0]["extra"])
assert x_["by_others"] and x_["posted_by"] == "cousin_b" and x_["found_as"] == "tagged" and x_["tagged"] == ["dana.test", "aunt_kv"]
assert asyncio.run(collect.tagged_posts(tcase, "instagram", "https://www.instagram.com/dana.test/", lambda e: None,
                                        signed=False))["found"] == 0  # read ahead stays logged out (offline: no web search)
collect.ig_signed_ready, collect.browser.call = _ready, _call
print("ok: tagged tab")

# sizes: rank weighs family against fans
from hunt import insite as _ins2
assert _ins2._person({"username": "aunt_kv", "full_name": "Kay", "is_private": True, "is_verified": False, "follower_count": 212,
                      "media_count": 3}) == {"handle": "aunt_kv", "name": "Kay", "url": "https://www.instagram.com/aunt_kv/",
                                             "private": True, "verified": False, "followers": 212, "posts": 3}
assert "followers" not in _ins2._person({"username": "x"})
tc_ = collect._tt_comment({"text": "hi", "create_time": 1786831634, "user": {"unique_id": "fan1", "custom_verify": "", "secret": 1,
                                                                           "follower_count": 0}}, "u")
assert (tc_["verified"], tc_["private"], tc_["followers"]) == (False, True, None)
assert collect.commenters([tc_, tc_])[0] == {"handle": "fan1", "name": "fan1", "n": 2, "verified": False, "private": True}
scase = Case("sizes test", purpose="self-check with made-up accounts")
collect._ensure(scase)
for i, n in enumerate((10, 200, 40)):
    collect.save_meta(scase, "tiktok", "https://www.tiktok.com/@dana.test", {"url": f"https://www.tiktok.com/@dana.test/video/{7300000000000000100 + i}",
                      "text": "", "media": [], "likes": n, "posted_at": "2026-08-01T10:00:00+00:00"}, "test")
scase.db.commit()
assert collect.account_sizes(scase) == {"tiktok": {"url": "https://www.tiktok.com/@dana.test", "likes_typical": 40}}
print("ok: sizes")

# posts that tell most first: made-up captions, newest first
CAPS_ = ["new merch drop, link in bio", "#ad thanks @brandco for sending these", "sunset", "lol", "story of my life",
         "my desk setup is finally done", "throwback", "use code DANA10", "with my girlfriend at the lake", "vibes",
         "day in the life of a #videographer", "mood", "#gifted", "monday", "📍 the warehouse #summerfest", "ok",
         "first day at work with @acme_media", "", "random", "#ambassador #partner"] * 2
rows_ = [{"id": i, "text": c, "extra": json.dumps({"pinned": i == 30}), "posted_at": f"2026-{12 - i // 4:02d}-01"} for i, c in enumerate(CAPS_)]
was_, now_ = rows_[:12], collect.telling_first(rows_)[:12]
assert now_[0]["id"] == 4 and any(r["id"] == 30 for r in now_), [r["text"] for r in now_]
assert not any(collect.tells(r["text"])[0] < 0 for r in now_), "no sponsored post in the first 12"
assert collect.telling_first(rows_)[-1]["text"] == "#ambassador #partner"
assert collect.tells("#ad thanks @brandco for sending these") == (-5, ["sponsored"])
assert collect.tells("day in the life of a #videographer")[1] == ["life summary", "work"]
print("ok: telling first", sum(collect.tells(r["text"], json.loads(r["extra"]))[0] >= 3 for r in was_), "->",
      sum(collect.tells(r["text"], json.loads(r["extra"]))[0] >= 3 for r in now_), "telling posts in the first 12;",
      sum(collect.tells(r["text"])[0] < 0 for r in was_), "-> 0 sponsored")

# words on slides count like the caption, kept as facts per post, read once per picture (stub reader: no OCR here)
from PIL import Image as _Im
oc_ = Case("slide text test", purpose="self-check with made-up slides")
collect._ensure(oc_)
_d = tempfile.mkdtemp()
_fs = []
for _i, _col in enumerate(("red", "blue")):
    _p = os.path.join(_d, f"s{_i}.jpg"); _Im.new("RGB", (64, 64), _col).save(_p); _fs.append(_p)
posts.add_posts(oc_, [{"source": "Instagram", "url": "https://www.instagram.com/p/SL1/", "text": "", "media": _fs,
                       "account_url": "https://www.instagram.com/dana.test/"}])
_said = {0: [], 1: ["CLASS OF 2024"]}
_calls = []
def _read(path):
    _calls.append(path)
    n = len(_calls) - 1
    return [{"kind": "text_in_image", "value": {"text": t, "role": "shirt"}, "quote": t, "where": "ocr box 1,2,3,4", "by": "ocr",
             "confidence": 0.6} for t in _said[n]]
r_ = collect.slide_text(oc_, read=_read)
assert (r_["posts"], r_["slides"], r_["read"], r_["lines"]) == (1, 2, 2, 1), r_
x_ = json.loads(oc_.rows("select extra from post_extra")[0]["extra"])
assert x_["slide_text"] == ["CLASS OF 2024"] and x_["facts"][0]["where"] == "slide 2, ocr box 1,2,3,4" and x_["facts"][0]["value"]["role"] == "shirt"
assert collect.tells("", x_)[1] == ["school"]
assert collect.slide_text(oc_, read=_read)["slides"] == 0 and len(_calls) == 2, "read once"
print("ok: slide text")

# the subject in a relative's photos:
# a relative's account with 3 posts, one a group photo with them; the face check is stubbed (no weights here)
from hunt import face as _face
from hunt.seed import Finding
rp_ = Case("relative photos test", purpose="self-check with made-up accounts")
collect._ensure(rp_)
REL_ = "https://www.tiktok.com/@cousin_b"
for _u in ("https://www.tiktok.com/@dana.t", REL_):
    rp_.add_finding(Finding("test", Seed("name", "Dana Test"), "TikTok", _u, {}))
rp_.decide("https://www.tiktok.com/@dana.t", "him")
_rel_posts = [{"url": f"{REL_}/video/730000000000000000{i}", "posted_at": f"2026-03-0{i + 1}T12:00:00+00:00", "text": t,
               "media": [("image", f"https://cdn/rel{i}.jpg")], "thumb": f"https://cdn/rel{i}.jpg"}
              for i, t in enumerate(("sunset", "family bbq with everyone", "my dog"))]
async def _newest_stub(platform, url, n):
    return _rel_posts
def _check_stub(gal, items):
    return [{"url": u, "match": "yes" if u.endswith("1") else "no", "score": 0.52 if u.endswith("1") else 0.1,
             "tie": {"weight": 4.0, "pics": [{"url": u}, {"url": "ref"}]} if u.endswith("1") else None} for u, _ in items]
_n0, _c0, _g0 = collect._newest, _face.check, _face.gallery
collect._newest, _face.check = _newest_stub, _check_stub
_init_rp = httpx.AsyncClient.__init__
httpx.AsyncClient.__init__ = lambda self, **kw: real_init(self, transport=httpx.MockTransport(
    lambda req: httpx.Response(200, content=b"img" + req.url.path.encode(), headers={"content-type": "image/jpeg"})), **kw)
got_ = asyncio.run(collect.relative_photos(rp_, relatives=[{"name": "B Cousin", "accounts": [{"url": REL_}]}], gal={"found": True}))
httpx.AsyncClient.__init__ = _init_rp
collect._newest, _face.check = _n0, _c0
assert (got_["accounts"], got_["pictures"], got_["matched"], got_["clues"]) == (1, 3, 1, 2), got_
cl_ = [c for r in rp_.rows("select url, attrs from findings") for c in json.loads(r["attrs"]).get("clues", [])]
assert [c["type"] for c in cl_] == ["relative_photo"] * 2 and cl_[0]["by"] == "cousin_b" and cl_[0]["date"] == "2026-03-02"
assert cl_[0]["text"] == "A photo posted by @cousin_b on March 2, 2026 shows a face similar to the reference photo"
assert cl_[0]["quote"] == "family bbq with everyone"
h_ = rp_.rows("select category, what, media_id from hits")
assert len(h_) == 1 and h_[0]["category"] == "relative_photo" and h_[0]["media_id"]
assert asyncio.run(collect.relative_photos(rp_, relatives=[], gal={"found": True}))["accounts"] == 0
assert asyncio.run(collect.relative_photos(rp_, relatives=[{"accounts": [{"url": REL_}]}], gal={"found": False, "why": "no face"}))["why"] == "no face"
print("ok: relative photos")
assert asyncio.run(collect.relative_photos(Case("no posts yet rp", purpose="self-check"), relatives=[]))["accounts"] == 0

# family comments are kept, and a deadline never loses the posts already read
_w = collect._relevant(None)
assert collect.keep_comment({"handle": "jo", "text": "happy birthday sis!! love you"}, "dana.t", _w)
assert collect.keep_comment({"handle": "jo", "text": "feliz cumpleaños hermano"}, "dana.t", _w)
assert not collect.keep_comment({"handle": "jo", "text": "happy birthday!"}, "dana.t", _w)
assert collect.tells("Happy Mother's Day to the best mom")[1][:1] == ["family occasion"]
dl_ = Case("deadline keeps test", purpose="self-check with made-up accounts")
collect._ensure(dl_)
for _i in range(2):
    collect.save_meta(dl_, "tiktok", "https://www.tiktok.com/@dana.t", {"url": f"https://www.tiktok.com/@dana.t/video/73000000000000001{_i}",
                      "text": "", "media": [], "posted_at": f"2026-0{_i + 1}-01T00:00:00+00:00"}, "test")
dl_.db.commit()
_tt0 = collect.tt_comments
async def _tt_slow(url, cap=300, replies=None):
    if url.endswith("11"):
        return [{"handle": "mom.d", "author": "Mom", "text": "so proud of you son", "posted_at": None, "url": url}]
    await asyncio.sleep(30)
collect.tt_comments = _tt_slow
async def _cut():
    try:
        await asyncio.wait_for(collect.comments_for(dl_, "tiktok", "https://www.tiktok.com/@dana.t", lambda e: None), 0.5)
    except TimeoutError:
        pass
asyncio.run(_cut())
collect.tt_comments = _tt0
assert [r["handle"] for r in dl_.rows("select handle from comments")] == ["mom.d"], "the finished post's comments stay"
print("ok: family comments kept, deadline keeps")

# a big account: personal posts only, close people only
bg_ = Case("big account test", purpose="self-check with made-up accounts")
bg_.add_seeds([Seed("name", "Dana Testa")])
collect._ensure(bg_)
BIGU_ = "https://www.tiktok.com/@dana.big"
for _i, (_t, _likes) in enumerate((("new dance trend", 50_000), ("happy birthday to my sister @sis.t", 40_000), ("giveaway #ad", 60_000))):
    collect.save_meta(bg_, "tiktok", BIGU_, {"url": f"{BIGU_}/video/73000000000000002{_i}", "text": _t, "media": [], "likes": _likes,
                      "posted_at": f"2026-0{_i + 1}-01T00:00:00+00:00"}, "test")
bg_.db.commit()
assert collect.is_big(bg_, BIGU_) == {"followers": None, "likes_typical": 50_000, "views_typical": None}
_asked = []
async def _tt_fans(url, cap=300, replies=None):
    _asked.append((url[-2:], cap, replies))
    return [{"handle": "fan1", "author": "Fan", "text": "happy birthday to your sister!!"},
            {"handle": "sis.t", "author": "Sis", "text": "love you bro"},
            {"handle": "aunt", "author": "Maria Testa", "text": "feliz cumpleaños mija"}]
collect.tt_comments = _tt_fans
r_ = asyncio.run(collect.comments_for(bg_, "tiktok", BIGU_, lambda e: None))
collect.tt_comments = _tt0
assert _asked == [("21", 20, 0)], _asked  # the one personal post, 20 comments, no reply lists
assert sorted(r["handle"] for r in bg_.rows("select handle from comments")) == ["aunt", "sis.t"], "a fan never kept"
assert r_["big"] and r_["posts"] == 1
print("ok: big account")
collect._set_state(bg_, "https://www.tiktok.com/@followers.only", followers=300_000)
assert collect.is_big(bg_, "https://www.tiktok.com/@followers.only")["followers"] == 300_000

# creator mode: the most telling own posts are heard, fans never read
from hunt import scan as _scan
cr_ = Case("creator test", purpose="self-check with made-up accounts")
collect._ensure(cr_)
CRU_ = "https://www.tiktok.com/@dana.big"
_vd = tempfile.mkdtemp()
for _i, _t in enumerate(["dance", "a day in my life at work", "trend", "my mom's birthday"] + ["clip"] * 30):
    _pid, _ = collect.save_meta(cr_, "tiktok", CRU_, {"url": f"{CRU_}/video/7300000000000001{_i:02d}", "text": _t, "media": [],
                                "posted_at": f"2026-01-{1 + _i % 28:02d}T00:00:00+00:00"}, "test")
    _vf = os.path.join(_vd, f"v{_i}.mp4"); open(_vf, "wb").write(b"video" + bytes([_i]))
    _file, _sha = posts.store(cr_, _vf); posts.attach(cr_, _pid, "video", _file, _sha, None)
cr_.db.commit()
_heard = []
async def _hear_stub(case, p, m):
    _heard.append(p["id"])
    return "hey guys my mom is visiting", [], "en"
_h0, _scan.hear = _scan.hear, _hear_stub
lo_ = asyncio.run(collect.learn_from_own(cr_, "tiktok", CRU_))
_scan.hear = _h0
assert (lo_["posts"], lo_["videos"], lo_["transcripts"], lo_["left"]) == (34, 34, 34, 0), lo_
_texts = {r["id"]: r["text"] for r in cr_.rows("select id, text from posts")}
assert {_texts[i] for i in _heard[:2]} == {"a day in my life at work", "my mom's birthday"} or \
    {"a day in my life at work", "my mom's birthday"} <= {_texts[i] for i in _heard}, "the telling posts are heard"
print("ok: creator mode")
_rows = [{"id": i, "text": t, "extra": json.dumps(x)} for i, (t, x) in enumerate([
    ("lol", {}), ("dance", {"views": 900_000}), ("storytime: how i got fired", {}), ("ok", {"pinned": True}),
    ("trend", {"views": 10}), ("", {"slide_text": ["PART 1 my life story"]})])]
assert [r["id"] for r in collect.creator_pick(_rows, 4)] == [3, 1, 4, 2], [r["id"] for r in collect.creator_pick(_rows, 4)]
assert 5 in [r["id"] for r in collect.creator_pick(_rows, 6)][:6]
print("ok: creator pick")

# words on screen through a video: a frame a second, the same picture read once
import subprocess as _sp
from pathlib import Path
from hunt import reel as _reel2
_fd = tempfile.mkdtemp()
from PIL import ImageDraw as _ID
for _i, _c in enumerate(("red", "red", "blue", "blue")):
    _fr = _Im.new("RGB", (320, 568), _c)
    _ID.Draw(_fr).rectangle((0, 0, 160, 568) if _c == "red" else (160, 0, 320, 568), fill="white")  # a different picture
    _fr.save(os.path.join(_fd, f"{_i:03d}.png"))
_vid = os.path.join(_fd, "v.mp4")
_sp.run([_reel2.ffmpeg(), "-v", "error", "-framerate", "1", "-i", os.path.join(_fd, "%03d.png"), "-pix_fmt", "yuv420p", "-vf",
         "scale=320:568", "-y", _vid], check=True)
_reads = []
def _read_frame(path):
    _reads.append(path)
    r, g, b = _Im.open(path).convert("RGB").getpixel((300, 10))
    lines = ["MY STORY part 1"] if r > b else ["GREW UP IN TAMPA", "@dana.big", "TikTok"]
    return [{"value": {"text": t}} for t in lines]
ft_ = collect.frame_text(_vid, _read_frame, Path(_fd))
assert ft_ == [[0, "MY STORY part 1"], [2, "GREW UP IN TAMPA"]], ft_  # frames at 0 s and 2 s
assert len(_reads) == 2
assert collect.tells("", {"frame_text": ft_})[1][:1] == ["life summary"] or "life summary" in collect.tells("", {"frame_text": [[0, "my journey"]]})[1]
print("ok: frame text")

# vehicles in her chosen accounts' own pictures (extract.vehicles_seen, stubbed): kept on each post's facts, once
import hunt.extract as _hx
async def _seen_stub(mine, case_dir, budget_s=90):
    return ([{"kind": "vehicle", "value": {"type": "motorcycle", "make": "Kawasaki", "model": "Ninja", "colour": "black"},
              "quote": "A photo posted January 2, 2026 shows a black motorcycle", "url": mine[1]["url"]}], {"pictures": 3})
_had = getattr(_hx, "vehicles_seen", None)
_hx.vehicles_seen = _seen_stub
ov_ = asyncio.run(collect.own_vehicles(cr_, CRU_))
ov2_ = asyncio.run(collect.own_vehicles(cr_, CRU_))
if _had is None:
    del _hx.vehicles_seen
else:
    _hx.vehicles_seen = _had
assert (ov_["seen"], ov_["with_make_model"]) == (1, 1), ov_
_vf_ = [f for r in cr_.rows("select extra from post_extra") for f in json.loads(r["extra"]).get("facts") or [] if f.get("kind") == "vehicle"]
assert len(_vf_) == 1, "kept once across two runs"
print("ok: own vehicles")
assert collect.empty({"kind": "vehicle", "value": {"plate": "", "state": None, "type": None}})
assert not collect.empty({"kind": "vehicle", "value": {"type": "motorcycle"}}) and not collect.empty({"kind": "place", "value": {}})

# every Instagram line resting: the background listing says it is waiting and why, never a full bar over 0 posts
from hunt import igfree as _igf
wt_ = Case("waiting test", purpose="self-check with made-up accounts")
collect._ensure(wt_)
_p0, _t0, _w0 = _igf.posts, collect.FILL_TRIES, collect.FILL_WAIT
async def _resting(url, *a, **k):
    raise _ex.Paused("Instagram paused until 19:20: every way out is resting or out of its hourly budget")
_igf.posts, collect.FILL_TRIES, collect.FILL_WAIT = _resting, 1, 0
_ev = []
asyncio.run(collect._fill(wt_, "https://www.instagram.com/dana.test/", _ev.append))
_igf.posts, collect.FILL_TRIES, collect.FILL_WAIT = _p0, _t0, _w0
_wait = [e for e in _ev if e.get("waiting")]
assert _wait and "Waiting on Instagram: Instagram paused until 19:20" in _wait[0]["note"] and _wait[0]["status"] == "running", _ev
assert _ev[-1]["status"] == "nothing found"
print("ok: waiting said plainly")

# a private account: stops at the profile, never listed
pv_ = Case("private test", purpose="self-check with made-up accounts")
PVU_ = "https://www.instagram.com/dana.private/"
pv_.add_finding(Finding("test", Seed("name", "Dana Test"), "Instagram", PVU_, {}))
_prof0, _chain0 = _igf.profile, collect.CHAINS["instagram"]
async def _prof_private(url):
    return {"fullname": "Dana Test", "bio": "orlando 🌴", "private": True, "image": "https://cdn/p.jpg", "followers": 240}
_listed = []
async def _list_step(*a):
    _listed.append(1)
    return [], True
_igf.profile, collect.CHAINS["instagram"] = _prof_private, [("free", _list_step)]
_ev = []
pr_ = asyncio.run(collect.account(pv_, PVU_, _ev.append))
assert pr_["private"] and not _listed and pr_["public"]["bio"] == "orlando 🌴", pr_
_src = [e for e in _ev if e.get("type") == "source"]
assert _src[-1]["status"] == "private" and _src[-1]["note"] == "No visible content is available, which may be due to privacy settings."
_at = json.loads(pv_.rows("select attrs from findings")[0]["attrs"])
assert _at["private"] and _at["fullname"] == "Dana Test" and _at["image"] == "https://cdn/p.jpg"
assert f"{pv_.name}:{PVU_}" not in collect.FILLS, "no background listing for a private account"
# found private by the listing itself (no profile read first): the same plain end
async def _prof_none(url):
    return None
async def _list_private(*a):
    raise _igf.Private("@dana.private is private")
_igf.profile, collect.CHAINS["instagram"] = _prof_none, [("free", _list_private)]
_ev = []
assert asyncio.run(collect.account(pv_, PVU_, _ev.append))["private"]
assert [e for e in _ev if e.get("type") == "source"][-1]["status"] == "private"
_igf.profile, collect.CHAINS["instagram"] = _prof0, _chain0
print("ok: private account")
