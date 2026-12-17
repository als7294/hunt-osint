"""Every place a page ties to its person, as one kind of fact for rank's running "possible current area":

    {kind: "place", value: {place, city, state, role, date, person?}, quote, url, where, confidence, by}

role   lives (says they live there now), lived (a past address), from (hometown), born, school, work, visited (a post's
       check-in or place tag), record_address (an address on a court/property/jail record), relative (where a relative
       lives), mentioned (a town the text names, no role stated)
date   ISO with its year when the page dates it: a post's date, an address's to/from, an article's date or an obituary's
       date of death for "lives"; else None
person the listing index on a results page (several people on one page)

Derived from the facts the readers already made (home, address, employer, relative, post, record, and the text's own
place mentions), so every reader emits places without knowing about them.
"""

import re

from .. import profile
from .schema import fact
from .text import address, iso

ROLES = ("lives", "lived", "from", "born", "school", "work", "visited", "record_address", "relative", "mentioned")
ADDRESS_COLS = re.compile(r"(?i)\b(address|situs|site|property location|location)\b")
DATE_COLS = re.compile(r"(?i)\b(date|filed|sale|booked|booking|recorded)\b")


AP = {"ala": "AL", "ariz": "AZ", "ark": "AR", "calif": "CA", "colo": "CO", "conn": "CT", "del": "DE", "fla": "FL", "ga": "GA",
      "ill": "IL", "ind": "IN", "kan": "KS", "ky": "KY", "la": "LA", "md": "MD", "mass": "MA", "mich": "MI", "minn": "MN",
      "miss": "MS", "mo": "MO", "mont": "MT", "neb": "NE", "nev": "NV", "n.h": "NH", "n.j": "NJ", "n.m": "NM", "n.y": "NY",
      "n.c": "NC", "n.d": "ND", "okla": "OK", "ore": "OR", "pa": "PA", "r.i": "RI", "s.c": "SC", "s.d": "SD", "tenn": "TN",
      "vt": "VT", "va": "VA", "wash": "WA", "w.va": "WV", "wis": "WI", "wyo": "WY"}  # newspapers' state abbreviations


def split(s: str) -> tuple[str | None, str | None]:
    """'Tulsa, OK' / 'Tulsa, Oklahoma, United States' / 'Broken Arrow OK' / 'Ocala' → (city, state code or None)."""
    parts = [p.strip(" .") for p in re.split(r",", str(s or "")) if p.strip(" .")]
    parts = [p for p in parts if p.lower() not in ("united states", "usa", "us")]
    if len(parts) == 1 and (m := re.fullmatch(r"(.+?)\s+([A-Z]{2})", parts[0])) and m[2].lower() in profile.STATES:
        parts = [m[1], m[2]]  # "Broken Arrow OK"
    if not parts:
        return None, None
    last = parts[-1].strip()
    code = last.upper() if last.lower() in profile.STATES else profile.US.get(last.lower()) or AP.get(last.lower().rstrip("."))
    if code:
        city = parts[-2] if len(parts) >= 2 else None
        return (re.sub(r"\s+\d{5}(-\d{4})?$", "", city).strip() if city else None), code
    return parts[0], None


def _one(place: str, role: str, date, src: dict, city=None, state=None) -> dict | None:
    if not city and not state:
        city, state = split(place)
    if not city and not state:
        return None
    city = city.title() if city and city.isupper() else city  # "TULSA" (records, TLO) → "Tulsa"
    named = ", ".join(x for x in (city, state) if x)
    v = {"place": named, "city": city, "state": state, "role": role, "date": date}
    if src.get("person") is not None:
        v["person"] = src["person"]
    f = fact("place", v, src.get("place_quote") or src.get("quote"), src.get("where", ""), src.get("by", "text"), src.get("confidence"))
    if src.get("person") is not None:
        f["person"] = src["person"]
    return f


def derive(facts: list[dict], page_type: str) -> list[dict]:
    """The place facts for a page: its own place mentions given their role, plus a place for every fact that holds one."""
    as_of = next((f["value"] for k in ("death", "published") for f in facts if f["kind"] == k), None)
    out, rest = [], []
    for f in facts:
        k, v = f["kind"], f["value"]
        if k == "place" and isinstance(v, str):  # the text's own mentions: their role came with them ("from", "lived")
            role = f.get("role") or "mentioned"
            when = iso(f["date"]) if f.get("date") else as_of if role == "lives" and page_type in ("obituary", "article") else None
            out.append(_one(v, role, when, f))
            continue
        rest.append(f)
        if k == "home":
            out.append(_one(v, "lives", as_of if page_type in ("obituary", "article") else None, f))
        elif k == "address" and isinstance(v, dict):
            # a street address is theirs only on a page about them: an obituary's or a story's is the chapel's, the venue's
            role = ("record_address" if page_type == "record" else "lived" if v.get("past") else "lives") \
                if page_type in ("person", "document", "profile", "record") else "mentioned"
            out.append(_one(v.get("address", ""), role, iso(v.get("to") or "") or iso(v.get("from") or ""), f,
                            v.get("city"), v.get("state")))
        elif k in ("relative", "associate") and isinstance(v, dict) and v.get("city"):
            out.append(_one(v["city"] + (f", {v['state']}" if v.get("state") else ""), "relative", None, f))
        elif k == "employer" and f.get("city"):
            out.append(_one(f["city"], "work", None, f))
        elif k == "school" and f.get("city"):
            out.append(_one(f["city"], "school", None, f))
        elif k == "post" and isinstance(v, dict) and v.get("location"):
            out.append(_one(v["location"], "visited", v.get("posted_at"), {**f, "place_quote": v["location"]}))  # its place tag
        elif k == "record" and isinstance(v, dict):
            when = next((iso(c) for h, c in v.items() if DATE_COLS.search(h) and iso(c)), None)
            for h, c in v.items():
                if ADDRESS_COLS.search(h) and (a := address(c) or (c if "," in c else None)):
                    a = a if isinstance(a, dict) else {"address": a}
                    out.append(_one(a["address"], "record_address", when, f, a.get("city"), a.get("state")))
    had = [f for f in rest if f["kind"] == "place"]  # places from an earlier pass are weighed with the new ones
    rest = [f for f in rest if f["kind"] != "place"]
    out = had + [p for p in out if p]
    key = lambda p: (str(p["value"]["city"]).lower(), p["value"]["state"], p["value"]["role"], p["value"].get("person"))
    dated = {key(p) for p in out if p["value"]["date"]}
    out = [p for p in out if p["value"]["date"] or key(p) not in dated]  # the same place undated adds nothing
    spot = lambda p: (str(p["value"]["city"]).lower(), p["value"]["state"], p["value"].get("person"))
    roled = {spot(p) for p in out if p["value"]["role"] != "mentioned"}
    for p in out:  # the town of the one who died: a hometown lead for their family (the lead's call), not anyone's current area
        if page_type == "obituary" and p["value"]["role"] in ("lives", "born"):
            p["value"]["when"] = "hometown"
    return rest + [p for p in out if p["value"]["role"] != "mentioned" or spot(p) not in roled]  # a bare mention adds nothing then
