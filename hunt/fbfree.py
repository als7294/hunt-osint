"""Facebook, free and logged out: a profile's or Page's posts with
their true dates, a post's comments, people and Page search, and the profile read for anyone (circle's relatives,
report's exhibits). No signed-in path here: the vault's cookies are never used, so the subject sees nothing.

How: facebook-gql-scraper (PyPI, MIT, pinned 0.12.0 in pyproject) finds Facebook's current GraphQL query ids by reading
Facebook's own public JS bundles in a sealed V8 (mini-racer: no file or network access from the JS), then asks
web.facebook.com/api/graphql/ as a logged-out browser does. Its FacebookContext is made without a cookies file, so every
query is logged out. Nothing using Facebook's mobile-app credentials. Metadata only: picture and video URLs are
returned, nothing is downloaded here (collect decides what to save).

Fast path first: read() is one plain GET of the profile page with a browser's Sec-Fetch headers (name, ID, followers,
Intro, the latest post with its date); the timeline, comment and search queries come second. Its profile-header query
fails on Facebook today (SchemaChangedError, 2026-12-04), so the profile always comes from that page read. Friends and
followers lists aren't read: the library reaches them only through the broken header query.

Speed: requests go out through every exit there is (hunt/exits.py: direct or HUNT_PROXY, plus each proxy in HUNT_EXITS),
each with its own context (its lsd token and the query ids cached for the context's lifetime, the ids shared with new
exits) and its own Facebook pace (exits.GAPS, HUNT_GAP_FACEBOOK). Each request takes the exit that is free soonest; an
exit Facebook slows down or walls rests for Facebook and the next takes over on the same request; a dead tunnel is
skipped for a minute. many() reads several profiles at once. Logged out, Facebook answers 3 posts per timeline page.
The first call in a fresh HUNT_HOME
spends ~200 GETs on Facebook's static JS (static.xx.fbcdn.net) to find the query ids; they are kept in HUNT_HOME/cache.

  read(url)                        the profile or Page as a logged-out visitor sees it: attrs (match.py's keys) or {}
  posts(url, since, limit)         (items, note): [{url, posted_at, text, media: [(kind, url)], id, handle, likes}]
  comments(post_id, cap)           [{author, handle, text, posted_at, posted_at_precision, likes, reply_to, url}]
  search(text, kind, limit)        [{url, name, uid, picture}]  kind: "profile" (people) or "page"
  many(urls, since, limit)         {url: (items, note)}, all at once
  post(url)                        one post: its page, else Meta's embed plugin, else {walled, open, note}
A login wall (even an HTTP 200 that lands on /login or bounces to "/") is retried once through the next exit, then
comes back as walled ({walled, open, note}, or Walled from posts()): never as an empty answer.
"""

import asyncio
import json
import os
import re
import threading
from pathlib import Path

from . import exits, facebook
from .sources.facebook import HEADERS as PAGE_HEADERS

SITE = "facebook"  # its pace per exit is exits.GAPS["facebook"] (HUNT_GAP_FACEBOOK overrides)
Blocked = exits.Blocked
_DISCOVER, _MAKE = threading.Lock(), threading.Lock()


def _context(e: exits.Exit):
    """This exit's logged-out FacebookContext: its lsd token and query ids live as long as it does; the ids the first
    exit found are copied to a new one, so none rediscovers. Every request it sends waits for the exit's Facebook pace."""
    with _MAKE:
        if "fb" not in e.state:
            import shutil
            import facebook_gql_scraper as F
            cache = Path(os.environ.get("HUNT_HOME", Path.home() / "Hunt")) / "cache"
            cache.mkdir(parents=True, exist_ok=True)
            state, first = cache / f"facebook_gql_state{e.n}.json", cache / "facebook_gql_state0.json"
            if not state.exists() and first.exists():
                shutil.copy(first, state)
            ctx = F.FacebookContext(state_file=str(state), quiet=True, proxy=e.proxy)
            ctx.session.verify = True  # the library turns certificate checks off when given a proxy: never through a VPS
            post = ctx.post

            def paced_post(*a, **kw):
                e.wait(SITE)
                return post(*a, **kw)

            def page(url):
                e.wait(SITE)
                return ctx.session.get(url, headers=PAGE_HEADERS, timeout=20)
            ctx.post, ctx.page = paced_post, page
            find = ctx.operation_discovery.discover_operation

            def one_at_a_time(*a, **kw):  # mini-racer's V8 crashes when two threads start it at once
                with _DISCOVER:
                    return find(*a, **kw)
            ctx.operation_discovery.discover_operation = one_at_a_time
            e.state["fb"] = ctx
    return e.state["fb"]


def run(fn, tries: int | None = None):
    """fn(ctx) on the exit free soonest for Facebook; a block rests that exit for Facebook and the next one tries."""
    from facebook_gql_scraper.exceptions import LoginRequiredError, LsdTokenFetchError, RateLimitExceededError
    return exits.run(SITE, lambda e: fn(_context(e)), blocked=(Blocked, RateLimitExceededError, LoginRequiredError, LsdTokenFetchError),
                     reserve=False, tries=tries)


WALL_TRIES = 2  # a login wall: the exit it met it on, then once more through the next exit


class Walled(Blocked):
    """Facebook showed a login wall on every way out tried: not empty, just not readable logged out. `open` is the page
    for her to open in her own browser (her worklist)."""

    def __init__(self, url: str, why: str = "a login wall"):
        super().__init__(f"Facebook showed {why} for {url}: open it in your browser")
        self.open = url


def walled(url: str, why: str = "a login wall") -> dict:
    return {"walled": True, "open": url, "note": f"Facebook showed {why} logged out: open it in your browser"}


def _wall(r) -> bool:
    """The answer is a login wall, even on HTTP 200: the final address is a login or checkpoint page, or a bounce to
    Facebook's front page ("/") from the page asked for."""
    from urllib.parse import urlparse
    path = urlparse(str(r.url)).path
    return path in ("", "/") or bool(re.match(r"/(?:login|checkpoint)\b|/login\.php", path))


def www(url: str | None) -> str | None:
    return url and url.replace("://web.facebook.com", "://www.facebook.com")


def _page(ctx, url: str) -> dict:
    r = ctx.page(url)
    if _wall(r):
        raise Blocked("login wall")
    page = facebook.parse_public(r.text, str(r.url), r.status_code)
    if page["state"] in ("refused", "login wall"):
        raise Blocked(page["state"])
    return page["attrs"] if page["state"] == "found" else {}


async def read(url: str) -> dict:
    """The profile or Page as a logged-out visitor sees it (one plain GET with a browser's Sec-Fetch headers): attrs in
    match.py's keys (name, ID, followers, Intro, the post the page carries, dated); {} when there is no such public page;
    walled() ({walled, open, note}) when Facebook walls it on two ways out: never mistaken for empty."""
    acct = facebook.account(url)
    if not (acct or "facebook.com" in url):
        return {}
    target = acct[0] if acct else url
    try:
        return await asyncio.to_thread(run, lambda ctx: _page(ctx, target), WALL_TRIES)
    except Blocked as e:
        return walled(target, "a login wall" if "wall" in str(e) or "refused" in str(e) else str(e))


def _lines(text: str) -> list:
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _cursor(objs) -> str | None:
    for o in objs:
        for d in facebook._dicts(o):
            if isinstance(d.get("page_info"), dict) and d["page_info"].get("has_next_page") and d["page_info"].get("end_cursor"):
                return d["page_info"]["end_cursor"]
    return None


def item(story: dict, handle: str | None = None) -> dict:
    return {"url": www(story["url"]), "posted_at": facebook._unix(story["creation_time"]), "text": story.get("text") or "",
            "media": story.get("media") or [], "id": story["post_id"], "handle": handle, "likes": story.get("reactions"),
            "tagged": story.get("tagged")}  # [{name, url}]: kept in post_extra (collect.EXTRA_KEYS), read by fbfamily


def timeline(uid: str, since: str | None = None, limit: int = 200, handle: str | None = None) -> list[dict]:
    """The account's own posts, newest first, down to `since` (an ISO date) or `limit`. Blocking: run in a thread."""
    from facebook_gql_scraper.facebookGraphql import ProfileCometTimelineFeedRefetchQueryGraphQL as Q
    out, seen, cursor = [], set(), None
    for _ in range(limit):  # 3 posts a page logged out: never more pages than posts wanted
        objs = _lines(run(lambda ctx: Q(ctx).send(userId=uid, cursor=cursor).text))
        page = []
        for s in facebook.stories_in(objs):
            actor = s.get("actor") or {}
            if s["post_id"] in seen or not (s.get("url") and "creation_time" in s) or actor.get("id") not in (None, uid):
                continue
            seen.add(s["post_id"])
            page.append(item(s, handle))
        out += page
        cursor = _cursor(objs)
        # past `since` once a whole page is older: one pinned old post on top doesn't end the listing
        if not cursor or len(out) >= limit or since and page and all(p["posted_at"][:10] < since[:10] for p in page):
            break
    out.sort(key=lambda p: p["posted_at"], reverse=True)
    return [p for p in out if not since or p["posted_at"][:10] >= since[:10]][:limit]


PHOTO_MAX = 12  # photo pages read one by one when the timeline is empty (each is a paced GET, plus its embed)
PHOTO = re.compile(r"/photo(?:\.php)?/?\?fbid=(\d+)(?:&amp;|&|\\u0026)set=([\w.\-]+)")


def photo_links(html_text: str) -> list[str]:
    """The photo pages a profile links to (/photo/?fbid=…&set=…), in page order: a profile with no public timeline
    posts often still shows its profile and cover photos logged out."""
    out = []
    for fbid, album in PHOTO.findall(html_text.replace("\\/", "/")):
        u = f"https://www.facebook.com/photo/?fbid={fbid}&set={album}"
        if u not in out:
            out.append(u)
    return out


async def _photos(target: str, since: str | None, handle: str | None) -> list[dict]:
    try:
        links = await asyncio.to_thread(run, lambda ctx: photo_links(ctx.page(target).text), WALL_TRIES)
    except Blocked:
        return []
    got = []
    for u in links[:PHOTO_MAX]:
        p = await post(u)
        if p.get("walled") or not (p.get("posted_at") or p.get("media")):
            continue
        if since and p.get("posted_at") and p["posted_at"][:10] < since[:10]:
            continue
        got.append(p | {"id": p.get("id") or _post_id(u), "handle": handle})
    return got


async def posts(url: str, since: str | None = None, limit: int = 200, uid: str | None = None) -> tuple[list[dict], str]:
    attrs = {"uid": uid, "url": url} if uid else await read(url)
    if attrs.get("walled"):
        raise Walled(attrs["open"])
    acct = facebook.account(attrs.get("url") or url)
    handle = acct and acct[0].rstrip("/").rsplit("/", 1)[-1]
    window = f" since {since[:10]}" if since else ""
    try:
        items = await asyncio.to_thread(timeline, attrs["uid"], since, limit, handle) if attrs.get("uid") else []
    except Blocked:  # the timeline query refused (seen on the vps1 exit): the photo pages may still open
        items = []
    if items:
        return items, f"{len(items)} posts{window} read from Facebook logged out (its public timeline, as any visitor sees it)"
    if photos := await _photos(acct[0] if acct else url, since, handle):
        return photos, f"{len(photos)} photo{"s" * (len(photos) != 1)}{window} read from Facebook logged out (the photo pages its profile links to)"
    if not attrs.get("uid"):
        return [], f"{url}: Facebook shows no public profile there logged out"
    return [], f"0 posts{window} read from Facebook logged out (its public timeline shows none)"


# One post, logged out: the post's own page; then Meta's public embed plugin (facebook.com/plugins/post.php, video.php for
# videos), which public posts show to anyone with their text, picture or video, author and counts; then walled().

PLUGIN = "https://www.facebook.com/plugins/{kind}.php?href={href}&show_text=true&width=500"
COUNT = re.compile(r'title="(Like|Comment|Share)">(?:<i[^>]*></i>)*\s*([\d.,]+\s*[KkMm]?)\s*</div>')


def embed(html_text: str, url: str) -> dict | None:
    """A post as the embed plugin shows it: {url, posted_at, text, media, author, likes, comments, shares, via}; None
    when the plugin shows no post (not public, removed)."""
    import html as h
    msg = re.search(r'data-testid="post_message"[^>]*>(.*?)</div>\s*</div>', html_text, re.S)
    counts = {k.lower(): facebook._num(v) for k, v in COUNT.findall(html_text)}
    when = re.search(r'data-utime="(\d{9,11})"', html_text)
    if not msg and not counts and not when:  # a photo with no caption and no reactions still carries its date
        return None
    text = ""
    if msg:
        body = re.sub(r"<br\s*/?>|</p>", "\n", msg[1])
        body = re.sub(r'<span class="text_exposed_hide">.*?</span>|<[^>]+>', "", body, flags=re.S)
        text = "\n".join(l.strip() for l in h.unescape(body).splitlines() if l.strip() and l.strip() not in ("...", "See more"))
    author = (re.search(r'aria-label="([^"]+)" role="img"', html_text) or re.search(r'<a title="([^"]+)"[^>]*href="/watch/', html_text) or [None, None])[1]
    videos = [v.replace("\\/", "/") for v in re.findall(r'"(?:hd_src|sd_src)":"([^"]+)"', html_text)]
    images = [h.unescape(u) for u in re.findall(r'<img[^>]+src="(https://scontent[^"]+)"', html_text) if "t39.30808-1/" not in u]  # -1: profile pictures
    media = [("video", videos[0])] if videos else [("image", images[0])] if images else []
    return {"url": www(url), "posted_at": facebook._unix(when[1]) if when else None, "text": text, "media": media,
            "author": h.unescape(author) if author else None, "likes": counts.get("like"), "comments": counts.get("comment"),
            "shares": counts.get("share"), "via": "embed"} | ({} if when else {"date_note": "the embed doesn't show the date: open the post for it"})


def _post_page(ctx, url: str) -> dict | None:
    r = ctx.page(url)
    if _wall(r) or r.status_code in (400, 403, 429):
        raise Blocked("login wall")
    st = next((s for s in facebook._stories(facebook._Tree(r.text).root) if s.get("url") and "creation_time" in s), None)
    if not st:
        return None
    actor = st.get("actor") or {}
    return item(st) | {"url": www(url), "author": actor.get("name"), "via": "page"}


def _embed(ctx, url: str) -> dict | None:
    from urllib.parse import quote
    kind = "video" if re.search(r"/(?:reel|videos|watch)\b", url) else "post"
    r = ctx.page(PLUGIN.format(kind=kind, href=quote(url, safe="")))
    if _wall(r) and "/plugins/" not in str(r.url):
        raise Blocked("login wall")
    return embed(r.text, url)


async def post(url: str) -> dict:
    """One public post, logged out: its page, else the embed plugin, else walled() for her to open in her browser."""
    # a photo page walls logged out while its embed opens: embed first,
    # so a walled page never rests the exit before the embed is asked
    for fn in ((_embed, _post_page) if "/photo" in url else (_post_page, _embed)):
        try:
            got = await asyncio.to_thread(run, lambda ctx, fn=fn: fn(ctx, url), WALL_TRIES)
        except Blocked:
            got = None
        if got:
            return got
    return walled(www(url) or url)


def _post_id(ref: str) -> str:
    """A post's ID from a post link (pfbid, story_fbid, fbid, /posts/<n>, /videos/<n>, /reel/<n>) or the ID itself."""
    m = re.search(r"(pfbid\w+)|[?&](?:story_)?fbid=(\d+)|/(?:posts|videos|reel|permalink)/(\d+)", ref)
    return next(g for g in m.groups() if g) if m else ref


class NoComments(Exception):
    """Facebook gives no logged-out comment list for this post (a profile or cover photo): said, never '0 comments', and
    no exit rests for it (it isn't a block)."""


def _comments(ctx, ref: str, cap: int) -> list[dict]:
    import facebook_gql_scraper as F
    from facebook_gql_scraper.exceptions import MediaPostNotFoundError, PostNotFoundError
    post_url = ref if ref.startswith("http") else None
    pid = _post_id(ref)
    try:
        p = F.Post.from_pfbid(ctx, pid) if pid.startswith("pfbid") else F.Post.from_any_id(ctx, pid)
    except (PostNotFoundError, MediaPostNotFoundError) as e:  # seen on the owner's profile photos, 2026-12-04
        raise NoComments("Facebook doesn't list this post's comments logged out (a photo); open it to read them") from e
    out = []
    for c in p.get_comments():
        d, a = c._data, c._data.get("author") or {}
        acct = facebook.account(www(a.get("url")))
        out.append({"author": a.get("display_name"), "handle": acct and acct[0].rstrip("/").rsplit("/", 1)[-1],
                    "text": d.get("text"), "posted_at": facebook._unix(d["creation_time"]) if d.get("creation_time") else None,
                    "posted_at_precision": "second" if d.get("creation_time") else None, "likes": d.get("reaction_count"),
                    "reply_to": None, "url": post_url, "id": d.get("id")})
        if len(out) >= cap:
            break
    return out


async def comments(ref: str, cap: int = 300) -> list[dict]:
    """A post's top-level comments, logged out: its numeric ID (posts() gives it as `id`) or its link."""
    return await asyncio.to_thread(run, lambda ctx: _comments(ctx, ref, cap))


def _search(ctx, text: str, kind: str, limit: int) -> list[dict]:
    from facebook_gql_scraper.structures import GeneralSearch
    out = []
    for r in GeneralSearch(ctx).search(text, filter_type=kind):
        d = r._data
        out.append({"url": www(d.get("url")), "name": d.get("display_name"), "uid": d.get("id"), "picture": d.get("profile_picture_url")})
        if len(out) >= limit:
            break
    return out


async def search(text: str, kind: str = "profile", limit: int = 10) -> list[dict]:
    """Facebook's own people ("profile") or Page ("page") search, logged out."""
    return await asyncio.to_thread(run, lambda ctx: _search(ctx, text, kind, limit))


async def many(urls: list[str], since: str | None = None, limit: int = 200) -> dict[str, tuple[list[dict], str]]:
    """Several profiles at once: each its own thread, every request on the exit that is free soonest."""
    got = await asyncio.gather(*(posts(u, since, limit) for u in urls), return_exceptions=True)
    return {u: g if not isinstance(g, BaseException) else ([], f"{type(g).__name__}: {g}") for u, g in zip(urls, got)}


def selftest():
    """Offline: a timeline answer's stories become items (own posts only, dated, with their pictures); post IDs from links."""
    me, other = {"id": "42", "url": "https://www.facebook.com/dana.vell"}, {"id": "7"}
    page = [{"data": {"node": {"timeline_list_feed_units": {"edges": [
        {"node": {"post_id": "1", "creation_time": 1796331957, "actors": [me], "url": "https://web.facebook.com/dana.vell/posts/pfbid0aa",
                  "message": {"text": "Lake day"}, "reaction_count": {"count": 12},
                  "attachments": [{"media": {"photo_image": {"uri": "https://scontent.example/1.jpg"}}}]}},
        {"node": {"post_id": "2", "creation_time": 1796331000, "actors": [other], "url": "https://www.facebook.com/x/posts/pfbid0bb"}}],
        "page_info": {"has_next_page": True, "end_cursor": "CUR"}}}}}]
    got = [item(s, "dana.vell") for s in facebook.stories_in(page) if (s.get("actor") or {}).get("id") in (None, "42")]
    assert got == [{"url": "https://www.facebook.com/dana.vell/posts/pfbid0aa", "posted_at": "2026-12-03T21:05:57+00:00",
                    "text": "Lake day", "media": [("image", "https://scontent.example/1.jpg")], "id": "1", "handle": "dana.vell",
                    "likes": 12, "tagged": None}], got
    assert _cursor(page) == "CUR"
    assert _post_id("https://www.facebook.com/NASA/posts/pfbid0quCG") == "pfbid0quCG"
    assert _post_id("https://www.facebook.com/photo/?fbid=1707142190781150&set=a.4") == "1707142190781150"
    assert _post_id("https://www.facebook.com/reel/1196498732708107/") == "1196498732708107" and _post_id("123") == "123"
    print("ok")


if __name__ == "__main__":
    selftest()
