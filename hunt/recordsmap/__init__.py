"""The records map: where each US state's and every Florida county's public records live online, and how to get in.

data/*.json holds one entry per search page: {state, county ("" statewide), type, name, platform, access, cost,
search_by, url, how, returns, verified, notes, source, checked}, plus what verify.py saw in a real browser
(http_status, human_check, platform_seen, final_url, verify_note). `access` is one of ACCESS.

    lookup("FL", "Marion", "official_records")  → entries, county first, then statewide
    for_place("FL", "Marion")                   → {free: [...], paid: [...], blocked: [...]} for the case screen
"""

import json
import os
import re
from functools import cache
from pathlib import Path

DATA = Path(__file__).parent / "data"
ACCESS = ("free", "free_login", "paid", "captcha", "bulk_free", "none")
BIG_TEN = ("CA", "TX", "FL", "NY", "PA", "IL", "OH", "GA", "NC", "MI")  # most populous states
STATEWIDE_TYPES = ("court", "business", "license", "inmate", "unclaimed_property")
# What a page's HTML says about the software behind it: platform → markers (lower case)
PLATFORMS = {
    "Tyler Odyssey": ("odyssey", "tylertech", "tyler technologies", "/portal/home/dashboard"),
    "Benchmark": ("benchmarkweb", "pioneer technology group", "pioneertechnologygroup", "/benchmarkweb/"),
    "Landmark Web": ("landmarkweb", "landmark web", "/landmarkweb/"),
    "Acclaim": ("acclaimweb", "harris recording", "harrisrecording"),
    "OnCore": ("oncore", "oncoreweb"),
    "qPublic/Schneider": ("qpublic", "schneidercorp", "schneider geospatial"),
    "Clericus": ("clericus",),
    "ShowCase": ("showcaseweb", "/showcase/"),
    "CourtView": ("courtview", "cvweb"),
    "Grant Street": ("grantstreet", "grant street group"),
    "Granicus": ("granicus",),
    "Vision Government Solutions": ("vgsi", "vision government"),
    "Patriot Properties": ("patriotproperties",),
    "Kofile": ("kofile", "countyfusion"),
    "Laserfiche": ("laserfiche", "weblink/"),
}
HUMAN = ("just a moment", "cf-challenge", "challenges.cloudflare.com", "g-recaptcha", "recaptcha/api", "hcaptcha",
         "are you a robot", "are you a human", "verify you are human", "captcha", "incapsula", "perimeterx", "_px",
         "the requested url was rejected")  # F5's bot wall (Ohio eLicense): a page for a person


# A source that shows a booking/offender photo (a mugshot): a free inmate/jail/arrest source, or one whose name or
# what it returns says so. the investigator: "a mugshot helps when there's a court record" — a reference photo for the face check.
_PHOTO_WORDS = re.compile(r"\b(mugshot|booking photo|inmate photo|offender (?:photo|information)|who'?s in jail|arrest)\b", re.I)


def has_photo(e: dict) -> bool:
    free = e.get("access") in ("free", "free_login", "bulk_free")
    text = f"{e.get('name', '')} {e.get('returns', '')}"
    if re.search(r"\bno (?:booking |offender )?photo", text, re.I):
        return False  # a custody-status locator that shows no photo (e.g. under a state law)
    return bool(free and (e.get("type") == "inmate" or _PHOTO_WORDS.search(text)))


# Facts, not sources: a state law that bars or restricts publishing booking photos ("booking_photo_law"), or a
# county confirmed to publish no online roster ("no_booking_photos"). Hunt shows these instead of looking.
FACT_TYPES = ("booking_photo_law", "no_booking_photos")


def photo_facts(places) -> list[dict]:
    """For (state, county) pairs: the laws that bar/restrict booking photos in those states, and the counties known to
    publish no online roster. [{state, county, kind, text, url}] — plain words Hunt can show as is."""
    out, seen = [], set()
    for st, county in places:
        for e in entries():
            if e["type"] not in FACT_TYPES or e["state"] != st or (e["county"] and e["county"].lower() != (county or "").lower()):
                continue
            if e["url"] + e["county"] in seen:
                continue
            seen.add(e["url"] + e["county"])
            out.append({"state": st, "county": e["county"], "kind": e["type"], "text": e["returns"] or e["name"], "url": e["url"]})
    return out


def normalise(e: dict) -> dict:
    """One entry in the shape the code relies on: access in ACCESS, state upper case, lists as lists, `photo` set."""
    e = dict(e)
    e["state"] = str(e.get("state") or "").upper()
    e["county"] = re.sub(r"\s+county$", "", str(e.get("county") or "").strip(), flags=re.I)
    a = str(e.get("access") or "").lower().replace(" ", "_").replace("-", "_")
    e["access"] = a if a in ACCESS else "paid" if e.get("cost") else "captcha" if e.get("human_check") else "free" \
        if a == "unknown" and e.get("verified") else "none" if a == "unknown" else a or "none"
    if isinstance(e.get("search_by"), str):
        e["search_by"] = [w.strip() for w in e["search_by"].split(",") if w.strip()]
    e["photo"] = has_photo(e)
    return e


@cache
def entries() -> tuple[dict, ...]:
    return tuple(normalise(e) for f in sorted(DATA.glob("*.json")) for e in json.loads(f.read_text()))


def lookup(state: str, county: str | None = None, type: str | None = None) -> list[dict]:
    """Entries for a state (and county): the county's own first, then the statewide ones. `type` narrows."""
    st, co = state.upper(), (county or "").lower().removesuffix(" county").strip()
    out = [e for e in entries() if e["state"] == st and (not type or e["type"] == type)
           and (not e["county"] or (co and e["county"].lower() == co))]
    return sorted(out, key=lambda e: (not e["county"], e["type"], e["name"]))


def platform(html: str, url: str = "") -> str | None:
    text = f"{url}\n{html}".lower()
    return next((p for p, marks in PLATFORMS.items() if any(m in text for m in marks)), None)


def human_check(html: str, title: str = "") -> bool:
    text = f"{title}\n{html[:200000]}".lower()
    return any(m in text for m in HUMAN)


def mugshot_sources(state: str, county: str | None = None) -> list[dict]:
    """Free sources for this place that show a booking/offender photo — a reference photo for the face check when the
    name and date of birth match. County's own first, then statewide (e.g. FL Dept. of Corrections). Pulling
    the image itself is a per-site reader, a follow-up; this names where it is."""
    return [{"name": e["name"], "type": e["type"], "county": e["county"], "url": e.get("final_url") or e["url"],
             "search_by": e.get("search_by"), "verified": e.get("verified")}
            for e in lookup(state, county) if e.get("photo")]


_STATE_CODE = re.compile(r"\b([A-Z]{2})\b(?:\s+\d{5}(?:-\d{4})?)?")
_STATE_NAME = {"alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO",
               "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
               "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
               "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
               "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
               "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY", "north carolina": "NC",
               "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
               "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX",
               "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
               "wisconsin": "WI", "wyoming": "WY", "district of columbia": "DC"}
_STATES = set(_STATE_NAME.values())


def places_in(texts) -> list[tuple[str, str | None]]:
    """(state, county) pairs mentioned across place strings — an address history, relatives' cities. State from a
    2-letter code or a spelled name; county from the names the map knows for that state. Deduped, order kept."""
    out = {}
    for t in texts:
        t = str(t or "")
        if not t.strip():
            continue
        st = next((c for c in _STATE_CODE.findall(t) if c in _STATES), None) or \
            next((v for k, v in _STATE_NAME.items() if re.search(rf"\b{re.escape(k)}\b", t, re.I)), None)
        if st:
            out.setdefault((st, county_of(t, st)), None)
    return list(out)


def case_places(case, places=()) -> list[tuple[str, str | None]]:
    """Every (state, county) a case touches: its address and location seeds, its residence, and `places` (the
    relatives' cities, an address history)."""
    from .lockin import hometowns  # where they grew up: old licences, voter rolls and records list it (backlog 8)
    texts = [s.value for s in case.seeds() if s.kind in ("location", "address")] + \
        [(case.details().get("subject_residence") or "").replace("US-", "")] + hometowns(case) + list(places)
    return places_in(texts)


def reference_photo_leads(case, places=()) -> list[dict]:
    """Booking-photo sources, as reference-photo candidates for the face check, for EVERY state and county the case
    touches — the subject's address history and the relatives' cities (`places`: extra place strings), not just one
    state. Only when the case has both a name and a date of birth."""
    name = next((s.value for s in case.seeds() if s.kind == "name"), None)
    dob = next((s.value for s in case.seeds() if s.kind == "dob"), None) or case.details().get("subject_dob")
    if not (name and dob):
        return []
    out, seen = [], set()
    for st, county in case_places(case, places):
        for src in mugshot_sources(st, county):
            if src["url"] in seen:
                continue
            seen.add(src["url"])
            src["note"] = (f"search '{name}' (DOB {dob}) here; if it returns a booking photo, use it as the reference "
                           f"for the face check")
            out.append(src)
    return out


def for_place(state: str, county: str | None = None) -> dict:
    """What the case screen shows: free sources to query (with a reader when one exists), and paid or blocked ones as
    a link with their price."""
    from . import readers
    out = {"free": [], "paid": [], "blocked": []}
    for e in lookup(state, county):
        if e["type"] in FACT_TYPES:
            continue  # facts are shown apart (photo_facts), not as sites to search
        item = {k: e.get(k) for k in ("name", "type", "county", "url", "platform", "cost", "verified", "search_by", "how", "photo")}
        item["reader"] = readers.for_entry(e)
        bucket = "paid" if e["access"] == "paid" else "blocked" if e["access"] in ("captcha", "none") or e.get("human_check") \
            else "free"
        out[bucket].append(item)
    return out


def case_place(c) -> tuple[str | None, str | None]:
    """(state, county) from the case: its residence (US-FL), then its location and address seeds ("Ocala, FL")."""
    text = " ; ".join(s.value for s in c.seeds() if s.kind in ("location", "address"))
    st = (c.details().get("subject_residence") or "").removeprefix("US-")[:2] or case_place_of(text)[0]
    return st, county_of(text, st) if st else None


def case_place_of(text: str) -> tuple[str | None, str | None]:
    """(state, county) from one place string: 'Miami, FL 33130' → ('FL', 'Miami-Dade')."""
    st = m[1] if (m := re.search(r"\b([A-Z]{2})\b(?:\s+\d{5})?\s*(?:;|$)", text or "")) else None
    return st, county_of(text, st) if st else None


def county_of(location: str, state: str) -> str | None:
    """'Ocala, Marion County, FL' → 'Marion'; a bare county name in the text also counts; else each town in the text
    is looked up in GeoNames' town table (geo: 'Miami' → Miami-Dade County, 'Hialeah' → Miami-Dade)."""
    counties = {e["county"].lower(): e["county"] for e in entries() if e["state"] == state.upper() and e["county"]}
    low = location.lower()
    named = next((c for k, c in counties.items() if re.search(rf"\b{re.escape(k)}\b(?: county)?", low)), None)
    return named or next((c for t in re.split(r"[;,]", location) if (c := _town_county(t, state, counties))), None)


def _town_county(town: str, state: str, counties: dict) -> str | None:
    from .. import geo
    name = next((n for n, code in geo.CODES.items() if code == state.upper()), None)
    rows = geo._table().get((geo._key(re.sub(r"\s+\d{5}.*$", "", town.strip())), name)) if name and town.strip() else None
    labels = {r[2].split(", ")[1].removesuffix(" County").removesuffix(" Parish").lower() for r in rows or [] if r[2].count(", ") >= 3}
    return counties.get(labels.pop()) if len(labels) == 1 else None  # two towns of that name in two counties: unsure


MOST = 8  # pages searched in one run
FIND_TYPES = ("court", "property")  # looked for on the web when the map has no searchable page of that kind for the place


async def query_place(state: str, county: str | None, name: str, types: tuple | None = None) -> dict:
    """for_place(), with every free entry that has a reader actually searched for `name` (results under `results`).
    A kind of record the map has no searchable page for here is looked for on the web first (finder.discover).
    `types` keeps only those kinds."""
    import asyncio

    from . import finder, readers
    out = for_place(state, county)
    if types:
        out["free"] = [i for i in out["free"] if i["type"] in types]
    if os.environ.get("HUNT_OFFLINE") == "1":  # offline checks: no live county sites (a left-behind site's browser outlived the test client)
        return out
    missing = [t for t in (types or FIND_TYPES) if t in FIND_TYPES and not any(i["type"] == t and i["reader"] for i in out["free"])]
    for found in await asyncio.gather(*(finder.discover(state, county, t) for t in missing)):
        out["free"] += found
    todo = [i for i in out["free"] if i["reader"]][:MOST]  # the county's own pages come first (lookup's order)
    found = await asyncio.gather(*(readers.read(i, name) for i in todo))
    for i, r in zip(todo, found):
        i["results"] = r
    return out


def save_run(case, state: str, county: str | None, out: dict) -> list[dict]:
    """Keep what a query_place() run searched on the case (meta records_searched, merged by url, newest wins), so
    the investigator's records paragraphs can name each site: [{state, county, type, name, url, results}]."""
    import json
    from pathlib import Path
    for i in out.get("free", []):  # a results page's screenshot (the finder takes one when it finds rows): kept as evidence
        res = i.get("results") or {}
        if shot := res.pop("shot", None):
            res["doc"] = f"/evidence/{case.name}/{Path(case._store(shot, 'png')[1]).name}"
    ran = [{"state": state.upper(), "county": county, "type": i.get("type"), "name": i.get("name"), "url": i.get("url"),
            "results": i.get("results")} for i in out.get("free", []) if "results" in i]
    _records(case, state, out)
    old = json.loads(case.meta("records_searched") or "[]")
    kept = list({x.get("url"): x for x in old + ran}.values())
    case.db.execute("insert or replace into meta values ('records_searched', ?)", (json.dumps(kept),))
    case.db.commit()
    mugshot_coverage(case)  # a booking source just run: its county reads "searched"
    return kept


LABELLED = ("licence_number", "fullname", "profession", "status", "issued", "expires", "location")


def _records(case, state: str, out: dict) -> int:
    """A results page's rows whose columns name a licence number and a person (finder.label: DC Health, Iowa's
    licensing, any table with a header) become records in the case, so lock-in weighs them like any licence row.
    The url is the results page with the number after #. Returns how many were added."""
    from ..seed import Finding, Seed
    seed = next((s for s in case.seeds() if s.kind == "name"), None) or Seed("name", "")
    n = 0
    for i in out.get("free", []):
        res = i.get("results") or {}
        for row in res.get("rows") or []:
            if not (row.get("licence_number") and row.get("fullname")):
                continue
            url = f"{res.get('url') or i.get('url')}#{row['licence_number']}"
            if case.rows("select 1 from findings where url = ?", url):  # the same search saved again
                continue
            attrs = {k: row[k] for k in LABELLED if row.get(k)} | {"state": state.upper()}
            case.add_finding(Finding("records", seed, i.get("name") or res.get("site") or "licence search", url, attrs))
            n += 1
    return n


NUMBER = re.compile(r"^(?=[^ ]*\d)[A-Z]{0,4}[-#]?\d[\dA-Z-]{2,14}$", re.I)  # RN123456, 0101-123456
# shortcut: a bare 5-digit licence number reads as a ZIP and is skipped; a labelled column still carries it
NOT_NUMBER = re.compile(r"^\d{5}(-\d{4})?$|^\d{1,4}$|^\(?\d{3}\)?[ .-]?\d{3}[ .-]\d{4}$|^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}$|^\d{4}-\d\d-\d\d")


def _guess(row: dict, last: str) -> dict:
    """A results row with no header the labels could read: the cell carrying the surname as the name and the one cell
    shaped like a licence number (letters then digits, never a ZIP, phone, date or short count) as the number. Two
    number-shaped cells: which is the licence can't be told, so nothing."""
    cells = [str(c).strip() for c in row.get("cells") or [] if str(c or "").strip()]
    name = next((c for c in cells if last and re.search(rf"\b{re.escape(last)}\b", c, re.I) and not re.search(r"\d", c)), "")
    nums = [c for c in cells if NUMBER.match(c) and not NOT_NUMBER.match(c)]
    return {"fullname": name, "licence_number": nums[0]} if name and len(nums) == 1 else {}


def records_pass(case) -> int:
    """Every results page already searched on the case (meta records_searched) read again for records: rows labelled
    by the current rules, else guessed (_guess), become records lock-in weighs. Runs when the ID is checked, so a page
    searched before a rule existed can still lock. Returns how many records were added."""
    import json
    from .finder import label
    try:
        ran = json.loads(case.meta("records_searched") or "[]")
    except ValueError:
        return 0
    from .lockin import name_parts
    last = name_parts(next((s.value for s in case.seeds() if s.kind == "name"), ""))[2]
    n = 0
    for x in ran:
        res = x.get("results") if isinstance(x.get("results"), dict) else {}
        rows = []
        for r in res.get("rows") or []:
            if not isinstance(r, dict):
                continue
            got = label(r["fields"]) if isinstance(r.get("fields"), dict) else {}
            if not (got.get("licence_number") and got.get("fullname")):
                got = {**got, **_guess(r, last)}
            rows.append({**r, **{k: v for k, v in got.items() if v}})
        if rows and x.get("state"):
            n += _records(case, x["state"], {"free": [{"name": x.get("name"), "url": x.get("url"), "results": {**res, "rows": rows}}]})
    if n:
        case.db.commit()
    return n


def file_places(case) -> list[str]:
    """Every place string in her subject file (intake: a TLO, a licence, a sheet): the subject's address and address
    history, and each relative's addresses and city. Strings or dicts, as intake wrote them."""
    import json
    try:
        f = json.loads(case.meta("subject_file") or "{}")
    except ValueError:
        return []

    def text(x) -> str:
        if isinstance(x, dict):
            return ", ".join(str(x[k]) for k in ("address", "street", "city", "county", "state", "zip") if x.get(k))
        return str(x or "")
    out = [", ".join(str(f[k]) for k in ("address", "city", "state") if f.get(k))]
    out += [text(a) for a in f.get("addresses") or []] + [text(c) for c in f.get("cities") or []]
    for r in f.get("relatives") or []:
        out += [text(a) for a in r.get("addresses") or []] + [text(r)] * bool(r.get("city") or r.get("state"))
    return [p for p in out if p.strip()]


def mugshot_coverage(case, save: bool = True) -> dict:
    """the investigator §4: booking/mugshot sources for every county the subject or a relative has lived in, any state.
    {"<County> County, <ST>": status} where status is "searched" (a free booking source there was run on this case),
    "free source" (one exists, not run yet), "no free source", "state law restricts booking photos" or "no online
    roster" (facts from the map); a town whose county isn't known is keyed "<ST> (county unknown)". Kept in case meta
    mugshot_coverage."""
    import json
    ran = {x.get("url") for x in json.loads(case.meta("records_searched") or "[]") if x.get("results")}
    laws = {f["state"] for f in photo_facts([(st, None) for st, _ in case_places(case)]) if f["kind"] == "booking_photo_law"}
    out = {}
    for st, county in case_places(case, file_places(case)):
        key = f"{county} County, {st}" if county else f"{st} (county unknown)"
        here = [s for s in mugshot_sources(st, county) if s["county"]] if county else []
        facts = {f["kind"] for f in photo_facts([(st, county)]) if f["county"]} if county else set()
        out[key] = "searched" if any(s["url"] in ran for s in here) else "free source" if here else \
            "no online roster" if "no_booking_photos" in facts else \
            "state law restricts booking photos" if st in laws else "no free source"
    if save:
        case.db.execute("insert or replace into meta values ('mugshot_coverage', ?)", (json.dumps(out),))
        case.db.commit()
    return out
