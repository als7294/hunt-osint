"""A possible home address from what Hunt already has connected, no new sources
to figure out address other ways from the tons of sources we have connected"). Four routes, each a list of
{address, route, url, quote}:

    records        the loaded record tables (licences, the voter rolls): rows whose name, age and place fit (lockin.score)
    business       the business filings for the subject's name (officers, agents, owners: businesses + registries), tied
                   to her accounts when an account's bio names the business; and the street a site linked from an
                   account's bio lists
    people_search  the free people-search pages in the Hunt browser (peoplesearch): the listing whose name and age fit,
                   its current and past addresses and its relatives; a walled site is skipped quietly
    property       the property rolls (parcels) for the subject's name and the relatives' names: the owners' addresses

An address two independent sources agree on (two people-search sites, or two routes; same house number and street word,
same state: lockin.street) is the possible address.
find(case) saves it in meta possible_address with every source, adds it as an address seed (so lock-in and the voter
lookup use it) and returns the run: per route ran, seconds, addresses, note. clue(case) is the clue for rank.
"""

import asyncio
import json
import re
import time
from datetime import date

import httpx

from .. import exits
from ..seed import Seed
from . import lockin

KEY = "possible_address"
HITS = "address_hits"  # every address hit the case holds, from runs and from pages she opened
ROUTES = ("records", "business", "people_search", "property")
RELATIVES = 6  # relatives' names searched in the property rolls
SITES = 3  # sites linked from the accounts' bios read for a street
SUFFIX = re.compile(r"\b(LLC|L L C|INC|CORP|CORPORATION|CO|COMPANY|LTD|LP|LLP|PLLC|PA|THE)\b")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _state(text: str) -> str:
    m = re.findall(r"\b([A-Z]{2})\b(?:\s+\d{5})?", str(text or "").upper())
    return m[-1] if m else ""


def key(address: str, where: str = "") -> str | None:
    """'4410 E Example St, Tulsa, OK 74135' → '4410 EXAMPLE OK': what two routes must share to agree."""
    s = lockin.street(address)
    return s and f"{s} {_state(address) or _state(where)}".strip()


def _line(attrs: dict) -> str:
    """A record's street as one line, its town added when the street line lacks one."""
    a = str(attrs.get("address") or "").strip()
    loc = str(attrs.get("location") or "").strip()
    return a if not loc or loc.split(",")[0].upper() in a.upper() else f"{a}, {loc}"


def _hit(route: str, address: str, url: str, quote: str, where: str = "") -> dict | None:
    k = key(address, where)
    return k and {"address": address, "key": k, "route": route, "url": url, "quote": quote[:300]}


def _fits(subject: dict, attrs: dict, need: int = 2) -> bool:
    """The name fits and the record agrees on more than the name (need points: age 2, town or county 2, DOB 5): on a
    common name the name alone is every namesake in the state."""
    return lockin.score(subject, attrs)[0] >= need


def _in_counties(subject: dict, attrs: dict) -> bool:
    """A record in one of the case's own counties (its towns, its hometown): where a relative's parcel can matter."""
    return bool((c := lockin._county_of(attrs)) and c in lockin._counties(subject.get("places") or []))


# --- records: the loaded tables, read locally -------------------------------------------------------------------------

async def records(case, subject: dict) -> tuple[list[dict], str]:
    from ..sources import licences, voter
    seeds = case.seeds()
    name = next((s for s in seeds if s.kind == "name"), None)
    narrowing = [s for s in seeds if s.kind in voter.NARROWS] + [Seed("location", h) for h in lockin.hometowns(case)]  # the
    # voter roll in the hometown's county too: an old registration, a parent's house
    found = []
    for src, call in (("licences", licences.search(name)), ("voter", voter.search(name, narrowing))):
        try:
            got = (await call)[0]
        except Exception:  # noqa: BLE001  one table failing leaves the others
            continue
        found += got
    have = case.rows("select url, attrs, site from findings where attrs like '%address%'")  # what the case already holds
    rows = [(f.url, f.attrs, f.site) for f in found] + [(r["url"], json.loads(r["attrs"] or "{}"), r["site"]) for r in have]
    out = [h for url, a, site in rows if a.get("address") and _fits(subject, a)
           and (h := _hit("records", _line(a), url, f"{site} lists {a.get('fullname')} at {_line(a)}"))]
    return out, f"{len(found)} record rows for the name, {len(out)} addresses that fit"


# --- business: officer filings and the accounts' own links ------------------------------------------------------------

def _plain(text) -> str:
    return re.sub(r"[^A-Z0-9]", "", SUFFIX.sub("", str(text or "").upper()))


def _accounts(case) -> list[dict]:
    """The accounts she marked "him": their attrs (bio, links, handle)."""
    decided = case.decisions()
    out = []
    for r in case.rows("select url, attrs from findings"):
        if lockin.decision(case, r["url"], decided) == "him":
            out.append({"url": r["url"], **json.loads(r["attrs"] or "{}")})
    return out


async def _fill(accounts: list[dict]) -> None:
    """An account without a bio in the case gets one read (insite.profile, through the exits, logged out)."""
    for a in accounts:
        if not a.get("bio"):
            try:
                from .. import insite
                p = await insite.profile(a["url"]) or {}
            except Exception:  # noqa: BLE001  no bio: that account names no business
                p = {}
            if not p.get("read"):
                a.update({k: v for k, v in p.items() if k in ("bio", "links", "bio_sites", "mentions", "fullname")})


async def _page(url: str) -> str:
    async def go(e):
        async with httpx.AsyncClient(proxy=e.proxy, timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as c:
            r = await c.get(url)
        if r.status_code in (401, 403, 429):
            from ..sources._pages import Blocked
            raise Blocked(f"{httpx.URL(url).host} refused ({r.status_code})")
        return r.text
    return await exits.arun(httpx.URL(url).host, go)


def _sites(accounts: list[dict]) -> list[str]:
    urls = []
    for a in accounts:
        for u in [*(a.get("bio_sites") or []), *(a.get("links") or [])]:
            u = u if isinstance(u, str) else (u or {}).get("url", "")
            if u.startswith("http") and not re.search(r"instagram|tiktok|facebook|youtube|twitter|x\.com|linktr", u):
                urls.append(u)
    return list(dict.fromkeys(urls))[:SITES]


async def business(case, subject: dict, accounts: list[dict]) -> tuple[list[dict], str]:
    from ..extract import parse
    from ..sources import businesses, registries
    name = next((s for s in case.seeds() if s.kind == "name"), None)
    bio = _plain(" ".join(" ".join(map(str, [a.get("bio") or "", *(a.get("mentions") or []), a.get("url", "")]))
                          for a in accounts))
    found = []
    for call in (businesses.search(name), registries.search(name)):
        try:
            found += (await call)[0]
        except Exception:  # noqa: BLE001
            continue
    out, tied = [], 0
    for f in found:
        a = f.attrs
        if not (a.get("address") and _fits(subject, a)):
            continue
        biz = _plain(a.get("business"))
        named = bool(biz and len(biz) >= 4 and biz in bio)
        tied += named
        out.append(_hit("business", _line(a), f.url, f"{f.site} lists {a.get('fullname')}, {', '.join(a.get('roles') or [])} of "
                                                     f"{a.get('business')}, at {_line(a)}" + ("; an account's bio names the business" if named else "")))
    read = 0
    for u in _sites(accounts):  # the account's own site: its contact page's street
        try:
            page = parse(await _page(u), u)
        except Exception:  # noqa: BLE001  a site that won't load: the others go on
            continue
        read += 1
        for fct in page["facts"]:
            if fct["kind"] == "address" and isinstance(fct["value"], dict) and not fct["value"].get("past"):
                out.append(_hit("business", fct["value"]["address"], u, f"{u}, linked from the account's bio, lists "
                                                                         f"{fct['value']['address']}"))
    out = [h for h in out if h]
    return out, (f"{len(found)} filings for the name, {len(out)} addresses that fit, {tied} tied to an account's bio; "
                 f"{read} of {len(_sites(accounts))} linked sites read")


# --- people search: the free pages in the Hunt browser ----------------------------------------------------------------

def ld_people(html: str) -> list[dict]:
    """The schema.org Person records a page embeds (ld+json): {name, year_of_birth, current: [street lines], past:
    [street lines], relatives: [names]}. ZabaSearch and other people-search sites publish their listings this way."""
    out = []

    def line(a) -> str | None:
        if not isinstance(a, dict) or not a.get("streetAddress"):
            return None
        tail = " ".join(str(a.get(k) or "") for k in ("addressRegion", "postalCode")).strip()
        return ", ".join(x for x in (str(a["streetAddress"]).strip(), str(a.get("addressLocality") or "").strip(), tail) if x)

    def many(x) -> list:
        return x if isinstance(x, list) else [x] if x else []

    def walk(x, nested=False):
        if isinstance(x, list):
            for v in x:
                walk(v, nested)
            return
        if not isinstance(x, dict):
            return
        if x.get("@type") == "Person" and x.get("name") and not nested:
            born = re.match(r"\s*(\d{4})", str(x.get("birthDate") or ""))
            cur = [y for a in many(x.get("address")) if (y := line(a))]
            past = [y for h in many(x.get("homeLocation")) for a in many(h.get("address") if isinstance(h, dict) else None)
                    if (y := line(a)) and y not in cur]
            out.append({"name": str(x["name"]), "year_of_birth": born[1] if born else None, "current": cur, "past": past,
                        "relatives": [str(r.get("name")) for r in many(x.get("relatedTo")) if isinstance(r, dict) and r.get("name")]})
        for k, v in x.items():
            walk(v, nested or k in ("relatedTo", "knows", "spouse", "parent", "children", "sibling", "colleague"))

    for b in re.findall(r"(?is)<script[^>]*application/ld\+json[^>]*>(.*?)</script>", html):
        try:
            walk(json.loads(b))
        except ValueError:
            continue
    return out


def page_hits(subject: dict, site: str, url: str, html: str) -> tuple[list[dict], list[str]]:
    """One people-search page: (address hits, relatives' names) of the listings whose name, age and place fit, read
    from the page's text (hunt.extract) and from the schema.org records it embeds (ld_people)."""
    from ..extract import parse
    out, relatives = [], []

    def add(who, age, addr, past):
        h = _hit("people_search", addr, url, f"{site} lists {who}" + (f", age {age}," if age else ",")
                 + f" {'formerly ' if past else ''}at {addr}")
        if h:
            out.append({**h, "site": site, "past": past})

    for p in ld_people(html):
        if any(_fits(subject, {"fullname": p["name"], "year_of_birth": p["year_of_birth"], "address": here,
                               "location": ", ".join(here.split(", ")[1:3])}, need=4)  # age and place, both: the place
               for here in (p["current"][:1] + p["past"]) or [""]):  # where they live now, or where they lived (a hometown)
            age = p["year_of_birth"] and str(date.today().year - int(p["year_of_birth"]))
            for a in p["current"]:
                add(p["name"], age, a, False)
            for a in p["past"]:
                add(p["name"], age, a, True)
            relatives += p["relatives"]
    page = parse(html, url)
    people = page.get("people") or []
    for p in people:
        if not _fits(subject, {"fullname": p.get("name"), "age": p.get("age"), "location": p.get("home")}, need=4):
            continue
        idx = set(p.get("f") or []) if len(people) > 1 else set(range(len(page["facts"])))
        for i, fct in enumerate(page["facts"]):
            if i in idx and fct["kind"] == "address" and isinstance(fct["value"], dict):
                add(p.get("name"), p.get("age"), fct["value"]["address"], bool(fct["value"].get("past")))
        relatives += p.get("relative_names") or []
    return out, list(dict.fromkeys(relatives))


async def people_search(case, subject: dict) -> tuple[list[dict], list[str], str]:
    """(addresses, relatives' names, note): every site in the Hunt browser at once, each page through page_hits."""
    from .. import peoplesearch
    links = peoplesearch.links(case)
    pages = await asyncio.gather(*(peoplesearch._read(case, x["site"], x["url"], lambda e: None) for x in links))
    out, relatives, walled = [], [], 0
    for got, link in zip(pages, links):
        if not got.get("html"):
            walled += bool(got.get("walled"))
            continue
        hits, rel = page_hits(subject, got["site"], link["url"], got["html"])
        out, relatives = out + hits, relatives + rel
    return out, list(dict.fromkeys(relatives)), f"{len(pages) - walled} of {len(pages)} sites read ({walled} walled, skipped)"


# --- property: the rolls by the subject's and the relatives' names ----------------------------------------------------

async def property_(case, subject: dict, relatives: list[str]) -> tuple[list[dict], str]:
    from ..sources import _bulk, parcels
    name = next((s.value for s in case.seeds() if s.kind == "name"), "")
    out, rows = [], 0
    for who in [name, *relatives[:RELATIVES]]:
        try:  # the rolls loaded on this machine: local, fast; the open-data portals are other states' cities
            found = (await asyncio.to_thread(_bulk.search, parcels.NAME, Seed("name", who), parcels.TABLES))[0]
        except Exception:  # noqa: BLE001
            continue
        rows += len(found)
        mine = who == name
        for f in found:
            a = f.attrs
            if not a.get("address") or not (_fits(subject, a) if mine else _in_counties(subject, a)):
                continue
            out.append(_hit("property", _line(a), f.url, f"{f.site} lists {a.get('fullname')} as "
                            f"{'owner' if mine else 'owner (a possible relative)'} of {_line(a)}"
                            + (", with a homestead exemption" if a.get("homestead") else "")))
    out = [h for h in out if h]
    return out, f"{rows} parcels for {1 + min(len(relatives), RELATIVES)} names, {len(out)} addresses"


# --- agreement --------------------------------------------------------------------------------------------------------

LABEL = {"records": "public records", "business": "business filings", "people_search": "people search",
         "property": "property rolls"}


def _source(h: dict) -> str:
    """Who vouches for a hit, as the investigator reads it: each people-search site by its name (two sites agreeing
    count as two), else the route ("public records")."""
    return h["site"] if h.get("site") else LABEL.get(h["route"], h["route"])


def agree(hits: list[dict]) -> list[dict]:
    """Addresses by how many independent sources name them, most first: {address, key, routes, agreed, sources}."""
    by = {}
    for h in hits:
        x = by.setdefault(h["key"], {"address": h["address"], "key": h["key"], "routes": [], "agreed_by": [], "sources": []})
        x["routes"] = sorted(set(x["routes"]) | {h["route"]})
        x["agreed_by"] = sorted(set(x["agreed_by"]) | {_source(h)})
        x["agreed"] = len(x["agreed_by"])  # how many independent sources list it
        x["sources"].append({k: h[k] for k in ("route", "url", "quote")})
        x["current"] = x.get("current", False) or not h.get("past")
    return sorted(by.values(), key=lambda x: (-x["agreed"], -len(x["sources"])))


async def find(case, save: bool = True, browse: bool = True) -> dict:
    """Run the routes, agree, save. {routes: {route: {ran, seconds, addresses, note}}, addresses, possible}."""
    subject, accounts, runs = lockin.subject(case), _accounts(case), {}
    if not any(s.kind == "name" for s in case.seeds()):
        return {"routes": {}, "addresses": [], "possible": None, "relatives": 0}

    async def timed(route, coro):
        t = time.monotonic()
        try:
            got = await coro
        except Exception as e:  # noqa: BLE001  a route that fails is reported, the others agree without it
            got = ([], f"failed ({type(e).__name__})") if route != "people_search" else ([], [], f"failed ({type(e).__name__})")
        runs[route] = {"ran": True, "seconds": round(time.monotonic() - t, 1), "addresses": len(got[0]), "note": got[-1]}
        return got

    await _fill(accounts)
    rec, biz, ps = await asyncio.gather(
        timed("records", records(case, subject)), timed("business", business(case, subject, accounts)),
        timed("people_search", people_search(case, subject)) if browse else asyncio.sleep(0, ([], [], "not run")))
    if not browse:
        runs["people_search"] = {"ran": False, "seconds": 0, "addresses": 0, "note": "not run"}
    prop = await timed("property", property_(case, subject, ps[1]))
    agreed, possible = settle(case, rec[0] + biz[0] + ps[0] + prop[0], save)
    return {"routes": runs, "addresses": agreed, "possible": possible, "relatives": len(ps[1])}


def settle(case, hits: list[dict], save: bool = True) -> tuple[list[dict], dict | None]:
    """These hits with every one the case already holds (meta HITS: earlier runs, pages she opened herself), agreed;
    the possible address saved (meta KEY), and added as an address seed."""
    seen = json.loads(case.meta(HITS) or "[]")
    have = {(h["key"], h["url"], h["route"]) for h in seen}
    hits = seen + [h for h in hits if (h["key"], h["url"], h["route"]) not in have]
    agreed = agree(hits)
    possible = next((a for a in agreed if a["agreed"] >= 2 and a["current"]), None)  # a past address isn't home
    if save:
        case.db.execute("insert or replace into meta values (?, ?)", (HITS, json.dumps(hits)))
        case.db.execute("insert or replace into meta values (?, ?)", (KEY, json.dumps(possible)))
        if possible and not any(s.kind == "address" and key(s.value) == possible["key"] for s in case.seeds()):
            case.add_seeds([Seed("address", possible["address"])], {possible["address"].lower(): possible["sources"][0]["url"]})
        case.db.commit()
    return agreed, possible


def from_page(case, site: str, url: str, html: str) -> dict:
    """A people-search page she opened herself (the capture extension): the same reader and fit rule as Hunt's own
    pages; its addresses join the case's and are agreed again. {addresses, relatives, possible, agreed, agreed_by}:
    agreed and agreed_by are the possible address's sources, else the best-agreed address this page lists ("2 sites
    now agree")."""
    hits, relatives = page_hits(lockin.subject(case), site, url, html)
    agreed, possible = settle(case, hits)
    keys = {h["key"] for h in hits}
    best = possible or next((a for a in agreed if a["key"] in keys), None)
    return {"addresses": len(hits), "relatives": len(relatives), "possible": possible and possible["address"],
            "agreed": best["agreed"] if best else 0, "agreed_by": best["agreed_by"] if best else []}


def clue(case) -> dict | None:
    """The possible address as a clue: {type, weight, url, quote}. Describes only: which public sources list it."""
    p = json.loads(case.meta(KEY) or "null")
    if not p:
        return None
    n = p["agreed"] if isinstance(p.get("agreed"), int) else len(p.get("agreed") or p["routes"])  # saved before the count
    return {"type": "possible_address", "weight": 2 + n, "url": p["sources"][0]["url"],
            "quote": f"{n} public sources list {p['address']}"}
