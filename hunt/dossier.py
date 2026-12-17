"""The profile so far: every fact Hunt holds about the person, with where each was seen.

One list built from the file (what she typed), the accounts and records in the person (her choices and the set), the
clues on them (a caption, a comment, a record's own fields) and what a chosen account taught. The same fact from two
places is one row with two sources, so a fact stands firmer as more clues agree: "in the file", "seen in 3 places",
"seen once". Describe only: a row says where a value was seen, never that it is true. Read only, no network, no model.

    facts(case, report) -> [{kind, value, in_file, seen, standing, sources: [{url, site, where}]}]

    uv run python -m hunt.dossier selftest
"""

import re
import sys
from urllib.parse import urlsplit

from . import match

KINDS = ("name", "birthday", "place", "employer", "email", "phone", "handle", "relative")
SEED_KIND = {"name": "name", "location": "place", "address": "place", "employer": "employer", "email": "email", "phone": "phone",
             "username": "handle", "dob": "birthday"}
CLUE_KIND = {"birthday": "birthday", "town": "place", "city": "place", "address": "place", "employer": "employer", "relative": "relative",
             "family": "relative", "name": "name", "nickname": "name", "handle": "handle"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _key(kind: str, value: str) -> str:
    v = re.sub(r"\s+", " ", str(value)).strip().lower()
    return re.sub(r"\D", "", v)[-10:] if kind == "phone" else v.lstrip("@") if kind == "handle" else v


def facts(case, report: dict) -> list[dict]:
    from .report import _record
    rows: dict[tuple, dict] = {}

    def see(kind, value, url, site, where):
        value = str(value or "").strip()
        if not value or len(value) > 120:
            return
        r = rows.setdefault((kind, _key(kind, value)), {"kind": kind, "value": value, "in_file": False, "sources": []})
        if where == "the file":
            r["in_file"] = True
        elif url and not any(s["url"] == url for s in r["sources"]):
            r["sources"].append({"url": url, "site": site, "where": where})

    for s in case.seeds():
        if s.kind in SEED_KIND:
            see(SEED_KIND[s.kind], s.value, "", "", "the file")
    employers = [s.value for s in case.seeds() if s.kind == "employer"]
    for c in report.get("candidates") or []:
        if c.get("decision") != "him" and c.get("tier") != "set":
            continue  # only what she chose or the set holds: a look-alike still undecided teaches the profile nothing
        a, url, site = c["attrs"], c["url"], c.get("site") or ""
        record = bool(_record(c))
        where = "a record" if record else "the profile"
        bio = " ".join(str(a.get(k) or "") for k in match.BIO_KEYS).lower()
        for e in employers:  # the bio names an employer the file holds
            if len(e) >= 4 and e.lower() in bio:
                see("employer", e, url, site, "the profile's bio")
        see("name", a.get("fullname") or a.get("name"), url, site, where)
        see("place", match.place_text(a), url, site, where)
        for k in match.EMPLOYER_KEYS:
            see("employer", a.get(k) if isinstance(a.get(k), str) else "", url, site, where)
        for p in match.phones(a):
            see("phone", p, url, site, where)
        for e in EMAIL.findall(" ".join(str(a.get(k) or "") for k in ("email", "emails", "bio", "description"))):
            see("email", e, url, site, where)
        for k in match.DOB_KEYS:
            see("birthday", a.get(k) if isinstance(a.get(k), (str, int)) else "", url, site, where)
        if not record and urlsplit(url).path.strip("/") and (h := url.rstrip("/").split("/")[-1].lstrip("@")):
            see("handle", h, url, site, "the profile's address")
        for k in a.get("clues") or []:  # what a post, a comment or a record's own fields showed
            if isinstance(k, dict) and k.get("url") and float(k.get("weight") or 0) > 0:
                kind = CLUE_KIND.get(str(k.get("type") or "").split("_", 1)[-1])
                if kind:
                    see(kind, k.get("quote"), k["url"], site, "a comment" if k.get("on") == "comment" else "a post" if str(k.get("type")).startswith("post_") else "a page")
    out = []
    for r in rows.values():
        hosts = {urlsplit(s["url"]).netloc for s in r["sources"]}  # two pages of one site are one place
        r["seen"] = len(hosts)
        r["standing"] = ("in the file" + (f", and seen in {len(hosts)} place{'s' * (len(hosts) != 1)}" if hosts else "")) if r["in_file"] \
            else f"seen in {len(hosts)} places" if len(hosts) > 1 else "seen once"
        if r["in_file"] or r["sources"]:
            out.append(r)
    return sorted(out, key=lambda r: (KINDS.index(r["kind"]), not r["in_file"], -r["seen"], r["value"].lower()))


def selftest():
    from types import SimpleNamespace as NS
    from .seed import Seed
    case = NS(seeds=lambda: [Seed("name", "Kestrel Vane"), Seed("employer", "Brightline Roofing"), Seed("dob", "1986-03-14")])
    acct = lambda url, site, **attrs: {"url": url, "site": site, "kind": "account", "decision": "him", "tier": "set", "found_by": ["maigret"],
                                       "attrs": attrs}  # noqa: E731
    report = {"candidates": [
        acct("https://instagram.example/kv88/", "Instagram", fullname="Kestrel Vane", location="Ocala, FL", bio="Brightline Roofing",
             clues=[{"type": "post_relative", "weight": 5.0, "url": "https://instagram.example/p/1/", "quote": "happy birthday mom @ines.v", "on": "comment"},
                    {"type": "post_town", "weight": -4.0, "url": "https://instagram.example/p/2/", "quote": "moved to Denver"}]),
        acct("https://facebook.example/kestrel.vane", "Facebook", fullname="Kestrel Vane", location="Ocala, FL", employer="Brightline Roofing"),
        {"url": "https://x.example/other", "site": "X", "kind": "account", "decision": None, "tier": "no", "probability": 0.1, "found_by": ["maigret"], "attrs": {"fullname": "Kes V", "location": "Reno, NV"}}]}
    got = {(f["kind"], f["value"]): f for f in facts(case, report)}
    assert got[("name", "Kestrel Vane")]["standing"] == "in the file, and seen in 2 places", got[("name", "Kestrel Vane")]
    assert got[("place", "Ocala, FL")]["standing"] == "seen in 2 places" and not got[("place", "Ocala, FL")]["in_file"]
    assert got[("employer", "Brightline Roofing")]["seen"] == 2 and got[("employer", "Brightline Roofing")]["in_file"]  # a bio and a field
    assert got[("relative", "happy birthday mom @ines.v")]["sources"][0]["where"] == "a comment"
    assert ("place", "Reno, NV") not in got and not any("Denver" in v for _, v in got), "only the person's accounts, and no clue against, feed the profile"
    assert got[("birthday", "1986-03-14")]["standing"] == "in the file"
    print("dossier selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        selftest()
