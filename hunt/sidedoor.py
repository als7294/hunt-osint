"""The side door: a name and a town -> the person's profiles on the main platforms.

The platforms refuse a logged-out name search, but search engines have indexed their profiles. Per platform one query
`"First Last" "Town" site:<platform>` (and one without the town), all at once through hunt/websearch.py (ddgs, free, no
key). Every hit is a candidate carrying a `search_engine` clue: the search that returned it (url) and what it showed
(quote); a hit whose title and snippet don't show the name is left out (engines ignore the quotes). No paid search.

Same-picture search of a profile photo: no free, reliable route, so none is run. Caption cross-search (captions()) is:
a distinctive caption's first words, in quotes, find the same post on another account.

Registered as a source (hunt/sources/__init__.py), so it runs in search.fan_out with the other name sources.
"""

import asyncio
import contextvars
import hashlib
import json
import re
from urllib.parse import quote_plus, urlparse

from . import match
from .seed import Finding, Seed

NAME = "sidedoor"
KINDS = {"name"}
NARROWS = ("location", "address")
DEADLINE = 45  # seconds: 16 free queries take ~10 s (search.fan_out reads this)
HEALTH_NOTE = "free web search (ddgs), several engines"
CASE = contextvars.ContextVar("sidedoor_case", default=None)  # search.fan_out sets it: costs go on the case
SITES = {"instagram": ("Instagram", "instagram.com"), "facebook": ("Facebook", "facebook.com"), "tiktok": ("TikTok", "tiktok.com"),
         "x": ("X", "x.com"), "youtube": ("YouTube", "youtube.com"), "snapchat": ("Snapchat", "snapchat.com"),
         "linkedin": ("LinkedIn", "linkedin.com"), "threads": ("Threads", "threads.net")}
NOT_PROFILE = {"p", "reel", "reels", "explore", "stories", "tv", "groups", "events", "watch", "hashtag", "search", "i", "intent",
               "share", "sharer", "home", "login", "pages", "marketplace", "status", "video", "photo", "posts", "public",
               "results", "feed", "pub", "dir", "jobs", "company", "school", "legal", "about", "help", "privacy", "tag", "discover"}


def profile_url(url: str) -> tuple[str, str, str, str] | None:
    """(platform key, site name, the profile's own address, handle) for a link to a main-platform profile or to a post
    whose address names its account; None for anything else (a photo page, a group, a search)."""
    from .search import platform_of
    key = platform_of(url)
    if key == "other":
        return None
    u = urlparse(url if "://" in url else "https://" + url)
    parts = [p for p in u.path.split("/") if p]
    site, host = SITES[key]
    if key == "facebook" and parts[:1] == ["profile.php"] and (m := re.search(r"\bid=(\d+)", u.query)):
        return key, site, f"https://www.facebook.com/profile.php?id={m[1]}", m[1]
    if key == "facebook" and parts[:1] == ["people"] and len(parts) >= 3:
        return key, site, f"https://www.facebook.com/people/{parts[1]}/{parts[2]}", parts[2]
    if key == "youtube" and parts[:1] and parts[0] in ("c", "channel", "user") and len(parts) >= 2:
        return key, site, f"https://www.youtube.com/{parts[0]}/{parts[1]}", parts[1]
    if key == "linkedin":
        return (key, site, f"https://www.linkedin.com/in/{parts[1]}", parts[1]) if parts[:1] == ["in"] and len(parts) >= 2 else None
    if key == "snapchat" and parts[:1] == ["add"] and len(parts) >= 2:
        return key, site, f"https://www.snapchat.com/add/{parts[1]}", parts[1]
    if not parts or parts[0].lower().lstrip("@") in NOT_PROFILE or parts[0].endswith((".php", ".html")) \
            or "." in parts[0] and key not in ("instagram", "facebook"):
        return None
    h = parts[0].lstrip("@")
    if key in ("tiktok", "threads", "youtube") and not parts[0].startswith("@"):
        return None
    if not re.fullmatch(r"[A-Za-z0-9_.-]{2,50}", h):
        return None
    address = {"instagram": f"https://www.instagram.com/{h}/", "facebook": f"https://www.facebook.com/{h}",
               "tiktok": f"https://www.tiktok.com/@{h}", "x": f"https://x.com/{h}", "youtube": f"https://www.youtube.com/@{h}",
               "snapchat": f"https://www.snapchat.com/@{h}", "threads": f"https://www.threads.net/@{h}"}[key]
    return key, site, address, h


def _town(narrowing: list[Seed]) -> str:
    """The town of the first location or address seed ('Tampa, FL' -> 'Tampa')."""
    for s in narrowing:
        parts = [p.strip() for p in s.value.split(",") if p.strip()]
        if s.kind == "address" and len(parts) >= 2:
            return re.sub(r"\s+\d{5}(?:-\d{4})?$", "", parts[-2] if len(parts) >= 3 else parts[-1])
        if parts:
            return parts[0]
    return ""


def queries(name: str, town: str, work: list[str] = ()) -> list[str]:
    """The Google queries for one name: each main platform with the town, then without; then Instagram with each work
    word she knows (no town: a profile states its work far more often than its town)."""
    out = [f'"{name}" "{town}" site:{host}' for _, host in SITES.values()] if town else []
    plain = [f'"{name}" "{town}"', f'"{name}" {town}'] if town else []  # a personal website (personal_site) is on no platform
    return out + [f'"{name}" site:{host}' for _, host in SITES.values()] + plain + \
        [f'site:instagram.com "{name}" {w}' for w in work]


# Work words a profile states beside the name (research 2005687: 'site:instagram.com "First Last" filmmaker', no town,
# found the owner's Instagram at #1 on Yahoo for 4 of 7 such words, where every name + town form found it 0 times)
TRADE_WORDS = ("filmmaker", "film", "director", "videographer", "media", "creator", "photographer", "producer", "editor",
               "designer", "artist", "musician", "dj", "singer", "rapper", "model", "actor", "writer", "author", "coach",
               "trainer", "barber", "stylist", "realtor", "nurse", "teacher", "chef", "mechanic", "contractor", "developer",
               "engineer", "lawyer", "attorney", "dentist", "therapist", "pastor", "photography", "tattoo", "makeup")
TRADES_MOST = 4  # trade queries per name on Instagram


def trades(case) -> list[str]:
    """Work words she knows or her chosen accounts state: an employer or job she typed, and the bios of the accounts she
    chose. None known, none asked (no guessing a trade)."""
    if case is None:
        return []
    texts = [s.value for s in case.seeds() if s.kind in ("employer", "occupation")]
    texts += [str((case.details() or {}).get(k) or "") for k in ("occupation", "job", "employer")]
    him = {match.norm_url(u) for u, d in case.decisions().items() if u and d["decision"] == "him"}
    for r in case.rows("select url, attrs from findings where url is not null"):
        if match.norm_url(r["url"]) not in him:
            continue
        a = json.loads(r["attrs"])
        texts += [str(a.get(k) or "") for k in ("bio", "description", "headline", "category", "works_at")]
    words = re.findall(r"[a-z]+", " ".join(texts).lower())
    return list(dict.fromkeys(w for w in words if w in TRADE_WORDS))[:TRADES_MOST]


def personal_site(url: str, name: str) -> str | None:
    """The site's own address when its domain carries the whole name ("dorianvellfilm.com" for Dorian Vell), else None.
    Live, 2026-12-05: a plain '"Dorian Vell" "Orlando"' search returned the owner's own site, which no site: query reaches."""
    from .search import platform_of
    host = (urlparse(url if "://" in url else "https://" + url).hostname or "").lower().removeprefix("www.")
    words = [w for w in re.findall(r"[a-z]+", name.lower()) if len(w) > 1]
    if not host or platform_of(url) != "other" or len(words) < 2 or (words[0] + words[-1]) not in re.sub(r"[^a-z]", "", host.split(".")[0]):
        return None
    return f"https://{host}/"


def _clue(search: str, quote: str, where: str) -> dict:
    return {"type": "search_engine", "url": search, "quote": " ".join(quote.split())[:200], "where": where}


def google_findings(seed: Seed, rows: list[dict], town: str) -> list[Finding]:
    """Profiles in the Google results, one Finding per profile, with the query that found it as its clue."""
    out, seen = [], set()
    for page in rows:
        term = (page.get("searchQuery") or {}).get("term") or ""
        search = f"https://www.google.com/search?q={quote_plus(term)}" if term else "https://www.google.com/"
        for r in page.get("organicResults") or []:
            hit = profile_url(r.get("url") or "")
            if not hit and town and (home := personal_site(r.get("url") or "", seed.value)) and \
                    town.lower() in f"{r.get('title')} {r.get('description')}".lower():  # a namesake's site: only beside the town
                hit = ("other", urlparse(home).hostname.removeprefix("www."), home, "")
            if not hit or hit[2] in seen:
                continue
            seen.add(hit[2])
            key, site, address, handle = hit
            title, said = str(r.get("title") or ""), str(r.get("description") or "")
            attrs = {"fullname": re.split(r"\s*[(@|•·-]\s*|\s+on\s+(?:Instagram|TikTok|X|Facebook)", title)[0].strip(),
                     "snippet": said[:400], "found_with": term,
                     "clues": [_clue(search, f"{title} · {said}", "google")]}
            if key == "other":  # a personal website: its own address carries the whole name, a second channel beside the town
                attrs["clues"].append({"type": "site_name", "url": address, "weight": match.bits(0.6, 0.1),
                                       "quote": address, "say": f"the website's own address ({site}) carries the name searched for"})
            if town and town.lower() in f"{title} {said}".lower():  # the town in what the engine shows, beside the name
                attrs["clues"].append({"type": "place", "url": search, "quote": f"'{town}' in the result: {said[:160]}",
                                       "weight": match.bits(0.7, 0.1)})
            out.append(Finding(NAME, seed, site, address, {k: v for k, v in attrs.items() if v}))
    return out


async def search(seed: Seed, narrowing: list[Seed] = ()):
    """Every `site:` query at once through hunt/websearch.py (ddgs), free; no paid search."""
    from . import websearch
    town, case = _town(list(narrowing)), CASE.get()
    try:
        work = trades(case)
    except Exception:  # noqa: BLE001  a case without those tables: no trade words
        work = []
    qs = queries(seed.value, town, work)
    answers = await websearch.search(qs)
    found, said = {}, []

    def add(new):
        for f in new:  # one profile from several searches: one finding, every search's clue
            if f.url in found:
                found[f.url].attrs["clues"] += f.attrs["clues"]
                found[f.url].attrs = {**f.attrs, **found[f.url].attrs}
            else:
                found[f.url] = f
    words = [w for w in re.findall(r"[^\W\d_]+", seed.value.lower()) if len(w) > 1]
    free = [f for f in google_findings(seed, websearch.as_google(answers), town)  # engines ignore quotes: the name must show
            if all(w in (f.attrs.get("fullname", "") + " " + f.attrs.get("snippet", "")).lower() for w in words)]
    add(free)
    said.append(f"web search: {len(free)} profiles from {len(qs)} queries")
    note = f"'{seed.value}'" + (f" in {town}" if town else "") + ": " + ", ".join(said)
    return list(found.values()), 0, note


# --- caption cross-search ------------------------------------------------------------------------------------------

CAPTIONS = 3  # captions searched per case
WORDS = 10  # first words of a caption, in quotes


def distinctive(text: str) -> str | None:
    """The first WORDS words of a caption worth searching: long enough, mostly words (not hashtags, mentions or links)."""
    words = [w for w in re.sub(r"https?://\S+", " ", text or "").split() if not w.startswith(("#", "@"))]
    plain = [w for w in words if re.fullmatch(r"[\w'’.,!?-]+", w)]
    return " ".join(plain[:WORDS]) if len(plain) >= 8 else None


async def captions(case, report: dict, emit) -> list[Finding]:
    """Search the first words of the confirmed accounts' most distinctive captions; another main-platform account
    carrying the same words is a candidate with a search_engine clue. Once per set of captions; free web search."""
    mine = {match.norm_url(c["url"]) for c in report["candidates"] if c.get("decision") == "him"}
    if not mine:
        return []
    try:
        rows = case.rows("select account_url, text from posts where account_url is not null and text is not null")
    except Exception:  # nothing collected yet
        return []
    picked = list(dict.fromkeys(q for r in rows if match.norm_url(r["account_url"]) in mine and (q := distinctive(r["text"]))))
    picked = sorted(picked, key=len, reverse=True)[:CAPTIONS]
    if not picked:
        return []
    stamp = hashlib.sha256(json.dumps(picked).encode()).hexdigest()
    if case.meta("captions_searched") == stamp:
        return []
    emit({"type": "log", "message": f"searching {len(picked)} captions for the same post on other accounts"})
    from . import websearch
    pages = websearch.as_google(await websearch.search([f'"{q}"' for q in picked]))
    seed = next((Seed(s.kind, s.value) for s in case.seeds() if s.kind == "name"), Seed("url", next(iter(mine))))
    found = []
    for f in google_findings(seed, pages, ""):
        if match.norm_url(f.url) in mine:
            continue
        for c in f.attrs["clues"]:
            c.update(quote=f"the same caption: {c['quote']}", weight=match.bits(0.6, 0.05))
        f.attrs.pop("fullname", None)  # a post's title, not the account's name
        case.add_finding(f)
        found.append(f)
    case.add_run(NAME, seed, "found" if found else "nothing found", len(found), 0, f"caption cross-search: {len(picked)} captions")
    case.db.execute("insert or replace into meta values ('captions_searched', ?)", (stamp,))
    return found
