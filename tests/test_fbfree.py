"""hunt/fbfree.py offline: a logged-out timeline answer becomes dated items, own posts only; post IDs from links."""
from hunt import fbfree

fbfree.selftest()

# Login walls, the embed plugin, and never "empty" for a walled page (offline)
import asyncio  # noqa: E402
from types import SimpleNamespace as NS  # noqa: E402

wall = lambda url, code=200: NS(url=url, status_code=code, text="")  # noqa: E731
assert fbfree._wall(wall("https://www.facebook.com/login/?next=x")) and fbfree._wall(wall("https://www.facebook.com/"))
assert fbfree._wall(wall("https://www.facebook.com/checkpoint/123")) and not fbfree._wall(wall("https://www.facebook.com/NASA"))

EMBED = ('<img src="https://scontent.example/v/t39.30808-1/pp.jpg" aria-label="Dana Vell" role="img" />'
         '<abbr data-utime="1796331957" class="timestamp">'
         '<img src="https://scontent.example/v/t39.30808-6/lake.jpg" width="500" />'
         '<div data-testid="post_message" class="_5pbx userContent"><p>Lake day &amp; a swim <span>👋</span></p><p>Back Monday</p></div></div>'
         '<div title="Like"><i class="x"></i><i class="y"></i>6.1K</div><div title="Comment"><i class="x"></i>182</div>'
         '<div title="Share"><i class="x"></i>472</div>')
got = fbfree.embed(EMBED, "https://web.facebook.com/dana.vell/posts/pfbid0abc")
assert got == {"url": "https://www.facebook.com/dana.vell/posts/pfbid0abc", "posted_at": "2026-12-03T21:05:57+00:00",
               "text": "Lake day & a swim 👋\nBack Monday", "media": [("image", "https://scontent.example/v/t39.30808-6/lake.jpg")],
               "author": "Dana Vell", "likes": 6100, "comments": 182, "shares": 472, "via": "embed"}, got
video = fbfree.embed(EMBED.replace('<abbr data-utime="1796331957" class="timestamp">', "") + '"hd_src":"https:\\/\\/video.example\\/v.mp4"',
                     "https://www.facebook.com/reel/1/")
assert video["media"] == [("video", "https://video.example/v.mp4")] and video["posted_at"] is None and "date" in video["date_note"]
photo = fbfree.embed('<abbr data-utime="1796331957"></abbr><img src="https://scontent.example/v/t39.30808-6/cover.jpg" />',
                    "https://www.facebook.com/photo/?fbid=1&set=a.2")  # a photo with no caption and no reactions
assert photo["posted_at"] == "2026-12-03T21:05:57+00:00" and photo["media"] == [("image", "https://scontent.example/v/t39.30808-6/cover.jpg")], photo
assert fbfree.embed("<html>This content isn't available</html>", "https://www.facebook.com/x/posts/1") is None

real_run = fbfree.run
try:  # every way out walled: read() says walled, posts() raises Walled (a Blocked: callers already catch it), post() walled
    def walled_run(fn, tries=None):
        raise fbfree.Blocked("login wall")
    fbfree.run = walled_run
    r = asyncio.run(fbfree.read("https://www.facebook.com/dana.vell"))
    assert r["walled"] and r["open"] == "https://www.facebook.com/dana.vell" and "open it in your browser" in r["note"], r
    try:
        asyncio.run(fbfree.posts("https://www.facebook.com/dana.vell"))
        raise AssertionError("a walled profile must not come back as an empty post list")
    except fbfree.Walled as w:
        assert w.open == "https://www.facebook.com/dana.vell" and isinstance(w, fbfree.Blocked)
    p = asyncio.run(fbfree.post("https://www.facebook.com/dana.vell/posts/pfbid0abc"))
    assert p["walled"] and p["open"].endswith("/posts/pfbid0abc")

    calls = []

    def page_walled_embed_ok(fn, tries=None):  # the post page is walled, the embed plugin answers
        calls.append(fn.__defaults__[0].__name__ if fn.__defaults__ else "?")
        if fn.__defaults__[0] is fbfree._post_page:
            raise fbfree.Blocked("login wall")
        return got
    fbfree.run = page_walled_embed_ok
    assert asyncio.run(fbfree.post("https://www.facebook.com/dana.vell/posts/pfbid0abc"))["via"] == "embed"
    assert calls == ["_post_page", "_embed"], calls

    # no public timeline posts: the profile's photo links are read one by one (profile and cover photos)
    html = ('<a href="/photo/?fbid=111&amp;set=a.9">x</a> "url":"https:\\/\\/www.facebook.com\\/photo\\/?fbid=222\\u0026set=a.9" '
            '<a href="/photo/?fbid=111&amp;set=a.9">again</a>')
    assert fbfree.photo_links(html) == ["https://www.facebook.com/photo/?fbid=111&set=a.9",
                                        "https://www.facebook.com/photo/?fbid=222&set=a.9"], fbfree.photo_links(html)
    real_read, real_post = fbfree.read, fbfree.post

    async def no_uid(url):
        return {}

    async def one_photo(u):
        return {"url": u, "posted_at": "2024-05-01T12:00:00+00:00", "text": "", "media": [("image", "https://scontent.example/p.jpg")],
                "via": "page"} if "111" in u else fbfree.walled(u)
    fbfree.read, fbfree.post = no_uid, one_photo
    fbfree.run = lambda fn, tries=None: fn(type("Ctx", (), {"page": lambda self, u: type("R", (), {"text": html})()})())
    items, note = asyncio.run(fbfree.posts("https://www.facebook.com/dorian.vell.5"))
    assert [(i["id"], i["handle"]) for i in items] == [("111", "dorian.vell.5")] and note.startswith("1 photo read"), (items, note)
    assert asyncio.run(fbfree.posts("https://www.facebook.com/dorian.vell.5", since="2025-01-01"))[0] == []

    async def has_uid(url):
        return {"uid": "100", "url": url}
    real_timeline = fbfree.timeline

    def refused(*a):
        raise fbfree.Blocked("facebook is refusing every exit for now")
    fbfree.read, fbfree.timeline = has_uid, refused  # the timeline query blocked: the photo pages are still read
    assert [i["id"] for i in asyncio.run(fbfree.posts("https://www.facebook.com/dorian.vell.5"))[0]] == ["111"]
    fbfree.timeline = real_timeline
    fbfree.read, fbfree.post = real_read, real_post
    # a photo's comments: Facebook gives no logged-out list; said plainly, and no exit rests for it
    from facebook_gql_scraper.exceptions import PostNotFoundError
    import facebook_gql_scraper as _F
    real_any = _F.Post.from_any_id

    def not_found(ctx, pid):
        raise PostNotFoundError(f"Post not found: {pid}")
    _F.Post.from_any_id = staticmethod(not_found)
    fbfree.run = lambda fn, tries=None: fn(None)
    try:
        asyncio.run(fbfree.comments("https://www.facebook.com/photo/?fbid=816513306724272&set=a.1"))
        raise AssertionError("must say no list")
    except fbfree.NoComments as e:
        assert not isinstance(e, fbfree.Blocked) and "photo" in str(e)
    finally:
        _F.Post.from_any_id = real_any
finally:
    fbfree.run = real_run
print("ok")

# Through a proxy exit the library would switch HTTPS certificate checks off; fbfree keeps them on
import os  # noqa: E402
import tempfile  # noqa: E402
from hunt import exits as _x  # noqa: E402

import atexit  # noqa: E402
import shutil  # noqa: E402

if "HUNT_HOME" not in os.environ:
    os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-fbfree-test-")
    atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)
ctx = fbfree._context(_x.Exit(7, "socks5h://127.0.0.1:1099", "vpsx"))
assert ctx.session.verify is True and ctx.session.proxies.get("https") == "socks5h://127.0.0.1:1099"
print("ok")

# An album post (several photos): each Photo node has viewer_image, no photo_image (live, 2026-12-17); a single photo keeps
# its photo_image, and actors' profile pictures are never media
from hunt import facebook  # noqa: E402
_album = {"post_id": "9", "creation_time": 1797200000, "url": "https://www.facebook.com/kv.page/posts/pfbid0abc",
          "actors": [{"id": "1", "profile_picture": {"uri": "https://scontent.example/avatar.jpg"}}],
          "attachments": [{"styles": {"attachment": {"all_subattachments": {"nodes": [
              {"media": {"__typename": "Photo", "image": {"uri": "https://scontent.example/a-s.jpg"}, "viewer_image": {"uri": "https://scontent.example/a.jpg"}}},
              {"media": {"__typename": "Photo", "image": {"uri": "https://scontent.example/b-s.jpg"}, "viewer_image": {"uri": "https://scontent.example/b.jpg"}}}]}}}}]}
_single = {"post_id": "8", "creation_time": 1797100000, "url": "https://www.facebook.com/kv.page/posts/pfbid0abd",
           "attachments": [{"media": {"__typename": "Photo", "photo_image": {"uri": "https://scontent.example/c.jpg"}, "image": {"uri": "https://scontent.example/c-s.jpg"}}}]}
_by = {st["post_id"]: st["media"] for st in facebook.stories_in([{"a": _album, "b": _single}])}
assert _by["9"] == [("image", "https://scontent.example/a.jpg"), ("image", "https://scontent.example/b.jpg")], _by
assert _by["8"] == [("image", "https://scontent.example/c.jpg")], _by
print("ok: album photos")

# A media pull's timeline stops at its start date: a pinned old post on top doesn't end it, a page all older does
_pages = [[("p1", 1797000000), ("pin", 1700000000)], [("p2", 1796000000)], [("old1", 1790000000), ("old2", 1789000000)], [("never", 1788000000)]]
_asked = []
_r = fbfree.run, fbfree._lines, fbfree._cursor, facebook.stories_in
fbfree.run = lambda fn, tries=None: len(_asked)
fbfree._lines = lambda n: (_asked.append(n), [n])[1]
fbfree._cursor = lambda objs: "more"
facebook.stories_in = lambda objs: [{"post_id": i, "url": f"https://www.facebook.com/kv.page/posts/{i}", "creation_time": t}
                                    for i, t in _pages[objs[0]]]
_got = fbfree.timeline("1", since="2026-11-01", limit=200)
fbfree.run, fbfree._lines, fbfree._cursor, facebook.stories_in = _r
assert len(_asked) == 3 and [p["id"] for p in _got] == ["p1", "p2"], (_asked, [p["id"] for p in _got])
print("ok: timeline stops at the start date")
