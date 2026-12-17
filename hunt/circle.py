"""The circle: find a person through the people around them.

1. household(): spouse/partner, parents, siblings, adult children, housemates, cheapest first: the names she typed
   ("people they know", meta key known_people), what the case already derives (graph.associates over the subject's
   posts, bios and records; people_index's same-address household from the voter rolls), the Florida tax roll's
   co-owners at the subject's address (parcels' DOR NAL table, indexed per county on demand), and obituary
   "survived by" lists naming the subject. Each relation keeps its source url and quote. Anyone who appears to be
   under 18 is listed but never searched.
2. accounts(): each adult's public Instagram, by name (Apify), plus @handles the case already names for them.
3. read(): their recent public posts (Apify), read for the subject: posts showing or naming the subject become posts
   with post_extra.by_others = true; handles that keep being tagged or commenting across several relatives' posts
   ("who keeps showing up") are ranked, and a strong one becomes a candidate with a `circle` clue.
4. home area (tagged places), routine (when the subject posts), days (everyone's posts by date and place).
5. side_jobs(): records of a business or licence, and a table of `site:` searches for the long tail (Thumbtack,
   Angi, Etsy, Rover, Airbnb, Turo, GoFundMe, race results…) whose dated results after the injury date are findings.

Nothing here messages, follows or views a Story: posts are read logged out through Apify. State is kept in the
case folder (circle.json), so no table changes.
"""

import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime

from . import graph, match
from .seed import Finding, Seed

FILE = "circle.json"
ADULT = 18
PER_PERSON = 3  # Instagram search results kept per relative
POSTS_EACH = 12  # recent posts read per relative's account
SHOWING_MIN = 3  # appearances, across...
SHOWING_SPREAD = 2  # ...at least this many relatives' accounts, before a handle becomes a candidate
STRONG_SPREAD = 3  # relatives' accounts a handle shows up across before its circle clue counts as strong (3 bits or more)
TLO_MOST = 8  # TLO relatives searched per run, in the order search.ranked_relatives gives (uncommon first names first)
STRONG_BITS = 3.0  # a circle clue at or above this counts as strong in search's tiers; only the investigator's hard definites reach it
UNSURE_MOST = 6  # candidates whose own followers are checked for the case's relatives (a signed-in read each)
SIDE_SITES = {  # where a side job leaves dated, public traces: site → what a hit there means
    "thumbtack.com": "a Thumbtack pro page (customer reviews are dated)",
    "angi.com": "an Angi pro page (dated reviews)",
    "yelp.com": "a Yelp business page (dated reviews)",
    "etsy.com/shop": "an Etsy shop",
    "rover.com": "a Rover sitter profile (dated reviews)",
    "airbnb.com/users": "an Airbnb host profile",
    "turo.com": "a Turo host profile",
    "gofundme.com": "a GoFundMe they organise",
    "athlinks.com": "race results",
    "runsignup.com": "race results",
    "leaguelineup.com": "a sports league page",
    "facebook.com": "a Facebook business page",
}
RELATION_WORDS = {"wife": "spouse", "husband": "spouse", "spouse": "spouse", "partner": "partner", "girlfriend": "partner",
                  "boyfriend": "partner", "fiance": "partner", "fiancee": "partner", "mother": "parent", "mom": "parent",
                  "father": "parent", "dad": "parent", "parent": "parent", "brother": "sibling", "sister": "sibling",
                  "sibling": "sibling", "son": "child", "daughter": "child", "child": "child", "roommate": "housemate",
                  "housemate": "housemate"}
TREE_RELATION = {"partner": "partner", "parent": "parent", "sibling": "sibling", "child": "child",
                 "grandparent": "grandparent", "grandchild": "grandchild", "relative": "relative"}
SURVIVED = re.compile(r"(?is)\b(?:survived by|leaves behind|is survived by)\b(.{0,600}?)(?:\.\s|$)")
_DATE = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{1,2}), (20\d\d)\b")


# --- state ---------------------------------------------------------------------------------------------------------

def load(case) -> dict:
    p = case.dir / FILE
    return json.loads(p.read_text()) if p.exists() else {}


def _save(case, data: dict):
    (case.dir / FILE).write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str))


def set_known(case, text: str):
    """What she typed under "people they know": 'Jane Doe (wife); Tom Doe (brother)'."""
    case.db.execute("insert or replace into meta values ('known_people', ?)", (text,))
    case.db.commit()


def typed(case) -> str:
    """Everything she typed under "People they know": the form's list (meta 'people', JSON) and known_people text."""
    try:
        listed = json.loads(case.meta("people") or "[]")
    except ValueError:
        listed = []
    return "\n".join([str(p) for p in listed if p] + [case.meta("known_people") or ""])


# --- 1. household -----------------------------------------------------------------------------------------------------

def _subject_name(case) -> str:
    return next((s.value for s in case.seeds() if s.kind == "name"), "")


_CITY = re.compile(r",\s*([A-Z][A-Za-z.\- ]+(?:,\s*[A-Z]{2})?)\s*$")  # a trailing ", City" or ", City, ST"


def known(text: str) -> list[dict]:
    """'Jane Doe (wife); Tom Doe, brother, Tampa FL' → people, as she typed them: name, relation, and the city they
    live in."""
    out = []
    for part in re.split(r"[;\n]", text or ""):
        part = part.strip()
        if not part:
            continue
        # "Name (relation), City" | "Name, relation, City" | "Name, relation" | "Name"
        m = re.match(r"(.+?)\s*\(([^)]+)\)\s*(?:,\s*(.+))?$", part) or \
            re.match(r"([^,]+?)\s*,\s*([A-Za-z][a-z ]+?)(?:\s*,\s*(.+))?$", part) or re.match(r"(.+)()()$", part)
        name, rel, city = m[1].strip(), (m[2] or "").strip().lower(), (m[3] or "").strip()
        relation = next((v for k, v in RELATION_WORDS.items() if k in rel), rel or "knows them")
        handle = name if name.startswith("@") else None
        out.append({"name": name, "relation": relation, "source": "typed", "source_url": None, "quote": part, "city": city or None,
                    "minor": bool((age := re.search(r"\b(\d{1,2})\b", rel)) and int(age[1]) < ADULT),
                    "under_18": bool(age and int(age[1]) < ADULT),  # an age she typed: the only time a relative is not searched
                    "handles": [handle.lstrip("@")] if handle else []})
    return out


def _from_associates(assoc: dict) -> list[dict]:
    out = []
    for p in assoc.get("people", []):
        if not p.get("name"):
            continue
        cite = (p.get("cites") or [{}])[0]
        relation = TREE_RELATION.get(p.get("tree") or "", None) or (p.get("labels") or ["associate"])[0]
        name = p["name"]
        out.append({"name": name.lstrip("@") if name.startswith("@") else name, "relation": relation,
                    "source": cite.get("kind") or "case", "source_url": cite.get("url"),  # where it was read (bio, post), never the finder's own word for how
                    "quote": cite.get("quote") or "", "minor": bool(p.get("minor")),
                    "handles": [name[1:]] if name.startswith("@") else []})
    return out


def _from_index(index_people: list[dict]) -> list[dict]:
    """people_index's best person's household (voter roll same address, records at the same street address)."""
    if not index_people:
        return []
    return [{"name": h["name"], "relation": "household" if "household" in h["label"] else "possible relative",
             "source": h["label"], "source_url": (h.get("cites") or [None])[0], "quote": h["label"], "minor": False,
             "handles": []}
            for h in index_people[0].get("household", []) if h.get("name")]


def tax_roll(addresses: list[str], subject: str, db=None) -> list[dict]:
    """Owners and co-owners the Florida tax roll (DOR NAL, parcels' fl-property table) lists at the subject's
    addresses. The table indexes names, so the address lookup builds a small index per county on first use."""
    from .sources import parcels
    db = db or parcels.FLORIDA.db
    if not addresses or not db.exists():
        return []
    out, me = [], {match._alnum(w) for w in subject.lower().split()}
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("create table if not exists addr_idx (home text, rowid_ int)")
        conn.execute("create index if not exists addr_home on addr_idx (home)")
        if not conn.execute("select 1 from addr_idx limit 1").fetchone():  # one pass, then instant lookups
            rows = conn.execute("select rowid, attrs from people").fetchall()
            conn.executemany("insert into addr_idx values (?, ?)",
                             [(_home(json.loads(a or "{}").get("address")), r) for r, a in rows])
            conn.commit()
        for addr in addresses:
            for name, role, record, attrs in conn.execute(
                    "select p.name, p.role, p.record, p.attrs from addr_idx i join people p on p.rowid = i.rowid_ "
                    "where i.home = ?", (_home(addr),)):
                if {match._alnum(w) for w in name.lower().replace(",", " ").split()} >= me:
                    continue  # the subject themself
                url = conn.execute("select url from records where id = ?", (record,)).fetchone()
                out.append({"name": name.title(), "relation": "co-owner" if role == "owner" else role,
                            "source": "Florida tax roll (DOR NAL)", "source_url": url[0] if url else None,
                            "quote": f"{name} listed as {role} at {json.loads(attrs or '{}').get('address', addr)}",
                            "minor": False, "handles": []})
    return out


def _home(address) -> str:
    """'123 N Main Street, Apt 4' → '123 n main st': the street line, as graph normalises it."""
    line = str(address or "").split(",")[0].lower()
    return " ".join(graph._STREET_WORD.get(w, w) for w in re.sub(r"[^\w ]", " ", line).split() if graph._STREET_WORD.get(w, w))


def survived_by(text: str, subject: str) -> tuple[list[str], str] | None:
    """Names in an obituary's "survived by" list, when the list names the subject. (names, the quote)."""
    first, last = (subject.split() + [""])[0], subject.split()[-1]
    for m in SURVIVED.finditer(text or ""):
        part = m[1]
        if not re.search(rf"\b{re.escape(first)}\b", part, re.I):
            continue
        names = [n.strip() for n in re.findall(r"([A-Z][a-z]+(?: [A-Z]\.?)?(?: \([A-Z][a-z]+\))?(?: [A-Z][a-z]+)?)", part)
                 if n.split()[0] not in ("His", "Her", "Their", "The", "And") and first not in n.split()]
        return [n if len(n.split()) > 1 else f"{n} {last}" for n in names][:12], m[0].strip()[:300]
    return None


OBIT_DAYS = 30  # obituaries under a surname in a town, kept this long: they rarely change and every case nearby reuses them


LEGACY_PAGES = 8  # obituary pages opened per surname + town (each a few seconds, paced)


async def legacy_free(surname: str, town: str, state: str = "") -> list[dict] | None:
    """Legacy.com read free in Hunt's cookie-free browser: its search for the surname in the town (its own city and state
    filter; the town as a keyword when the state isn't known), then up to
    LEGACY_PAGES obituary pages, kept only when the page names the town. Rows shaped like the paid actor's
    {fullName, bio, obituaryUrl}. None when there's no browser here (or Legacy.com stops it: a human check is never solved)."""
    from . import browser
    if os.environ.get("HUNT_OFFLINE") == "1":
        return None  # offline checks: no live pages
    try:
        return await browser.call(_legacy, surname, town, state)
    except Exception:  # noqa: BLE001  no Chromium, or the site refused: the caller falls back
        return None


async def _legacy(surname: str, town: str, state: str = "") -> list[dict] | None:
    import asyncio
    from urllib.parse import quote_plus

    from . import browser
    from .recordsmap import human_check
    ctx = await browser.clean()
    page = await ctx.new_page()
    try:
        from .recordsmap import _STATE_NAME
        full = next((k.title() for k, v in _STATE_NAME.items() if v == state.upper()), "")
        where = f"&city={quote_plus(town)}&state={quote_plus(full)}&country=United%20States" if full and town else \
            f"&keyword={quote_plus(town)}"
        await page.goto(f"https://www.legacy.com/obituaries/search?lastName={quote_plus(surname)}{where}",
                        timeout=45000, wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)
        if human_check(await page.content(), await page.title()):
            return None
        links = await page.eval_on_selector_all("a[href*='/obituaries/name/']", "els => els.map(e => e.href)")
        links = list(dict.fromkeys(u.split("#")[0] for u in links if "-obituary" in u))[:LEGACY_PAGES]
        out = []
        for u in links:
            await asyncio.sleep(1.5)  # a reader's pace
            try:
                await page.goto(u, timeout=30000, wait_until="domcontentloaded")
                text = await page.inner_text("main") if await page.query_selector("main") else await page.inner_text("body")
                from .peoplesearch import _keep
                _keep(await page.content(), u)
            except Exception:  # noqa: BLE001  one page failing never loses the rest
                continue
            if town and not re.search(rf"\b{re.escape(town)}\b", text, re.I):
                continue
            name = (await page.title()).split(" Obituary")[0].strip()
            out.append({"fullName": name, "bio": text[:6000], "obituaryUrl": u})
        return out
    finally:
        await page.close()


def _obits_file():
    from .case import HOME
    return HOME / "cache" / "obituaries.json"


def _obits_cached(surname: str, town: str) -> list[dict] | None:
    """Legacy.com rows already fetched for this surname + town within OBIT_DAYS (any case), else None."""
    try:
        hit = json.loads(_obits_file().read_text()).get(f"{surname.lower()}|{town.lower()}")
    except (OSError, ValueError):
        return None
    if hit and (datetime.now() - datetime.fromisoformat(hit["at"])).days < OBIT_DAYS:
        return hit["rows"]
    return None


def _obits_save(surname: str, town: str, rows: list[dict]) -> None:
    f = _obits_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(f.read_text())
    except (OSError, ValueError):
        data = {}
    data[f"{surname.lower()}|{town.lower()}"] = {"at": datetime.now().isoformat(timespec="seconds"), "rows": rows}
    f.write_text(json.dumps(data))


async def obituaries(case, subject: str, place: str) -> list[dict]:
    """Obituaries on Legacy.com under the subject's surname near their place whose survived-by list names them."""
    last = subject.split()[-1] if subject else ""
    if not last:
        return []
    town = place.split(",")[0].strip()
    rows = _obits_cached(last, town)
    if rows is None:
        st = (m[1].upper() if (m := re.search(r",\s*([A-Za-z]{2})\b", place)) else "")
        rows = await legacy_free(last, town, st)  # free: Legacy.com's own search and pages, in Hunt's cookie-free browser
        if rows is None:
            return []
        _obits_save(last, town, rows)
    out = []
    for r in rows:
        found = survived_by(r.get("bio") or r.get("obituary_text") or "", subject)
        if found:
            names, quote = found
            dead = r.get("fullName") or r.get("full_name") or ""
            out.append({"name": dead, "relation": "relative (obituary)", "source": "Legacy.com obituary",
                        "source_url": r.get("obituaryUrl") or r.get("legacyUrl"), "quote": quote, "minor": False, "handles": []})
            out += [{"name": n, "relation": "relative (named in an obituary)", "source": "Legacy.com obituary",
                     "source_url": r.get("obituaryUrl") or r.get("legacyUrl"), "quote": quote, "minor": False, "handles": []} for n in names]
    return out


def merge(people: list[dict]) -> list[dict]:
    """One row per person (by folded name), cheapest source first, keeping every handle."""
    out = {}
    for p in people:
        key = re.sub(r"[^a-z]", "", p["name"].lower())
        if not key:
            continue
        if key in out:
            out[key]["handles"] = list(dict.fromkeys(out[key]["handles"] + p["handles"]))
            out[key]["minor"] |= p["minor"]
            out[key]["under_18"] = bool(out[key].get("under_18") or p.get("under_18"))
            out[key]["city"] = out[key].get("city") or p.get("city")
            out[key]["post_accounts"] = list(dict.fromkeys(out[key].get("post_accounts", []) + p.get("post_accounts", [])))
        else:
            out[key] = dict(p, accounts=[], city=p.get("city"))
    return list(out.values())


PROFILE = {"instagram": "https://www.instagram.com/{}/", "tiktok": "https://www.tiktok.com/@{}", "facebook": "https://www.facebook.com/{}"}


def from_posts(case) -> list[dict]:
    """The people their own posts treat as family (postleads.family, kept by the detective as meta post_family): a
    handle becomes that platform's account, a commenter's name is searched like any relative's. Low-confidence ones
    (a shared surname alone) stay out."""
    from .search import platform_of
    out = []
    for f in json.loads(case.meta("post_family") or "[]"):
        if f.get("confidence") == "low":  # a son or daughter is searched like any relative: most are adults (marked, never hidden)
            continue
        ev = (f.get("evidence") or [{}])[0]
        who, plat = f["who"], platform_of(ev.get("url") or "")
        handle = bool(re.fullmatch(r"[\w.]{2,30}", who))
        out.append({"name": who if handle else who.title(), "relation": f["relation"], "source": "their posts",
                    "source_url": ev.get("url"), "quote": (ev.get("quote") or "")[:200], "city": None, "minor": False,
                    "handles": [], "post_accounts": [PROFILE[plat].format(who)] if handle and plat in PROFILE else []})
    return out


async def household(case, emit=lambda e: None, spend: bool = True) -> list[dict]:
    from . import people_index, posts as posts_mod, search
    subject = _subject_name(case)
    people = known(typed(case))
    report = search.build(case)
    assoc = graph.associates(posts_mod.list_posts(case), report["candidates"], case.seeds(), graph.photo_labels(case), case.name)
    people += _from_associates(assoc)
    people += from_posts(case)
    try:
        index, _ = people_index.for_case(case)
    except Exception as e:  # a missing voter table is not a reason to stop
        index = []
        emit({"type": "log", "message": f"circle: people index unavailable ({e})"})
    people += _from_index(index)
    addresses = [a["address"] for p in index[:1] for a in p.get("addresses", [])] + \
        [s.value for s in case.seeds() if s.kind == "address"]
    people += tax_roll(addresses, subject)
    place = next((s.value for s in case.seeds() if s.kind == "location"), "")
    if spend and subject:
        try:
            people += await obituaries(case, subject, place)
        except Exception as e:  # noqa: BLE001  a site down never stops the household
            emit({"type": "log", "message": f"circle: obituaries skipped ({type(e).__name__})"})
    out = merge(people)
    emit({"type": "log", "message": f"circle: {len(out)} people around the subject"})
    return out


# --- 2. their accounts ---------------------------------------------------------------------------------------------

async def accounts(case, people: list[dict], emit) -> None:
    """Fill each adult's `accounts`: Instagram handles already named, else their name searched free in the city the
    relative lives in (find_people: the web first, Facebook's own search, the signed-in search last)."""
    case_place = next((s.value for s in case.seeds() if s.kind == "location"), "")
    for p in people:
        p["place"] = p.get("city") or case_place  # the city THIS relative lives in, else the case's
        p["accounts"] = p.get("post_accounts", []) + [f"https://www.instagram.com/{h}/" for h in p["handles"]]
        if p.get("under_18") or p["accounts"] or len(p["name"].split()) < 2:
            continue  # a stated age under 18 is not searched (a son or daughter of unknown age is: the owner, 2026-12-05: "Yes, search them"); a first name alone finds strangers
        town = p["place"].split(",")[0].strip()
        found = await find_people(p["name"], town, emit)
        found.sort(key=lambda r: (not r["says_town"], r["site"] != "Facebook"))  # their own town first; Facebook: her friends lists
        p["accounts"] = list(dict.fromkeys(r["url"] for r in found))[:PER_PERSON + 2]
        emit({"type": "log", "message": f"circle: {p['name']}: {len(p['accounts'])} possible accounts"})


_FB_NOT = {"groups", "pages", "events", "watch", "marketplace", "photo", "photo.php", "story.php", "share", "p", "reel",
           "permalink.php", "login", "help", "policies", "hashtag", "media", "public", "search", "posts", "videos"}


def profile_url(url: str) -> tuple[str, str, str] | None:
    """(site, handle, profile url) for an Instagram, TikTok or Facebook PROFILE link (a post's link gives None)."""
    from urllib.parse import parse_qs, urlparse
    u = urlparse(url if "//" in url else "https://" + url)
    host, parts = u.netloc.lower().removeprefix("www.").removeprefix("m.").removeprefix("web."), [x for x in u.path.split("/") if x]
    if host == "instagram.com" and len(parts) == 1 and parts[0] not in ("p", "reel", "explore", "stories", "accounts"):
        return "Instagram", parts[0].lower(), f"https://www.instagram.com/{parts[0].lower()}/"
    if host == "tiktok.com" and parts and parts[0].startswith("@") and len(parts) == 1:
        return "TikTok", parts[0][1:].lower(), f"https://www.tiktok.com/{parts[0].lower()}"
    if host == "facebook.com":
        if parts[:1] == ["profile.php"] and (uid := parse_qs(u.query).get("id")):
            return "Facebook", uid[0], f"https://www.facebook.com/profile.php?id={uid[0]}"
        if len(parts) >= 3 and parts[0] == "people":
            return "Facebook", parts[2], f"https://www.facebook.com/people/{parts[1]}/{parts[2]}/"
        if len(parts) == 1 and parts[0].lower() not in _FB_NOT:
            return "Facebook", parts[0].lower(), f"https://www.facebook.com/{parts[0]}"
    return None


SITES = (("Instagram", "instagram.com"), ("TikTok", "tiktok.com"), ("Facebook", "facebook.com"))


async def find_people(name: str, town: str, emit, sites=SITES) -> list[dict]:
    """A person's possible profiles, free, in the investigator's order of caution: the web (the search session's websearch:
    `site:instagram.com "Name" "Town"`, TikTok, Facebook; engines ignore quotes, so only hits showing every word of the
    name count), then Facebook's own logged-out people search (fbfree), and only when both find nothing the signed-in
    people search in Hunt's own browser. [{site, url, handle, name, bio, says_town, how}]."""
    words = [w for w in re.findall(r"[a-z]+", name.lower()) if len(w) > 1]
    shows = lambda t: all(re.search(rf"\b{w}\b", t.lower()) for w in words)
    out, seen = [], set()

    def add(site, url, shown, bio, how, web=False):
        pr = profile_url(url)
        if not pr or pr[2] in seen or pr[0] != site:
            return
        seen.add(pr[2])
        out.append({"site": pr[0], "url": pr[2], "handle": pr[1], "name": shown, "bio": bio, "how": how, "web": web,
                    "says_town": bool(town) and bool(re.search(rf"\b{re.escape(town)}\b", f"{shown} {bio}", re.I))})
    try:
        from . import websearch
        qs = {f'site:{host} "{name}"' + (f' "{town}"' if town else ""): site for site, host in sites}
        answers = await websearch.search(list(qs))
        for q, site in qs.items():
            for h in answers.get(q) or []:
                text = f"{h.get('title') or ''} {h.get('snippet') or ''}"
                if shows(text):
                    add(site, h.get("url") or "", (h.get("title") or "").split(" (")[0].split(" |")[0].strip(),
                        h.get("snippet") or "", f"a web search for {q}", web=True)
    except ImportError:
        emit({"type": "log", "message": "circle: the free web search isn't here yet"})
    if any(site == "Facebook" for site, _ in sites) and not any(r["site"] == "Facebook" for r in out):
        try:
            from . import fbfree
            for r in await fbfree.search(name, "profile", 10):
                if match.name_similarity(r.get("name") or "", name) >= 88:
                    add("Facebook", r.get("url") or "", r.get("name") or "", "", f"Facebook's people search for {name}")
        except Exception as e:  # noqa: BLE001  not merged yet, or Facebook answered nothing
            emit({"type": "log", "message": f"circle: Facebook's free people search not run ({type(e).__name__})"})
    if not out:  # last resort: signed in, at a human pace
        for r in await free_people(name, town, emit):
            if match.name_similarity(r["name"], name) >= 85:
                add(r["site"], r["url"], r["name"], r["bio"], "Hunt's signed-in people search")
    return out


def _handle(url: str) -> str:
    return url.rstrip("/").split("/")[-1].lstrip("@").lower()


def _who(item: dict) -> list[tuple[str, str, str]]:
    """(handle, how, quote) for everyone a post tags, mentions or has commenting."""
    tags = [t if isinstance(t, dict) else {"username": t} for t in item.get("taggedUsers") or [] if t]  # plain strings, or dicts
    out = [((t.get("username") or "").lower(), "tagged", t.get("full_name") or t.get("username") or "") for t in tags]
    out += [(h.lower().lstrip("@"), "mentioned", f"@{h}") for h in item.get("mentions") or [] if isinstance(h, str)]
    out += [((c.get("ownerUsername") or "").lower(), "commented", (c.get("text") or "")[:160])
            for c in item.get("latestComments") or [] if isinstance(c, dict)]
    return [w for w in out if w[0]]


# --- 3. read them for the subject -----------------------------------------------------------------------------------

_AT = re.compile(r"(?<![\w.])@([A-Za-z0-9_](?:[A-Za-z0-9_.]{0,28}[A-Za-z0-9_])?)")


READ_AT_ONCE = 3  # accounts read at the same time (each site paces its own requests)
PART_S = 45  # most one part of the circle may take after a search (household, people around them, side jobs)
FB_COMMENTED = 3  # a relative's newest Facebook posts whose commenters are read (each a logged-out request)


async def _ig_posts(case, url: str, emit, most: int) -> list[dict]:
    """Instagram, logged out: collect's igfree reader (true dates); when Instagram blocks it, the first page in Hunt's browser."""
    from . import collect
    from .sources._api import off
    if off("instagram"):  # HUNT_SKIP=instagram: no request to it at all
        return []
    try:
        from . import igfree
        items, _ = await igfree.posts(url, limit=most)
        return items
    except ImportError:
        pass
    except Exception as e:  # noqa: BLE001  igfree.Blocked (a 401/429, a login wall, a private account) and anything else
        emit({"type": "log", "message": f"circle: {_handle(url)} not read logged out ({type(e).__name__}); trying Hunt's browser"})
    items, _ = await collect.in_browser(case, "instagram", url, emit)
    return items


async def _fb_posts(url: str, emit, most: int) -> list[dict]:
    """Facebook, logged out (fbfree): the newest posts, and who commented on the newest FB_COMMENTED of them."""
    from . import fbfree
    items, _ = await fbfree.posts(url, limit=most)
    for it in items[:FB_COMMENTED]:
        try:
            it["comments_by"] = [{"ownerUsername": (c.get("handle") or "").lower(), "name": c.get("author") or "", "text": c.get("text") or ""}
                                 for c in await fbfree.comments(it.get("id") or it["url"], 50) if c.get("handle") or c.get("author")]
        except Exception as e:  # noqa: BLE001  one post's comments failing never loses the posts
            emit({"type": "log", "message": f"circle: comments on {it['url']} not read ({type(e).__name__})"})
    return items


async def free_posts(case, urls: list[str], emit, most: int = POSTS_EACH) -> list[dict]:
    """Recent public posts read free, in the row shape the circle reads (url, timestamp, caption, ownerUsername, mentions,
    latestComments, displayUrl): Instagram through collect's logged-out reader, TikTok through yt-dlp, Facebook through
    fbfree with the people who commented. Logged out, Instagram shows no tagged users, commenters or place: there only a
    caption's @mentions count (commenters need a sign-in: collect.circle_reads)."""
    from . import collect
    if os.environ.get("HUNT_OFFLINE") == "1":
        return []  # offline checks: no live pages
    import asyncio
    sem = asyncio.Semaphore(READ_AT_ONCE)

    async def one(u):
        plat = "tiktok" if "tiktok.com" in u else "instagram" if "instagram.com" in u else "facebook" if "facebook.com" in u else None
        if not plat:
            return []
        async with sem:
            return await _one(u, plat)

    async def _one(u, plat):
        rows = []
        try:
            if plat == "tiktok":
                items, _ = await collect._ytdlp_list("tiktok", u, None)
            elif plat == "instagram":
                items = await _ig_posts(case, u, emit, most)
            else:
                items = await _fb_posts(u, emit, most)
        except Exception as e:  # noqa: BLE001  one account failing never stops the rest
            emit({"type": "log", "message": f"circle: posts of {_handle(u)} not read ({str(e)[:100]})"})
            return rows
        items = sorted(items, key=lambda i: i.get("posted_at") or "", reverse=True)[:most]
        for it in items:
            text = it.get("text") or ""
            rows.append({"url": it.get("url"), "timestamp": it.get("posted_at"), "caption": text,
                         "ownerUsername": (it.get("handle") or _handle(u)).lower(), "mentions": _AT.findall(text),
                         "latestComments": it.get("comments_by") or [],
                         "displayUrl": it.get("thumb") or next((m for k, m in it.get("media") or [] if k == "image"), None)})
        return rows
    return [r for got in await asyncio.gather(*map(one, urls)) for r in got]  # in the order of `urls`


async def posts_of(case, urls: list[str], emit, most: int = 20) -> list[dict]:
    """Recent posts of these accounts, read free (free_posts)."""
    return await free_posts(case, urls, emit, most) if urls else []


async def read(case, people: list[dict], emit) -> list[dict]:
    """Each relative account's recent public posts (posts_of: free first), each row with `_by` (the person)."""
    urls = {u: p for p in people for u in p["accounts"]}
    if not urls:
        return []
    rows = await posts_of(case, list(urls), emit, POSTS_EACH)
    by_handle = {_handle(u): p for u, p in urls.items()}
    for r in rows:
        r["_by"] = by_handle.get((r.get("ownerUsername") or "").lower(), {}).get("name")
    return [r for r in rows if r.get("_by")]


def analyse(rows: list[dict], subject: str, subject_handles: set[str], relative_handles: set[str]) -> dict:
    """by_others (posts showing or naming the subject) and showing_up (handles across several relatives' posts)."""
    first = subject.split()[0].lower() if subject else ""
    full = subject.lower()
    by_others, seen = [], defaultdict(lambda: {"count": 0, "members": set(), "quotes": [], "names": set()})
    for r in rows:
        caption, who = r.get("caption") or "", _who(r)
        hit = [w for w in who if w[0] in subject_handles and w[1] != "commented"]
        named = full and full in caption.lower()
        tagged_name = [w for w in who if w[1] == "tagged" and full and match.name_similarity(w[2], subject) >= 90]
        if hit or named or tagged_name:
            why = f"tags @{hit[0][0]}" if hit else f"tags {tagged_name[0][2]}" if tagged_name else f"names {subject}"
            by_others.append({"url": r.get("url"), "posted_at": r.get("timestamp"), "text": caption,
                              "media": [("image", r["displayUrl"])] if r.get("displayUrl") else [],
                              "posted_by": r.get("ownerUsername"), "by": r["_by"], "why": why,
                              "place": r.get("locationName")})
        for handle, how, quote in who:
            if handle in relative_handles or handle == (r.get("ownerUsername") or "").lower():
                continue
            s = seen[handle]
            s["count"] += 1
            s["members"].add(r["_by"])
            if len(s["quotes"]) < 3:
                s["quotes"].append({"url": r.get("url"), "how": how, "quote": quote or caption[:120], "date": r.get("timestamp")})
            if how == "tagged" and quote:
                s["names"].add(quote)
        if first and re.search(rf"\b{re.escape(first)}\b", caption, re.I):  # "with Sam" in a sister's caption
            for handle, how, quote in who:
                if how == "tagged" and handle not in relative_handles:
                    seen[handle]["count"] += 1  # a tag on a post that also names the subject's first name counts twice
    showing = []
    for h, s in seen.items():
        if s["count"] >= SHOWING_MIN and len(s["members"]) >= SHOWING_SPREAD or h in subject_handles and s["count"]:
            members = sorted(s["members"])
            why = (f"@{h} appears {s['count']} times across posts by {', '.join(members)}"
                   + (f"; tagged as '{sorted(s['names'])[0]}'" if s["names"] else ""))
            showing.append({"handle": h, "url": f"https://www.instagram.com/{h}/", "count": s["count"],
                            "members": members, "why": why, "known": h in subject_handles, "quotes": s["quotes"]})
    showing.sort(key=lambda s: (-len(s["members"]), -s["count"]))
    return {"by_others": by_others, "showing_up": showing}


def store(case, result: dict, candidates: list[dict]) -> int:
    """by_others posts into the case (post_extra.by_others = true), and new showing-up handles as candidates with a
    `circle` clue. Returns how many candidates were added."""
    from . import posts as posts_mod
    items = [{"source": "Instagram", "url": p["url"], "account_url": f"https://www.instagram.com/{p['posted_by']}/",
              "posted_at": p["posted_at"], "text": p["text"], "by_others": True, "posted_by": p["posted_by"],
              "media_urls": [u for _, u in p["media"]], "place": p.get("place"), "why": p["why"]}
             for p in result["by_others"] if p.get("url")]
    if items:
        posts_mod.add_posts(case, items, origin="added")
    have, subject = {match.norm_url(c["url"]) for c in candidates}, Seed("name", _subject_name(case))
    added = 0
    for s in result["showing_up"]:
        q = s["quotes"][0]
        w = strength("circle", min(1.0, 0.25 * len(s["members"]) + 0.05 * s["count"]))
        # three different people around them tagging or naming one handle is strong on its own; fewer stay under it
        clue = {"type": "circle", "weight": w if len(s["members"]) >= STRONG_SPREAD else min(STRONG_BITS - 0.1, w), "url": q["url"],
                "quote": q["quote"], "why": s["why"]} | ({"date": str(q["date"])[:10]} if q.get("date") else {})
        if match.norm_url(s["url"]) in have:  # an account Hunt already has: the clue goes on it (it was dropped before)
            from .detective import add_clue
            add_clue(case, s["url"], clue)
            continue
        if s["known"]:
            continue
        case.add_finding(Finding("circle", subject, "Instagram", s["url"], {"username": s["handle"], "clues": [clue]}))
        added += 1
    case.db.commit()
    return added


# --- 3b. people around a confirmed account -----------------------------------------------------------------------

def like_subject(handle: str, fullname: str, subject: str, handles: set[str]) -> str | None:
    """Why a handle seen around the subject could be the subject's own: their name in it, or a handle stem they use."""
    h, words = match._alnum(handle), [match._alnum(w) for w in subject.lower().split() if len(w) > 1]
    if fullname and subject and match.name_similarity(fullname, subject) >= 90:
        return f"its name '{fullname}' is the subject's"
    if len(words) >= 2 and words[0] in h and words[-1] in h:
        return f"the handle contains '{words[0]}' and '{words[-1]}'"
    for k in handles:
        stem = re.sub(r"(?:tech|official|media|tv|real|the|hq|\d+)$", "", match._alnum(k))
        if len(stem) >= 5 and stem in h and match._alnum(k) != h:
            return f"the handle shares '{stem}' with @{k}"
    return None


def _mentions(item: dict) -> list[tuple[str, str]]:
    """(handle, display name) a post tags or mentions: TikTok's detailedMentions, Instagram's taggedUsers/mentions."""
    out = [(m.get("name") or "", m.get("nickName") or "") for m in item.get("detailedMentions") or [] if isinstance(m, dict)]
    out += [(t.get("username") or "", t.get("full_name") or "") if isinstance(t, dict) else (t, "") for t in item.get("taggedUsers") or []]
    out += [(m.lstrip("@"), "") for m in item.get("mentions") or [] if isinstance(m, str) and " " not in m.strip()]
    return [(h.lower(), n) for h, n in out if h]


async def around(case, emit, subject: str, confirmed: list[str], subject_handles: set[str],
                 most: int = 4, saved: list[dict] = ()) -> list[dict]:
    """From the subject's confirmed TikTok and Instagram accounts: who their posts tag or credit; then those people's
    own recent Instagram posts, read for accounts that look like the subject's (name or handle). Each becomes a
    candidate with a `circle` clue naming the chain. [{handle, url, why, via, quote, post}]."""
    # their own posts the search already saved (`saved`, posts.list_posts) first: read again only when there are none
    rows = [{"caption": p.get("text") or "", "mentions": _AT.findall(p.get("text") or ""), "url": p.get("url")} for p in saved] or \
        await posts_of(case, [u for u in confirmed if "tiktok.com/@" in u or "instagram.com/" in u], emit)
    tagged = Counter(h for r in rows for h, _ in _mentions(r) if h not in subject_handles)
    people = [h for h, _ in tagged.most_common(most)]
    emit({"type": "log", "message": f"around: the subject's posts tag {len(tagged)} accounts; reading {', '.join('@' + h for h in people) or 'none'}"})
    if not people:
        return []
    theirs = await posts_of(case, [f"https://www.instagram.com/{h}/" for h in people], emit)
    found = {}
    for r in theirs:
        owner = (r.get("ownerUsername") or "").lower()
        for h, name in _mentions(r) + [((c.get("ownerUsername") or "").lower(), "") for c in r.get("latestComments") or []
                                       if isinstance(c, dict)]:
            if not h or h in subject_handles or h == owner or h in found:
                continue
            if why := like_subject(h, name, subject, subject_handles):
                found[h] = {"handle": h, "url": f"https://www.instagram.com/{h}/", "via": owner, "post": r.get("url"),
                            "quote": (r.get("caption") or "")[:200] or f"@{h}",
                            "why": f"@{owner}, an account the subject tags, tags @{h} on Instagram; {why}"}
    have = {match.norm_url(c["url"]) for c in case.rows("select url from findings where url is not null")}
    seed = Seed("name", subject)
    for f in found.values():
        clue = {"type": "circle", "weight": min(STRONG_BITS - 0.1, strength("circle", 0.8)), "url": f["post"], "quote": f["quote"], "why": f["why"]}
        if match.norm_url(f["url"]) in have:
            from .detective import add_clue
            add_clue(case, f["url"], clue)
        else:
            case.add_finding(Finding("circle", seed, "Instagram", f["url"], {"username": f["handle"], "clues": [clue]}))
    case.db.commit()
    return list(found.values())


# --- 4. home area, routine, days ---------------------------------------------------------------------------------

def home_area(rows: list[dict], subject_posts: list[dict]) -> list[dict]:
    places = Counter(r.get("locationName") for r in rows if r.get("locationName"))
    places.update((p.get("extra") or {}).get("place") for p in subject_posts if (p.get("extra") or {}).get("place"))
    return [{"place": p, "posts": n} for p, n in places.most_common(5)]


def routine(subject_posts: list[dict]) -> dict:
    """When the subject posts: {hours: [24 counts], days: {Mon: n…}} from timestamps with a time."""
    hours, days = [0] * 24, Counter()
    for p in subject_posts:
        t = p.get("posted_at") or ""
        if len(t) >= 16 and "T" in t:
            try:
                d = datetime.fromisoformat(t.replace("Z", "+00:00"))
            except ValueError:
                continue
            hours[d.hour] += 1
            days[d.strftime("%a")] += 1
    return {"hours": hours, "days": dict(days)}


def days(rows: list[dict], by_others: list[dict], subject_posts: list[dict]) -> list[dict]:
    """Everyone's posts grouped by date and place, busiest first: "2026-07-04, Clearwater Beach: 3 relatives posted, 2 tag
    a possible account, the Instagram account @dq (one possible account) posted 1". Never says an account is theirs."""
    from .search import platform_of
    shown = {p["url"] for p in by_others}
    group = defaultdict(lambda: {"who": set(), "shown": 0, "subject": 0, "accounts": set(), "urls": []})
    for r in rows:
        if not (r.get("timestamp") and r.get("locationName")):
            continue
        g = group[(r["timestamp"][:10], r["locationName"])]
        g["who"].add(r["_by"])
        g["shown"] += r.get("url") in shown
        g["urls"].append(r.get("url"))
    for p in subject_posts:
        if p.get("posted_at") and (place := (p.get("extra") or {}).get("place")):
            g = group[(p["posted_at"][:10], place)]
            g["subject"] += 1
            g["accounts"].add(p.get("account_url") or "")
            g["urls"].append(p.get("url"))
    out = []
    for (day, place), g in group.items():
        if len(g["who"]) + bool(g["subject"]) < 2 and not g["shown"]:
            continue
        bits = [f"{len(g['who'])} relative{'s' * (len(g['who']) != 1)} posted"] if g["who"] else []
        bits += [f"{g['shown']} tag a possible account"] if g["shown"] else []
        named = [f"the {platform_of(u).title() if platform_of(u) != 'other' else ''} account @{_handle(u)}".replace("  ", " ")
                 for u in sorted(g["accounts"]) if u]
        bits += [f"{' and '.join(named)} (one possible account{'s' * (len(named) > 1)}) posted {g['subject']}" if named
                 else f"a possible account posted {g['subject']}"] if g["subject"] else []
        out.append({"date": day, "place": place, "text": f"{day}, {place}: {', '.join(bits)}", "urls": g["urls"]})
    return sorted(out, key=lambda d: d["date"], reverse=True)


# --- 5. side jobs ------------------------------------------------------------------------------------------------

def site_queries(name: str, place: str) -> list[str]:
    town = place.split(",")[0].strip()
    return [f'site:{site} "{name}"' + (f' "{town}"' if town and site == "facebook.com" else "") for site in SIDE_SITES]


def _dated(text: str) -> str | None:
    if m := _DATE.search(text or ""):
        return datetime.strptime(f"{m[1]} {m[2]} {m[3]}", "%b %d %Y").date().isoformat()
    return None


async def side_jobs(case, candidates: list[dict], emit) -> list[dict]:
    """Business and licence records the case holds for the subject, and `site:` hits, each dated where it can be.
    after_injury marks a dated trace after the injury date: the finding a "can't work" claim turns on."""
    injury = case.details().get("injury_date") or ""
    from .search import in_person
    out = [{"what": c["site"], "url": c["url"], "date": next((str(c["attrs"].get(k))[:10] for k in
                                                              ("issued", "filed", "registered", "last_update", "status_date")
                                                              if c["attrs"].get(k)), None),
            "quote": c["attrs"].get("name") or c["attrs"].get("entity") or c["site"], "source": c["found_by"][0]}
           for c in candidates if set(c.get("found_by") or []) & {"businesses", "licences", "fmcsa", "npi"} and in_person(c)]
    name = _subject_name(case)
    place = next((s.value for s in case.seeds() if s.kind == "location"), "")
    rows = []
    if name:
        try:
            from . import websearch  # the search session's free web search
            answers = await websearch.search(site_queries(name, place))
            rows = [{"organicResults": [{"url": h.get("url"), "title": h.get("title") or "", "description": h.get("snippet") or ""}
                                        for h in hits]} for hits in answers.values()]
        except ImportError:
            emit({"type": "log", "message": "circle: side-job search waits for the free web search"})
    last = name.split()[-1].lower() if name else ""
    for page in rows:
        for o in page.get("organicResults") or []:
            text = f"{o.get('title', '')} {o.get('description', '')}"
            if not last or last not in text.lower():
                continue
            site = next((v for k, v in SIDE_SITES.items() if k.split("/")[0] in (o.get("url") or "")), "a web page")
            out.append({"what": site, "url": o.get("url"), "date": _dated(o.get("description") or "") or o.get("date"),
                        "quote": (o.get("description") or o.get("title") or "")[:240], "source": "web search"})
    for o in out:
        o["after_injury"] = bool(injury and o.get("date") and str(o["date"]) > injury)
    return out


# --- the investigator's family search: the claimant through a relative's friends, followers and post likes --------------------
#
# Her workflow : pick relatives with uncommon first names, searched with the city THEY live
# in; find the relative's profile; look for the claimant in the relative's friends/followers; and when he isn't
# there, open the likes on the relative's posts, pick out uncommon names and frequent likers, and search those on
# Instagram and TikTok to see whether they follow the relative or the claimant — leads to his account under a name
# she didn't have.
#
# Friends lists, followers and post likers come only from the signed-in browser the collect session owns, through a
# `reads` object this module is handed (its methods below). Hunt never likes, follows or messages. Without `reads`
# the module still ranks relatives and searches their accounts; the signed-in steps are skipped with a note.

# Very common US first names: a relative with one of these is skipped (a common first name on a common surname is
# thousands of people). Everyone else counts as worth searching. Lower case.
COMMON_FIRST = set("james john robert michael william david richard joseph thomas charles christopher daniel matthew "
                   "anthony mark donald steven paul andrew joshua kenneth kevin brian george timothy ronald jason "
                   "edward jeffrey ryan jacob gary nicholas eric jonathan stephen larry justin scott brandon homebox "
                   "benjamin gregory samuel raymond patrick alexander jack dennis jerry tyler aaron jose adam henry "
                   "nathan douglas peter zachary kyle walter ethan jeremy harold keith christian roger noah gerald "
                   "carl terry sean austin arthur lawrence jesse dylan bryan joe jordan billy bruce albert willie "
                   "mary patricia jennifer linda elizabeth barbara susan jessica sarah karen nancy lisa margaret "
                   "betty sandra ashley dorothy kimberly emily donna michelle carol amanda melissa deborah stephanie "
                   "rebecca sharon laura cynthia kathleen amy angela shirley anna brenda pamela nicole ruth katherine "
                   "samantha christine emma catherine debra virginia rachel carolyn janet maria heather diane julie "
                   "joyce victoria kelly christina joan evelyn lauren judith megan andrea cheryl hannah jacqueline "
                   "martha gloria teresa ann sara madison frances kathryn janice jean abigail alice".split())


def uncommon_first(name: str) -> bool:
    """A first name worth searching: not one of the commonest, and long enough to narrow."""
    first = (name.lstrip("@").split() or [""])[0].lower()
    return len(first) >= 3 and first not in COMMON_FIRST


def pick_relatives(people: list[dict]) -> list[dict]:
    """The relatives worth searching, the investigator's way: family (not friends/co-workers), adult, uncommon first name, and
    only those Hunt can place — a city of their own, or an account already found. Rarest-sounding first name first."""
    fam = {"spouse", "partner", "parent", "sibling", "child", "grandparent", "grandchild", "relative", "possible relative"}
    out = [p for p in people if not p.get("under_18") and (p.get("post_accounts") or (uncommon_first(p["name"]) and len(p["name"].split()) >= 2))
           and (any(r in (p.get("relation") or "") for r in fam) or p.get("source") == "typed")]  # their own posts named the account
    return sorted(out, key=lambda p: (not p.get("city") and not p.get("accounts"), p["name"]))


def _keep(case, f) -> None:
    """search.keep_finding: a re-run adds its clues to the finding already there, not one more row."""
    from .search import keep_finding
    keep_finding(case, f)


def tie(for_: bool, strong: bool, text: str, to: str, url: str, weight: float, kind: str = "circle", date: str | None = None) -> dict:
    """One clue in the search session's ties contract ({kind, for, strong, text, to, url}), carrying as well the keys
    match.clues scores ({type, weight, url, quote}). `for_` is whether this is evidence the account IS the subject; `strong` marks a hard definite; `text` is her plain words ("Friends include Maria
    Lopez and Luis Lopez, their mother and brother"); `to` is the account the tie scores, `url` the evidence."""
    # search's tiers read strength from the weight alone: 3 bits or more is strong, below is weak (search session)
    weight = max(weight, STRONG_BITS) if strong else min(weight, STRONG_BITS - 0.1)
    return {"kind": kind, "for": for_, "strong": strong, "text": text, "to": to, "url": url,
            "type": kind, "weight": weight if for_ else -weight, "quote": text} | ({"date": date[:10]} if date else {})


def relatives_in_contacts(contacts: list[dict], relatives: list[dict]) -> list[dict]:
    """Case relatives whose name appears in an account's own friends/followers — the investigator's "hard definite". Returns the
    matched relatives (name + relation), each once."""
    out = {}
    for c in contacts:
        who = c.get("name") or ""
        for rel in relatives:
            if who and len(rel["name"].split()) >= 2 and match.name_similarity(who, rel["name"]) >= 90:
                out.setdefault(rel["name"], {"name": rel["name"], "relation": rel.get("relation") or "relative"})
    return list(out.values())


def _and_list(people: list[dict]) -> str:
    """'Maria Lopez and Luis Lopez, their mother and brother'."""
    names = [p["name"] for p in people]
    rels = [p["relation"] for p in people]
    join = lambda xs: xs[0] if len(xs) == 1 else " and ".join([", ".join(xs[:-1]), xs[-1]] if len(xs) > 2 else xs)
    return f"{join(names)}, their {join(rels)}"


def claimant_in_contacts(contacts: list[dict], subject: str, subject_handles: set[str]) -> dict | None:
    """The claimant in a relative's friends/followers list, if he's there: the matching contact plus how we know
    ('is in', 'follows and is followed back'). `contacts`: [{handle, name, url, follows_back?}]. Match on a known
    handle, else the full name."""
    for c in contacts:
        handle = (c.get("handle") or _handle(c.get("url") or "")).lower()
        named = subject and c.get("name") and match.name_similarity(c["name"], subject) >= 90
        if handle in subject_handles or named:
            # Facebook friendship is always both ways, so a Facebook friends list counts as followed back
            mutual = bool(c.get("follows_back")) or "facebook.com" in (c.get("url") or "")
            how = "follows the relative and is followed back" if mutual else "is in the relative's list"
            if "facebook.com" in (c.get("url") or ""):
                how = "is in the relative's Facebook friends list"
            return {"contact": c, "how": how, "handle": handle, "named": bool(named), "mutual": mutual}
    return None


FB_RELATIVE_ACCOUNTS = 2  # a relative's Facebook accounts read for commenters (find_people keeps up to 5 per name)


async def _commenters(rel: dict, subject: str, subject_handles: set[str], leads: list[dict], emit) -> list[dict]:
    """the investigator's likers step without a sign-in: Facebook shows who comments on a public post logged out, not who likes it.
    The claimant commenting on a relative's posts is a tie (not strong: the relative's account is found by name and town);
    anyone else who comments often or has an uncommon name becomes a lead (`leads`, in place)."""
    out = []
    for acc in [a for a in rel.get("accounts", []) if "facebook.com" in a][:FB_RELATIVE_ACCOUNTS]:
        try:
            items = await _fb_posts(acc, emit, 12)
        except Exception as e:  # noqa: BLE001  walled or changed: this account only
            emit({"type": "log", "message": f"family search: {rel['name']}'s Facebook posts not read ({type(e).__name__})"})
            continue
        said = Counter()
        names, urls = {}, {}
        for it in items:
            for c in it.get("comments_by") or []:
                key = c["ownerUsername"] or c["name"].lower()
                said[key] += 1
                names[key] = c["name"]
                urls.setdefault(key, (it.get("url"), it.get("posted_at"), c.get("text") or ""))
        theirs = {k for k in said if k in subject_handles or names[k] and match.name_similarity(names[k], subject) >= 90}
        for key, n in said.items():
            name, (post, when, text) = names[key], urls[key]
            if key in theirs:
                day = f", posted {when[:10]}," if when else ""
                out.append(tie(True, False, f"{name or '@' + key} commented on {n} of {rel['name']}'s ({match.relation_said(rel)}) Facebook "
                                            f"posts; one{day} reads '{text[:80]}'", f"https://www.facebook.com/{key}" if key and " " not in key
                               else acc, post or acc, strength("circle", 0.6), date=when))
        for lead in liker_leads([{"handle": k, "name": names[k], "count": n} for k, n in said.items() if k not in theirs],
                                subject, subject_handles):
            leads.append({"name": lead["name"], "handle": lead["handle"], "site": "Facebook", "url": f"https://www.facebook.com/{lead['handle']}"
                          if lead["handle"] else acc, "via": rel["name"], "why": lead["why"].replace("likes", "comments"),
                          "follows_relative": None, "follows_claimant": None})
    return out


def liker_leads(likers: list[dict], subject: str, subject_handles: set[str], often: int = 3, most: int = 6) -> list[dict]:
    """From the people who like a relative's posts, the leads worth chasing: uncommon names, and whoever
    likes often. `likers`: [{handle, name, count}]. Leaves out the subject's own handles. Rarest / most-frequent
    first."""
    out = []
    for l in likers:
        handle, name = (l.get("handle") or "").lower(), l.get("name") or ""
        if not (handle or name) or handle in subject_handles:
            continue
        frequent, rare = (l.get("count") or 0) >= often, uncommon_first(name or handle)
        if frequent or rare:
            why = ["likes often" if frequent else "", "an uncommon name" if rare and name else ""]
            out.append({"handle": handle, "name": name, "count": l.get("count") or 0,
                        "why": ", ".join(w for w in why if w) or "likes the relative's posts"})
    return sorted(out, key=lambda x: (-x["count"], x["name"]))[:most]


async def search_name(case, name: str, city: str = "") -> list[dict]:
    """A name searched free on Instagram and TikTok in a town (find_people): [{site, url, handle, name}] of close matches.
    The likers route uses it: whether a frequent liker's own account follows the relative or the claimant."""
    return [r for r in await find_people(name, city.split(",")[0].strip(), lambda e: None, SITES[:2])
            if not r["name"] or match.name_similarity(r["name"], name) >= 85]


# --- how common a name is in a town --
COMMON_IN_TOWN = 1.0  # expected people of that name in the town at or above which the pair is common
COMMON_NATIONWIDE = 500  # ...or this many across the US: Instagram and TikTok search aren't narrowed by town


def rarity(name: str, city: str = "") -> dict:
    """How many people share this first + last name, in the town ('Orlando, FL') and across the US, from the offline
    table in hunt/namefreq.py. {first_pct, last_per_100k, town_pop, in_town, nationwide, common, why}: `why` is plain
    words for the run note."""
    from . import namefreq as nf
    words = [w for w in re.sub(r"[^a-z' -]", " ", (name or "").lower()).split() if w]
    first, last = (words[0], words[-1]) if len(words) >= 2 else (words[0] if words else "", "")
    fp = nf.FIRST_PERCENT.get(first, nf.FIRST_DEFAULT)
    lp = nf.SURNAME_PER_100K.get(last, nf.SURNAME_DEFAULT)
    m = re.match(r"\s*([^,]+?)\s*,\s*([A-Za-z]{2})\b", city or "")
    town = f"{m[1].strip().lower()}, {m[2].upper()}" if m else ""
    pop = nf.CITY_POP.get(town, nf.CITY_DEFAULT) if town else 0
    share = fp / 100 * lp / 100_000
    in_town, nationwide = pop * share, round(nf.US_POP * share)
    common = in_town >= COMMON_IN_TOWN or nationwide >= COMMON_NATIONWIDE
    where = f" in {m[1].strip()}" if m else ""
    why = (f"'{name}' is a common name: about {nationwide:,} people in the US share it"
           + (f", about {in_town:.0f} of them{where}" if m and in_town >= 0.5 else "") if common else
           f"'{name}' is uncommon: about {max(nationwide, 1):,} in the US" + (f", likely the only one{where}" if m else ""))
    return {"first_pct": fp, "last_per_100k": lp, "town_pop": pop, "in_town": round(in_town, 3), "nationwide": nationwide,
            "common": common, "why": why}



async def free_people(name: str, town: str, emit) -> list[dict]:
    """Free route: the collect session's people search in Hunt's own browser (insite.search: Instagram, Facebook and TikTok
    by name + town, at a human pace; a search shows nothing to the person). [{site, url, handle, name, bio}]."""
    try:
        from . import insite
        if os.environ.get("HUNT_OFFLINE") == "1" and not getattr(insite.search, "fake", False):
            return []  # offline checks: no browser
        found, _, said = await insite.search(Seed("name", name), [Seed("location", town)] if town else [], emit)
    except Exception as e:  # noqa: BLE001  not merged, or no browser on this machine
        emit({"type": "log", "message": f"circle: free people search for {name} not run ({type(e).__name__})"})
        return []
    emit({"type": "log", "message": f"circle: {said}"})
    return [{"site": f.site, "url": f.url, "handle": _handle(f.url), "name": f.attrs.get("fullname") or "",
             "bio": f.attrs.get("bio") or ""} for f in found if f.url]


# --- name-only discovery: the subject's own name in the towns from the file ---------------------------------------------
# the investigator often starts with a name, a date of birth and an address, no username. Each name she gave (aliases, maiden name)
# is searched on Facebook in each city from the file (and on Instagram when the fan-out found little there); what comes
# back is a normal candidate, scored by match.py like any other. Then the top name matches' bios are read for the
# accounts they name (cross_links): one person's accounts pointing at each other is what lifts them out of the namesakes.
NAME_FILE = "name_search.json"
NAME_PLACES = 4  # cities searched (address seeds first, then the subject file's addresses)


def name_places(case) -> list[tuple[str, str]]:
    """(city, state code) pairs from the case's address/location seeds and the subject file's addresses, in order."""
    from . import search
    from .recordsmap import _STATE_NAME
    codes = set(_STATE_NAME.values())
    texts = [s.value for s in case.seeds() if s.kind in ("address", "location")]
    texts += [a.get("address") if isinstance(a, dict) else str(a) for a in search._subject_file(case).get("addresses") or []]
    out = {}
    for t in texts:
        if m := re.search(r"([A-Za-z][A-Za-z .'-]+?),\s*([A-Z]{2})\b", str(t or "")):
            city = m[1].strip()  # shortcut: "12 Oak St Orlando, FL" (no comma after the street) gives a wrong town
            if m[2] in codes and city:
                out.setdefault((city.title(), m[2]), None)
    return list(out)[:NAME_PLACES]


def wrong_year(text: str, years: list[int]) -> bool:
    """A birth year written in a handle or name ('asmith1975') that is not the subject's (±1) rules the account out.
    shortcut: only 4-digit years from 1940 on; 2-digit years and 'class of' lines are left to match.py and the investigator."""
    if not years:
        return False
    found = [int(y) for y in re.findall(r"(?<!\d)(19[4-9]\d|20[01]\d)(?!\d)", text or "")]
    return bool(found) and not any(abs(y - b) <= 1 for y in found for b in years)


LINK_BITS = 2.5  # a pair of accounts naming each other, one with the name and one with a place from the file: a strong
# link (search counts 2 bits and up as one), short of a hard definite (3)
CROSS_READ = {"instagram": 10, "tiktok": 10}  # top name matches whose bios are read for the accounts they name (free reads)


def place_words(case) -> list[str]:
    """The towns and full state names from the file, as words to find in a bio ('Orlando', 'Florida')."""
    from .recordsmap import _STATE_NAME
    full = {v: k.title() for k, v in _STATE_NAME.items()}
    return list(dict.fromkeys(w for c, st in name_places(case) for w in (c, full.get(st, "")) if w))


def says(text: str, words: list[str]) -> str | None:
    return next((w for w in words if re.search(rf"\b{re.escape(w)}\b", text or "", re.I)), None)


async def cross_links(case, emit=lambda e: None, read=None) -> list[dict]:
    """Name-only: the top Instagram and TikTok name matches' bios are read (free), and each account a bio names on another
    platform is read too. When one of the pair shows the subject's name and either shows a town or state from the file,
    both get a `link` clue naming the other: one person's two accounts pointing at each other. Returns the pairs."""
    from . import followup, pivot, search
    if read is None and os.environ.get("HUNT_OFFLINE") == "1":
        return []  # offline checks: no live profile reads
    read = read or followup._insite
    names = [s.value for s in case.seeds() if s.kind == "name"]
    words = place_words(case)
    if not names or not words:
        return []
    named = lambda a: any(match.name_similarity(str(a.get("fullname") or a.get("name") or ""), n) >= 85 for n in names)
    rep = search.build(case)
    have = {match.norm_url(c["url"]): c for c in rep["candidates"]}
    picks = []
    for key, n in CROSS_READ.items():
        picks += [c for c in rep["candidates"] if search.platform_of(c["url"]) == key and c.get("decision") != "not him"
                  and not c["attrs"].get("private")][:n]
    pairs, cache = [], {}

    async def attrs_of(url, known=None):
        if url not in cache:
            cache[url] = known if known and known.get("bio") else (await read(url) or known or {})
        return cache[url]
    for c in picks:
        a = await attrs_of(c["url"], c["attrs"])
        for f in pivot.facts(a, c["url"]):
            if f["kind"] != "username" or f["rank"] > 1 or (p := f.get("platform")) not in followup.MAIN:
                continue
            url = followup.MAIN[p].format(f["value"])
            if match.norm_url(url) == match.norm_url(c["url"]):
                continue
            b = await attrs_of(url, (have.get(match.norm_url(url)) or {}).get("attrs"))
            if not b:
                continue
            place = says(a.get("bio"), words) or says(b.get("bio"), words)
            if not ((named(a) or named(b)) and place):
                continue
            who = next(x for x in (("A", a), ("B", b)) if named(x[1]))
            pairs.append({"from": c["url"], "to": url, "site": followup.SITE[p], "place": place, "name_on": who[0]})
            nm = str(who[1].get("fullname") or who[1].get("name"))
            sa, sb = c["site"], followup.SITE[p]
            clue_a = {"type": "link", "weight": LINK_BITS, "url": c["url"],
                      "quote": f"Its bio names the {sb} account {f['value']}" + (f", whose bio says {place}" if says(b.get("bio"), words) else "")
                      + (f"; {sb} shows the name {nm}" if who[0] == "B" else "")}
            clue_b = {"type": "link", "weight": LINK_BITS, "url": c["url"],
                      "quote": f"The {sa} account {_handle(c['url'])}" + (f", which shows the name {nm}," if who[0] == "A" else "")
                      + " names it in its bio"}
            here = lambda x, u: [{"type": "place", "url": u, "quote": f"Its bio says {w}"}] if (w := says(x.get("bio"), words)) else []
            _keep(case, Finding("circle_link", Seed("name", names[0]), c["site"], c["url"],
                                     {**_bio_attrs(a), "clues": [clue_a, *here(a, c["url"])]}))
            _keep(case, Finding("circle_link", Seed("name", names[0]), followup.SITE[p], url,
                                     {**_bio_attrs(b), "username": f["value"], "named_by": c["url"], "clues": [clue_b, *here(b, url)]}))
    if pairs:
        case.db.commit()
        emit({"type": "log", "message": f"{len(pairs)} pair{'s' * (len(pairs) != 1)} of accounts name each other, one with "
                                        f"the name and one with a place from the file"})
    return pairs


def _bio_attrs(a: dict) -> dict:
    return {k: a[k] for k in ("fullname", "bio", "links", "website", "image", "private", "followers") if a.get(k) is not None}


async def name_search(case, emit=lambda e: None, read=None, reads=None) -> dict:
    """search.run's hook when no username is known. the investigator's way: a name + town is searched broadly only when the pair is
    uncommon (rarity()); a common one skips the broad runs and, when the file lists relatives, goes through them instead
    (family_search: relatives with uncommon first names in their own towns, the claimant in their friends lists, then
    likers). Either way the top name matches' bios are paired (cross_links, free). A search already run for the same
    names and towns isn't paid for again. Returns {added, cost_usd, rarity, broad, pairs, family?}; saved to name_search.json."""
    from . import search
    names = list(dict.fromkeys(s.value for s in case.seeds() if s.kind == "name"))
    if not names:
        return {"added": 0, "cost_usd": 0.0, "queries": []}
    places = name_places(case)
    town = f"{places[0][0]}, {places[0][1]}" if places else ""
    rar = {n: rarity(n, town) for n in names}
    broad = [n for n in names if not rar[n]["common"]]  # aliases too: a rare maiden name is searched even if the main one is common
    for n in names:
        emit({"type": "log", "message": f"Name search: {rar[n]['why']}; "
                                        + ("searching it in the file's towns" if n in broad else "skipping the broad name search")})
    key = json.dumps([broad, places])
    try:
        prev = json.loads((case.dir / NAME_FILE).read_text())
    except (OSError, ValueError):
        prev = {}
    again = prev.get("key") == key  # same names and towns as last time: its candidates are in the case already
    if again and broad:
        emit({"type": "log", "message": f"Name search: already run on {prev.get('ran_at', '')[:10]} for the same names and towns; not run again"})
    have = {match.norm_url(c["url"]) for c in search.build(case)["candidates"]}
    rows = []
    if broad and not again:  # free: the web first, Facebook's own search, the signed-in search last (find_people)
        years, words = search.birth_years(case.seeds()), place_words(case)
        for n in broad:
            for c, st in places[:2] or [("", "")]:
                for r in await find_people(n, c, emit):
                    if (not r["name"] or match.name_similarity(r["name"], n) >= 85) and not wrong_year(f"{r['handle']} {r['name']}", years):
                        rows.append({**r, "query": f"{n} {c}".strip(), "place_query": bool(c), "says_place": says(r["bio"], words)})
        rows.sort(key=lambda r: not r["says_place"])
        rows, ruled = judge_hits(case, rows)
        if ruled:
            emit({"type": "log", "message": f"Name search: {len(ruled)} namesake{'s' * (len(ruled) != 1)} ruled out by the file "
                                            f"({'; '.join(r['judged']['rule_outs'][0]['text'] for r in ruled[:3])})"})
    added = 0
    for r in rows:
        if match.norm_url(r["url"]) in have:
            continue
        have.add(match.norm_url(r["url"]))
        clues = []
        if r["place_query"]:
            clues.append({"type": "site_search", "url": r["url"], "quote": f"Found by {r['how']}"})
        attrs = {"username": r["handle"], "fullname": r["name"], "clues": clues + judged_clues(r)}
        if r["bio"]:
            attrs["snippet" if r.get("web") else "bio"] = r["bio"]  # a search engine's snippet isn't their bio
        case.add_finding(Finding("name_search", Seed("name", names[0]), r["site"], r["url"], attrs))
        added += 1
    case.db.commit()
    starts = await free_starts(case, emit, names, places)  # free: web results and handle forms read from the sites themselves
    pairs = await cross_links(case, emit, read)
    out = {"ran_at": prev.get("ran_at") if again else datetime.now().isoformat(timespec="seconds"), "key": key, "free_starts": starts,
           "rarity": {n: rar[n]["why"] for n in names}, "broad": broad, "added": added, "pairs": pairs,
           "searched": [f"{n} in {c}" if c else n for n in broad for c, _ in places[:2] or [("", "")]]}
    relatives = getattr(search, "ranked_relatives", None)
    if not broad and not any(s.kind == "username" for s in case.seeds()) and relatives and relatives(case):
        emit({"type": "log", "message": "Name search: a common name, so going through the relatives in the file instead"})
        fam = await family_search(case, reads if reads is not None else _collect_reads(case), emit)
        out["family"] = {"relatives": len(fam["relatives"]), "ties": len(fam["ties"]), "leads": len(fam["leads"])}
    (case.dir / NAME_FILE).write_text(json.dumps(out, indent=1))
    emit({"type": "log", "message": f"Name search added {added} possible account{'s' * (added != 1)}"})
    return out


async def free_starts(case, emit, names: list[str], places: list[tuple[str, str]]) -> dict:
    """Candidates for any name, common or not, free: the handle forms made from the name ("dorianvell_media") read from
    Instagram's own pages (followup.try_variants, once per case). {forms}: how many it added."""
    from . import followup, search
    out = {"forms": 0}
    try:
        out["forms"] = len(await followup.try_variants(case, search.build(case), emit))
    except Exception as e:  # noqa: BLE001
        emit({"type": "log", "message": f"name search: handle forms not tried ({type(e).__name__})"})
    return out


def judge_hits(case, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """the investigator's rules on each hit before it reaches her (detective.judge against the file: a birthday, a relative, a past
    employer or an email front as the handle is a tie; a middle name, birthday, stated age or state that isn't theirs
    rules it out). (kept: ties first, each with `judged`; ruled_out). A namesake the file rules out never becomes a
    candidate, so it can't rank above a weak real match."""
    from . import detective
    s = detective.case_subject(case)
    kept, out = [], []
    for r in rows:
        acct = {"url": r["url"], "name": r.get("name") or "", "handle": r.get("handle") or "", "bio": r.get("bio") or "",
                "location": "", "birthday": None, "private": False, "friends": [], "posts": []}
        got = detective.judge(s, acct)
        (out if got["verdict"] == "not same" else kept).append({**r, "judged": got})
    kept.sort(key=lambda r: r["judged"]["verdict"] != "same")
    return kept, out


def judged_clues(r: dict) -> list[dict]:
    """judge()'s ties on a kept hit as clues the score weighs (described as found, never concluded)."""
    w = {"birthday": match.bits(0.95, 0.003), "relative": match.bits(0.9, 0.01), "employer": match.bits(0.9, 0.01),
         "email": match.bits(0.9, 0.005)}
    return [{"type": t["kind"] if t["kind"] in ("relative", "employer") else "named_by" if t["kind"] == "email" else "birthday",
             "weight": w.get(t["kind"], 1.0), "url": r["url"], "quote": t["text"]} for t in (r.get("judged") or {}).get("ties", [])]


def _collect_reads(case):
    """The collect session's signed-in reader for friends/followers/likers (collect.circle_reads), or None."""
    try:
        from .collect import circle_reads
    except ImportError:
        return None
    return circle_reads(case)


async def family_search(case, reads=None, emit=lambda e: None) -> dict:
    """the investigator's family search end to end. `reads` (from the collect session's signed-in browser, or None) gives:
        await reads.followers(account_url)        -> [{handle, name, url, follows_back?}]
        await reads.likers(account_url, limit)    -> [{handle, name, count}] across the account's recent posts
        await reads.follows(account_url, target_url) -> bool | None   (does account follow target?)
    Without it, relatives are ranked and their accounts searched, and the signed-in steps are skipped with a note.
    Returns {relatives:[...], ties:[tie...], leads:[...]}. Every tie is also added to the case as a clue."""
    from .search import build, in_person
    report = build(case)
    subject = _subject_name(case)
    mine = [c for c in report["candidates"] if in_person(c)]
    subject_urls = [c["url"] for c in mine]
    subject_handles = {_handle(u) for u in subject_urls} | {s.value.lstrip("@").lower() for s in case.seeds() if s.kind == "username"}
    people = await household(case, emit, spend=False)
    relatives = pick_relatives(people)
    from . import search as _search
    ranked = getattr(_search, "ranked_relatives", None)  # the TLO file's relatives in the investigator's order (search session)
    if ranked:
        tlo = [{"name": r["name"], "relation": r.get("relation") or "relative", "source": "TLO subject file", "source_url": None,
                "quote": r.get("why") or "", "minor": False, "handles": [],
                "city": ", ".join(x for x in (r.get("city"), r.get("state")) if x) or None} for r in ranked(case) or [] if r.get("name")]
        known_names = {re.sub(r"[^a-z]", "", t["name"].lower()) for t in tlo}
        relatives = merge(tlo)[:TLO_MOST] + [r for r in relatives if re.sub(r"[^a-z]", "", r["name"].lower()) not in known_names]
    await accounts(case, relatives, emit)  # paid when Apify may run, else Hunt's own browser
    ties, leads = [], []
    for rel in relatives:
        if reads is None:  # logged out: who comments on the relative's Facebook posts stands in for who likes them
            ties += await _commenters(rel, subject, subject_handles, leads, emit)
        for acc in rel.get("accounts", []):
            if reads is None:
                continue
            contacts = await reads.followers(acc)
            found = claimant_in_contacts(contacts, subject, subject_handles)
            if found:
                c = found["contact"]
                priv = " (the possible account is private)" if c.get("private") else ""
                ties.append(tie(True, found.get("named") or found["mutual"],
                                f"{rel['name']} ({match.relation_said(rel)}) — the claimant {found['how']}{priv}",
                                c.get("url") or acc, acc, strength("circle", 0.9 if found["mutual"] else 0.7)))
                continue  # he's in this relative's list; no need to mine its likers
            for lead in liker_leads(await reads.likers(acc, 60), subject, subject_handles):
                for hit in await search_name(case, lead["name"] or lead["handle"], rel.get("city") or ""):
                    follows_rel = await reads.follows(hit["url"], acc)
                    follows_subj = False
                    for u in subject_urls:
                        if await reads.follows(hit["url"], u):
                            follows_subj = True
                            break
                    if follows_rel or follows_subj:
                        who = "the claimant" if follows_subj else rel["name"]
                        ties.append(tie(True, follows_subj,
                                        f"Likes {rel['name']}'s posts ({lead['why']}) and follows {who}",
                                        hit["url"], acc if follows_rel else subject_urls[0],
                                        strength("circle", 0.85 if follows_subj else 0.5)))
                    leads.append({"name": lead["name"], "handle": hit["handle"], "site": hit["site"], "url": hit["url"],
                                  "via": rel["name"], "follows_relative": bool(follows_rel), "follows_claimant": bool(follows_subj)})
    # The other direction, the investigator's "hard definite": an unsure candidate whose OWN followers include the case's
    # relatives. More relatives named, stronger the tie.
    if reads is not None:
        from .search import LIKELY
        unsure = [c for c in report["candidates"] if "instagram.com/" in c["url"] and c.get("decision") != "not him"
                  and 0.1 <= c.get("probability", 0) < LIKELY][:UNSURE_MOST]
        for c in unsure:
            named = relatives_in_contacts(await reads.followers(c["url"]), people)
            if status := getattr(reads, "status", {}).get(c["url"]):  # listed / private / not listed, kept on the account
                _keep(case, Finding("circle", Seed(c["seed"]["kind"], c["seed"]["value"]), c["site"], c["url"],
                                         {"friends_status": status}))
            if named:
                ties.append(tie(True, len(named) >= 2, f"Friends include {_and_list(named)}", c["url"], c["url"],
                                strength("circle", min(1.0, 0.45 * len(named)))))
    have = {match.norm_url(r["url"]) for r in case.rows("select url from findings where url is not null")}
    for t in ties:
        clue = {k: t[k] for k in ("type", "weight", "url", "quote", "kind", "for", "strong", "to", "text")}
        if match.norm_url(t["to"]) in have:
            from .detective import add_clue
            add_clue(case, t["to"], clue)
        else:
            case.add_finding(Finding("circle", Seed("name", subject), _handle(t["to"]) and "Instagram" or "web", t["to"],
                                     {"username": _handle(t["to"]), "clues": [clue]}))
    case.db.commit()
    if reads is None:
        emit({"type": "log", "message": f"family search: ranked {len(relatives)} relatives and searched their accounts; "
                                        "friends, followers and likes need the signed-in browser (not wired here yet)"})
    else:
        emit({"type": "log", "message": f"family search: {len(relatives)} relatives, {len(ties)} ties to the claimant, "
                                        f"{len(leads)} leads from post likes"})
        for note in getattr(reads, "notes", []):  # why a platform or a private list gave nothing
            emit({"type": "log", "message": f"family search: {note}"})
    case.audit("family search", {"relatives": len(relatives), "ties": len(ties), "leads": len(leads), "signed_in": reads is not None})
    out = {"relatives": [{"name": r["name"], "relation": r["relation"], "city": r.get("city"), "accounts": r.get("accounts", [])}
                         for r in relatives], "ties": ties, "leads": leads}
    # into circle.json too: the People card re-reads GET /circle after this job, which showed nothing new before
    saved, seen = load(case), set()
    people = [p for p in saved.get("people", []) + [{"name": r["name"], "relation": r["relation"] or "possible relative",
                                                     "source_url": r.get("source_url"), "quote": r.get("quote") or "",
                                                     "accounts": r.get("accounts", []), "minor": r.get("minor", False),
                                                     "source": r.get("source") or ""} for r in relatives]
              if not (k := re.sub(r"[^a-z]", "", p["name"].lower())) in seen and not seen.add(k)]
    _save(case, saved | {"people": people_view(people), "family_ties": ties, "family_leads": leads})
    return out


# --- plain words for the screen ----------------------------------------------------------------------------------

ORDER = ("spouse", "partner", "parent", "sibling", "child", "housemate", "household", "co-owner", "possible relative")
LABEL = {"spouse": "Spouse", "partner": "Partner", "parent": "Parent", "sibling": "Brother or sister", "child": "Grown child",
         "housemate": "Lives with them", "household": "Lives with them", "co-owner": "Owns the home with them",
         "possible relative": "Possible relative"}


def plain(p: dict) -> dict:
    """One person as the screen shows them: who they are to the subject, and one sentence on how we know."""
    src, quote, rel = str(p.get("source") or ""), (p.get("quote") or "").strip(), p["relation"]
    if src == "typed":
        how = "You told us."
    elif "tax roll" in src:
        how = "The county tax roll lists them as an owner of the subject's home."
    elif "obituary" in src.lower():
        how = f"An obituary names them both: “{quote[:120]}”"
    elif "household" in src or "same address" in src:
        how = "A public record puts them at the subject's address."
    elif quote:
        how = f"A post or profile in the case says: “{quote[:120]}”"
    else:
        how = "Found in the subject's records."
    label = "Child" if rel == "child" and p.get("minor") else LABEL.get(rel) or (rel[:1].upper() + rel[1:] if rel else "Knows them")
    accounts = len(p.get("accounts") or [])
    return {"name": p["name"], "label": label, "how": how, "minor": p.get("minor", False),
            "found": "Under 18: not searched" if p.get("under_18") else
            f"{accounts} account{'s' * (accounts != 1)} found" if accounts else "No accounts found yet"}


def people_view(people: list[dict]) -> list[dict]:
    rank = lambda p: next((i for i, r in enumerate(ORDER) if p["relation"].startswith(r)), len(ORDER))
    return [p | plain(p) for p in sorted(people, key=lambda p: (rank(p), p.get("source") != "typed", p["name"]))]


# --- the job --------------------------------------------------------------------------------------------------------

async def run(case, emit, spend: bool = True) -> dict:
    """The whole circle, saved to circle.json and returned in the API's shape."""
    from . import posts as posts_mod, search
    from .search import in_person
    import asyncio
    report = search.build(case)
    mine = [c for c in report["candidates"] if in_person(c)]
    subject_handles = {_handle(c["url"]) for c in mine} | {s.value.lstrip("@").lower() for s in case.seeds() if s.kind == "username"}
    mine_urls = {match.norm_url(c["url"]) for c in mine}
    subject_posts = [p for p in posts_mod.list_posts(case) if match.norm_url(p.get("account_url") or "") in mine_urls]

    async def part(what, work, empty):  # each part at once, each capped: a slow site never holds the others
        try:
            return await asyncio.wait_for(work, PART_S)
        except Exception as e:  # noqa: BLE001  a site down or slow never stops the circle
            emit({"type": "log", "message": f"circle: {what} stopped ({type(e).__name__})"})
            return empty

    kept = {"people": []}  # what the household step found, kept if a later step runs out of time (live 12-05: 3 people
    # found, then the 45 s cap on the whole part threw them away and the card showed none)

    async def family():
        emit({"type": "stage", "stage": "circle: household"})
        people = kept["people"] = await household(case, emit, spend)
        if spend:
            emit({"type": "stage", "stage": "circle: their accounts"})
            await accounts(case, people, emit)
            emit({"type": "stage", "stage": "circle: reading their posts"})
            return people, await read(case, people, emit)
        return people, []

    async def none():
        return []
    fam, around_found, side = await asyncio.gather(
        part("the household", family(), None),
        part("the people around their accounts", around(case, emit, _subject_name(case), [c["url"] for c in mine], subject_handles,
                                                       saved=subject_posts) if spend and mine else none(), []),
        part("the side-job search", side_jobs(case, report["candidates"], emit) if spend else none(), []))
    # timed out: the people found so far (with any accounts found for them), no posts read
    people, rows = fam if fam is not None else (kept["people"], [])
    relative_handles = {_handle(u) for p in people for u in p.get("accounts") or []}
    result = analyse(rows, _subject_name(case), subject_handles, relative_handles)
    added = store(case, result, report["candidates"])
    out = {"people": people_view([{k: p.get(k, [] if k == "accounts" else None) for k in
                                   ("name", "relation", "source_url", "quote", "accounts", "minor", "source")} for p in people]),
           "by_others": result["by_others"], "showing_up": result["showing_up"],
           "home_area": home_area(rows, subject_posts), "routine": routine(subject_posts),
           "days": days(rows, result["by_others"], subject_posts), "side_jobs": side, "around": around_found,
           "added_candidates": added, "ran_at": datetime.now().isoformat(timespec="seconds")}
    _save(case, out)
    case.audit("circle", {"people": len(people), "by_others": len(result["by_others"]),
                          "showing_up": len(result["showing_up"]), "candidates_added": added, "side_jobs": len(side)})
    emit({"type": "log", "message": f"circle: {len(people)} people, {len(result['by_others'])} posts by others showing the "
                                    f"subject, {len(result['showing_up'])} handles keep showing up, {added} new candidates"})
    return out


# --- clue strength -------------------------------------------------------------------------------------------------
# match.score reads attrs["clues"] itself (match.clues): a clue's `weight` is its evidence in bits (log2 m/u), as match.py's.

CLUE_BITS = match.CLUE_BITS  # one table, in match (investigator audit, 2026-12-05)


def strength(kind: str, frac: float = 1.0) -> float:
    """A clue's weight in bits: its type's evidence, scaled by how much of it this case shows (0-1)."""
    return round(CLUE_BITS[kind] * max(0.0, min(1.0, frac)), 2)


async def after_search(case, emit) -> dict | None:
    """search.run's hook: run the circle when she typed people they know or an account is confirmed, else nothing."""
    from . import search
    from .search import in_person
    if typed(case).strip() or any(in_person(c) for c in search.build(case)["candidates"]):
        return await run(case, emit)
    return None
