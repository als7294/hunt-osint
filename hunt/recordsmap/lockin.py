"""Lock in an ID: after a search, the
strongest public identifier whose record agrees with the subject, shown at the top of the case as a possible ID.

    lock_in(case)          → {identifier, kind, site, url, fullname, location, address, dates, agreed, score, strength,
                              quote} or None; kept in meta `locked_id`
    clues(lock, attrs)     → rank's Clue dicts ({type, weight, url, quote}) when an account's facts repeat the record's
                              town, address or employer
    not_searched(case)     → ID lookups in the case's states Hunt can't read (behind a check, none other has the record):
                              kept quietly in meta ids_not_searched for the coverage notes, never shown to her as a to-do

A record counts only when the first and last names agree AND something that pins the person agrees too: a birth date,
birth year or age, the middle name, the street address, or the town. A state alone, or the name alone, never locks, and
two records tied at the top on one site (two namesakes) lock nothing.
"""

import json
import re
from datetime import date

ID_KEYS = {  # attrs key → what the number is (order: the strongest kind first when two records tie)
    "npi": "NPI number", "crd": "FINRA CRD number", "register_number": "federal register number",
    "npn": "insurance NPN", "faa_id": "FAA airman ID", "callsign": "FCC call sign", "licence_number": "licence number",
    "voter_id": "voter ID", "usdot": "USDOT number", "dot_number": "USDOT number", "credential_number": "credential number",
    "notary_id": "notary ID", "document_number": "business filing number"}
SUFFIX = {"JR", "SR", "II", "III", "IV"}
STRONG, LOCK = 4, 2  # "strong": two pinning facts (middle name + town) or a birth date; "possible": the name and one of them
MONTHS = "January February March April May June July August September October November December".split()


def _words(s) -> list[str]:
    return [w for w in re.findall(r"[A-Z][A-Z'-]*", str(s or "").upper()) if w not in SUFFIX]


def name_parts(full: str) -> tuple[str, str, str]:
    """(first, middle, last): 'QUILL, DORIAN A' and 'Dorian A. Quill Jr' → ('DORIAN', 'A', 'QUILL')."""
    if "," in (full or ""):
        last, rest = full.split(",", 1)
        w = _words(rest)
        return (w[0] if w else "", " ".join(w[1:]), " ".join(_words(last)))
    w = _words(full)
    return (w[0], " ".join(w[1:-1]), w[-1]) if len(w) >= 2 else ("", "", w[0] if w else "")


def long_date(iso) -> str | None:
    """'2027-03-31' → 'March 31, 2027'."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(iso or "")[:10])
    return f"{MONTHS[int(m[2]) - 1]} {int(m[3])}, {m[1]}" if m and 1 <= int(m[2]) <= 12 else (str(iso) if iso else None)


def _subject(case) -> dict:
    """What the case knows about the subject, from every place it lands during the run
    investigation"): seeds; her own documents (meta subject_file from intake: a driver licence or ID, a TLO, a police
    report: name with middle, DOB, address); and the accounts and records she marked "him" (their towns, employers)."""
    seeds, doc = case.seeds(), _doc(case)
    name = doc.get("name") if len(_words(doc.get("name"))) > len(_words(_seed(seeds, "name"))) else _seed(seeds, "name")
    dob = doc.get("dob") or _seed(seeds, "dob") or case.details().get("subject_dob")
    streets = [s.value for s in seeds if s.kind == "address"] + ([doc["address"]] if doc.get("address") else [])
    places = [s.value for s in seeds if s.kind in ("location", "address")] + [case.details().get("subject_residence") or ""] \
        + [", ".join(p for p in (doc.get("city"), doc.get("state")) if p), *hometowns(case)]
    employers = set()
    for f in _confirmed(case):
        places.append(f.get("location") or "")
        employers |= {str(e).upper() for e in [f.get("business"), f.get("employer"), *(f.get("employers") or [])] if e and len(str(e)) > 3}
    first, middle, last = name_parts(name or "")
    names = [(first, last)]
    for a in doc.get("aliases") or []:  # AKA, maiden name, née (intake): a bare surname keeps her first name
        w = _words(a)
        names.append((first, w[0]) if len(w) == 1 else name_parts(str(a))[::2])
    year = int(m[0]) if (m := re.search(r"\b(19|20)\d\d\b", str(dob or ""))) else None
    age = _seed(seeds, "age")
    return {"first": first, "middle": middle, "last": last, "names": [n for n in names if n[0] and n[1]],
            "dob": str(dob or "")[:10], "year": year,
            # an age only ("24"): born this year minus the age, or the year before (the birthday may not have come yet)
            "years": {year} if year else {date.today().year - int(age) - k for k in (0, 1)} if str(age or "").isdigit() else set(),
            "places": [p for p in places if p], "streets": [s for s in streets if s], "employers": employers,
            "counties": _counties(places), "licence_number": doc.get("license_number")}


DIRECTION = {"N", "S", "E", "W", "NE", "NW", "SE", "SW", "NORTH", "SOUTH", "EAST", "WEST"}


def street(text) -> str | None:
    """'4410 E. Example St, Tampa' → '4410 EXAMPLE': the house number and the street's own first word (a direction
    skipped), so two addresses on one street number but different streets never agree."""
    w = re.findall(r"[A-Z0-9]+", str(text or "").upper())
    if len(w) < 2 or not w[0].isdigit():
        return None
    word = next((x for x in w[1:] if x not in DIRECTION), None)
    return f"{w[0]} {word}" if word else None


def _street_in(streets, text) -> bool:
    """Any of the subject's streets in this text, compared by street() key."""
    t = " ".join(re.findall(r"[A-Z0-9]+", str(text or "").upper()))
    keys = [k for k in (street(s) for s in streets) if k]
    return any(re.search(rf"\b{k.split()[0]}\b(?:\s+(?:{'|'.join(DIRECTION)}))?\s+{k.split()[1]}\b", t) for k in keys)


def _same_first(a: str, b: str) -> bool:
    """One first name is the other, an initial or prefix of it, or a nickname of it (Bill / William: match.py's table)."""
    from ..match import _related
    a, b = a.lower(), b.lower()
    return bool(a and b) and (a.startswith(b) or b.startswith(a) or _related(a, b))


def _same_last(a: str, b: str) -> bool:
    """The same surname, or one is a part of the other's hyphenated or two-word surname (SMITH and SMITH-JONES)."""
    pa, pb = set(re.split(r"[-\s]+", a)), set(re.split(r"[-\s]+", b))
    return bool(a and b) and (a == b or (len(pa) > 1 and b in pa) or (len(pb) > 1 and a in pb))


HOMETOWNS = "hometowns"  # [{place, quote, url, source}]: where they say they grew up (their own videos, a profile)


def _hometown(case) -> str:
    """rank's possible hometown (meta hometown {place}), a second place an old licence or record may list."""
    try:
        h = json.loads(case.meta("hometown") or "null")
    except ValueError:
        return ""
    return str((h or {}).get("read") or (h or {}).get("place") or "") if isinstance(h, dict) else str(h or "")


def add_hometown(case, place: str, quote: str = "", url: str = "", source: str = "") -> bool:
    """A hometown with its quote and post (extract.life_story's "I grew up in …", a profile's "From …"): kept in meta
    hometowns, so lock-in and the records routes count its county and state like the typed city. True when new."""
    have = json.loads(case.meta(HOMETOWNS) or "[]")
    if not str(place or "").strip() or any(h["place"].lower() == place.strip().lower() for h in have):
        return False
    have.append({"place": place.strip(), "quote": quote[:300], "url": url, "source": source})
    case.db.execute("insert or replace into meta values (?, ?)", (HOMETOWNS, json.dumps(have)))
    case.db.commit()
    return True


def hometowns(case) -> list[str]:
    """Every hometown the case holds: rank's, then the ones quoted from their own posts and profiles."""
    try:
        quoted = [h["place"] for h in json.loads(case.meta(HOMETOWNS) or "[]")]
    except (ValueError, KeyError, TypeError):
        quoted = []
    return list(dict.fromkeys(p for p in [_hometown(case), *quoted] if p))


def _counties(places) -> set[tuple[str, str]]:
    """(state, county) of each place the case knows: 'Orlando, FL' → ('FL', 'Orange'), so Winter Park agrees too."""
    from . import places_in
    return {(st, c) for st, c in places_in(places) if c}


def _county_of(attrs: dict) -> tuple[str, str] | None:
    from . import county_of, places_in
    loc = str(attrs.get("location") or "")
    got = places_in([loc]) if loc else []
    st = got[0][0] if got else None
    c = (str(attrs.get("county") or "").removesuffix(" County").removesuffix(" county").strip() or (got[0][1] if got else None)
         or (county_of(loc, st) if st else None))
    return (st, c.title()) if st and c else None


def _seed(seeds, kind):
    return next((s.value for s in seeds if s.kind == kind), None)


def _doc(case) -> dict:
    """Her own documents' subject file (intake.subject_file: meta subject_file), {} when none. Read only: Hunt never
    looks a driver licence up anywhere, it only matches against it."""
    try:
        d = json.loads(case.meta("subject_file") or "{}")
    except ValueError:
        return {}
    lic = d.get("license") or next(iter(d.get("licenses") or []), None) or {}
    return {**d, "license_number": d.get("license_number") or lic.get("number")}


def decision(case, url: str, decided: dict | None = None) -> str | None:
    """Her latest call on a url ("him", "not him", "unsure") or None. decide() stores urls normalised (match.norm_url),
    so a lookup by the raw url must normalise too. `decided`: case.decisions() read once by a caller with many urls."""
    from ..match import norm_url
    return ((case.decisions() if decided is None else decided).get(norm_url(url)) or {}).get("decision") if url else None


def _confirmed(case) -> list[dict]:
    """The attrs of every finding she marked "him" (accounts and records alike)."""
    decided = case.decisions()
    return [json.loads(f["attrs"] or "{}") for f in case.rows("select url, attrs from findings") if decision(case, f["url"], decided) == "him"]


def _towns(places) -> set[str]:
    """'Ocala, FL 34470' → {'OCALA'}: the part before the state, each comma-separated piece."""
    out = set()
    for p in places:
        for part in str(p).split(","):
            t = re.sub(r"\b[A-Z]{2}\b\s*\d{0,5}(-\d{4})?$|\bcounty\b|\d+", "", part.strip(), flags=re.I).strip().upper()
            if t and len(t) > 2 and t.lower() not in _STATE_NAMES:  # "Ocala, Florida": Florida is the state, not a town
                out.add(t)
    return out


def _state_names():
    from . import _STATE_NAME
    return set(_STATE_NAME)


_STATE_NAMES = _state_names()


def _states(places) -> set[str]:
    from . import places_in
    return {st for st, _ in places_in(places)}


def score(subject: dict, attrs: dict) -> tuple[int, list[str]]:
    """How strongly one record agrees with the subject, and what agreed. -99: not their name."""
    first, middle, last = name_parts(attrs.get("fullname") or attrs.get("licensee") or "")
    if not first or not any(_same_last(last, sl) and _same_first(first, sf)
                            for sf, sl in subject.get("names") or [(subject["first"], subject["last"])]):
        return -99, []
    pts, why = 0, ["name"]
    middle = middle or str(attrs.get("middle_name") or "").upper()
    if subject["middle"] and middle:
        a, b = middle.split()[0], subject["middle"].split()[0]
        if a[0] != b[0] or (len(a) > 1 and len(b) > 1 and a != b):
            return -99, []  # a different middle name: another person (a strong rule-out, the owner 2026-12-05)
        if len(a) > 1 and len(b) > 1:
            pts, why = pts + 2, why + ["middle name"]
        else:  # an initial only: about one namesake in twenty shares it, so it pins less than a whole middle name
            pts, why = pts + 1, why + ["middle initial"]
    year = attrs.get("year_of_birth") or attrs.get("birth_year") or (str(attrs.get("dob"))[:4] if attrs.get("dob") else None)
    years = subject.get("years") or ({subject["year"]} if subject["year"] else set())
    if not str(year or "").isdigit() and str(attrs.get("age") or "").isdigit():  # a record that gives an age: its year
        year, by_age = date.today().year - int(attrs["age"]), True
    else:
        by_age = False
    rs, ss = _states([attrs.get("location") or ""]), _states(subject["places"])
    away = bool(rs and ss and not rs & ss)  # the record is in a state none of her places are in
    if years and str(year or "").isdigit():
        if attrs.get("dob") and subject["dob"] and str(attrs["dob"])[:10] == subject["dob"]:
            pts, why = pts + 5, why + ["date of birth"]
        elif int(year) in years and subject["year"] and not by_age:  # out of state, a birth year alone fits namesakes
            pts, why = pts + (1 if away else 3), why + ["birth year"]  # nationwide (bench: 98 of 98 such twins locked)
        elif min(abs(int(year) - y) for y in years) <= 1:  # an age on either side: within a year
            pts, why = pts + (1 if away else 2), why + ["age"]
        else:
            return -99, []  # another person of that name
    where = " ".join(str(attrs.get(k) or "") for k in ("location", "address", "business_address", "county")).upper()
    if subject["streets"] and attrs.get("address") and _street_in(subject["streets"], where):
        pts, why = pts + 3, why + ["street address"]
    if any(re.search(rf"\b{re.escape(t)}\b", where) for t in _towns(subject["places"])):
        pts, why = pts + 2, why + ["town"]
    elif subject.get("counties") and _county_of(attrs) in subject["counties"]:
        pts, why = pts + 2, why + ["county"]  # the same county, another town (Winter Park for Orlando)
    elif rs and ss:
        pts += 1 if rs & ss else 0  # another state is no proof against: people move, practise next door
    biz = " ".join(str(attrs.get(k) or "") for k in ("business", "employer")).upper()
    if biz.strip() and any(e in biz or biz.strip() in e for e in subject.get("employers") or ()):
        pts, why = pts + 2, why + ["employer"]
    return pts, why


def _identifier(attrs: dict) -> tuple[str, str] | None:
    return next(((str(attrs[k]), kind) for k, kind in ID_KEYS.items() if attrs.get(k)), None)


def quote(lock: dict) -> str:
    """Describe only: 'A public record lists …', every date with its year."""
    bits = [f"A public record ({lock['site']}) lists {lock['fullname']}"]
    bits.append(f"with {lock['kind']} {lock['identifier']}" + (f" ({lock['licence']})" if lock.get("licence") else ""))
    if lock.get("location") or lock.get("address"):
        bits.append("at " + ", ".join(p for p in (lock.get("address"), lock.get("location")) if p))
    dates = [f"{k} {long_date(v)}" for k, v in (lock.get("dates") or {}).items() if v]
    return " ".join(bits) + (", " + ", ".join(dates) if dates else "") + "."


def candidates(case) -> list[dict]:
    """Every record in the case that carries an identifier, scored against the subject, best first."""
    subject, decided = _subject(case), case.decisions()
    out = []
    for f in case.rows("select id, source, site, url, attrs, fetched_at from findings"):
        attrs = json.loads(f["attrs"] or "{}")
        if not (ident := _identifier(attrs)) or decision(case, f["url"], decided) == "not him":
            continue
        pts, why = score(subject, attrs)
        if decision(case, f["url"], decided) == "him":
            pts, why = pts + 5, why + ["her own call"]
        if pts < 0:
            continue
        out.append({"identifier": ident[0], "kind": ident[1], "source": f["source"], "site": f["site"], "url": f["url"],
                    "fullname": " ".join(p for p in name_parts(attrs.get("fullname") or attrs.get("licensee") or "") if p).title()
                    if "," in str(attrs.get("fullname") or "") else attrs.get("fullname") or attrs.get("licensee"), "licence": attrs.get("licence"),
                    "location": attrs.get("location"), "address": attrs.get("address"),
                    "business": attrs.get("business"), "status": attrs.get("status"), "found_at": f["fetched_at"], "finding_id": f["id"],
                    "record_name": attrs.get("fullname") or attrs.get("licensee"),
                    "dates": {k: attrs.get(k) for k in ("issued", "expires", "registered", "released") if attrs.get(k)},
                    "agreed": why, "score": pts})
    for c in out:  # a middle initial pins only when no other record of the name is left standing (no namesake competes)
        if "middle initial" in c["agreed"] and sum(_one_name(x, c) for x in out) == 1:
            c["score"], c["agreed"] = c["score"] + 1, c["agreed"] + ["the only record of that name"]
    rank = list(ID_KEYS.values())
    return sorted(out, key=lambda c: (-c["score"], rank.index(c["kind"]) if c["kind"] in rank else 99))


def _one_name(a: dict, b: dict) -> bool:
    (fa, _, la), (fb, _, lb) = name_parts(a["record_name"] or a["fullname"] or ""), name_parts(b["record_name"] or b["fullname"] or "")
    return _same_last(la, lb) and _same_first(fa, fb)


def lock_in(case, save: bool = True) -> dict | None:
    """The strongest identifier that pins the subject, or None. Two different people's records tied at the top: none."""
    if save:
        from . import records_pass
        records_pass(case)  # results pages searched earlier, read with today's rules
    found = candidates(case)
    best = found[0] if found and found[0]["score"] >= LOCK else None
    if best and any(x["score"] == best["score"] and x["identifier"] != best["identifier"]
                    and (x["site"] == best["site"] or x["fullname"] != best["fullname"]) for x in found[1:]):
        best = None  # a tie on one site, or between two different names: two people, nothing to lock
    if best:
        best = {**best, "strength": "strong" if best["score"] >= STRONG else "possible", "quote": quote(best)}
    saved = _saved(case)
    if not best and saved and decision(case, saved["url"]) != "not him":
        return saved  # a refresh that finds nothing never wipes a saved ID; only her "not him" takes it away
    if best:
        best["locked_at"] = saved.get("locked_at") if saved and saved["identifier"] == best["identifier"] else now()
        if saved and saved["identifier"] != best["identifier"]:
            best["replaces"] = saved["identifier"]  # upgraded: a better match appeared
    if save:
        case.db.execute("insert or replace into meta values ('locked_id', ?)", (json.dumps(best),))
        case.db.execute("insert or replace into meta values ('public_id', ?)", (json.dumps(public_id(case, best)),))
        case.db.commit()
    return best


def refresh(case) -> dict | None:
    """Call whenever a new fact lands (a search, her "him"/"not him", a document, a steer): the possible ID, and the
    booking-source coverage of every county in her file (meta mugshot_coverage). Returns lock_in's answer."""
    from . import mugshot_coverage
    try:
        mugshot_coverage(case)
        case.db.execute("insert or replace into meta values ('ids_not_searched', ?)", (json.dumps(not_searched(case)),))
        case.db.commit()
    except Exception:  # noqa: BLE001  coverage is a side note: the ID still refreshes
        pass
    return lock_in(case)


def _saved(case) -> dict | None:
    try:
        return json.loads(case.meta("locked_id") or "null")
    except ValueError:
        return None


def now() -> str:
    from ..seed import now as _now
    return _now()


def subject(case) -> dict:
    """What the case knows about the subject (_subject), built once: pass it to doc_clues for every account of a build."""
    return _subject(case)


def doc_clues(case, attrs: dict, url: str, sub: dict | None = None, doc: dict | None = None,
              subject: dict | None = None) -> list[dict]:
    """Standing clues from what she already has (her documents' subject file and the seeds): an account or record whose
    facts agree gets a strong tie, one that contradicts a strong rule-out. Clue kinds and weights (agreed with rank):
    doc_dob +5 / doc_dob_conflict -8, doc_middle +2 / doc_middle_conflict -6, doc_address +5, doc_town +1,
    doc_licence_number +8 (the number on her card appearing in a public record: only ever matched, never looked up).
    `url` is the account's or record's own page: the clue's evidence. `sub` (or `subject`) and `doc`: _subject() and
    _doc() worked out once per build by a caller with many accounts (search.build); then no database read happens here."""
    sub, out = sub or subject or _subject(case), []
    doc = doc if doc is not None else {"license_number": sub.get("licence_number")} if "licence_number" in sub else _doc(case)
    def clue(kind, weight, quote):
        out.append({"type": kind, "weight": weight, "url": url, "quote": quote})
    dob = str(attrs.get("dob") or "")[:10]
    year = attrs.get("year_of_birth") or attrs.get("birth_year")
    if sub["dob"] and re.fullmatch(r"\d{4}-\d{2}-\d{2}", dob):
        clue(*(("doc_dob", 5, "the date of birth agrees with her file") if dob == sub["dob"] else
               ("doc_dob_conflict", -8, "the date of birth differs from her file")))
    elif sub["year"] and str(year or "").isdigit():
        clue(*(("doc_dob", 3, "the birth year agrees with her file") if int(year) == sub["year"] else
               ("doc_dob_conflict", -8, "the birth year differs from her file")))
    elif sub["dob"] and (bd := str(attrs.get("birthday") or "")[-5:]) and re.fullmatch(r"\d{2}-\d{2}", bd):
        clue(*(("doc_dob", 3, "the birthday agrees with her file") if bd == sub["dob"][5:] else
               ("doc_dob_conflict", -6, "the birthday differs from her file")))
    middle = name_parts(attrs.get("fullname") or "")[1] or str(attrs.get("middle_name") or "").upper()
    if sub["middle"] and middle and name_parts(attrs.get("fullname") or "")[2] == sub["last"]:
        clue(*(("doc_middle", 2, "the middle name agrees with her file") if middle[0] == sub["middle"][0] else
               ("doc_middle_conflict", -6, "the middle name differs from her file")))
    text = " ".join(str(attrs.get(k) or "") for k in ("address", "location", "bio", "about")).upper()
    if _street_in(sub["streets"], text):
        clue("doc_address", 5, "the street address agrees with her file")
    elif any(re.search(rf"\b{re.escape(t)}\b", text) for t in _towns(sub["places"])):
        clue("doc_town", 1, "the town agrees with her file")
    num = re.sub(r"\W", "", str(doc.get("license_number") or sub.get("licence_number") or "")).upper()
    if len(num) >= 6 and num in re.sub(r"\W", "", json.dumps(attrs)).upper():
        clue("doc_licence_number", 8, "the licence number on her card appears in this record")
    return out


def public_id(case, lock: dict | None) -> dict:
    """The shape the report and the Possible ID card read (meta `public_id`, agreed between the report and the UI):
    {identifier, type, issuer, state, name (as the record writes it), city, issued, expires, status, url, checked_at,
    screenshot, agreed}; {} when nothing is locked. Dates YYYY-MM-DD; missing fields null."""
    if not lock:
        return {}
    from . import places_in
    loc = lock.get("location") or ""
    shot = case.rows("select evidence from captures where finding_id = ? and kind = 'screenshot' order by ts desc limit 1",
                     lock.get("finding_id")) if lock.get("finding_id") else []
    iso = lambda v: v[:10] if v and re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", str(v)) else None  # noqa: E731
    return {"identifier": lock["identifier"], "type": lock.get("licence") or lock["kind"], "issuer": lock["site"],
            "state": next((st for st, _ in places_in([loc])), None), "name": lock.get("record_name") or lock.get("fullname"),
            "city": loc.split(",")[0].strip() or None if "," in loc else None,
            "issued": iso(lock["dates"].get("issued")), "expires": iso(lock["dates"].get("expires")),
            "status": lock.get("status"), "url": lock["url"], "checked_at": lock.get("found_at"),
            "screenshot": shot[0]["evidence"] if shot else None, "agreed": lock.get("agreed")}


def clues(lock: dict | None, attrs: dict) -> list[dict]:
    """rank's Clues for one account: its own facts repeating the locked record's town, street or employer."""
    if not lock:
        return []
    text = " ".join(str(attrs.get(k) or "") for k in ("location", "bio", "work", "employer", "about", "address")).upper()
    out = []
    town = (lock.get("location") or "").split(",")[0].strip().upper()
    if lock.get("business") and len(lock["business"]) > 3 and lock["business"].upper() in text:
        out.append({"type": "record_employer", "weight": 3, "url": lock["url"],
                    "quote": f"{lock['site']} lists {lock['business']}; the account names it too"})
    if lock.get("address") and _street_in([lock["address"]], text):
        out.append({"type": "record_address", "weight": 4, "url": lock["url"],
                    "quote": f"{lock['site']} lists {lock['address']}; the account names the same street"})
    elif town and len(town) > 2 and re.search(rf"\b{re.escape(town)}\b", text):
        out.append({"type": "record_town", "weight": 1, "url": lock["url"],
                    "quote": f"{lock['site']} lists {lock['location']}; the account names the same town"})
    return out


def not_searched(case) -> list[dict]:
    """ID lookups in the case's states that Hunt could not search (behind a human check), minus every one whose record
    Hunt already got another way; empty once a strong ID is locked. the owner (2026-12-05: "i dont want one"): never a list
    for her to work through, only a quiet note in the case's coverage (meta ids_not_searched, written by refresh). A board's `alternative` (map) names the sources that return the same licence
    without a check (NPI carries a doctor's state licence number); when one of them found a record that agrees with
    the subject, that board drops off. [{state, name, url}], state order."""
    from . import case_places, entries
    found = candidates(case)
    if found and found[0]["score"] >= STRONG:
        return []
    have = {c["source"] for c in found if c["score"] >= LOCK}
    states = {st for st, _ in case_places(case)} | {"US"}
    out = [{"state": e["state"], "name": e["name"], "url": e["url"]} for e in entries()
           if e["state"] in states and not e["county"] and e["type"] in ("license", "voter", "sex_offender", "inmate")
           and (e.get("human_check") or e["access"] == "captcha") and not have & set(e.get("alternative") or ())
           and not human_free(e)]
    return sorted({x["url"]: x for x in out}.values(), key=lambda x: (x["state"] == "US", x["state"], x["name"]))


def human_free(e: dict) -> bool:
    """A board whose whole roster Hunt reads without the check: a bulk file or open-data set (`alternative` naming a
    records table or a licences dataset, not a per-person source like NPI)."""
    return bool(set(e.get("alternative") or ()) & {"licences", "businesses", "voter", "ids_bulk", "ids_insurance"})


def same_person(case, lock: dict | None = None) -> dict[str, str]:
    """Records (and accounts) that are clearly the person of the locked ID, for rank to auto-link as set with the tie
    named. Clearly means
    the name agrees AND either the date of birth agrees (her file's, or the locked record's) or the street address is
    the locked record's (or her file's); nothing that contradicts (another middle name, another birth year) and nothing
    she marked "not him". {url: tie}, the locked record itself included."""
    lock = lock or _saved(case)
    if not lock:
        return {}
    subject, decided = _subject(case), case.decisions()
    rows = case.rows("select url, site, attrs from findings")
    own = next((json.loads(r["attrs"] or "{}") for r in rows if r["url"] == lock["url"]), {})
    dob = subject["dob"] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", subject["dob"] or "") else str(own.get("dob") or "")[:10]
    streets = [x for x in [lock.get("address") or own.get("address"), *subject["streets"]] if x]
    out = {lock["url"]: f"the locked {lock['kind']} itself"}
    for r in rows:
        a = json.loads(r["attrs"] or "{}")
        if r["url"] in out or decision(case, r["url"], decided) == "not him" or score(subject, a)[0] < 0:
            continue
        if dob and str(a.get("dob") or "")[:10] == dob:
            out[r["url"]] = f"the same name and date of birth ({long_date(dob)}) as the locked {lock['kind']}"
        elif streets and _street_in(streets, " ".join(str(a.get(k) or "") for k in ("address", "location", "business_address"))):
            out[r["url"]] = f"the same name and street address as the locked {lock['kind']}"
    return out
