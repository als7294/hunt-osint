"""Every kind of clue Hunt can hold, in one list: what it is called, what it says, where it comes from.

The list is hunt/cluetypes.json (one object per type: type, group, label, means, source, direction for|against|both,
keeps, seen_as: where the code uses it, clue | reason | tie). It is the running list for people: docs/clues.md is
written from it (never by hand) and the app reads it at GET /api/clue-types. test_cluetypes.py fails when the code can
store a clue type the list doesn't name, or when docs/clues.md is stale, so a new clue can't ship unlisted. The same
page lists every source Hunt can ask (sources(): the registry in hunt/sources, GET /api/sources).

    uv run python -m hunt.cluetypes doc        # rewrite docs/clues.md
    uv run python -m hunt.cluetypes selftest
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
LIST = HERE / "cluetypes.json"
DOC = HERE.parent / "docs" / "clues.md"
GROUPS = ("Name and handle", "Place", "Birthday and age", "People around them", "Work", "Photos and face",
          "Links between accounts", "Posts and comments", "Public records", "Searches and listings", "Email and phone", "Her decision")
DIRECTIONS = {"for": "points to the person", "against": "points away", "both": "either way"}
# a clue dict in the code: "type": "x" near a weight or a quote (events and API payloads have neither)
LITERAL = re.compile(r'"type":\s*"([a-z_]+)"')
FSTRING = re.compile(r'"type":\s*f"([a-z_]+)\{')
NEAR = 300


def load() -> list[dict]:
    return [t | {"icon": icon(t["type"])} for t in json.loads(LIST.read_text())]


def by_type() -> dict[str, dict]:
    return {t["type"]: t for t in load()}


def describe(kind: str) -> dict | None:
    """The list's entry for a stored clue type, for a card or a report line; None for one the list doesn't know."""
    return by_type().get(kind)


def in_code() -> tuple[set[str], set[str]]:
    """(clue types the code names outright, prefixes of types it builds with an f-string), read from hunt/*.py.
    shortcut: reads source text, so a type built some other way (a variable) is missed; list it by hand if one appears."""
    from . import match
    exact, prefixes = set(match.CLUE_BITS), set()
    for f in HERE.rglob("*.py"):
        if f.name == "cluetypes.py":
            continue
        text = f.read_text()
        for m in LITERAL.finditer(text):
            around = text[max(0, m.start() - NEAR): m.end() + NEAR]
            if '"weight"' in around and ('"quote"' in around or '"url"' in around):
                exact.add(m[1])
        prefixes |= {m[1] for m in FSTRING.finditer(text)}
    return exact, prefixes


def missing() -> list[str]:
    """Clue types the code can store that the list doesn't name."""
    known = set(by_type())
    exact, prefixes = in_code()
    return sorted(t for t in exact if t not in known) + sorted(f"{p}*" for p in prefixes if not any(k.startswith(p) for k in known))


# The app's pictures (hunt/static/v2/icons): a clue's by the first word its type holds, a records source's by what it holds.
ICONS = (("relative", "users"), ("family", "users"), ("circle", "users"), ("crowd", "users"), ("birthday", "cake"), ("birth", "cake"),
         ("dob", "cake"), ("age", "cake"), ("face", "user"), ("photo", "image"), ("camera", "image"), ("vehicle", "image"),
         ("employer", "briefcase"), ("work", "briefcase"), ("linkedin", "briefcase"), ("city", "map-pin"), ("town", "map-pin"),
         ("place", "map-pin"), ("home", "map-pin"), ("address", "map-pin"), ("email", "mail"), ("identifier", "mail"),
         ("phone", "phone"), ("breach", "lock"), ("record", "file-text"), ("search", "search"), ("web", "search"),
         ("ai_link", "text"), ("bio", "text"), ("link", "link"), ("named_by", "link"), ("handle", "at-sign"),
         ("username", "at-sign"), ("variant", "at-sign"), ("name", "user"), ("nickname", "user"), ("confirmed", "eye"),
         ("unread", "eye"), ("post", "message-circle"), ("middle", "user"), ("licence", "file-text"), ("people", "users"),
         ("overlap", "users"), ("style", "text"), ("hours", "history"))
MANY_SITES = {"maigret", "wmn", "sherlock", "social_analyzer", "user_scanner", "holehe", "mailcat", "majors", "searxng", "sidedoor",
              "signedin", "phone", "ahmia", "leakcheck", "xposedornot", "hudsonrock", "wayback", "activity"}
# name prefix -> (record_kind, what it holds); the first that fits
RECORD_KINDS = (("courts", "court", "Court cases"), ("courtlistener", "court", "Court cases"), ("fmcsa", "carrier", "Motor carriers"),
                ("licences", "licence", "Licences"), ("boards", "licence", "Licensing boards"), ("discipline", "health", "Board actions"),
                ("npi", "health", "Health providers"), ("parcels", "property", "Property owned"), ("voter", "voter", "Voter rolls"),
                ("fec", "donor", "Campaign donations"), ("edgar", "company", "Company filings"), ("businesses", "company", "Businesses"),
                ("opencorporates", "company", "Company officers"), ("registries", "company", "Business registries"),
                ("ucc", "company", "Liens and filings"), ("census", "census", "Census records"), ("vitals", "vital", "Vital records"),
                ("knot", "vital", "Wedding registries"), ("ids_", "registry", "Public IDs"), ("statefiles", "registry", "State files"),
                ("florida", "registry", "Florida records"), ("athlinks", "other", "Race results"), ("ultrasignup", "other", "Race results"),
                ("usapl", "other", "Meet results"), ("crossfit", "other", "Competition ranks"), ("utr", "other", "Tennis ratings"),
                ("activity", "other", "Competition results"))
STATES = {"az": "Arizona", "ct": "Connecticut", "fl": "Florida", "ga": "Georgia", "mi": "Michigan", "oh": "Ohio", "ok": "Oklahoma",
          "pa": "Pennsylvania", "tx": "Texas", "wi": "Wisconsin", "nc": "North Carolina"}


def icon(kind: str) -> str:
    """The picture for a clue type: a comment or caption clue reads as a message, then by the fact it is about."""
    fact = kind.split("_", 1)[1] if kind.startswith(("post_", "learned_", "detective_", "record_", "doc_")) else kind
    return next((pic for word, pic in ICONS if word in fact), "message-circle" if kind.startswith("post_") else "check")


def sources() -> list[dict]:
    """Every source a search can ask, keyed as job events name it: [{name, label, kinds, what, group accounts | records |
    people | web | archive | contact, holds, and where they apply record_kind, state, site}]."""
    from . import search
    out = []
    for src in search.SOURCES:
        name = src.NAME
        said = (sys.modules.get(getattr(src, "__name__", ""), src).__doc__ or "").strip().split("\n")[0].strip()
        row = {"name": name, "kinds": sorted(src.KINDS), "what": said}
        rec = next((r for r in RECORD_KINDS if name.startswith(r[0])), None)
        st = re.fullmatch(r"courts_([a-z]{2})", name)
        one = search.STATE_SOURCES.get(name) or ({st[1].upper()} if st else set())
        if rec:
            row |= {"group": "people" if rec[0] == "knot" else "records", "record_kind": rec[1], "holds": rec[2]}
        elif name == "wayback":
            row |= {"group": "archive", "holds": "Old copies of pages"}
        elif name in ("searxng", "sidedoor"):
            row |= {"group": "web", "holds": "Web search"}
        elif set(src.KINDS) <= {"email", "phone"}:
            row |= {"group": "contact", "holds": "Email and phone checks"}
        else:
            row |= {"group": "accounts", "holds": "Accounts"}
        if len(one) == 1:
            row["state"] = next(iter(one))
        if row["group"] == "accounts" and name not in MANY_SITES:
            row["site"] = re.sub(r"_(signedin|account|free|people|threads)$", "", name)
        state = STATES.get(row.get("state", "").lower())
        row["label"] = f"{state} {rec[2].lower()}" if rec and state else rec[2] if rec else name.replace("_", " ").title()
        out.append(row)
    return sorted(out, key=lambda x: x["name"])


# record types in the records map -> the app's record pictures
MAP_KINDS = {"court": "court", "property": "property", "license": "licence", "voter": "voter", "business": "company", "ucc": "company",
             "marriage": "vital", "inmate": "registry", "sex_offender": "registry", "vehicle": "vehicle"}


def _leaves(package: str) -> int | None:
    """How many site modules an installed multi-site tool carries; None when it isn't installed here."""
    import importlib
    import pkgutil
    try:
        m = importlib.import_module(package)
        return sum(not x.ispkg for x in pkgutil.walk_packages(m.__path__, m.__name__ + "."))
    except Exception:  # noqa: BLE001  a tool that isn't installed on this machine just has no count
        return None


def everywhere() -> dict:
    """Every place Hunt can look, not only the search registry: {sources: [...], counts: {...}, total}. Beyond sources():
    each records-map site the source-finder can reach (state, county, record_kind, access, url; via "source-finder"),
    the people-search sites, the web and picture search engines, the platforms whose posts and comments are read, the
    side door's and the circle's sites, and the recovery pages. A row that sends no job event of its own says `via`.
    Sites inside a multi-site tool are counted on that tool's row (`sites`), not listed."""
    from . import circle, collect, peoplesearch, photosearch, recordsmap, recovery, sidedoor, websearch
    from .sources import maigret
    rows = sources()
    inside = {"maigret": maigret.TOP_SITES, "holehe": _leaves("holehe.modules"), "user_scanner": _leaves("user_scanner")}
    for r in rows:
        if inside.get(r["name"]):
            r["sites"] = inside[r["name"]]
    seen = set()
    for e in recordsmap.entries():
        if e.get("type") in recordsmap.FACT_TYPES or e.get("access") == "none" or not e.get("url") or e["url"] in seen:
            continue  # a law about booking photos is a fact, and a record with no page online is nowhere to look
        seen.add(e["url"])
        rows.append({"name": e["url"], "label": e["name"], "group": "records", "record_kind": MAP_KINDS.get(e["type"], "other"),
                     "holds": str(e["type"]).replace("_", " ").capitalize(), "state": e["state"], "county": e.get("county") or None,
                     "access": e["access"], "via": "source-finder"})
    def more(names, via, group, holds):
        rows.extend({"name": f"{via}:{str(n).lower()}", "label": str(n), "group": group, "holds": holds, "via": via} for n in names)
    more(peoplesearch.SITES, "people_search", "people", "People-search pages")
    more(websearch.ENGINES, "websearch", "web", "Web search")
    more(photosearch.ENGINES, "photosearch", "web", "Picture search")
    more(collect.NAMES.values(), "collect", "accounts", "Posts and comments")
    more([v[0] for v in sidedoor.SITES.values()], "sidedoor", "web", "Site search through a search engine")
    more([n for n, _ in circle.SITES], "circle", "people", "Relatives' and friends' accounts")
    more(recovery.SITES, "recovery", "contact", "Masked recovery hints")
    counts = {"search registry": len(sources()), "records map": len(seen), "other readers": len(rows) - len(sources()) - len(seen),
              "sites inside tools": sum(v for v in inside.values() if v)}
    return {"sources": rows, "counts": counts, "total": len(rows) + counts["sites inside tools"]}


def doc() -> str:
    """the project notes, written from the list."""
    rows = load()
    out = ["# Every clue Hunt can hold, and every source it can ask", "",
           "Written from `hunt/cluetypes.json` and the source registry by `python -m hunt.cluetypes doc`: change those, not "
           "this file. A clue never says an account is the person's; it says what a page shows. The score adds them up, and "
           "the investigator decides.", "", f"## Clues ({len(rows)})", ""]
    for group in GROUPS:
        mine = sorted((t for t in rows if t["group"] == group), key=lambda t: t["label"].lower())
        if not mine:
            continue
        out += [f"### {group} ({len(mine)})", "", "| Clue | What it says | Where it comes from | Direction | Stored as |", "|---|---|---|---|---|"]
        out += [f"| {t['label']} | {t['means']} | {t['source']} | {DIRECTIONS[t['direction']]} | `{t['type']}` |" for t in mine]
        out.append("")
    srcs = sources()
    out += [f"## Sources ({len(srcs)})", "", "Each is asked about the kinds of thing it can search. `hunt/coverage.py` keeps track, per "
            "case, of which were asked about what, and runs the ones still owed when nothing is in the set.", "",
            "| Source | Asked about | What it is |", "|---|---|---|"]
    out += [f"| `{x['name']}` ({x['label']}) | {', '.join(x['kinds'])} | {x['what'].replace('|', '/')} |" for x in srcs]
    ev = everywhere()
    by = {}
    for x in ev["sources"]:
        if x.get("via") == "source-finder":
            by.setdefault(x["holds"], set()).add(x["state"])
            by.setdefault(x["holds"] + "#n", []).append(1)
    out += ["", f"## Everywhere Hunt can look ({ev['total']:,})", "",
            "The search registry above, plus " + ", ".join(f"{v:,} {k}" for k, v in ev["counts"].items() if k != "search registry")
            + ". The records map's sites, by what they hold:", "", "| Record | Sites | States |", "|---|---|---|"]
    out += [f"| {k} | {len(by[k + '#n']):,} | {len(v)} |" for k, v in sorted(by.items(), key=lambda kv: -len(by.get(kv[0] + "#n", []))) if not k.endswith("#n")]
    return "\n".join(out) + "\n"


def selftest():
    rows = load()
    assert rows and len({t["type"] for t in rows}) == len(rows), "a type is listed twice"
    for t in rows:
        assert set(t) >= {"type", "group", "label", "means", "source", "direction"}, t
        assert t["group"] in GROUPS and t["direction"] in DIRECTIONS and t["label"] and t["means"], t
        assert not re.search(r"is theirs|belongs to|confirm|prove|verified|fake|contradict|able to", t["means"], re.I), t  # her wording rule
    assert len({t["label"] for t in rows}) == len(rows), "two clue types share a label"
    assert not missing(), f"clue types in the code that hunt/cluetypes.json doesn't list: {missing()}"
    assert not DOC.exists() or DOC.read_text() == doc(), "docs/clues.md is stale: run python -m hunt.cluetypes doc"
    print(f"cluetypes selftest ok: {len(rows)} types listed")


if __name__ == "__main__":
    if sys.argv[1:] == ["doc"]:
        DOC.write_text(doc())
        print(f"wrote {DOC}")
    elif sys.argv[1:] == ["selftest"]:
        selftest()
