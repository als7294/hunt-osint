"""GitHub REST API, logged out: username → profile; name or email → user search.

Logged out, GitHub allows 60 profile reads an hour and 10 searches a minute per IP.
So responses are cached for a day and a search reads at most PROFILES profiles.
HUNT_GITHUB_TOKEN (optional, off by default) raises that to 5,000 an hour.
GitHub's Acceptable Use Policy bans selling personal data taken from it, e.g. to recruiters.
"""

import hashlib
import os
import re
import time
from urllib.parse import quote

import httpx

from ..case import HOME
from ..seed import Finding
from ._api import Limited, client, fetch, handles, tidy

NAME = "github"
KINDS = {"username", "name", "email"}
API = "https://api.github.com"
CACHE = HOME / "cache" / "github"
PROFILES = 10  # profiles read per search; each spends one of the hour's 60
DISPLAYED = 5  # accounts read whose display name is a searched handle
PROFILES_KEYED = 100  # with HUNT_GITHUB_TOKEN: one search page, 100 of the hour's 5,000
LOGIN = re.compile(r"[A-Za-z0-9](?:-?[A-Za-z0-9]){0,38}")  # GitHub's own username rule
KEY = "HUNT_GITHUB_TOKEN"
KEY_URL = "https://github.com/settings/personal-access-tokens/new"  # no permissions needed
KEY_FREE = "5,000 profile reads an hour (logged out: 60) and 30 searches a minute (10)"
HEALTH = API + "/rate_limit"  # doesn't count against the quota


REFUSED: set = set()  # keys GitHub refused this run: searched logged out from then on, at the logged-out pace


def _token() -> str | None:
    t = os.environ.get(KEY)
    return None if not t or hashlib.sha256(t.encode()).hexdigest()[:12] in REFUSED else t


async def _get(c, path, **params):
    """fetch() with a one-day disk cache, so re-running a case doesn't spend the hourly quota."""
    url = httpx.URL(API + path, params=params)
    file = CACHE / f"{hashlib.sha256(str(url).encode()).hexdigest()}.json"
    if file.exists() and time.time() - file.stat().st_mtime < 86400:
        return httpx.Response(200, content=file.read_bytes(), request=httpx.Request("GET", url))
    try:
        r = await fetch(c, str(url))
    except httpx.HTTPStatusError as e:  # a bad or expired HUNT_GITHUB_TOKEN: GitHub refuses it, though it answers logged out
        if e.response.status_code != 401 or "Authorization" not in c.headers:
            raise
        del c.headers["Authorization"]
        REFUSED.add(hashlib.sha256((os.environ.get(KEY) or "").encode()).hexdigest()[:12])
        r = await fetch(c, str(url))
    if r:
        CACHE.mkdir(parents=True, exist_ok=True)
        file.write_bytes(r.content)
    return r


def _finding(seed, r, socials=()):
    u = r.json()
    links = list(dict.fromkeys(l for l in [u.get("blog")] + [s["url"] for s in socials] if l))
    others = set(handles(s["url"] for s in socials)) | {u.get("twitter_username") or ""}
    attrs = {"fullname": u.get("name"), "location": u.get("location"), "website": u.get("blog"), "links": links,
             "bio": u.get("bio"), "company": u.get("company"), "email": u.get("email"),
             "other_usernames": sorted(h for h in others if h and h.lower() != u["login"].lower()),
             "image": u.get("avatar_url"), "type": u.get("type"), "created_at": u.get("created_at"),
             "followers": u.get("followers"), "public_repos": u.get("public_repos")}
    return Finding(NAME, seed, "GitHub", u["html_url"], tidy(attrs), body=r.text)


def _html(login: str, page: str) -> dict:
    """A public profile page's own fields (when the API is out of quota or refuses the key): what anyone sees."""
    import html as h
    grab = lambda prop: (m := re.search(rf'itemprop="{prop}"[^>]*>\s*(?:<[^>]+>\s*)*([^<]*?)\s*<', page)) and h.unescape(m[1]).strip()
    bio = re.search(r'data-bio-text="([^"]*)"', page)
    img = re.search(r'itemprop="image" href="([^"]+)"', page)
    site = re.search(r'itemprop="url"[^>]*>\s*<a[^>]+href="([^"]+)"', page)
    return tidy({"fullname": grab("name"), "location": grab("homeLocation"), "company": grab("worksFor"),
                 "bio": h.unescape(bio[1]) if bio else None, "image": img[1] if img else None,
                 "website": site[1] if site else None, "read_from": "the public profile page"})


async def _page_profile(seed, login: str):
    """github.com/<login> read as a page: a Finding, or None when there is no such account."""
    async with client(Accept="text/html") as c:
        r = await c.get(f"https://github.com/{quote(login)}")
    if r.status_code != 200:
        return None
    return Finding(NAME, seed, "GitHub", f"https://github.com/{login}", _html(login, r.text), body=r.text)


async def _without_api(seed):
    """The handle's own page, and the accounts a free web search finds that show the handle as their name
    ("VellMedia" on example-user), read as pages: no API quota needed."""
    from .. import websearch
    found = [f] if LOGIN.fullmatch(seed.value) and (f := await _page_profile(seed, seed.value)) else []
    hits = (await websearch.search([f'"{seed.value}" site:github.com'])).values()
    logins = list(dict.fromkeys(m[1] for hs in hits for h in hs if (m := re.match(r"https://github\.com/([A-Za-z0-9-]{1,39})/?$", h["url"]))
                                and m[1].lower() != seed.value.lower()))[:3]
    same = lambda n: re.sub(r"[\W_]", "", str(n or "").lower()) == re.sub(r"[\W_]", "", seed.value.lower())
    for login in logins:
        if (f := await _page_profile(seed, login)) and same(f.attrs.get("fullname")):
            found.append(f)
    return found, 1, f"read {len(found)} public GitHub page(s) (the API's hourly quota was spent; web search for the name)"


async def search(seed):
    token = _token()
    async with client(**({"Authorization": f"Bearer {token}"} if token else {})) as c:
        if seed.kind == "username":
            found, notes = [], []
            try:
                r = await _get(c, f"/users/{seed.value}") if LOGIN.fullmatch(seed.value) else None
                if r:
                    socials = await _get(c, f"/users/{seed.value}/social_accounts")
                    found.append(_finding(seed, r, socials.json() if socials else []))
                    notes.append("read the GitHub profile and its social links")
                else:
                    notes.append(f"no GitHub account '{seed.value}'")
            except (Limited, httpx.HTTPStatusError):  # the hour's 60 API reads are spent: public pages and web search instead
                return await _without_api(seed)
            # Someone who uses the handle as their display name under another login ("VellMedia" on example-user)
            same = lambda n: re.sub(r"[\W_]", "", str(n or "").lower()) == re.sub(r"[\W_]", "", seed.value.lower())
            hits = await _get(c, "/search/users", q=f'fullname:"{seed.value}" type:user', per_page=DISPLAYED)
            for item in (hits.json()["items"] if hits else []):
                if item["login"].lower() != seed.value.lower() and (r := await _get(c, f"/users/{quote(item['login'])}")) \
                        and same(r.json().get("name")):
                    found.append(_finding(seed, r))
            if len(found) > (1 if notes[0].startswith("read") else 0):
                notes.append(f"{len(found) - (1 if notes[0].startswith('read') else 0)} other account(s) show it as their name")
            return found, 2, "; ".join(notes)

        q = f'fullname:"{seed.value}" type:user' if seed.kind == "name" else f'"{seed.value}" in:email type:user'
        limit = PROFILES_KEYED if _token() else PROFILES  # a common name: read enough that the subject is among them
        hits = (await _get(c, "/search/users", q=q, per_page=limit)).json()
        found, note = [], ""
        try:
            for item in hits["items"][:PROFILES_KEYED if _token() else PROFILES]:  # a refused key: the logged-out pace
                if r := await _get(c, f"/users/{quote(item['login'])}"):
                    found.append(_finding(seed, r))
        except Limited:
            note = f"; rate-limited after {len(found)} profiles"
    how = "named" if seed.kind == "name" else "showing the email"
    return found, 1, (f"GitHub search found {hits['total_count']} users {how} '{seed.value}'; "
                      f"read the first {len(found)} of up to {limit}{note}")
