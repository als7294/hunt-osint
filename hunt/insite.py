"""Signed-in people search: a name (and a town) → profiles, through each platform's own search, in the Hunt Browser.

Runs only for platforms the accounts vault shows connected (hunt/vault.py); otherwise it says so and costs nothing.
  Instagram  its search API from inside an instagram.com page (the browser's own session), then each profile's
             web_profile_info: bio, name, link, followers, private, business city. No profile page, no Story is opened.
  Facebook   its people search page (name + town), read from the page's own JSON; then each profile's page, for the
             Intro lines (Lives in, From, Works at). Facebook shows no one who looked.
  TikTok     its user search, read off the network. Profiles are never opened signed in (TikTok's profile-view history
             can show the viewer), so nothing more is read here; collect.py reads them signed out.
Never LinkedIn (a signed-in profile open shows her). Every profile found is a Finding with a `site_search` clue: the
search page that listed it and what it showed; a `place` clue when the town shows on the profile.

A source module (hunt/sources): NAME, KINDS, NARROWS, DEADLINE, HEALTH_NOTE, search(seed, narrowing).
"""

import asyncio
import json
import re
from urllib.parse import quote, quote_plus

from . import browser, collect, exits, match, vault
from .seed import Finding, Seed

NAME = "signedin"
KINDS = {"name"}
NARROWS = ("location", "address")
DEADLINE = 90
HEALTH_NOTE = "the platforms' own people search, through the accounts signed in to Hunt's browser"
PLATFORMS = ("instagram", "facebook", "tiktok")
LIMIT = 8  # profiles read per platform
IG_APP = "936619743392459"  # the web app's id, which instagram.com's own pages send with every API call
LABEL = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok"}


def _town(narrowing) -> str:
    for s in narrowing or ():
        if s.kind in NARROWS and s.value:
            parts = [p.strip() for p in str(s.value).split(",") if p.strip()]
            return parts[-2] if s.kind == "address" and len(parts) >= 3 else parts[0]
    return ""


def _clue(platform: str, search_url: str, name: str, town: str) -> dict:
    return {"type": "site_search", "url": search_url, "where": platform,
            "quote": f"{LABEL[platform]}'s own people search lists it for '{name}'" + (f" ({town})" if town else "")}


def _place(town: str, url: str, text: str) -> dict | None:
    if town and town.lower() in (text or "").lower():
        return {"type": "place", "url": url, "quote": f"'{town}' on the profile: {' '.join(text.split())[:160]}",
                "weight": match.bits(0.7, 0.1)}
    return None


# Parsers (also fed fixtures by test_collect.py)

def ig_users(data: dict) -> list[dict]:
    """Instagram topsearch → [{username, full_name, private, image}]."""
    out = []
    for u in (data or {}).get("users") or []:
        u = u.get("user") or u
        if u.get("username"):
            out.append({"username": u["username"], "full_name": u.get("full_name"), "private": u.get("is_private"),
                        "image": u.get("profile_pic_url")})
    return out


def ig_profile(data: dict) -> dict:
    u = ((data or {}).get("data") or {}).get("user") or {}
    city = u.get("business_address_json")
    try:
        city = (json.loads(city) if isinstance(city, str) else city or {}).get("city_name")
    except ValueError:
        city = None
    return {k: v for k, v in {"fullname": u.get("full_name"), "bio": u.get("biography"), "website": u.get("external_url"),
                              "followers": (u.get("edge_followed_by") or {}).get("count"), "private": u.get("is_private"),
                              "image": u.get("profile_pic_url_hd") or u.get("profile_pic_url"), "location": city,
                              "category": u.get("category_name"),
                              "email": u.get("business_email") or u.get("public_email"), "posts": (u.get("edge_owner_to_timeline_media") or {}).get("count")}.items()
            if v not in (None, "")}


def fb_people(body) -> list[dict]:
    """Facebook search results: every User entity with the snippet lines beside it."""
    out, seen = [], set()
    for d in collect.walk(body):
        ent = d.get("entity") if isinstance(d.get("entity"), dict) else None
        if not ent or ent.get("__typename") != "User" or not ent.get("url") or ent["url"] in seen:
            continue
        seen.add(ent["url"])
        lines = [s for x in collect.walk(d) for s in (x.get("text"),) if isinstance(s, str) and s != ent.get("name")]
        out.append({"url": ent["url"].split("?")[0], "full_name": ent.get("name") or d.get("title", {}).get("text"),
                    "image": ((ent.get("profile_picture") or {}).get("uri")), "snippet": " · ".join(dict.fromkeys(lines))[:300]})
    return out


def tt_users(body) -> list[dict]:
    out = []
    for d in collect.walk(body):
        u = d.get("user_info") if isinstance(d.get("user_info"), dict) else None
        if u and u.get("unique_id"):
            out.append({"username": u["unique_id"], "full_name": u.get("nickname"), "bio": u.get("signature"),
                        "followers": u.get("follower_count"), "image": ((u.get("avatar_thumb") or {}).get("url_list") or [None])[0]})
    return out


INTRO = re.compile(r"^(?:Lives in|From|Works at|Worked at|Studied at|Studies at|Went to)\s.+$", re.M)


# Browser work (runs on the engine's loop through browser.call)

async def _instagram(name: str, town: str, emit) -> list[Finding]:
    t = await browser.tab("instagram", "https://www.instagram.com/")
    if not await browser.human_check(t, emit, timeout=60):
        raise RuntimeError("Instagram wants a sign-in or a check")
    api = f"/api/v1/web/search/topsearch/?context=user&query={quote(name)}"
    users = ig_users(await _get_json(t, api, {"X-IG-App-ID": IG_APP}))[:LIMIT]
    search_url = f"https://www.instagram.com/explore/search/keyword/?q={quote_plus(name)}"
    out = []
    for u in users:
        await browser.pause(0.8, 1.8)
        prof = ig_profile(await _get_json(t, f"/api/v1/users/web_profile_info/?username={u['username']}", {"X-IG-App-ID": IG_APP}))
        url = f"https://www.instagram.com/{u['username']}/"
        attrs = {"fullname": u.get("full_name"), "image": u.get("image"), "private": u.get("private")} | prof
        attrs = {k: v for k, v in attrs.items() if v not in (None, "")}
        attrs["clues"] = [_clue("instagram", search_url, name, town)]
        if p := _place(town, url, f"{prof.get('bio', '')} {prof.get('location', '')}"):
            attrs["clues"].append(p)
        out.append(Finding(NAME, Seed("name", name), "Instagram", url, attrs))
    return out


async def _get_json(t, path: str, headers: dict) -> dict:
    """GET a same-site API path from inside the page, with the page's own cookies (read-only: GET only)."""
    res = await t.page.evaluate("""async ([p, h]) => { const r = await fetch(p, {headers: h, credentials: 'include'});
        return {status: r.status, text: await r.text()}; }""", [path, headers])
    if res["status"] != 200:
        raise RuntimeError(f"HTTP {res['status']} from {path.split('?')[0]}")
    try:
        return json.loads(res["text"])
    except ValueError:
        raise RuntimeError(f"{path.split('?')[0]} didn't answer JSON (signed out?)")


async def _facebook(name: str, town: str, emit) -> list[Finding]:
    search_url = f"https://www.facebook.com/search/people/?q={quote_plus(' '.join(filter(None, (name, town))))}"
    people = await _listen("facebook", search_url, emit, fb_people, re.compile(r"/api/graphql"))
    out = []
    for p in people[:LIMIT]:
        t = await browser.tab("facebook", p["url"])  # Facebook shows no one who looked
        await browser.pause(1.5, 2.5)
        try:
            intro = INTRO.findall(await t.page.inner_text("body", timeout=8000))[:6]
        except Exception:  # noqa: BLE001  a slow page: the search's own lines still count
            intro = []
        attrs = {"fullname": p.get("full_name"), "image": p.get("image"), "snippet": p.get("snippet"),
                 "location": next((re.sub(r"^(?:Lives in|From)\s+", "", i) for i in intro if i.startswith(("Lives in", "From"))), None),
                 "employer": next((re.sub(r"^Works? at\s+|^Worked at\s+", "", i) for i in intro if "orked at" in i or i.startswith("Works at")), None),
                 "intro": intro}
        attrs = {k: v for k, v in attrs.items() if v not in (None, "", [])}
        attrs["clues"] = [_clue("facebook", search_url, name, town)]
        if pl := _place(town, p["url"], " ".join(intro) + " " + (p.get("snippet") or "")):
            attrs["clues"].append(pl)
        out.append(Finding(NAME, Seed("name", name), "Facebook", p["url"], attrs))
    return out


async def _tiktok(name: str, town: str, emit) -> list[Finding]:
    search_url = f"https://www.tiktok.com/search/user?q={quote_plus(name)}"
    users = await _listen("tiktok", search_url, emit, tt_users, re.compile(r"/api/search/user/"))
    out = []
    for u in users[:LIMIT]:
        url = f"https://www.tiktok.com/@{u['username']}"
        attrs = {k: v for k, v in {"fullname": u.get("full_name"), "bio": u.get("bio"), "followers": u.get("followers"),
                                   "image": u.get("image")}.items() if v not in (None, "")}
        attrs["clues"] = [_clue("tiktok", search_url, name, town)]
        if p := _place(town, url, u.get("bio") or ""):
            attrs["clues"].append(p)
        out.append(Finding(NAME, Seed("name", name), "TikTok", url, attrs))
    return out


async def _listen(platform, url, emit, parse, feed) -> list:
    """Open a search page in the platform's tab and gather `parse` results from its JSON (network and page)."""
    t = await browser.tab(platform)
    got, pending = [], set()

    async def read(resp):
        try:
            if resp.request.resource_type in ("xhr", "fetch") and feed.search(resp.url):
                got.extend(parse(_loads(await resp.text())))
        except Exception:  # noqa: BLE001
            pass

    def on(resp):
        task = asyncio.ensure_future(read(resp))
        pending.add(task)
        task.add_done_callback(pending.discard)
    t.page.on("response", on)
    try:
        await t.page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        await browser.pause(2.5, 3.5)
        if not await browser.human_check(t, emit, timeout=60):
            raise RuntimeError(f"{LABEL[platform]} wants a sign-in or a check")
        await browser.scroll(t.page)
        if pending:
            await asyncio.wait(list(pending), timeout=10)
        got.extend(parse([json.loads(b) for b in collect.EMBEDDED.findall(await t.page.content()) if _ok(b)]))
    finally:
        t.page.remove_listener("response", on)
    seen, out = set(), []
    for g in got:
        key = g.get("url") or g.get("username")
        if key not in seen:
            seen.add(key)
            out.append(g)
    return out


def _loads(text: str):
    try:
        return json.loads(text)
    except ValueError:  # Facebook: several JSON documents, one per line
        return [json.loads(line) for line in text.splitlines() if _ok(line)]


def _ok(s: str) -> bool:
    try:
        json.loads(s)
        return True
    except ValueError:
        return False


RUN = {"instagram": _instagram, "facebook": _facebook, "tiktok": _tiktok}


async def search(seed: Seed, narrowing: list[Seed] = (), emit=lambda e: None):
    try:
        on = [p for p in PLATFORMS if await vault.connected(p)]
    except Exception as e:  # noqa: BLE001  no browser on this machine
        return [], 0, f"Hunt's browser isn't available here ({type(e).__name__}); not run"
    if not on:
        return [], 0, "no account signed in to Hunt's browser (Settings → Accounts); not run"
    town, found, said = _town(narrowing), [], []
    for p in on:  # one at a time: each uses its platform's one tab, at a human pace
        try:
            got = await browser.call(RUN[p], seed.value, town, emit)
            vault.used(p)
            found += got
            said.append(f"{LABEL[p]}: {len(got)}")
        except Exception as e:  # noqa: BLE001  one platform failing never loses the others
            said.append(f"{LABEL[p]}: {str(e)[:120]}")
    return found, 0, f"'{seed.value}'" + (f" in {town}" if town else "") + " via signed-in search: " + ", ".join(said)


# Reading one profile, logged out where the site allows: what search and enrich can't get over plain HTTP

MENTION = re.compile(r"(?<![\w.])@\s?([A-Za-z0-9_](?:[A-Za-z0-9_.]{0,28}[A-Za-z0-9_])?)")
DOMAIN = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|net|org|io|co|me|shop|tv|app|dev|us|link|bio|page|store))\b", re.I)


def _unwrap(url: str) -> str:
    """Instagram's l.instagram.com/?u=<target> redirect → the target."""
    from urllib.parse import parse_qs, urlparse
    q = parse_qs(urlparse(url).query)
    return q["u"][0] if "l.instagram.com" in url and q.get("u") else url


def ig_user(body) -> dict | None:
    """The profile in Instagram's own page JSON (signed out it's under xig_user_by_username)."""
    for d in collect.walk(body):
        u = d.get("xig_user_by_username") or (d.get("user") if isinstance(d.get("user"), dict) and "biography" in d["user"] else None)
        if isinstance(u, dict) and u.get("username"):
            return u
    return None


def ig_facts(u: dict) -> dict:
    links = [_unwrap(l.get("lynx_url") or l.get("url") or "") for l in u.get("bio_links") or []] + \
        ([_unwrap(u["external_url"])] if u.get("external_url") else [])
    return _facts("instagram", u.get("username"), u.get("full_name"), u.get("biography"), links,
                  u.get("follower_count") or (u.get("edge_followed_by") or {}).get("count"),
                  u.get("following_count") or (u.get("edge_follow") or {}).get("count"),
                  u.get("media_count") or (u.get("edge_owner_to_timeline_media") or {}).get("count"),
                  u.get("is_private"), u.get("is_verified"), u.get("profile_pic_url_hd") or u.get("profile_pic_url"),
                  pronouns=u.get("pronouns") or None, category=u.get("category_name"),
                  emails=[e for e in (u.get("business_email"), u.get("public_email")) if e],
                  phones=[_phone(u.get("public_phone_country_code"), p) for p in (u.get("business_phone_number"), u.get("contact_phone_number"),
                                                                                  u.get("public_phone_number")) if p],
                  address=_address(u.get("business_address_json")))


def tt_facts(info: dict) -> dict:
    u, st = info.get("user") or {}, info.get("stats") or {}
    link = (u.get("bioLink") or {}).get("link")
    return _facts("tiktok", u.get("uniqueId"), u.get("nickname"), u.get("signature"), [link] if link else [],
                  st.get("followerCount"), st.get("followingCount"), st.get("videoCount"), u.get("privateAccount"),
                  u.get("verified"), u.get("avatarLarger") or u.get("avatarThumb"))


EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)")


def _phone(cc, number) -> str:
    number = str(number).strip()
    return f"+{cc} {number}" if cc and not number.startswith("+") else number


def _address(raw) -> str | None:
    try:
        a = json.loads(raw) if isinstance(raw, str) else raw or {}
    except ValueError:
        return None
    return ", ".join(x for x in (a.get("street_address"), a.get("city_name"), a.get("zip_code")) if x) or None


def _facts(platform, handle, name, bio, links, followers, following, posts, private, verified, image, emails=(), phones=(), **more) -> dict:
    bio = bio or ""
    # contact details the profile shows: its contact buttons, and any written in the bio (never a masked recovery hint)
    more["emails"] = list(dict.fromkeys([e.lower() for e in emails] + [e.lower() for e in EMAIL.findall(bio)]))
    more["phones"] = list(dict.fromkeys(list(phones) + PHONE.findall(bio)))
    mentions = [m for m in dict.fromkeys(MENTION.findall(bio)) if m.lower() != (handle or "").lower()]
    sites = [d.lower() for d in dict.fromkeys(DOMAIN.findall(bio))]
    out = {"platform": platform, "handle": handle, "fullname": name, "bio": bio, "links": [l for l in links if l],
           "mentions": mentions, "bio_sites": sites, "followers": followers, "following": following, "posts": posts,
           "private": private, "verified": verified, "image": image} | more
    return {k: v for k, v in out.items() if v not in (None, "", []) or k in ("emails", "phones")}


def unread(url: str, kind: str, why: str) -> dict:
    """A profile page that couldn't be read: read "blocked" (refused or blank on every exit, the office line included),
    "failed" (a network error) or "skipped" (HUNT_SKIP switched the site off: nothing was asked). Never scored as a blank profile: search shows "couldn't read the page" instead."""
    return {"platform": collect.platform_of(url), "handle": collect.handle(url), "url": url, "read": kind, "how": why[:200]}


async def profile(url: str) -> dict | None:
    """One profile's facts {platform, handle, fullname, bio, links, mentions (@handles in the bio), bio_sites, followers,
    following, posts, private, verified, image, url, how}; None when the account isn't there; unread() {read: "blocked"
    | "failed", how} when its page couldn't be read (a blank TikTok page or an Instagram block on every exit). TikTok over
    plain HTTP through the exits (never signed in: profile-view history), Instagram logged out (instaloader, then the
    cookie-free browser; Instagram shows no one who looked, and Story views are blocked). Raises nothing."""
    p = collect.platform_of(url)
    if p and exits.off(p):  # HUNT_SKIP: no request at all
        return unread(url, "skipped", f"{p.capitalize()} is switched off (HUNT_SKIP)")
    if p == "tiktok":
        import httpx
        from . import public
        from .sources._api import UA
        h = collect.handle(url)
        u = f"https://www.tiktok.com/@{h}"

        async def go(e):
            try:
                async with httpx.AsyncClient(proxy=e.proxy, timeout=30, follow_redirects=True, headers={"User-Agent": UA}) as c:
                    r = await c.get(u)
            except httpx.TransportError as err:  # a timeout or a tunnel blip: this way out rests a minute, the next one reads
                failed.append(type(err).__name__)
                raise exits.Dead(str(err)) from err
            page = public._page_json(r, "webapp.user-detail")
            if (page.get("userInfo") or {}).get("user"):
                return page["userInfo"]
            if isinstance(wall := public._tt_wall(r), public.Wall):
                raise exits.Blocked(str(wall))
            if page.get("statusCode"):  # TikTok's own answer: no such account (or one it won't show anyone)
                return None
            raise exits.Blocked("TikTok's page carried no profile (blank or a challenge page)")  # the next exit tries
        failed: list[str] = []
        try:
            info = await exits.arun("tiktok", go)
        except exits.Blocked as e:  # every way out tried: refused, blank, or (all of them) a network error
            return unread(u, "failed" if failed and "every exit" in str(e) else "blocked",
                          f"TikTok: {', '.join(dict.fromkeys(failed))} on every way out" if failed else f"TikTok: {e}")
        except httpx.HTTPError as e:
            return unread(u, "failed", f"TikTok: {type(e).__name__}")
        return tt_facts(info) | {"url": u, "how": "TikTok's public page"} if info else None
    if p == "instagram":
        from . import igfree
        u = f"https://www.instagram.com/{collect.handle(url)}/"
        try:  # plain HTTP through instaloader first (~1-2 s, no browser); the cookie-free browser if Instagram balks
            got = await igfree.page_user(u)
            return ig_facts(got) | {"url": u, "how": "Instagram's own page, logged out"} if got else None
        except igfree.Blocked as e:
            why = str(e)
        if "paused until" in why:  # the shared budget (exits.BUDGET) says wait: the browser would only spend more
            return unread(u, "blocked", f"Instagram: {why}")
        line = next((e for e in exits.exits() if not e.proxy), None)  # the cookie-free browser goes out this line
        try:
            if line:
                await asyncio.to_thread(line.wait, "instagram")  # its token from the same budget, or Paused
            got = await browser.call(_ig_profile, u)
        except exits.Paused as e:
            return unread(u, "blocked", f"Instagram: {e}")
        except Exception as e:  # noqa: BLE001  no browser here, or the page never loaded
            return unread(u, "blocked", f"Instagram: {why}; browser: {type(e).__name__}")
        if not got and line:  # an empty page is a sign too: that line rests for Instagram, for every process
            line.rest("instagram", why="the cookie-free browser got no profile")
        return got or unread(u, "blocked", f"Instagram: {why}")
    return None


async def _ig_profile(url: str) -> dict | None:
    """Logged out, in the cookie-free browser: a stranger's visit whatever she signed in to."""
    page = await (await browser.clean()).new_page()  # its own page: several reads can run at once
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        blocks = []
        for _ in range(12):  # no human pacing on a logged-out read: take the profile the moment its JSON is in the page
            html = await page.content()
            if "xig_user_by_username" in html or '"biography"' in html:
                blocks = [json.loads(b) for b in collect.EMBEDDED.findall(html) if _ok(b)]
                if ig_user(blocks):
                    break
            await asyncio.sleep(0.5)
    finally:
        await page.close()
    u = ig_user(blocks)
    return ig_facts(u) | {"url": url, "how": "Instagram's own page, logged out"} if u else None


# The circle session's reads (hunt/circle.family_search through collect.circle_reads): friends, followers and likers,
# read-only through Instagram's own web API from inside an instagram.com page signed in as her. Nothing is opened that
# shows her to anyone (no profile page, no Story); these lists notify no one. Other platforms: [] / None for now.
# Never raises: the caller doesn't catch.

FOLLOW_CAP = 1000  # people read per list
PAGE = 50


FB_LOCKED = re.compile(r"locked (?:their|his|her) profile|this profile is locked|only .{0,30}friends can see", re.I)
FB_HIDDEN = re.compile(r"no friends to show|friends list is hidden|doesn't share|hasn't shared", re.I)


class CircleReads:
    """Her signed-in session (Instagram's followers, likers and Facebook's friends show only signed in; Hunt is free, so
    there is no paid route). `status[url]` says what a followers read found: listed | private | not listed | unavailable."""

    def __init__(self, case=None):
        self.case, self._ids, self._lists = case, {}, {}
        self.notes: list[str] = []
        self.status: dict[str, str] = {}

    async def followers(self, account_url: str) -> list[dict]:
        """[{handle, name, url, follows_back, private}]: an Instagram account's followers, or a Facebook profile's
        friends (follows_back None: friendship is mutual)."""
        if collect.platform_of(account_url) == "facebook":
            return await self._fb_friends_read(account_url)
        out = await self._safe("followers", account_url, [], self._followers, account_url)
        self.status[account_url] = "listed" if out else await self._why_empty(account_url)
        return out

    async def following(self, account_url: str) -> list[dict]:
        """[{handle, name, url, private, verified, followers, posts}]: who an Instagram account follows (the same read
        followers() makes for follows_back, so asking both costs one list). Facebook: its friends, as followers()."""
        if collect.platform_of(account_url) == "facebook":
            return await self._fb_friends_read(account_url)
        async def read(url):
            return await self._list(await self._tab(), url, "following")
        return await self._safe("following", account_url, [], read, account_url)

    async def likers(self, account_url: str, limit: int = 60) -> list[dict]:
        """[{handle, name, url, count}]: who liked (on Facebook, reacted to) the account's recent posts, count = on how
        many, most first."""
        if collect.platform_of(account_url) == "facebook":
            self.notes.append(f"reactions on {account_url}: no free read lists who reacted on Facebook")
            return []
        return await self._safe("likers", account_url, [], self._likers, account_url, limit)

    async def follows(self, account_url: str, target_url: str) -> bool | None:
        """Does account_url follow target_url? None when it can't be told (another platform, a private list)."""
        if collect.platform_of(account_url) == collect.platform_of(target_url) == "facebook":
            friends = await self._fb_friends_read(account_url)
            return None if self.status.get(account_url) != "listed" else \
                any(p["handle"].lower() == collect.handle(target_url).lower() for p in friends)
        if collect.platform_of(account_url) != "instagram" or collect.platform_of(target_url) != "instagram":
            return None
        if await _connected("instagram"):  # one filtered query, free: cheaper than buying the whole list
            got = await self._safe("follows", account_url, None, self._follows, account_url, target_url)
            if got is not None:
                return got
        return None

    async def _why_empty(self, url: str) -> str:
        """An empty list: a private account (only followers see it) or a public one that lists no one."""
        try:
            f = await profile(url)
        except Exception:  # noqa: BLE001
            f = None
        why = "unavailable" if f is None else "private" if f.get("private") else "not listed"
        self.notes.append(f"followers of {url}: {why}")
        return why

    async def _fb_friends_read(self, url: str) -> list[dict]:
        """A Facebook friends list: no login-free route exists (the one Apify actor wants her password, which Hunt never
        gives anyone), so it's her signed-in session, one short visit to the Friends tab."""
        key = (collect.handle(url).lower(), "fb-friends")
        if key in self._lists:
            return self._lists[key]
        if not await _connected("facebook"):
            self.notes.append(f"friends of {url}: Facebook shows friends lists only signed in, and no Facebook account is signed in")
            self.status[url] = "unavailable"
            return []
        try:
            people, why = await browser.call(_fb_friends, url)
        except Exception as e:  # noqa: BLE001
            self.notes.append(f"friends of {url}: {type(e).__name__}: {str(e)[:120]}")
            self.status[url] = "unavailable"
            return []
        self.status[url] = "listed" if people else why
        if not people:
            self.notes.append(f"friends of {url}: {why}")
        if self.case is not None:
            self.case.audit("signed-in read", {"what": "facebook friends", "account": url, "result": len(people), "status": self.status[url]})
        self._lists[key] = people
        return people

    async def _safe(self, what, url, default, fn, *args):
        if collect.platform_of(url) != "instagram":
            self.notes.append(f"{what}: {url} is not on Instagram; only Instagram's lists are read so far")
            return default
        try:
            if not await vault.connected("instagram"):
                self.notes.append(f"{what}: the free read found nothing, and no Instagram account is signed in (the fallback)")
                return default
            if not await collect.ig_signed_ready():  # her session rests after a challenge, or Instagram is switched off
                self.notes.append(f"{what} {url}: her Instagram session is resting or Instagram is switched off")
                return default
            await collect.spend_signed()  # the session's own budget (exits.BUDGET["instagram_signed"])
            out = await browser.call(fn, *args)
            if isinstance(out, list):  # a list pages ~25 people a request: book the pages read
                for _ in range(len(out) // 25):
                    exits._tokens(collect.SIGNED_SITE, collect.signed_exit(), True)
            vault.used("instagram")
            if self.case is not None:
                self.case.audit("signed-in read", {"what": what, "account": url, "result": out if isinstance(out, bool) else len(out)})
            return out
        except Exception as e:  # noqa: BLE001  a private list, a wall, a rate limit: no answer, never a crash
            collect.signed_trouble(e)  # a challenge or "wait" rests her session for every process
            self.notes.append(f"{what} {url}: {type(e).__name__}: {str(e)[:120]}")
            return default

    async def _tab(self):
        t = await browser.tab("instagram")
        if "instagram.com" not in t.page.url:
            await t.page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=45_000)
            await browser.pause(1.5, 2.5)
        return t

    async def _id(self, t, url: str) -> str:
        h = collect.handle(url).lower()
        if h not in self._ids:
            data = await _get_json(t, f"/api/v1/users/web_profile_info/?username={quote(h)}", {"X-IG-App-ID": IG_APP})
            self._ids[h] = str(((data.get("data") or {}).get("user") or {})["id"])
        return self._ids[h]

    async def _list(self, t, url: str, kind: str, query: str = "") -> list[dict]:
        key = (collect.handle(url).lower(), kind, query)
        if key in self._lists:
            return self._lists[key]
        uid, out, max_id = await self._id(t, url), [], ""
        while len(out) < FOLLOW_CAP:
            path = f"/api/v1/friendships/{uid}/{kind}/?count={PAGE}" + (f"&query={quote(query)}" if query else "") + \
                   (f"&max_id={quote(max_id)}" if max_id else "")
            data = await _get_json(t, path, {"X-IG-App-ID": IG_APP})
            out += [_person(u) for u in data.get("users") or []]
            max_id = str(data.get("next_max_id") or "")
            if not max_id or query:
                break
            await browser.pause(0.9, 2.0)
        self._lists[key] = out
        return out

    async def _followers(self, url: str) -> list[dict]:
        t = await self._tab()
        people = await self._list(t, url, "followers")
        mutual = {p["handle"].lower() for p in await self._list(t, url, "following")}
        return [p | {"follows_back": p["handle"].lower() in mutual} for p in people]

    async def _likers(self, url: str, limit: int) -> list[dict]:
        t = await self._tab()
        uid = await self._id(t, url)
        feed = await _get_json(t, f"/api/v1/feed/user/{uid}/?count=12", {"X-IG-App-ID": IG_APP})
        counts, people = {}, {}
        for item in (feed.get("items") or [])[:12]:
            await browser.pause(0.9, 2.0)
            data = await _get_json(t, f"/api/v1/media/{str(item.get('pk') or item.get('id')).split('_')[0]}/likers/", {"X-IG-App-ID": IG_APP})
            for u in data.get("users") or []:
                p = _person(u)
                counts[p["handle"]] = counts.get(p["handle"], 0) + 1
                people[p["handle"]] = p
        ranked = sorted(people.values(), key=lambda p: -counts[p["handle"]])[:limit]
        return [p | {"count": counts[p["handle"]]} for p in ranked]

    async def _follows(self, url: str, target: str) -> bool:
        t = await self._tab()
        want = collect.handle(target).lower()
        return any(p["handle"].lower() == want for p in await self._list(t, url, "following", query=want))


def _person(u: dict) -> dict:
    h = u.get("username") or ""
    # size, when Instagram's users list carries it (rank: a public figure is no family sign; few posts fits a second account)
    size = {k: u[f] for k, f in (("verified", "is_verified"), ("followers", "follower_count"), ("posts", "media_count")) if u.get(f) is not None}
    return {"handle": h, "name": u.get("full_name") or "", "url": f"https://www.instagram.com/{h}/", "private": u.get("is_private")} | size


# the investigator's dead giveaways : the birthday, and LinkedIn

# the investigator (answer 3) searches "cumpleaños" as well as "birthday": Spanish wishes and first-person forms count the same
# Florida claimants: English, Spanish, Portuguese, French and Haitian Creole. Portuguese "aniversário" only
# with its accent (Spanish "aniversario" is a wedding anniversary); Creole "fèt" alone is any party, so "bòn fèt" / "fèt mwen".
BDAY = re.compile(r"\b(?:birth ?day|b-?day|bday|cumpleaños|cumpleanos|feliz cumple|cumple|aniversario de vida|cumpleañer[oa]s?|"
                  r"cumplo \d+(?: años| anos)?|felicidades en tu d[ií]a|"
                  r"aniversário|aniversariante|fiz \d+ anos|"
                  r"anniversaire|anniv|j'ai eu \d+ ans|"
                  r"b[òo]n f[èe]t|f[èe]t mwen|jou f[èe]t|aniv[èe]s[èe])\b", re.I)
CAKE = re.compile(r"🎂|🥳")
HAPPY = re.compile(r"\b(?:happy|hbd|feliz|felicidades|felicitaciones|parab[ée]ns|joyeux|bon|b[òo]n)\b", re.I)
BIO_BDAY = re.compile(r"(?:🎂|\bb-?day\b|\bbirthday\b|\bborn\b|\bcumple(?:años)?\b)[:\s-]*([A-Za-z]{3,9}\.? \d{1,2}|\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?)", re.I)


def is_birthday(text: str) -> bool:
    return bool(BDAY.search(text or "") or (CAKE.search(text or "") and HAPPY.search(text or "")))


def birthday_hits(items: list[dict], account: str, by_others: bool = False) -> list[dict]:
    """Posts (or wishes) that mention a birthday: [{date, text, url, kind: post|wish, by}]."""
    out = []
    for i in items:
        if is_birthday(i.get("text") or ""):
            out.append({"date": i.get("posted_at"), "text": " ".join((i.get("text") or "").split())[:400], "url": i.get("url"),
                        "kind": "wish" if by_others or i.get("by_others") else "post", "by": i.get("handle") or account})
    return out


def bio_birthday(bio: str) -> str | None:
    """A birthday written in a bio ("🎂 March 3", "bday 3/14"), as written."""
    m = BIO_BDAY.search(bio or "")
    return m[1] if m else None


async def birthdays(url: str, case=None, born: tuple[int, int] | None = None) -> dict:
    """For one candidate account on Facebook, Instagram or TikTok: {platform, url, bio_birthday, about_birthday,
    hits: [{date, text, url, kind: post|wish, by}], checked (posts looked at), how, notes}. Signed in where a session
    exists (Facebook's search inside the profile, Instagram's feed), logged out where the page allows (TikTok always:
    profile-view history), plus any posts of that account already saved in `case`. Read-only; never raises. (`born` is
    kept for callers; Facebook's search inside the profile, signed in, is what reaches years back.)"""
    p = collect.platform_of(url)
    out = {"platform": p, "url": url, "bio_birthday": None, "about_birthday": None, "hits": [], "checked": 0, "how": [], "notes": []}
    if p not in ("facebook", "instagram", "tiktok"):
        out["notes"].append("birthday reads cover Facebook, Instagram and TikTok")
        return out
    items = []
    if case is not None:  # what Hunt already saved from this account
        rows = case.rows("select url, posted_at, text from posts where account_url = ?", url) if _has_posts(case) else []
        items += [dict(r) for r in rows]
        if rows:
            out["how"].append(f"{len(rows)} saved posts")
    try:
        if p == "tiktok":
            f = await profile(url)
            out["bio_birthday"] = bio_birthday((f or {}).get("bio"))
            got, _ = await collect._ytdlp_list("tiktok", url, None)  # signed out, always
            items += got
            out["how"].append(f"TikTok's profile listing, logged out ({len(got)} posts)")
        elif p == "instagram":
            f = await profile(url)
            out["bio_birthday"] = bio_birthday((f or {}).get("bio"))
            from . import igfree
            try:  # every post, logged out (instaloader), free
                got, _ = await igfree.posts(url)
                out["how"].append(f"Instagram, logged out ({len(got)} posts)")
            except igfree.Blocked as e:
                got = None
                out["notes"].append(f"Instagram logged out: {e}")
            if got is None and await collect.ig_signed_ready():  # the fallback: her own session, on its own budget
                try:
                    await collect.spend_signed()
                    got = await browser.call(_ig_captions, url)
                    for _ in range(len(got) // 12):  # the feed pages 12 posts a request
                        exits._tokens(collect.SIGNED_SITE, collect.signed_exit(), True)
                    out["how"].append(f"Instagram feed, signed in ({len(got)} posts)")
                except Exception as e:  # noqa: BLE001  spent, resting or challenged: no captions this time, never a crash
                    collect.signed_trouble(e)
                    out["notes"].append(f"Instagram signed in: {str(e)[:120]}")
            items += got or []
        else:
            from . import fbfree
            try:  # logged out (facebook-gql-scraper), newest first
                got, _ = await fbfree.posts(url, None, BDAY_FB)
                items += got
                out["how"].append(f"Facebook, logged out, newest {len(got)} posts")
            except fbfree.Blocked as e:
                out["notes"].append(f"Facebook logged out: {e}")
            if not await _connected("facebook"):
                out["notes"].append("Facebook's search inside the profile and its About birthday need a sign-in (optional: "
                                    "Settings → Accounts → Facebook)")
            else:
                about, found = await browser.call(_fb_birthdays, url)
                out["about_birthday"] = about
                items += found
                out["how"].append(f"Facebook's search inside the profile, signed in ({len(found)} posts)")
    except Exception as e:  # noqa: BLE001  a wall or a broken page: say so, keep what was found
        out["notes"].append(f"{type(e).__name__}: {str(e)[:160]}")
    seen = set()
    for h in birthday_hits(items, collect.handle(url)):
        if h["url"] not in seen:
            seen.add(h["url"])
            out["hits"].append(h)
    out["checked"] = len({i.get("url") for i in items})
    return out


BDAY_FB = 60  # Facebook posts read logged out per candidate for birthdays (3 a call)


def _has_posts(case) -> bool:
    return bool(case.db.execute("select 1 from sqlite_master where name = 'posts'").fetchone())


async def _connected(platform: str) -> bool:
    try:
        return await vault.connected(platform)
    except Exception:  # noqa: BLE001  no browser here
        return False


async def _ig_captions(url: str, cap: int = 600) -> list[dict]:
    """Every caption of an Instagram account through its feed API, signed in (read-only GETs), newest first."""
    await browser.spaced("instagram", url)
    reads = CircleReads()
    t = await reads._tab()
    uid, out, max_id = await reads._id(t, url), [], ""
    while len(out) < cap:
        data = await _get_json(t, f"/api/v1/feed/user/{uid}/?count=33" + (f"&max_id={quote(max_id)}" if max_id else ""),
                               {"X-IG-App-ID": IG_APP})
        out += [p for p in (collect.ig_node(i) for i in data.get("items") or []) if p]
        max_id = str(data.get("next_max_id") or "")
        if not (data.get("more_available") and max_id):
            break
        await browser.pause(0.9, 2.0)
    return out


FB_ABOUT_BDAY = re.compile(r"(?:Birthday|Birth date|Date of birth)\s*\n?\s*([A-Z][a-z]+ \d{1,2}(?:, \d{4})?)", re.I)


async def _fb_birthdays(url: str) -> tuple[str | None, list[dict]]:
    """Facebook, signed in: the About page's birthday, and the profile's own search for birthday words (the search box
    the investigator uses on the mobile site answers the same at /search/?q= inside the profile)."""
    base, pid = url.split("?")[0].rstrip("/"), re.search(r"[?&]id=(\d+)", url)
    page = (lambda sk, q="": f"https://www.facebook.com/profile.php?id={pid[1]}&sk={sk}" + (f"&q={quote(q)}" if q else "")) if pid else \
        (lambda sk, q="": f"{base}/{sk}/" + (f"?q={quote(q)}" if q else ""))
    await browser.spaced("facebook", url)  # each page counts toward the profile's day
    t = await browser.tab("facebook", page("about_contact_and_basic_info"))
    await browser.pause(2, 3)
    if not await browser.human_check(t, lambda e: None, timeout=0):
        raise RuntimeError("Facebook wants a sign-in or a check")
    m = FB_ABOUT_BDAY.search(await t.page.inner_text("body", timeout=8000))
    found: dict = {}
    for word in ("birthday", "cumpleaños"):  # Facebook's search matches "cumple" and "bday" posts through these two
        await browser.spaced("facebook", url)
        for p in await _listen("facebook", page("search", word), lambda e: None, lambda b: collect.parse("facebook", b),
                               re.compile(r"/api/graphql")):
            found.setdefault(p["url"], p)
        await browser.pause(1.5, 3)
    await browser.leave(t)
    return (m[1] if m else None), list(found.values())


# LinkedIn: logged out only. A signed-in profile open shows her to the person, so the Hunt Browser never opens one.

LI_TITLE = re.compile(r"^(?P<name>[^|–\-]+?)\s*[-–]\s*(?P<headline>.+?)(?:\s*[-–]\s*(?P<company>[^|]+?))?\s*\|\s*LinkedIn", re.S)
LI_LOC = re.compile(r"(?:Location|Ubicación):\s*([^·\n]+)")
LI_EXP = re.compile(r"(?:Experience|Experiencia):\s*([^·\n]+)")


def li_from_page(html: str) -> dict:
    """A public LinkedIn profile page's own data (its JSON-LD Person block)."""
    for b in collect.EMBEDDED.findall(html):
        try:
            data = json.loads(b)
        except ValueError:
            continue
        for d in collect.walk(data):
            if d.get("@type") == "Person" and d.get("name"):
                works = d.get("worksFor") or []
                works = works if isinstance(works, list) else [works]
                addr = d.get("address") or {}
                img = d.get("image")
                return {k: v for k, v in {
                    "name": d.get("name"), "headline": (d.get("jobTitle") or [None])[0] if isinstance(d.get("jobTitle"), list) else d.get("jobTitle"),
                    "city": addr.get("addressLocality") if isinstance(addr, dict) else None,
                    "employers": [w.get("name") for w in works if isinstance(w, dict) and w.get("name")],
                    "schools": [s.get("name") for s in (d.get("alumniOf") or []) if isinstance(s, dict) and s.get("name")],
                    "photo": img.get("contentUrl") if isinstance(img, dict) else img}.items() if v not in (None, "", [])}
    return {}


def li_from_result(title: str = "", snippet: str = "") -> dict:
    """What a search engine shows of a LinkedIn profile: "Name - Headline - Company | LinkedIn" and its snippet."""
    m = LI_TITLE.search(title or "")
    out = {"name": m["name"].strip(), "headline": m["headline"].strip()} if m else {}
    if m and m["company"]:
        out["employers"] = [m["company"].strip()]
    if loc := LI_LOC.search(snippet or ""):
        out["city"] = loc[1].strip()
    if exp := LI_EXP.search(snippet or ""):
        out["employers"] = list(dict.fromkeys(out.get("employers", []) + [exp[1].strip()]))
    return out


async def linkedin(url: str, title: str = "", snippet: str = "") -> dict:
    """One LinkedIn profile, logged out only: {url, name, headline, city, employers, schools, photo, walled, how, note}.
    The public page when LinkedIn serves it; when it walls (it usually does for automated reads), what the search result
    that found it showed (`title`, `snippet`, as search already has them), and a plain note saying so. Never signed in,
    never the Hunt Browser. Never raises."""
    import httpx
    from . import exits
    from .sources._api import UA
    out = {"url": url.split("?")[0], "walled": False}

    async def get(e):  # out the exit used longest ago; LinkedIn's 999/429 moves the read to the next one, if there is one
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, proxy=e.proxy,
                                     headers={"User-Agent": UA, "Accept-Language": "en-US"}) as c:
            got = await c.get(out["url"])
        if got.status_code in (999, 429) and len(exits.exits()) > 1:
            raise exits.Blocked(f"HTTP {got.status_code}")
        return got
    if not exits.ready("linkedin"):  # LinkedIn answers one logged-out read per address every few minutes: the snippet then
        got = li_from_result(title, snippet)
        return out | got | {"walled": True, "how": "the search result that found it" if got else "nothing",
                            "note": "Hunt read a LinkedIn page minutes ago and LinkedIn allows one now and then, so this is what "
                                    "the search result showed"}
    try:
        r = await exits.arun("linkedin", get)
        page = li_from_page(r.text) if r.status_code == 200 else {}
        walled = not page and (r.status_code in (999, 403, 429) or "authwall" in str(r.url) or "login" in str(r.url))
    except Exception as e:  # noqa: BLE001
        page, walled, r = {}, True, None
        out["note"] = f"LinkedIn didn't answer ({type(e).__name__})"
    if page:
        return out | page | {"how": "LinkedIn's public profile page, logged out"}
    got = li_from_result(title, snippet)
    out |= got | {"walled": True, "how": "the search result that found it" if got else "nothing"}
    out.setdefault("note", "LinkedIn showed a sign-in wall to a logged-out read (HTTP "
                   f"{getattr(r, 'status_code', '?')}), so this is what the search result showed" if walled else
                   "LinkedIn's page had no profile data")
    return out


# Instagram, signed in, through its web API (GETs only): a post's comments, and an account's highlights as posts.

async def ig_comments(post_url: str, media_id: str | None = None, cap: int = 300) -> list[dict]:
    """A post's comments and the replies under them, [{author, handle, text, posted_at, likes, reply_to, url}]."""
    reads = CircleReads()
    t = await reads._tab()
    if not media_id:
        media_id = str(collect.shortcode_id(post_url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]))
    mid = str(media_id).split("_")[0]
    out, min_id = [], ""
    while len(out) < cap:
        data = await _get_json(t, f"/api/v1/media/{mid}/comments/?can_support_threading=true" + (f"&min_id={quote(min_id)}" if min_id else ""),
                               {"X-IG-App-ID": IG_APP})
        for c in data.get("comments") or []:
            out.append(_ig_comment(c, post_url))
            if c.get("child_comment_count"):  # the owner's answers usually sit here
                await browser.pause(0.6, 1.4)
                kids = await _get_json(t, f"/api/v1/media/{mid}/comments/{c['pk']}/child_comments/", {"X-IG-App-ID": IG_APP})
                out += [_ig_comment(k, post_url, reply_to=str(c["pk"])) for k in kids.get("child_comments") or []]
        min_id = str(data.get("next_min_id") or "")
        if not min_id:
            break
        await browser.pause(0.8, 1.8)
    return out


def _ig_comment(c: dict, post_url: str, reply_to: str | None = None) -> dict:
    u = c.get("user") or {}
    return {"author": u.get("full_name") or u.get("username"), "handle": u.get("username"), "text": c.get("text"),
            "posted_at": collect._iso(c.get("created_at_utc") or c.get("created_at")), "posted_at_precision": "second",
            "likes": c.get("comment_like_count"), "reply_to": reply_to, "url": post_url}


async def ig_highlights(url: str) -> list[dict]:
    """Every highlight item of an account as a dated post: {url, posted_at, text (the highlight's title), media, id,
    handle, thumb, kind: "highlight", highlight}. Read through the API: no Story is opened, nothing is marked seen."""
    await browser.spaced("instagram", url)
    reads = CircleReads()
    t = await reads._tab()
    uid, h = await reads._id(t, url), collect.handle(url)
    tray = await _get_json(t, f"/api/v1/highlights/{uid}/highlights_tray/", {"X-IG-App-ID": IG_APP})
    out = []
    for reel in tray.get("tray") or []:
        hid, title = str(reel.get("id") or ""), reel.get("title") or ""
        if not hid:
            continue
        await browser.pause(0.8, 1.8)
        data = await _get_json(t, f"/api/v1/feed/reels_media/?reel_ids={quote(hid)}", {"X-IG-App-ID": IG_APP})
        for item in ((data.get("reels") or {}).get(hid) or {}).get("items") or []:
            out.append(highlight_item(item, h, hid, title))
    return out


TAGGED_MAX = 60  # posts read from an account's tagged tab: the newest, where who they are with now shows


async def ig_tagged(url: str, cap: int = TAGGED_MAX) -> list[dict]:
    """Posts by others that tag this account (its "Tagged" tab), newest first, through the API with her session: a
    tagged tab shows nothing to the account. Each page spends one of the session's tokens (collect.spend_signed)."""
    await browser.spaced("instagram", url)
    reads = CircleReads()
    t = await reads._tab()
    uid, h = await reads._id(t, url), collect.handle(url).lower()
    out, max_id = [], ""
    while len(out) < cap:
        await collect.spend_signed()
        data = await _get_json(t, f"/api/v1/usertags/{uid}/feed/?count=12" + (f"&max_id={quote(max_id)}" if max_id else ""),
                               {"X-IG-App-ID": IG_APP})
        out += [p for p in (tagged_item(i, h) for i in data.get("items") or []) if p]
        max_id = str(data.get("next_max_id") or "")
        if not data.get("more_available") or not max_id:
            break
        await browser.pause(0.8, 1.8)
    return out[:cap]


def tagged_item(item: dict, subject: str) -> dict | None:
    """One post of the tagged tab as a collect item with by_others, posted_by, found_as "tagged" and who it tags."""
    owner = ((item.get("user") or item.get("owner") or {}).get("username") or "").lower()
    if not item.get("code") or owner == subject:
        return None
    kids = item.get("carousel_media") or [item]
    tagged = list(dict.fromkeys(((t.get("user") or {}).get("username") or "").lower() for k in kids
                                for t in (k.get("usertags") or {}).get("in") or [] if (t.get("user") or {}).get("username")))
    media = []
    for k in kids:
        v, im = collect._best(k.get("video_versions")), collect._best((k.get("image_versions2") or {}).get("candidates"))
        if v or im:
            media.append(("video", v) if v else ("image", im))
    text = (item.get("caption") or {}).get("text") or ""
    return {"url": f"https://www.instagram.com/p/{item['code']}/", "posted_at": collect._iso(item.get("taken_at")), "text": text,
            "media": media, "id": str(item.get("pk") or "").split("_")[0] or None, "handle": owner,
            "thumb": collect._best((kids[0].get("image_versions2") or {}).get("candidates")), "by_others": True,
            "posted_by": owner or None, "found_as": "tagged", "tagged": tagged, "mentions": collect.mentions(text)}


def highlight_item(item: dict, handle: str, hid: str, title: str) -> dict:
    pk = str(item.get("pk") or item.get("id") or "").split("_")[0]
    video = collect._best(item.get("video_versions"))
    image = collect._best((item.get("image_versions2") or {}).get("candidates"))
    return {"url": f"https://www.instagram.com/{handle}/#highlight-{hid.split(':')[-1]}-{pk}",  # never a /stories/ link
            "posted_at": collect._iso(item.get("taken_at")), "text": title, "media": [("video", video)] if video else [("image", image)] if image else [],
            "id": pk, "handle": handle, "thumb": image, "kind": "highlight", "highlight": hid, "highlight_title": title}


# Facebook: a post's comments (signed in, from the page's own data) and the About section (signed in, or what a
# logged-out visitor is shown, which for a Page is usually its intro).

def fb_comment_nodes(body) -> list[dict]:
    out, seen = [], set()
    for d in collect.walk(body):
        if d.get("__typename") != "Comment" or not isinstance(d.get("body"), dict):
            continue
        key = d.get("id") or d.get("legacy_fbid")
        if key in seen:
            continue
        seen.add(key)
        a = d.get("author") or {}
        parent = (d.get("comment_parent") or d.get("parent_comment") or {}) if isinstance(d.get("comment_parent") or d.get("parent_comment"), dict) else {}
        out.append({"author": a.get("name"), "handle": collect.handle(a.get("url") or "") or a.get("name"), "text": d["body"].get("text"),
                    "posted_at": collect._iso(d.get("created_time")), "posted_at_precision": "second" if d.get("created_time") else None,
                    "likes": ((d.get("feedback") or {}).get("reactors") or {}).get("count"), "reply_to": parent.get("id"),
                    "url": d.get("url")})
    return out


async def fb_comments(post_url: str) -> list[dict]:
    """A Facebook post's comments, signed in: the post page's own JSON plus what loads as its comments open."""
    got = await _listen("facebook", post_url, lambda e: None, fb_comment_nodes, re.compile(r"/api/graphql"))
    return [c for c in got if c.get("text")]


ABOUT = {"city": re.compile(r"^Lives in (.+)$", re.M), "hometown": re.compile(r"^From (.+)$", re.M),
         "work": re.compile(r"^(?:Works at|Worked at|Owner at|Former .+ at) (.+)$", re.M),
         "education": re.compile(r"^(?:Studied .+ at|Studies .+ at|Studied at|Went to|Goes to) (.+)$", re.M),
         "relationship": re.compile(r"^(Single|Married(?: to .+)?|In a relationship(?: with .+)?|Engaged(?: to .+)?|Divorced|Widowed)$", re.M)}


def fb_about_text(text: str) -> dict:
    """The About section's lines, from the page as shown: {city, hometown, work: [], education: [], relationship, birthday}."""
    out = {}
    for k, rx in ABOUT.items():
        found = list(dict.fromkeys(m.strip() for m in rx.findall(text or "")))
        if found:
            out[k] = found if k in ("work", "education") else found[0]
    if m := FB_ABOUT_BDAY.search(text or ""):
        out["birthday"] = m[1]
    return out


async def fb_about(url: str) -> dict:
    """A Facebook profile's or Page's About section: {city, hometown, work, education, relationship, birthday, how,
    note}. Signed in it reads every About tab; signed out it reads what the page shows a visitor (a Page's intro;
    a personal profile is walled, and the note says so). Never raises."""
    signed = await _connected("facebook")
    try:
        return await browser.call(_fb_about, url, signed)
    except Exception as e:  # noqa: BLE001
        return {"how": "nothing", "note": f"Facebook's About didn't load ({type(e).__name__})"}


async def _fb_about(url: str, signed: bool) -> dict:
    base, pid = url.split("?")[0].rstrip("/"), re.search(r"[?&]id=(\d+)", url)
    tabs = ["about_overview", "about_contact_and_basic_info"]  # the overview sums work, school, places and family: two loads, not five
    page = (lambda sk: f"https://www.facebook.com/profile.php?id={pid[1]}&sk={sk}") if pid else (lambda sk: f"{base}/{sk}/")
    text, walled = "", False
    for sk in (tabs if signed else ["about", ""]):
        if signed:
            await browser.spaced("facebook", url)
        t = await browser.tab("facebook", page(sk) if sk else base)
        await browser.pause(1.5, 2.5)
        try:
            body = await t.page.inner_text("body", timeout=8000)
        except Exception:  # noqa: BLE001
            continue
        walled = walled or bool(browser.LOGIN_PAGE.search(t.page.url)) or await t.page.locator("input[type=password]:visible").count() > 0
        text += "\n" + body
    if signed:
        await browser.leave(t)
    out = fb_about_text(text)
    out["how"] = "Facebook's About tabs, signed in" if signed else "what Facebook shows a logged-out visitor"
    if not signed and not out:
        out["note"] = ("Facebook shows this profile's About only signed in: sign in once in Settings → Accounts → Facebook"
                       if walled else "this page shows no About lines to a logged-out visitor")
    return out


def fb_friend_nodes(body, owner: str = "") -> list[dict]:
    """People in a Facebook friends list's JSON: User entities with a profile url, the owner left out."""
    out, seen = [], set()
    for d in collect.walk(body):
        if d.get("__typename") != "User" or not isinstance(d.get("url"), str) or "facebook.com" not in d["url"] or not d.get("name"):
            continue
        h = collect.handle(d["url"])
        if not h or h.lower() == owner.lower() or h in seen:
            continue
        seen.add(h)
        out.append({"handle": h, "name": d["name"], "url": d["url"].split("?")[0], "follows_back": None, "private": None})
    return out


async def _fb_friends(url: str) -> tuple[list[dict], str]:
    """One short, spaced signed-in visit to the profile's Friends tab: (people, why when none)."""
    base, pid = url.split("?")[0].rstrip("/"), re.search(r"[?&]id=(\d+)", url)
    page = f"https://www.facebook.com/profile.php?id={pid[1]}&sk=friends" if pid else f"{base}/friends/"
    owner = collect.handle(url)
    await browser.spaced("facebook", url)
    people = await _listen("facebook", page, lambda e: None, lambda b: fb_friend_nodes(b, owner), re.compile(r"/api/graphql"))
    t = await browser.tab("facebook")
    text = ""
    try:
        text = await t.page.inner_text("body", timeout=5000)
    finally:
        await browser.leave(t)
    why = "private" if FB_LOCKED.search(text) else "not listed"
    return people, why


# the investigator's dead giveaways as ties for search : the birthday, and LinkedIn's employer and city.
# Ties are circle.tie's shape ({kind, for, strong, text, to, url} + {type, weight, quote}); words describe, never conclude.

MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
MONTHS |= {"ene": 1, "fev": 2, "abr": 4, "mai": 5, "ago": 8, "set": 9, "out": 10, "dic": 12, "dez": 12}  # Spanish, Portuguese
FIRST_PERSON = re.compile(r"\b(?:my|mi)\s+(?:birth ?day|b-?day|bday|cumple(?:años|anos)?)\b|\b(?:birthday|bday|b-day) (?:boy|girl)\b|"
                          r"another year older|\bi turned \d+|\bturning \d+ today\b|cumpleañer[oa]|\bhoy cumplo\b|\bcumplo \d+|"
                          r"\bmeu anivers[áa]rio\b|\baniversariante\b|\bfiz \d+ anos\b|\bmon anniversaire\b|\bj'ai eu \d+ ans\b|"
                          r"\bf[èe]t mwen\b|\bjou f[èe]t mwen\b", re.I)


def month_day(s) -> tuple[int, int] | None:
    """(month, day) from "2002-04-23", "April 23", "23 April", "4/23", "04/23/2002"; None when it isn't a date."""
    s = str(s or "").strip()
    if m := re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s):
        md = int(m[2]), int(m[3])
    elif m := re.match(r"(\d{1,2})[/.-](\d{1,2})(?:[/.-]\d{2,4})?$", s):
        md = int(m[1]), int(m[2])
    elif m := re.search(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})\b", s):
        md = (MONTHS.get(m[1][:3].lower()), int(m[2]))
    elif m := re.search(r"\b(\d{1,2})\s+(?:de\s+)?([A-Za-zñç]{3,10})", s):  # "23 April", "23 de abril"
        md = (MONTHS.get(m[2][:3].lower()), int(m[1]))
    else:
        return None
    return md if md[0] and 1 <= md[0] <= 12 and 1 <= md[1] <= 31 else None


BDAY_AFTER = 7  # days after the birthday a post still marks it


def in_window(md: tuple[int, int], born: tuple[int, int]) -> bool:
    """A month and day from a day before the birthday (time zones) to BDAY_AFTER days after; a leap year, so 29 February counts."""
    from datetime import date
    d = (date(2000, *md) - date(2000, *born)).days % 366
    return d <= BDAY_AFTER or d == 365


def _days_apart(a: tuple[int, int], b: tuple[int, int]) -> int:
    from datetime import date
    da, db = date(2000, *a), date(2000, *b)  # a leap year, so 29 February counts
    d = abs((da - db).days)
    return min(d, 366 - d)


def _say_md(md: tuple[int, int]) -> str:
    return f"{('January February March April May June July August September October November December').split()[md[0] - 1]} {md[1]}"


def birthday_ties(url: str, read: dict, born: tuple[int, int], source: str = "the file's birth date") -> list[dict]:
    """Ties from one account's birthday read (birthdays()): its bio or About birthday, and birthday posts and wishes."""
    from .circle import tie
    out = []
    for where, val in (("bio", read.get("bio_birthday")), ("About section", read.get("about_birthday"))):
        if md := month_day(val):
            same = _days_apart(md, born) == 0
            out.append(tie(same, same, f"The profile's {where} gives a birthday of {val}" + (f", the same month and day as {source}" if same
                           else f"; {source} is {_say_md(born)}"), url, url, 3.5 if same else 1.5, "birthday")
                       | ({"date": read["read_at"][:10]} if read.get("read_at") else {}))  # when the page said it
    on, off = [], []
    for h in read.get("hits") or []:
        md = month_day(h.get("date"))
        if not md or not (h.get("kind") == "wish" or FIRST_PERSON.search(h.get("text") or "")):
            continue  # "happy birthday mom" on her own page says nothing about her own birthday
        (on if in_window(md, born) else off).append(h)  # the day before (UTC) through a week after: a late post still counts
    if on:
        years = sorted({h["date"][:4] for h in on})
        own = [h for h in on if h.get("kind") != "wish" and FIRST_PERSON.search(h.get("text") or "")]
        # the account itself saying it's its birthday on the file's day, or
        # other people's wishes on that day in two or more years
        strong = bool(own) or len(years) >= 2
        first = (own or on)[0]
        out.append(tie(True, strong, (f"{len(on)} birthday posts or wishes fall within a week of " if len(on) > 1 else
                                      "A birthday post or wish falls within a week of ") +
                       f"{_say_md(born)} ({', '.join(years)}), the month and day of {source}; " + ("one reads " if len(on) > 1 else "it reads ") +
                       f"'{(first.get('text') or '')[:80]}'", url, first.get("url") or url, 3.5 if strong else 1.8, "birthday")
                       | ({"date": first["date"][:10]} if first.get("date") else {}))
    elif off:
        days = sorted({_say_md(month_day(h["date"])) for h in off})
        out.append(tie(False, False, f"Birthday posts on this account fall on {', '.join(days[:3])}, not {_say_md(born)} as {source} "
                       "gives", url, off[0].get("url") or url, 1.5, "birthday") | ({"date": off[0]["date"][:10]} if off[0].get("date") else {}))
    return out


SUFFIX = re.compile(r"\b(?:inc|llc|l\.l\.c|ltd|co|corp|corporation|company|the|group|holdings|pllc|pa|lp)\b\.?|[^a-z0-9 ]", re.I)


def _org(name: str) -> str:
    return " ".join(SUFFIX.sub(" ", (name or "").lower().replace(".com", " ").replace(".shop", " ")).split())


def same_employer(a: str, b: str) -> bool:
    x, y = _org(a).replace(" ", ""), _org(b).replace(" ", "")  # "vellforge shop" and "Vell Forge" are one name
    return (x == y and len(x) >= 3) or (len(min(x, y, key=len)) >= 6 and (x in y or y in x))  # no "Desk" inside "Vell Forge"


def linkedin_ties(url: str, li: dict, employers: list[str], cities: list[str]) -> list[dict]:
    """A LinkedIn profile (linkedin()) against the file's employers and cities: an employer match is a tie, with the
    city as well a strong one. A city alone proves nothing (namesakes share cities)."""
    from .circle import tie
    hit = next(((e, w) for w in li.get("employers") or [] for e in employers if same_employer(e, w)), None)
    if not hit:
        return []
    city = li.get("city") or ""
    in_city = next((c for c in cities if c and c.split(",")[0].strip().lower() in city.lower()), None)
    how = "its public page" if not li.get("walled") else "the search result that found it (LinkedIn walls logged-out reads)"
    return [tie(True, bool(in_city), f"The LinkedIn profile lists {hit[1]} as an employer, as the subject file lists {hit[0]}"
                + (f", and gives {city}, one of the file's cities" if in_city else "") + f" (from {how})", url, url,
                3.5 if in_city else 1.8, "linkedin")]


def _cities(sf: dict) -> list[str]:
    out = [c if isinstance(c, str) else (c or {}).get("city") for c in sf.get("cities") or []]
    out += [(a or {}).get("city") for a in sf.get("addresses") or [] if isinstance(a, dict)]
    return [c for c in dict.fromkeys(out) if c]


async def giveaway_ties(case, candidates: list[dict], emit=lambda e: None, limit: int = 8) -> list[dict]:
    """Birthday and LinkedIn ties for search's possible accounts (FB/IG/TikTok and LinkedIn; at most `limit` of each, best
    first; none marked "not him"). The birthday comes from the subject file, else from her confirmed account's bio or
    About. LinkedIn is read logged out only. Never raises; reads cost nothing beyond free tools and logged-out pages."""
    from . import intake
    try:
        sf = intake.subject_file(case) or {}
    except Exception:  # noqa: BLE001
        sf = {}
    keep = [c for c in candidates if c.get("decision") != "not him" and c.get("url")]
    keep.sort(key=lambda c: -(c.get("score") or c.get("p") or 0))
    born, source = month_day(sf.get("dob") or sf.get("birthday") or case.details().get("subject_dob")), "the file's birth date"
    out = []
    if not born:  # her confirmed account may say it
        for c in [c for c in keep if c.get("decision") == "him" and collect.platform_of(c["url"]) in ("facebook", "instagram", "tiktok")]:
            r = await _try(birthdays(c["url"], case))
            if r and (md := month_day(r.get("about_birthday") or r.get("bio_birthday"))):
                born, source = md, "the birthday on the confirmed account"
                break
    if born:  # the accounts read at once: each is one Apify run or a page read
        cs = [c for c in keep if collect.platform_of(c["url"]) in ("facebook", "instagram", "tiktok") and c.get("decision") != "him"][:limit]
        for c, r in zip(cs, await asyncio.gather(*(_try(birthdays(c["url"], case, born)) for c in cs))):
            if r:
                out += birthday_ties(c["url"], r, born, source)
    employers = [e if isinstance(e, str) else (e or {}).get("name") for e in sf.get("employers") or []]
    for c in [c for c in keep if c.get("decision") == "him" and collect.platform_of(c["url"]) in ("instagram", "tiktok")][:2]:
        if f := await _try(profile(c["url"])):  # "Creative Director - @vellforge.example": a workplace named in her own bio
            employers += [m.replace(".", " ") for m in f.get("mentions") or [] if "." in m] + f.get("bio_sites", [])
    employers, cities = [e for e in dict.fromkeys(employers) if e], _cities(sf)
    if employers:
        for c in [c for c in keep if collect.platform_of(c["url"]) == "linkedin"][:limit]:
            a = c.get("attrs") or {}
            li = await _try(linkedin(c["url"], a.get("title") or "", a.get("snippet") or a.get("headline") or "")) or {}
            li["employers"] = list(dict.fromkeys((li.get("employers") or []) + [x for x in (a.get("employer"),) if x]))
            li["city"] = li.get("city") or a.get("location") or ""
            out += linkedin_ties(c["url"], li, employers, cities)
    if out:
        emit({"type": "log", "message": f"Birthday and LinkedIn checks: {sum(t['for'] for t in out)} ties for, {sum(not t['for'] for t in out)} against"})
    return out


async def _try(coro):
    try:
        return await coro
    except Exception:  # noqa: BLE001  one account's read never stops the others
        return None
