"""Follow the person's own accounts outward: a confirmed account (or one in the set: search.tier, or a main-platform
account under a handle she typed) is read again for everything that leads on, and a second search runs from that.

  - The profile itself, fresh: TikTok's own page data (bio, display name, bio link), Instagram through insite.profile's
    reader (bio, website, business email), GitHub's API (display name, website) and the emails its public commits carry.
  - What the profile names: handles cross-posted in the bio ("Tiktok 300k+ @ vellmedia", "ig: jane.doe", pivot.CROSS),
    handle-like display names, bio links and link-in-bio pages (Linktree, Beacons, a personal site), read once,
    logged out, for the accounts and emails they list.
  - Then: every handle on a named platform becomes a candidate at that platform's address (the account names it), every
    new handle and email becomes a seed taken from that account (case.derived: never evidence for it) and is searched.
  - Handle variants (variants()): name + trade words + the known handles + the person's bio words ("dorianvell_media"),
    tried on Instagram through insite.profile; only the ones that exist come back, ranked like any candidate.

Emails found here are stored with emails.collect's (case meta "published_emails"), so the person card and the report list
them with where they were shown. Read only: nothing here follows, likes, messages or logs in.
"""

from .hid import hid
import asyncio
import json
import re
from urllib.parse import urlsplit

import httpx

from . import emails, match, pivot
from .seed import Finding, Seed, _handle
from .sources._api import off

MOST = 8  # anchors followed per search
PAGES = 6  # link-in-bio and personal pages read per search
VARIANTS = 15  # handle variants tried on Instagram per case
BIO_HOSTS = {"linktr.ee", "beacons.ai", "lnk.bio", "bio.link", "solo.to", "carrd.co", "linkin.bio", "tap.bio", "campsite.bio",
             "linkpop.com", "allmylinks.com", "hoo.be", "msha.ke", "stan.store", "about.me", "withkoji.com"}
MAIN = {"tiktok": "https://www.tiktok.com/@{}", "instagram": "https://www.instagram.com/{}/", "twitter": "https://x.com/{}",
        "youtube": "https://www.youtube.com/@{}", "snapchat": "https://www.snapchat.com/add/{}", "threads": "https://www.threads.net/@{}",
        "github": "https://github.com/{}", "twitch": "https://www.twitch.tv/{}", "facebook": "https://www.facebook.com/{}"}
SITE = {"tiktok": "TikTok", "instagram": "Instagram", "twitter": "X", "youtube": "YouTube", "snapchat": "Snapchat",
        "threads": "Threads", "github": "GitHub", "twitch": "Twitch", "facebook": "Facebook"}
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
# words people put after their name in a handle: their trade, their kind of page
TRADES = ["media", "films", "film", "photo", "photography", "creative", "design", "studio", "official", "art", "music",
          "video", "tv", "dev", "tech", "fit", "life", "co", "real", "the"]
NOREPLY = re.compile(r"noreply|no-reply|users\.noreply\.github\.com", re.I)


def anchors(report: dict, case) -> list[dict]:
    """The accounts to follow: hers ('him'), very high scorers, and main-platform hits under a handle she typed."""
    from .search import platform_of
    derived = case.derived()
    typed = {s.value.lower() for s in case.seeds() if s.kind == "username" and s.value.lower() not in derived}
    out = [c for c in report["candidates"] if c.get("decision") != "not him" and c.get("kind", "account") == "account"
           and (  # a private account's bio, link and handles are public and often start the chain: followed like any other
        c.get("decision") == "him" or c.get("tier") == "set"
        or c["seed"]["kind"] == "username" and c["seed"]["value"].lower() in typed and platform_of(c["url"]) != "other"
        and not c["attrs"].get("guessed_from"))]
    # so the chain starts without her: a main-platform
    # account whose handle is a form of their name AND whose profile shows something else from the file (tier "maybe":
    # a place, an age, an employer; never the name alone). What it names is still only a lead until something agrees
    # (run() gives a link from an account she hasn't chosen the weak weight).
    names, have = name_forms(case), {c["url"] for c in out}
    out += [c for c in report["candidates"] if c["url"] not in have and c.get("decision") is None and c.get("tier") == "maybe"
            and c.get("kind", "account") == "account"
            and platform_of(c["url"]) != "other" and not c["attrs"].get("guessed_from") and name_form(c["url"], names)][:PROVISIONAL]
    return sorted(out, key=lambda c: (c.get("decision") != "him", -c["probability"]))[:MOST]


async def read_profile(http: httpx.AsyncClient, c: dict, case) -> dict:
    """The account's own profile now, as attrs ({} when it can't be read)."""
    from .search import platform_of
    key, url = platform_of(c["url"]), c["url"]
    got = await _insite(url) if key in ("instagram", "tiktok") and not off(key) else {}
    if got and not got.get("read"):  # an unread page ({"read": "blocked"}) still tries the plain page below
        return got
    try:
        if key == "tiktok":
            r = await http.get(url, headers={"User-Agent": UA})
            m = re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', r.text, re.S)
            u = json.loads(m[1])["__DEFAULT_SCOPE__"]["webapp.user-detail"]["userInfo"]["user"] if m else {}
            link = (u.get("bioLink") or {}).get("link")
            return _tidy({"fullname": u.get("nickname"), "bio": u.get("signature"), "website": link, "image": u.get("avatarLarger"),
                          "private": u.get("privateAccount"), "instagram_username": u.get("ins_id"), "twitter_username": u.get("twitter_id")}) or got
        if "github.com" in url:
            from .sources import github
            h = _handle(url)
            r = await http.get(f"https://api.github.com/users/{h}")
            u = r.json() if r.status_code == 200 else {}  # a 403 is the hour's 60 logged-out reads spent, not "no profile"
            attrs = _tidy({"fullname": u.get("name"), "bio": u.get("bio"), "website": u.get("blog"), "email": u.get("email"),
                           "location": u.get("location"), "company": u.get("company")})
            if not attrs.get("fullname"):  # rate-limited, or the API leaves the name out: the public page shows it
                page = await http.get(f"https://github.com/{h}", headers={"User-Agent": UA, "Accept": "text/html"})
                if page.status_code == 200:
                    attrs = {**github._html(h, page.text), **attrs}
            return attrs
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return got
    return got


async def _insite(url: str) -> dict:
    """The collect session's free reader (hunt/insite.profile: Instagram from its own page JSON in Hunt's browser, TikTok
    over plain HTTP, never signed in), as attrs; {} when it isn't there or can't read the page."""
    try:
        from . import insite
        r = await insite.profile(url)
    except Exception as hid_e:  # not merged yet, or no browser here
        hid("followup._insite", hid_e)
        return {}
    if not r:
        return {}
    if r.get("read"):  # the page couldn't be read ("blocked" everywhere, or "failed"): unknown, not blank (insite 647dcb5)
        return {"read": r["read"], "read_how": r.get("how")}
    bio = " ".join([r.get("bio") or ""] + [f"@{m}" for m in r.get("mentions") or [] if f"@{m}" not in (r.get("bio") or "")])
    contact = {"contact_emails": [e for e in r.get("emails") or ([r["email"]] if r.get("email") else []) if e],
               "contact_phones": [p for p in r.get("phones") or ([r["phone"]] if r.get("phone") else []) if p],
               "contact_address": r.get("address")}
    return _tidy({**contact, "fullname": r.get("fullname"), "bio": bio.strip(), "links": list(r.get("links") or []) + list(r.get("bio_sites") or []),
                  "website": (r.get("links") or [None])[0], "image": r.get("image"), "private": r.get("private"),
                  "followers": r.get("followers")})


def name_forms(case) -> set[str]:
    """Each name in the file as a handle would carry it: 'dorianvell' and 'velldorian' for Dorian Vell."""
    out = set()
    for s in case.seeds():
        w = [match._alnum(x) for x in pivot._words(s.value)] if s.kind == "name" else []
        if len(w) >= 2 and len(w[0]) >= 2 and len(w[-1]) >= 3:
            out |= {w[0] + w[-1], w[-1] + w[0]}
    return out


def name_form(url: str, names: set[str]) -> bool:
    """Is the account's handle a form of their name: the whole name inside it ('dorianvell_media', 'the.dorian.vell')?"""
    h = match._alnum(url.rstrip("/").split("/")[-1])
    return any(n in h for n in names)


PROVISIONAL = 2  # name-form accounts that show something from the file, followed before she decides


READ_CAP = {"instagram": 10, "tiktok": 20}  # profiles read per search: Instagram goes through one browser tab at ~3 s each,
# and dozens in a row risk its rate limit or a login wall (which pauses collecting too); TikTok is plain HTTP at ~0.7 s


def _name_words(name: str) -> list[str]:
    from .pivot import _words
    w = _words(name)
    return [w[0], w[-1]] if len(w) >= 2 else []


def read_first(c: dict, words: list[str]) -> tuple:
    """The read order
    name alone and came 8th, past the 5 read): a handle that is a form of their name first, then a personal-sized account,
    whatever its score; a crowd page (thousands of followers) last; then by score."""
    from .search import small
    from urllib.parse import urlparse
    seg = urlparse(c["url"]).path.strip("/").split("/")[0].lstrip("@")  # the profile's own handle (dots and digits kept)
    h = match._alnum(_handle(c["url"]) or seg or "")
    form = len(words) == 2 and bool(h) and words[1] in h and (words[0] in h or h.startswith(words[0][0]))
    a = c.get("attrs") or {}
    n = next((a[k] for k in ("followers_count", "followers", "follower_count") if isinstance(a.get(k), (int, float))), None)
    return (not form, not (n is None or small(c)), -(c.get("probability") or 0))


async def read_candidates(case, report: dict, emit) -> int:
    """The top Instagram and TikTok candidates by score, read with insite.profile (bio, links, picture) when the page
    hasn't been read yet, so a bio naming one of her handles can count. Instagram one at a time, TikTok four at a time."""
    from .search import platform_of
    read = set(json.loads(case.meta("profiles_read") or "[]"))
    names = name_forms(case)
    words = [w for s in case.seeds() if s.kind == "name" for w in _name_words(s.value)][:2]
    # a handle that is a form of their name goes first: unread it scores as one namesake in thousands and sat below the
    # cap (the lead's self-test: found at 17 s, eighth of ten, never opened); then personal-sized accounts; then the score
    picks = {k: sorted((c for c in report["candidates"] if platform_of(c["url"]) == k and not off(k) and c.get("decision") != "not him"
                        and c["url"] not in read and not c["attrs"].get("bio")),
                       key=lambda c: (not name_form(c["url"], names),) + read_first(c, words))[:n] for k, n in READ_CAP.items()}
    got = 0

    async def one(c):
        nonlocal got
        attrs = await _insite(c["url"])
        if not attrs.get("read"):  # a page that couldn't be read is tried again by the next pass
            read.add(c["url"])
        if attrs:
            case.add_finding(Finding("insite-profile", Seed(c["seed"]["kind"], c["seed"]["value"]), c["site"], c["url"], attrs))
            got += 1
    sem = asyncio.Semaphore(4)  # insite.profile is safe four at once (collect, 2026-12-04)

    async def limited(c):
        async with sem:
            await one(c)
    await asyncio.gather(*map(limited, picks["instagram"] + picks["tiktok"]))
    got += await _linkedin(case, report, read)
    case.db.execute("insert or replace into meta values ('profiles_read', ?)", (json.dumps(sorted(read)),))
    if got:
        emit({"type": "log", "message": f"read {got} Instagram and TikTok profiles for their bios and links"})
    return got


LINKEDIN = 2  # LinkedIn profiles read per search: about one logged-out read a minute is all it allows, so never a sweep


async def _linkedin(case, report: dict, read: set) -> int:
    """The top LinkedIn candidates (in the set or a maybe), read one after the other through the collect session's
    insite.linkedin: the public page's JSON-LD when LinkedIn serves it, else what the search result showed. Its name,
    headline, city, employer and photo then count like any profile's (the photo is a face reference, the investigator's answer 3).
    LinkedIn walls: the first wall stops LinkedIn for this pass."""
    from .search import platform_of
    picks = [c for c in report["candidates"] if platform_of(c["url"]) == "linkedin" and c["url"] not in read
             and c.get("tier") in ("set", "maybe")][:LINKEDIN]
    try:
        from . import insite
    except Exception as hid_e:
        hid("followup._linkedin", hid_e)
        return 0
    got = 0
    for c in picks:
        read.add(c["url"])
        li = await insite.linkedin(c["url"], str(c["attrs"].get("fullname") or ""), str(c["attrs"].get("snippet") or ""))
        attrs = _tidy({"fullname": li.get("name"), "headline": li.get("headline"), "location": li.get("city"),
                       "employer": (li.get("employers") or [None])[0], "schools": li.get("schools"), "image": li.get("photo")})
        if attrs:
            case.add_finding(Finding("insite-linkedin", Seed(c["seed"]["kind"], c["seed"]["value"]), c["site"], c["url"], attrs))
            got += 1
        if li.get("walled") and "999" in str(li.get("note") or ""):
            break
    return got


def instagram_attrs(r: dict) -> dict:
    """An Instagram profile row (the profile scraper's field names: fullName, biography, externalUrl…) as attrs."""
    return _tidy({"fullname": r.get("fullName"), "bio": r.get("biography"), "website": r.get("externalUrl"),
                  "links": [x.get("url") for x in r.get("externalUrls") or [] if isinstance(x, dict) and x.get("url")],
                  "image": r.get("profilePicUrl"), "private": r.get("private"), "followers": r.get("followersCount"),
                  "email": r.get("businessEmail") or r.get("publicEmail"), "phone": r.get("businessPhoneNumber"),
                  "category": r.get("businessCategoryName")})


async def commit_emails(http: httpx.AsyncClient, login: str, names: set[str]) -> list[tuple[str, str]]:
    """(email, the commit page showing it) from the account's latest public repos, when the commit's author name is the
    person's (their name or display name): GitHub shows every commit's author email to anyone."""
    out = {}
    try:
        repos = (await http.get(f"https://api.github.com/users/{login}/repos", params={"per_page": 5, "sort": "pushed"})).json()
        for rp in repos if isinstance(repos, list) else []:
            if rp.get("fork"):
                continue
            commits = (await http.get(f"https://api.github.com/repos/{login}/{rp['name']}/commits", params={"per_page": 10})).json()
            for x in commits if isinstance(commits, list) else []:
                a = (x.get("commit") or {}).get("author") or {}
                e = str(a.get("email") or "").lower()
                if e and not NOREPLY.search(e) and match._alnum(a.get("name") or "") in names:
                    out.setdefault(e, x.get("html_url") or rp.get("html_url"))
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        pass
    return list(out.items())


async def read_page(http: httpx.AsyncClient, url: str, subject: list[dict], own: bool) -> tuple[list[str], list[str]]:
    """(profile links, emails) a link-in-bio page or personal site shows. On a link-in-bio page (`own`) every address is
    theirs; on a site, emails.published's rules decide."""
    try:
        r = await http.get(url if "://" in url else "https://" + url, headers={"User-Agent": UA})
        if r.status_code >= 400:
            return [], []
    except httpx.HTTPError:
        return [], []
    links = re.findall(r'href="(https?://[^"]+)"', r.text)
    shown = emails.published(r.text, subject)
    if own:
        shown += [e.lower() for e in re.findall(r"mailto:([^\"'?]+)", r.text)]
    return list(dict.fromkeys(links)), list(dict.fromkeys(shown))


def variants(case, report: dict) -> list[str]:
    """Handles made from the name with a trade word ("dorianvell_media"), from the known handles with one, and from the
    person's own bio words: the forms people pick when their plain name is taken. Most likely first, VARIANTS at most."""
    names = [s.value for s in case.seeds() if s.kind == "name"]
    handles = [s.value.lower() for s in case.seeds() if s.kind == "username"]
    bio = " ".join(str(c["attrs"].get(k) or "") for c in anchors(report, case) for k in ("bio", "headline", "category")).lower()
    words = [w for w in TRADES if w in bio] + [w for w in re.findall(r"[a-z]{4,12}", bio) if w in TRADES] + TRADES
    words = list(dict.fromkeys(words))
    fls = [(w[0], w[0] + w[-1]) for n in names if len(w := pivot._words(n)) >= 2]
    out = []
    for i, t in enumerate(words):  # commonest forms of every word first, then the rarer ones
        out += [f for first, fl in fls for f in (f"{fl}_{t}", f"{fl}{t}")]
        if i < 3:
            out += [f"{h}_{t}" for h in handles]
    out += [f"{h}{x}" if x != "real" else f"real{h}" for h in handles for x in ("official", "real")]
    out += [f for t in words[:8] for first, fl in fls for f in (f"{fl}.{t}", f"{first}{t}", f"{first}_{t}")]
    have = {h for h in handles} | {s.value.lower() for s in case.seeds() if s.kind == "username"}
    return [h for h in dict.fromkeys(out) if h not in have and 3 < len(h) <= 30][:VARIANTS]


FREE_FORMS = 12  # handle forms read through insite.profile per case


async def try_variants(case, report: dict, emit) -> list[Finding]:
    """variants() on Instagram: the commonest FREE_FORMS read free through insite.profile, four at once. Only the ones that
    exist become candidates."""
    if case.meta("variants_tried"):
        return []
    hs = variants(case, report)
    if not hs or off("instagram"):
        return []
    name = next((s.value for s in case.seeds() if s.kind == "name"), "")
    hs, sem = hs[:FREE_FORMS], asyncio.Semaphore(4)  # read free through insite.profile, four at once

    async def one(h):
        async with sem:
            return h, await _insite(f"https://www.instagram.com/{h}/")
    read = dict(await asyncio.gather(*map(one, hs)))
    # an unread page ({read: blocked|failed}) says nothing about whether the handle exists: not a candidate (live 12-05: a
    # block on every exit had turned all 12 guesses into "exist on Instagram")
    profiles, how = {h: a for h, a in read.items() if a and a.get("read") not in ("blocked", "failed")}, "Instagram's own pages"
    unread = [h for h, a in read.items() if a and a.get("read") in ("blocked", "failed")]
    case.db.execute("insert or replace into meta values ('variants_tried', ?)", (json.dumps(hs),))
    found = []
    for h, attrs in profiles.items():
        url = f"https://www.instagram.com/{h}/"
        attrs = attrs | {"guessed_from": name, "clues": [{"type": "variant", "url": url, "weight": 0.0,
                                                        "quote": f"'{h}' is one of {len(hs)} handle forms tried from the name and known handles"}]}
        f = Finding("variants", Seed("username", h), "Instagram", url, attrs)
        case.add_finding(f)
        found.append(f)
    case.add_run("variants", Seed("name", name or "-"), "found" if found else "nothing found", len(found), len(hs),
                 f"tried {len(hs)} handle forms on Instagram ({how}): {', '.join(hs[:12])}{'…' if len(hs) > 12 else ''}"
                 + (f"; {len(unread)} couldn't be read (Instagram blocked), so not checked" if unread else ""))
    emit({"type": "log", "message": f"handle variants: {len(found)} of {len(hs)} exist on Instagram"
                                    + (f", {len(unread)} not checked (Instagram blocked the read)" if unread else "")})
    return found


async def run(case, report: dict, emit, search_again=None) -> dict:
    """Follow the anchors once each; returns {followed, accounts, emails, seeds}. `search_again(seeds)` runs the second
    pass (search.fan_out), given the new seeds already added to the case as taken from their account."""
    done = set(json.loads(case.meta("followed") or "[]"))
    todo = [c for c in anchors(report, case) if c["url"] not in done]
    out = {"followed": 0, "accounts": [], "emails": [], "seeds": []}
    if todo:
        subject = report.get("subject_seeds", [])
        held = json.loads(case.meta(emails.KEY) or "{}")
        stored = {(e["value"], e["source_url"]): e for e in held.get("emails", [])}
        have = {s.value.lower() for s in case.seeds()}
        known = [s.value for s in case.seeds() if s.kind == "username"]
        urls = {match.norm_url(c["url"]) for c in report["candidates"]}
        seeds, sources, pages = [], {}, 0
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, trust_env=False) as http:
            for c in todo:
                emit({"type": "log", "message": f"Reading their {c['site']} profile"})
                fresh = await read_profile(http, c, case)
                if fresh:
                    case.add_finding(Finding("followup", Seed(c["seed"]["kind"], c["seed"]["value"]), c["site"], c["url"], fresh))
                attrs = c["attrs"] | fresh
                facts = pivot.facts(attrs, c["url"])
                names = {match._alnum(n) for n in [*(s["value"] for s in subject if s["kind"] == "name"), attrs.get("fullname") or ""] if n}
                mine = names | {match._alnum(x) for x in known} | \
                    {w for x in subject if x["kind"] == "name" for w in pivot._words(x["value"]) if len(w) >= 4}
                for e in attrs.get("contact_emails") or []:  # the contact button creator and business accounts show
                    facts.append({"kind": "email", "value": e.lower(), "how": f"Contact email on their {c['site']}", "rank": 0, "url": c["url"]})
                for ph in attrs.get("contact_phones") or []:
                    facts.append({"kind": "phone", "value": ph, "how": f"Contact phone on their {c['site']}", "rank": 0, "url": c["url"]})
                facts += await old_bios(case, c, emit)
                facts += captions(case, c, emit)
                if "github.com" in c["url"] and (login := _handle(c["url"])):
                    for e, where in await commit_emails(http, login, names):
                        facts.append({"kind": "email", "value": e, "how": f"signs its public commits with {e}", "rank": 0, "url": where})
                for f in [{"value": f.get("url") or f["value"]} for f in facts  # link-in-bio pages and personal sites
                          if f["kind"] == "url" or f.get("url") and pivot._host(f["url"]) in BIO_HOSTS]:
                    host = pivot._host(f["value"])
                    if pages >= PAGES or host in emails.PLATFORMS - BIO_HOSTS or host not in BIO_HOSTS and pivot._profile(f["value"])[0]:
                        continue
                    pages += 1
                    links, shown = await read_page(http, f["value"], subject, host in BIO_HOSTS)
                    for l in links:
                        site, h = pivot._profile(l)
                        # a link page is theirs; any other site may be an employer's or a cause's (endoverdose.net in a bio):
                        # only its links to accounts that carry their name or a handle of theirs
                        if site and h and (host in BIO_HOSTS or _related(h, mine)):
                            facts.append({"kind": "username", "value": h, "how": f"its link page {host} links to the {site} account {h}",
                                          "rank": 1, "platform": match._alnum(site), "url": l})
                    for e in [e for e in shown if host in BIO_HOSTS or _related(e.split("@")[0], mine)]:  # not a cause's info@
                        facts.append({"kind": "email", "value": e, "how": f"its page {host} lists {e}", "rank": 0, "url": f["value"]})
                for f in facts:
                    v = f["value"]
                    if f["kind"] == "email" and not NOREPLY.search(v):
                        stored.setdefault((v, f.get("url") or c["url"]), {"value": v, "source_url": f.get("url") or c["url"],
                                                                          "from_url": c["url"],
                                                                          "why": f["how"] if f["how"].startswith("Contact") else f"{c['site']} {f['how']}"})
                        out["emails"].append(v)
                    if f["kind"] == "username" and f["rank"] <= 2 and (p := f.get("platform")) in MAIN:
                        url = MAIN[p].format(v)
                        if match.norm_url(url) not in urls:  # the account names it: a candidate at once, checked by the search below
                            urls.add(match.norm_url(url))
                            # "ig: x" in the bio or a twitter_username field says "my other account"; a link may be anyone's
                            # (an employer's, a brand's: the owner's TikTok → four 'iconfactory' strangers at 0.66) unless the
                            # handle carries their name or a handle of theirs
                            own = f["how"].startswith("names the ") or _related(v, mine)
                            case.add_finding(Finding("followup", Seed("username", v), SITE[p], url, {"named_by": c["url"], "clues": [
                                {"type": "named_by", "url": f.get("source") or c["url"], "quote": f.get("said") or f"{c['site']} {f['how']}",
                                 # her own account naming it as its own is as good as her saying so; else a weak "for"
                                 "weight": match.bits(0.9, 0.01) if c.get("decision") == "him" and own else match.bits(0.6, 0.2),
                                 **({} if own else {"weak": True})}]}))
                            out["accounts"].append(url)
                    if f["kind"] in ("username", "email", "phone") and f["rank"] <= 2 and v.lower() not in have:
                        have.add(v.lower())
                        seeds.append(Seed(f["kind"], v))
                        # a handle only linked to (not "ig: x", not carrying their name or handle) is a lead: what it finds
                        # is weighed as one (match.score's "lead:"), never as a username the subject is known to use
                        linked = f["kind"] == "username" and not f["how"].startswith("names the ") and not _related(v, mine)
                        sources[v] = ("lead:link:" if linked else "") + c["url"]
                done.add(c["url"])
                out["followed"] += 1
        case.db.execute("insert or replace into meta values (?, ?)", (emails.KEY, json.dumps({**held, "emails": list(stored.values())})))
        case.db.execute("insert or replace into meta values ('followed', ?)", (json.dumps(sorted(done)),))
        if seeds:
            case.add_seeds(seeds, sources)  # taken from that account: never evidence for it
            out["seeds"] = [s.value for s in seeds]
        emit({"type": "log", "message": f"followed {out['followed']} of their accounts: {len(out['accounts'])} accounts they name, "
                                        f"{len(set(out['emails']))} emails, {len(seeds)} new leads searched"})
        if seeds and search_again:
            await search_again(seeds)
    return out


async def old_bios(case, c: dict, emit) -> list[dict]:
    """What the account's archived copies said and no longer do (wayback.old_profile, one copy a year): handles named in
    an old bio ("ig: …"), links, emails, and the handles the account itself went by. Stored on the account as old_bios."""
    from .search import platform_of
    from .sources import wayback
    from .sources._api import client
    if platform_of(c["url"]) == "other":
        return []
    emit({"type": "log", "message": f"Reading their old {c['site']} bios (archived copies)"})
    try:
        async with client() as cl:
            old = await wayback.old_profile(cl, c["url"])
    except Exception as hid_e:  # the archive is slow or refusing: this account only
        hid("followup.old_bios", hid_e)
        return []
    if not old:
        return []
    case.add_finding(Finding("wayback-profile", Seed(c["seed"]["kind"], c["seed"]["value"]), c["site"], c["url"], old))
    out = []
    for b in old.get("old_bios", []):
        for f in pivot.facts({"bio": b["bio"]}, c["url"]):
            if f["rank"] <= 2:
                year = b["at"][:4]
                f["said"] = f"Their {c['site']} bio in {year} {f['how'].replace(' in the bio', '')}"
                f["source"] = f"https://web.archive.org/web/{b['at'].replace('-', '')}/{c['url']}"
                f["how"] = f"{f['how']} (an archived copy from {b['at']})"
                out.append(f)
    for h in old.get("old_handles", []):
        out.append({"kind": "username", "value": h, "rank": 1, "how": f"went by '{h}' in an archived copy", "url": old["archive"]})
    return out


def captions(case, c: dict, emit) -> list[dict]:
    """Handles on another platform that the account's own saved captions name ("follow my insta @…", "ig: …"). Bare
    @mentions are left out: those are mostly friends (the circle session reads them)."""
    try:
        rows = case.rows("select id, url, text from posts where account_url = ? and text is not null", c["url"])
    except Exception as hid_e:  # nothing collected yet
        hid("followup.captions", hid_e)
        return []
    if not rows:
        return []
    emit({"type": "log", "message": f"Reading {len(rows)} captions for other accounts"})
    out, seen = [], set()
    for r in rows:
        for word, h in pivot.CROSS.findall(r["text"]):
            site = pivot.CROSS_WORDS[word.lower()]
            if h.lower() in seen or h.lower() in pivot.NOT_HANDLES:
                continue
            seen.add(h.lower())
            line = next((l for l in r["text"].splitlines() if h in l), r["text"])[:120]
            out.append({"kind": "username", "value": h, "rank": 1, "platform": match._alnum(site), "url": r["url"] or c["url"],
                        "how": f"names the {site} account '{h}' under a post", "source": r["url"] or c["url"],
                        "said": f"They wrote '{line.strip()}' under a {c['site']} post"})
    return out


async def mine_first(case, seeds: list[Seed], emit) -> list[Seed]:
    """Before the big fan-out: a handle or profile link she typed on a main platform is looked up there first (TikTok and
    Instagram for a bare handle), and every account that exists is followed (run()) at once. Returns the new seeds, for
    the fan-out to search with hers."""
    from .search import platform_of
    from .sources.wayback import PROFILES  # noqa: F401  (the archive's own profile addresses)
    have = {match.norm_url(r["url"]) for r in case.rows("select url from findings where url is not null")}
    urls = [s.value for s in seeds if s.kind == "url" and platform_of(s.value) != "other"]
    urls += [MAIN[k].format(s.value) for s in seeds if s.kind == "username" for k in ("tiktok", "instagram")]
    found = 0
    async with httpx.AsyncClient(timeout=20, follow_redirects=True, trust_env=False) as http:
        todo = [u for u in urls if match.norm_url(u) not in have]

        async def probe(u):
            h = _handle(u) or ""
            return u, h, await read_profile(http, {"url": u, "attrs": {}, "seed": {"kind": "username", "value": h}}, case)
        for u, h, attrs in await asyncio.gather(*map(probe, todo)):  # TikTok and Instagram at once
            if attrs:  # it exists: a candidate under her own handle, followed below
                case.add_finding(Finding("followup", Seed("username", h), SITE.get(platform_of(u), platform_of(u).title()), u, attrs))
                found += 1
    if not found and not urls:
        return []
    from . import search
    out = await run(case, search.build(case), emit)  # on this thread: the fan-out beside it writes to the same connection
    return [Seed(("email" if "@" in v else "username"), v) for v in out["seeds"]]


def _related(handle: str, words: set[str]) -> bool:
    """Does a handle carry one of these (a name, a handle; letters and digits only), or a name's word of four letters or more?"""
    h = match._alnum(handle)
    return any(w and len(w) >= 4 and (w in h or len(h) >= 4 and h in w) for w in words)


def _tidy(attrs: dict) -> dict:
    return {k: v for k, v in attrs.items() if v not in (None, "", [], {})}
