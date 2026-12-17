"""Instagram, free and logged out, through instaloader (pinned 4.16.1, MIT): a profile and its post list, details only.

What a logged-out visitor's browser gets: the profile page with its embedded JSON (name, bio, private or not, followers,
the first 12 posts), then the logged-out website's own "more posts" query, 12 at a time. Never the iPhone app's
endpoints and never a sign-in. The list's own fields are used as they are (caption, the display image, the media
id, which carries the true date), so there is no extra request per post. Comments, likers, followers and highlights
need a sign-in: those stay with her signed-in fallback for chosen accounts.

Fewer requests:
- a profile and its posts are read once a day per account (HUNT_HOME/cache/igfree); the next day only the posts newer
  than the newest one already held are asked for;
- every request goes out through hunt/exits.py ('instagram': ui's per-exit adaptive pace, a blocked exit rests and the
  same request moves to the next exit);
- when every exit is blocked, the public embed pages answer instead ('instagram_embed', limited separately by
  Instagram): the profile's embed carries its name, counts and 6 newest posts with dates, captions and images. They are
  fetched as a browser fetches an embed inside another site's page.
the owner's @dorianvell_media (2026-12-04, the Mac's home line): profile 1.5 s; all 13 posts in 2 requests.
"""

import asyncio
import datetime as dt
import json
import os
import re

from . import collect, exits
from .case import HOME

PAGE = 12  # posts per request, Instagram's own page size
EMBED_HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                               "Version/18.0 Safari/605.1.15", "Accept": "text/html", "Sec-Fetch-Dest": "iframe",
                 "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "cross-site", "Referer": "https://www.google.com/"}
CONTEXT = re.compile(r'"contextJSON":"((?:\\.|[^"\\])*)"')


class Blocked(RuntimeError):
    """Instagram refused (a 401/429 or a login wall) on every route: say so, try her signed-in fallback."""


class Private(collect.Private):
    """The account is private: a logged-out visitor sees its profile, never its posts. Never a block: no exit rests for
    it and no read is tried again."""


def _offline():
    if os.environ.get("HUNT_OFFLINE"):  # checks never reach Instagram
        raise Blocked("offline")


def _loader(exit=None):
    import instaloader
    from instaloader.instaloadercontext import RateController

    class Paced(RateController):  # the exit's own pace per request; never instaloader's long sleeps on a limit
        def wait_before_query(self, query_type):
            if exit is not None:
                exit.wait("instagram")

        def handle_429(self, query_type):
            raise Blocked("Instagram answered 429 (too many requests from this connection)")
    L = instaloader.Instaloader(quiet=True, download_pictures=False, download_videos=False, download_video_thumbnails=False,
                                save_metadata=False, max_connection_attempts=1, request_timeout=20,
                                rate_controller=lambda ctx: Paced(ctx))
    if proxy := (exit.proxy if exit is not None else os.environ.get("HUNT_PROXY")):
        L.context._session.proxies = {"http": proxy, "https": proxy}
    return L


def _via_exits(site: str, fn):
    """fn(exit) through the exits; Blocked when every exit is resting for the site."""
    try:
        return exits.run(site, fn, blocked=(Blocked,), reserve=False)
    except exits.Blocked as e:
        raise Blocked(str(e)) from e


# The daily cache: {day, node, user, posts, complete, to}

def _cache_file(h: str):
    return HOME / "cache" / "igfree" / f"{h.lower()}.json"


def _cached(h: str) -> dict:
    try:
        return json.loads(_cache_file(h).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(h: str, **kv) -> None:
    f = _cache_file(h)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(_cached(h) | kv, ensure_ascii=False), encoding="utf-8")


PROFILE_TTL, POSTS_TTL = 24 * 3600, 6 * 3600  # a profile page reused across cases for 24 h, its post list for 6 h:
# every request saved is budget kept (exits.BUDGET: Instagram blocked every line on 2026-12-04)


def _fresh(c: dict, key: str, ttl: float) -> bool:
    import time
    return time.time() - float(c.get(key) or 0) < ttl


def _now() -> float:
    import time
    return time.time()


def _today() -> str:
    return dt.date.today().isoformat()


# The web route (instaloader)

def _page_on(exit, handle: str) -> tuple[dict, dict] | None:
    from instaloader import exceptions as ix
    from instaloader.structures import Profile
    try:
        return Profile._from_page(_loader(exit).context, handle)
    except ix.ProfileNotExistsException:
        return None
    except (ix.ConnectionException, ix.LoginRequiredException) as e:  # 401, 429, a login wall
        if exits.is_dead(e) or "ProxyError" in str(e):
            raise
        raise Blocked(f"Instagram refused the logged-out page ({str(e)[:120]})") from e


def _page(handle: str) -> tuple[dict, dict] | None:
    """(node, page user) from today's cache or the profile page; None for no such account."""
    _offline()
    h = handle.lower()
    c = _cached(h)
    if _fresh(c, "page_at", PROFILE_TTL) and "node" in c:
        return (c["node"], c["user"]) if c["node"] else None
    got = _via_exits("instagram", lambda e: _page_on(e, h))
    if got is None and _embed(h) is not None:
        # Instagram's soft block: a 200 page with no profile in it reads as "no such account" (measured 2026-12-04: the
        # 24th profile in a row without pace). The separately limited embed says whether it exists; if it does, this
        # was a block, never a "not found".
        raise Blocked(f"Instagram served @{h}'s page without the profile (a soft block)")
    _save(h, day=_today(), page_at=_now(), node=got[0] if got else None, user=got[1] if got else None)
    return got


def page_data(html: str) -> list[dict]:
    """The query results a profile or post page embeds (instaloader's own parse), for HTML fetched by another route."""
    from contextlib import suppress
    from instaloader.instaloadercontext import _embedded_query_data
    data = []
    for script in re.finditer(r'<script type="application/json"[^>]*>(.*?)</script>', html, re.DOTALL):
        with suppress(ValueError):
            data.extend(_embedded_query_data(json.loads(script.group(1))))
    return data


def page_user_from(html: str) -> tuple[dict, dict] | None:
    """(node, page user) from a profile page's HTML, as Profile._from_page gives them; None without a profile in it."""
    from instaloader.structures import Profile
    user: dict = {}
    for d in page_data(html):
        user.update(d.get("xig_user_by_username") or {})
    if not user.get("pk"):
        return None
    node = dict(user, id=user["pk"])
    node.pop("polaris_ordered_timeline_connection", None)
    return Profile._normalize_profile_data(node), user


def _attrs(node: dict) -> dict:
    return {"fullname": node.get("full_name"), "bio": node.get("biography"), "private": node.get("is_private"),
            "followers": (node.get("edge_followed_by") or {}).get("count"), "image": node.get("profile_pic_url_hd") or node.get("profile_pic_url"),
            "verified": node.get("is_verified"), "id": str(node.get("pk") or node.get("id") or "") or None}


def post(n: dict, handle: str) -> dict | None:
    """One node of the logged-out post list in the Post shape (the date decoded from the media id)."""
    code, pk = n.get("code"), str(n.get("pk") or "").split("_")[0]
    if not code or not pk:
        return None
    image = n.get("display_uri") or ((n.get("image_versions2") or {}).get("candidates") or [{}])[0].get("url")
    kind = "video" if n.get("media_type") == 2 or n.get("product_type") == "clips" else "image"
    return {"url": f"https://www.instagram.com/p/{code}/", "posted_at": collect.id_date("instagram", pk), "date_from_id": True,
            "text": (n.get("caption") or {}).get("text") or "", "media": [(kind, image)] if image else [], "id": pk,
            "handle": handle, "thumb": image, "carousel_count": n.get("carousel_media_count"),
            "pinned": bool(n.get("is_pinned") or n.get("timeline_pinned_user_ids")) or None}


def _list_on(exit, handle: str, user: dict, since: str | None, limit: int, known: set) -> tuple[list[dict], bool, bool]:
    """(new posts, complete?, met a post already held?) newest first, paced per request on this exit."""
    from instaloader import exceptions as ix
    from instaloader.nodeiterator import NodeIterator
    first = user.get("polaris_ordered_timeline_connection")
    qv = {"id": user["id"], "__relay_internal__pv__PolarisSEOIsCrawlerrelayprovider": False}
    if first is None:  # no profile page: the same post-list query asks for the first 12 too
        qv |= {"first": PAGE, "after": None, "before": None, "last": None}
    it = NodeIterator(context=_loader(exit).context, node_wrapper=lambda x: x,
                      edge_extractor=lambda d: d["data"]["node"]["polaris_ordered_timeline_connection"],
                      query_variables=qv, query_referer=f"https://www.instagram.com/{handle}/", doc_id="28904005159232689",
                      query_hash=None, first_data=first, web_api=True)
    out, complete, met = [], True, False
    try:
        for n in it:
            p = post(n, handle)
            if not p:
                continue
            if p["url"] in known and not n.get("is_pinned"):
                met = True  # everything from here down is already held
                break
            if since and p["posted_at"] and p["posted_at"][:10] < since[:10] and n.get("product_type") != "clips" and not n.get("is_pinned"):
                break  # past the window (newest first; a pinned post can be older)
            out.append(p)
            if len(out) >= limit:
                complete = False
                break
    except (ix.ConnectionException, ix.LoginRequiredException, ix.QueryReturnedBadRequestException, TypeError, KeyError) as e:
        # TypeError/KeyError: the query answered {"data": {"node": null}}, the list's own soft block
        if not out:
            raise Blocked(f"Instagram refused the post list ({type(e).__name__}: {str(e)[:120]})") from e
        complete = False  # what came before the refusal is kept
    return out, complete, met


def _posts(handle: str, since: str | None, limit: int) -> tuple[list[dict], bool]:
    h = handle.lower()
    c = _cached(h)
    held = c.get("posts") or []
    covered = c.get("complete") or (since and c.get("to") and since[:10] >= c["to"][:10])
    if _fresh(c, "posts_at", POSTS_TTL) and held and covered:  # read in the last 6 h: nothing asked of Instagram
        return [p for p in held if not since or (p["posted_at"] or "")[:10] >= since[:10]][:limit], bool(c.get("complete"))
    if got := _graph(h, since, limit):  # Meta's own API first for Business/Creator accounts: no wall, real counts
        _, every, complete = got
        dates = [p["posted_at"] for p in every if p.get("posted_at")]
        _save(h, day=_today(), posts_at=_now(), posts=every, complete=complete, to=min(dates) if dates else None)
        return every, complete
    try:
        got = _page(h)
    except Blocked:
        # no profile page: the embed gives the account id, which is all the post-list query needs
        # the full lists from this afternoon came from the same query)
        ctx = _embed(h)
        got = ({"pk": ctx.get("owner_id"), "is_private": False}, {"id": str(ctx["owner_id"])}) if ctx and ctx.get("owner_id") else None
        if ctx and not got:
            raise
    if got is None:
        raise ValueError(f"no Instagram account @{h}")
    node, user = got
    if node.get("is_private"):  # not a refusal: nothing is rested, nothing is retried
        raise Private(f"@{h}: no visible content is available, which may be due to privacy settings")
    if not user.get("id"):
        raise Blocked("the logged-out page carried no posts")
    known = {p["url"] for p in held} if c.get("complete") else set()  # stop at a held post only when the list was whole
    new, complete, met = _via_exits("instagram", lambda e: _list_on(e, h, user, since, limit, known))
    every = new + [p for p in held if p["url"] not in {x["url"] for x in new}] if met else new
    complete = bool(c.get("complete")) if met else complete
    dates = [p["posted_at"] for p in every if p.get("posted_at")]
    _save(h, day=_today(), posts_at=_now(), posts=every, complete=complete, to=min(dates) if dates else None)
    return [p for p in every if not since or (p["posted_at"] or "")[:10] >= since[:10]][:limit], complete


# One post's page (logged out): who is tagged, the first comments with their authors, the place (circle, comments)

def details_from_media(media: dict, url: str) -> dict:
    """The post page's xig_polaris_media.if_not_gated_logged_out: {tagged, comments, location, likes, comments_count}."""
    tagged = [((t.get("user") or {}).get("username") or "").lower() for t in (media.get("usertags") or {}).get("in") or []]
    for kid in media.get("carousel_media") or []:  # a carousel tags people per picture
        tagged += [((t.get("user") or {}).get("username") or "").lower() for t in (kid.get("usertags") or {}).get("in") or []]
    raw = media.get("comments") or media.get("preview_comments") or \
        [e.get("node") or {} for e in ((media.get("edge_media_to_parent_comment") or {}).get("edges") or [])]
    comments = []
    for c in raw:
        who = (c.get("user") or c.get("owner") or {}).get("username")
        if c.get("text") and who:
            comments.append({"author": who, "handle": who, "text": c["text"], "url": url, "likes": c.get("comment_like_count"),
                             "posted_at": collect._iso(c.get("created_at") or c.get("created_at_utc")),
                             "posted_at_precision": "second" if c.get("created_at") or c.get("created_at_utc") else None,
                             "reply_to": None})
    loc = media.get("location") or {}
    return {"tagged": [t for t in dict.fromkeys(tagged) if t], "comments": comments,
            "location": {"name": loc.get("name"), "id": str(loc.get("pk") or loc.get("id") or "") or None} if loc else None,
            "likes": media.get("like_count"), "comments_count": media.get("comment_count")}


def _details_on(exit, code: str) -> dict | None:
    from instaloader import exceptions as ix
    try:
        page = _loader(exit).context.get_page_data(f"p/{code}/")
    except ix.QueryReturnedNotFoundException:
        return None
    except (ix.ConnectionException, ix.LoginRequiredException) as e:
        raise Blocked(f"Instagram refused the post page ({str(e)[:120]})") from e
    pm = next((d["xig_polaris_media"] for d in page if d.get("xig_polaris_media")), None)
    if not pm:
        raise Blocked("Instagram served the post page without the post (a soft block)")
    media = pm.get("if_not_gated_logged_out")
    if not media:
        return {"gated": True}  # the owner limits it to signed-in viewers: say so, it isn't a block
    return details_from_media(media, f"https://www.instagram.com/p/{code}/")


def _details(url: str) -> dict | None:
    _offline()
    m = re.search(r"/(?:p|reel|reels|tv)/([\w-]+)", url)
    if not m:
        raise ValueError(f"not an Instagram post: {url}")
    code = m[1]
    f = HOME / "cache" / "igfree" / "posts" / f"{code}.json"
    try:
        hit = json.loads(f.read_text(encoding="utf-8"))
        if hit.get("day") == _today():
            return hit["details"]
    except (OSError, ValueError, KeyError):
        pass
    got = _via_exits("instagram", lambda e: _details_on(e, code))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"day": _today(), "details": got}, ensure_ascii=False), encoding="utf-8")
    return got


async def post_details(url: str) -> dict | None:
    """One public post, logged out: {tagged: [handles], comments: [the first page, with authors], location, likes,
    comments_count}; {"gated": True} when its owner shows it only signed in; None when it's gone. One request per post
    through the exits (Instagram allows a logged-out address about 200 an hour), cached for the day. Raises Blocked."""
    return await asyncio.to_thread(_details, url)


# The embed route: separately limited, used when every exit is blocked on the web route

def _context(html: str) -> dict:
    m = CONTEXT.search(html)
    return json.loads(json.loads('"' + m[1] + '"')) if m else {}


def _embed_on(exit, handle: str) -> dict | None:
    import httpx
    exit.wait("instagram_embed")
    try:
        with httpx.Client(proxy=exit.proxy, timeout=20, follow_redirects=True, headers=EMBED_HEADERS) as c:
            r = c.get(f"https://www.instagram.com/{handle}/embed/")
    except httpx.TimeoutException as e:  # Instagram holding the answer: say "blocked" and move on, never crash the read
        raise Blocked("Instagram's embed didn't answer in 20 s") from e
    if r.status_code == 404:
        return None
    if r.status_code in (401, 429) or "/accounts/login" in str(r.url):
        raise Blocked(f"Instagram's embed answered {r.status_code}")
    ctx = (_context(r.text).get("context")) or {}
    if not ctx.get("username"):  # a private account (or one that hides its embed) shows no profile there: it says nothing
        # about the line, so the line is never rested for it (a rest took the embed from every case for hours, 2026-12-05);
        # only a refusal (401/429, a login page, no answer) above rests it
        return {"empty": "Instagram's embed shows no profile for this account (which may be due to privacy settings, or embedding turned off)"}
    return ctx


def embed_post(m: dict, handle: str) -> dict | None:
    """One post of the profile embed's graphql_media in the Post shape."""
    s = m.get("shortcode_media") or m
    if not s.get("shortcode"):
        return None
    cap = ((s.get("edge_media_to_caption") or {}).get("edges") or [{}])[0].get("node", {}).get("text") or ""
    when = collect._iso(s["taken_at_timestamp"]) if s.get("taken_at_timestamp") else collect.id_date("instagram", s.get("id"))
    image = s.get("display_url")
    return {"url": f"https://www.instagram.com/p/{s['shortcode']}/", "posted_at": when, "text": cap, "id": str(s.get("id") or ""),
            "media": [("video" if s.get("is_video") else "image", image)] if image else [], "handle": handle, "thumb": image,
            "likes": (s.get("edge_liked_by") or {}).get("count"), "comments": (s.get("edge_media_to_comment") or {}).get("count")}


def _embed(handle: str) -> dict | None:
    """The profile embed's context, None when Instagram says no such account; cached for 24 h."""
    _offline()
    h = handle.lower()
    c = _cached(h)
    if _fresh(c, "embed_at", PROFILE_TTL):
        return c.get("embed")
    ctx = _via_exits("instagram_embed", lambda e: _embed_on(e, h))
    _save(h, embed_day=_today(), embed_at=_now(), embed=ctx)
    return ctx


def _embed_attrs(ctx: dict) -> dict:
    return {"fullname": ctx.get("full_name"), "bio": None, "private": False, "followers": ctx.get("followers_count"),
            "image": ctx.get("profile_pic_url"), "verified": ctx.get("is_verified"), "id": str(ctx.get("owner_id") or "") or None,
            "posts": ctx.get("posts_count"), "how": "Instagram's public embed"}


# The official route: Meta's Instagram Graph API, Business Discovery. the owner's own Business/Creator account (linked to a
# Facebook Page, a Meta app in his name, the project notes) reads any public Business or Creator account:
# profile, every post with caption, true timestamp, media, likes and comment counts. Never a personal account, never
# comment text or tagged people. Not a scrape: no exit, no wall; Meta limits it per token (exits.BUDGET instagram_graph).
# Off until HUNT_IG_GRAPH_TOKEN (a long-lived token, 60 days) and HUNT_IG_GRAPH_ID (his IG business account id) are set.

GRAPH = "https://graph.facebook.com/v24.0"
GRAPH_PROFILE = "username,name,biography,website,followers_count,follows_count,media_count,profile_picture_url,id"
GRAPH_MEDIA = ("id,caption,timestamp,media_type,media_product_type,media_url,thumbnail_url,permalink,like_count,"
               "comments_count,children{media_type,media_url}")
GRAPH_PAGE = 50
GRAPH_NOT = 7 * 24 * 3600  # "not a business account" is remembered a week: accounts rarely switch


class NotBusiness(Exception):
    """Business Discovery has no such Business/Creator account (personal, private, age-gated or missing)."""


def graph_ready() -> bool:
    return bool(os.environ.get("HUNT_IG_GRAPH_TOKEN") and os.environ.get("HUNT_IG_GRAPH_ID")) and not exits.off("instagram")


def graph_exit() -> "exits.Exit":
    return exits.Exit(0, None, "graph")  # the token as a budget key, like her session (collect.signed_exit)


def _graph_get(handle: str, after: str | None = None) -> dict:
    import httpx
    _offline()
    e = graph_exit()
    e.wait("instagram_graph")
    media = f"media.limit({GRAPH_PAGE})" + (f".after({after})" if after else "") + "{" + GRAPH_MEDIA + "}"
    r = httpx.get(f"{GRAPH}/{os.environ['HUNT_IG_GRAPH_ID']}", timeout=30,
                  params={"fields": f"business_discovery.username({handle}){{{GRAPH_PROFILE},{media}}}",
                          "access_token": os.environ["HUNT_IG_GRAPH_TOKEN"]})
    return graph_answer(r.status_code, r.json() if r.content else {}, e)


def graph_answer(status: int, j: dict, e=None) -> dict:
    """Business Discovery's answer, or NotBusiness / Blocked (a rate limit rests the token; an expired token says so)."""
    err = j.get("error")
    if not err and status == 200 and j.get("business_discovery"):
        return j["business_discovery"]
    err = err or {}
    code, msg = err.get("code"), (err.get("message") or f"HTTP {status}")[:160]
    if code in (4, 17, 32, 613) or status == 429:
        if e is not None:
            e.rest("instagram_graph", why=f"Graph API rate limit: {msg}")
        raise Blocked(f"Meta's Graph API limit reached ({msg})")
    if code == 190:
        raise Blocked(f"the Graph API token expired or was revoked: make a new one  ({msg})")
    raise NotBusiness(msg)


def graph_post(m: dict, handle: str) -> dict | None:
    """One Business Discovery media item in the Post shape."""
    code = re.search(r"/(?:p|reel|reels|tv)/([\w-]+)", m.get("permalink") or "")
    if not code:
        return None
    when = dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z").isoformat() if m.get("timestamp") else None
    kids = (m.get("children") or {}).get("data") or []
    media = [("video" if k.get("media_type") == "VIDEO" else "image", k["media_url"]) for k in kids if k.get("media_url")] or \
        ([("video" if m.get("media_type") == "VIDEO" else "image", m["media_url"])] if m.get("media_url") else [])
    return {"url": f"https://www.instagram.com/p/{code[1]}/", "posted_at": when, "text": m.get("caption") or "", "media": media,
            "id": str(m.get("id") or ""), "handle": handle, "thumb": m.get("thumbnail_url") or m.get("media_url"),
            "likes": m.get("like_count"), "comments": m.get("comments_count"), "carousel_count": len(kids) or None,
            "how": "Meta's Graph API (Business Discovery)"}


def graph_attrs(bd: dict) -> dict:
    return {"fullname": bd.get("name"), "bio": bd.get("biography"), "private": False, "followers": bd.get("followers_count"),
            "image": bd.get("profile_picture_url"), "verified": None, "id": str(bd.get("id") or "") or None,
            "posts": bd.get("media_count"), "website": bd.get("website"), "how": "Meta's Graph API (Business Discovery)"}


def _graph(handle: str, since: str | None = None, limit: int = 0) -> tuple[dict, list[dict], bool] | None:
    """(profile attrs, posts newest first, complete?) through Business Discovery; None when it can't answer for this
    account (not set up, not a Business/Creator account, or the token resting). `limit` 0: the profile only."""
    h = handle.lower()
    c = _cached(h)
    if not graph_ready() or _fresh(c, "graph_not_at", GRAPH_NOT):
        return None
    try:
        bd = _graph_get(h)
        out, complete = [], True
        while True:
            page = bd.get("media") or {}
            for m in page.get("data") or []:
                p = graph_post(m, h)
                if not p:
                    continue
                if since and p["posted_at"] and p["posted_at"][:10] < since[:10]:
                    return graph_attrs(bd), out, True
                out.append(p)
            after = ((page.get("paging") or {}).get("cursors") or {}).get("after")
            if not limit or len(out) >= limit or not after or not (page.get("paging") or {}).get("next"):
                complete = not after or not (page.get("paging") or {}).get("next")
                return graph_attrs(bd), out[:limit] if limit else out, complete
            bd = _graph_get(h, after)
    except NotBusiness:
        _save(h, graph_not_at=_now())
        return None
    except (Blocked, exits.Blocked, OSError, ValueError, KeyError):
        return None  # the token resting, expired or Meta down: the other routes answer


# The archive route: the Wayback Machine's copies of the profile page carry the same embedded JSON (profile and the
# first 12 posts as they were on the capture's day). Free, and never a request to Instagram, so it answers while every
# line is walled. Only accounts someone archived have copies; a capture older than a few years may predate the JSON.

WAYBACK = "https://web.archive.org"
CAPTURES = 4  # the newest captures tried, newest first, until one carries the profile


def _wayback_on(exit, handle: str) -> dict | None:
    """{at, node, user} from the newest archived copy of @handle's page that carries the profile; None without one."""
    import httpx
    with httpx.Client(proxy=exit.proxy, timeout=30, follow_redirects=True, headers={"User-Agent": "Hunt (archive reader)"}) as c:
        r = c.get(f"{WAYBACK}/cdx/search/cdx", params={"url": f"instagram.com/{handle}/", "output": "json", "fl": "timestamp",
                                                         "filter": "statuscode:200", "limit": f"-{CAPTURES}"})
        if r.status_code == 429 or r.status_code >= 500:
            raise Blocked(f"the Wayback Machine answered {r.status_code}")
        stamps = [row[0] for row in (r.json() if r.text.strip() else [])[1:]]
        for ts in reversed(stamps):
            exit.wait("wayback")
            page = c.get(f"{WAYBACK}/web/{ts}id_/https://www.instagram.com/{handle}/")
            if page.status_code == 429:
                raise Blocked("the Wayback Machine answered 429")
            got = page_user_from(page.text) if page.status_code == 200 else None
            if got:
                return {"at": collect._iso(dt.datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc).timestamp()),
                        "node": got[0], "user": got[1]}
    return None


def _wayback(handle: str) -> dict | None:
    """The archived page (cached 24 h, a miss too)."""
    _offline()
    h = handle.lower()
    c = _cached(h)
    if _fresh(c, "wayback_at", PROFILE_TTL):
        return c.get("wayback")
    got = exits.run("wayback", lambda e: _wayback_on(e, h), blocked=(Blocked,))
    _save(h, wayback_at=_now(), wayback=got)
    return got


def wayback_posts(got: dict, handle: str) -> list[dict]:
    """The archived page's posts in the Post shape, each saying which capture it came from."""
    edges = ((got.get("user") or {}).get("polaris_ordered_timeline_connection") or {}).get("edges") or []
    return [p | {"seen_in": f"Wayback Machine capture of {got['at'][:10]}"} for p in (post(e.get("node") or {}, handle) for e in edges) if p]


def _fallback_posts(h: str, embed: bool = True) -> list[dict] | None:
    """When the web route is walled: what every other route has, merged newest first (the embed's 6 newest, the last
    list read however old, the archived page's 12). None when Instagram says there is no such account."""
    found: dict[str, dict] = {}
    try:
        ctx = _embed(h) if embed else {}
        if ctx is None:
            return None
        for p in (embed_post(m, h) for m in ctx.get("graphql_media") or []):
            if p:
                found.setdefault(p["url"], p)
    except Blocked:
        pass
    for p in _cached(h).get("posts") or []:  # a stale list beats nothing: it says when it was read
        found.setdefault(p["url"], p)
    try:
        if got := _wayback(h):
            for p in wayback_posts(got, h):
                found.setdefault(p["url"], p)
    except (Blocked, exits.Blocked, OSError, ValueError):
        pass
    return sorted(found.values(), key=lambda p: p.get("posted_at") or "", reverse=True)


# What callers use

async def profile(handle: str) -> dict | None:
    """What anyone sees of @handle: {fullname, bio, private, followers, image, verified, id}, or None (no such account).
    The web route first, the embed when Instagram blocks it."""
    h = (collect.handle(handle) or handle).lower()
    if not _fresh(_cached(h), "page_at", PROFILE_TTL) and (g := await asyncio.to_thread(_graph, h)):
        return g[0]
    try:
        got = await asyncio.to_thread(_page, h)
        return _attrs(got[0]) if got else None
    except Blocked as e:
        walled = e
    try:
        ctx = await asyncio.to_thread(_embed, h)
        if ctx is None:
            return None
        if ctx.get("username"):
            return _embed_attrs(ctx)
    except Blocked:
        pass
    c = _cached(h)
    if c.get("node"):  # the last profile page read, however old
        return _attrs(c["node"]) | {"how": f"Instagram's profile page as read on {c.get('day')}", "partial": True}
    try:
        if got := await asyncio.to_thread(_wayback, h):
            return _attrs(got["node"]) | {"how": f"Wayback Machine capture of {got['at'][:10]}", "partial": True}
    except (Blocked, exits.Blocked, OSError, ValueError):
        pass
    raise walled


async def page_user(handle: str) -> dict | None:
    """The profile page's own user JSON (xig_user_by_username), as insite.ig_facts reads it; None for no such account."""
    got = await asyncio.to_thread(_page, collect.handle(handle) or handle)
    return dict(got[1], pk=got[0].get("pk")) if got else None


QUICK_LIMIT = 24  # a search that must not wait reads at most the profile page and one "more posts" query now


def _quick(h: str, since: str | None, limit: int) -> tuple[list[dict], bool]:
    """What there is without waiting on Instagram: a fresh list, Meta's API, the web read only if a line has budget
    right now (and then just its first 24), else the embed if its line is free, the last read and the Wayback copy."""
    c = _cached(h)
    covered = c.get("complete") or (since and c.get("to") and since[:10] >= c["to"][:10])
    if (_fresh(c, "posts_at", POSTS_TTL) and c.get("posts") and covered) or exits.ready("instagram"):
        return _posts(h, since, limit if covered else min(limit, QUICK_LIMIT))
    if got := _graph(h, since, limit):
        return got[1], got[2]
    got = _fallback_posts(h, embed=exits.ready("instagram_embed"))
    if got is None:
        raise ValueError(f"no Instagram account @{h}")
    return got, False


async def posts(url: str, since: str | None = None, limit: int = 400, wait: bool = True) -> tuple[list[dict], bool]:
    """(posts newest first back to `since`, complete?) for a public account, logged out. When Instagram blocks the web
    route on every exit: whatever the other routes hold (the embed's 6 newest, the last list read, the Wayback
    Machine's copy), with complete False: always what there is, never nothing. wait=False (a search): never waits on
    Instagram's budget; whatever is quick now, complete False when more is due (collect fills the rest later)."""
    h = (collect.handle(url) or url).lower()
    try:
        return await asyncio.to_thread(_posts if wait else _quick, h, since, limit)
    except Blocked as e:
        got = await asyncio.to_thread(_fallback_posts, h, wait or exits.ready("instagram_embed"))
        if got is None:
            raise ValueError(f"no Instagram account @{h}") from e
        if not got:
            raise
        return [p for p in got if not since or (p["posted_at"] or "")[:10] >= since[:10]][:limit], False  # partial
