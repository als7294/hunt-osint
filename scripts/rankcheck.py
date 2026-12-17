"""The offline yardstick for ranking: Hunt's own search.build() over the detective's synthetic test set (eval/cases*,
all made-up people on *.example hosts), scored against each case's answer.

    python scripts/rankcheck.py            # both sets, one line per trap
    python scripts/rankcheck.py selftest   # one case, asserts the numbers are sane

Each "match" case becomes a throwaway case: what she typed as seeds (names, dob, city, handles, emails), every account as
a finding a name search returned (fullname, location, bio, birthday, private). Then per case: is the true account
first; is it in the set (search.tier); is any decoy (a rule-out, a not-enough or a relative) in the set or likely.
Each account's posts go in the posts table, as if already collected; build() reads only what is stored.
"""

import asyncio
import glob
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-rankcheck-")
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)


def seeds_of(typed: dict):
    from hunt.seed import Seed
    out = [Seed("name", n) for n in typed["names"]] + ([Seed("dob", typed["dob"])] if typed.get("dob") else [])
    out += [Seed("location", typed["city"])] if typed.get("city") else []
    out += [Seed("username", h) for h in typed.get("handles") or []] + [Seed("email", e) for e in typed.get("emails") or []]
    return out


PEOPLE = "--people" in sys.argv  # type the person's relatives under "People they know", as Lena does from the TLO
ALIAS = "--alias" in sys.argv  # her other names only in the case file (a TLO's AKA lines), searched like the name
NO_ALIAS = "--no-alias" in sys.argv  # her other names not given at all
HISTORY = "--history" in sys.argv  # the person's address history as ids' address hits (meta address_hits), as a people-search page lists it
FOUND = "--found" in sys.argv  # nothing typed: Hunt's possible relatives, she confirms the right ones and rejects the rest


async def one(c: dict) -> dict:
    from hunt import geo, match, search
    from hunt.case import Case
    from hunt.seed import Finding, Seed
    case = Case(f"rank {c['id']}", "offline ranking check")
    typed = dict(c["typed"])
    if ALIAS or NO_ALIAS:  # keep the name and its middle-name form; the other names leave what she typed
        main = typed["names"][0]
        others = [n for n in typed["names"][1:] if match.name_similarity(n, main) < 90 and not match._contained(main, n)]
        typed["names"] = [n for n in typed["names"] if n not in others]
        if ALIAS:
            case.db.execute("insert or replace into meta values ('subject_file', ?)", (json.dumps({"aliases": others}),))
    case.add_seeds(seeds_of(typed), typed=True)
    if ALIAS:  # what search.run does at the start
        case.add_seeds([Seed("name", a) for a in search.file_aliases(case)], typed=True)
    if PEOPLE and (who := REPO / "eval" / "people" / f"{c['person']}.json").exists():
        from hunt import circle
        circle.set_known(case, "; ".join(f"{r['name']} ({r['relation']})" for r in json.loads(who.read_text())["relatives"]))
    if HISTORY and (who := REPO / "eval" / "people" / f"{c['person']}.json").exists():
        hits = [{"address": f"{x['address']}, {x['city']}, {x['state']}", "route": "people_search", "site": "a people-search site",
                 "url": f"https://people.example/{c['person']}", "quote": "", "past": bool(x.get("to"))}
                for x in json.loads(who.read_text())["addresses"]]
        case.db.execute("insert or replace into meta values ('address_hits', ?)", (json.dumps(hits),))
    by = Seed("name", c["typed"]["names"][0])
    for a in c["accounts"]:
        attrs = {"fullname": a["name"], "location": a["location"], "bio": a["bio"], "birthday": a["birthday"],
                 "private": a["private"], "followers_count": a["followers"], "username": a["handle"], "friends": a["friends"]}
        case.add_finding(Finding("eval", by, a["site"], a["url"], {k: v for k, v in attrs.items() if v not in (None, "")}))
        if a.get("posts"):
            from hunt import posts as _posts
            case.db.executescript(_posts.SCHEMA)
        for k, post in enumerate(a.get("posts") or []):  # as if collected: build() reads only what is already stored
            case.db.execute("insert into posts (source, account_url, url, posted_at, text, origin, fetched_at) "
                            "values ('eval', ?, ?, ?, ?, 'fetched', '')", (a["url"], f"{a['url']}/post/{k}", post["posted_at"], post["text"]))
    texts = sorted({c["typed"]["city"]} | {a["location"] for a in c["accounts"] if a["location"]})
    places = await geo.locate(texts)
    report = search.build(case, places)
    e = c["expect"]
    poss = report.get("possible_relatives") or []
    right = [r for r in poss if set(r["accounts"]) & set(e["relatives"])]
    if FOUND:  # her calls on the cards, then the search re-scores
        for r in poss:
            search.decide_relative(case, r, "her" if r in right else "not her")
        report = search.build(case, places)
    cs = report["candidates"]
    decoys = {d["url"] for d in e["not_same"]} | set(e["not_enough"]) | set(e["relatives"])
    true = set(e["same"])
    top = cs[0]["url"] if cs else None
    t = next((x for x in cs if x["url"] in true), None)
    return {"id": c["id"], "trap": c.get("trap") or "-", "top1": top in true, "tier": t["tier"] if t else "missing",
            "p": t["probability"] if t else 0.0, "likely": bool(t and search.in_person(t)),
            "false_set": sum(x["tier"] == "set" for x in cs if x["url"] in decoys),
            "false_likely": sum(search.in_person(x) for x in cs if x["url"] in decoys),
            "rel_total": len(e["relatives"]),
            "rel_found": len({a["url"] for r in report.get("relatives", []) for a in r["accounts"]} & set(e["relatives"])),
            "rel_wrong": len({a["url"] for r in report.get("relatives", []) for a in r["accounts"]} & true),
            "poss": len(poss), "poss_right": len(right),
            "decoy_over_true": sum(x["probability"] > (t["probability"] if t else 0) for x in cs if x["url"] in decoys)}


async def run(paths: list[str]) -> list[dict]:
    from hunt import geo

    async def no_net(*a, **k):  # offline: US towns come from the local GeoNames table, nothing else is asked
        raise ValueError("offline")
    geo._fetch = no_net
    out = []
    for p in paths:
        c = json.loads(Path(p).read_text())
        if c.get("kind") == "match":
            out.append(await one(c))
    return out


def summary(rows: list[dict], label: str):
    n = len(rows)
    pct = lambda k: f"{100 * sum(bool(r[k]) for r in rows) / n:.0f}%"
    tiers = Counter(r["tier"] for r in rows)
    print(f"{label:<14} {n:>4} cases | true first {pct('top1'):>4} | true likely {pct('likely'):>4} | true in set "
          f"{100 * tiers['set'] / n:.0f}% (maybe {100 * tiers['maybe'] / n:.0f}%, no {100 * tiers['no'] / n:.0f}%) | "
          f"cases with a decoy in the set {pct('false_set'):>4}, likely {pct('false_likely'):>4}, above the true one "
          f"{pct('decoy_over_true'):>4} | relatives' accounts found {sum(r['rel_found'] for r in rows)}/{sum(r['rel_total'] for r in rows)}, "
          f"true account called a relative's {sum(r['rel_wrong'] for r in rows)} | possible relatives offered "
          f"{sum(r['poss'] for r in rows)}, right {sum(r['poss_right'] for r in rows)}")


TIES = {"family": "same username family", "bio": "same bio phrase", "people": "same people in friends", "town": "same town",
        "email": "an email she typed"}


async def pair(c: dict, ties: tuple) -> dict:
    """--pairs: the true account confirmed ("That's them"), plus a second true account on another platform with a
    different picture and only `ties` to the first, beside two same-name decoys there; is the second one found first,
    and is it in the set?"""
    from hunt import geo, search
    from hunt.case import Case
    from hunt.seed import Finding, Seed
    case = Case(f"pair {c['id']} {'+'.join(ties) or 'none'}", "offline ranking check")
    case.add_seeds(seeds_of(c["typed"]), typed=True)
    by = Seed("name", c["typed"]["names"][0])
    t = next(a for a in c["accounts"] if a["url"] in c["expect"]["same"])
    phrase = f"restoring old wooden sailboats in {c['typed']['city'].split(',')[0]} every weekend"
    for a in c["accounts"]:
        attrs = {"fullname": a["name"], "location": a["location"], "bio": a["bio"] + (f" · {phrase}" if a is t and "bio" in ties else ""),
                 "username": a["handle"], "friends": a["friends"]}
        case.add_finding(Finding("eval", by, a["site"], a["url"], {k: v for k, v in attrs.items() if v not in (None, "")}))
    case.decide(t["url"], "him")
    name, h = t["name"], t["handle"].lstrip("@")
    second = {"url": f"https://other.example/{h}_media" if "family" in ties else "https://other.example/u81723",
              "fullname": name, "bio": phrase if "bio" in ties else "Coffee and good music",
              "friends": t["friends"] if "people" in ties else []} \
        | ({"location": c["typed"]["city"]} if "town" in ties else {}) | ({"email": c["typed"]["emails"][0]} if "email" in ties and c["typed"].get("emails") else {})
    decoys = [{"url": f"https://other.example/u{i}", "fullname": name, "bio": "Coffee and good music", "friends": []} for i in (5, 6)]
    far = "Fairbanks, AK" if "Alaska" not in c["typed"]["city"] and ", AK" not in c["typed"]["city"] else "Key West, FL"
    decoys.append({"url": f"https://other.example/{h}_life", "fullname": name, "bio": "Coffee and good music", "friends": [],
                   "location": far})  # a handle of the same family but another region: never in the set unasked
    size = 300 if "--small" in sys.argv else 50_000 if "--big" in sys.argv else None  # every Other account's followers
    for d in decoys + [second]:  # decoys first: a tie, not insertion order, must lift it
        case.add_finding(Finding("eval", by, "Other", d["url"], {k: v for k, v in d.items() if k != "url" and v}
                                 | ({"followers_count": size} if size else {})))
    places = await geo.locate(sorted({c["typed"]["city"], far} | {a["location"] for a in c["accounts"] if a["location"]}))
    report = search.build(case, places)
    other = [x for x in report["candidates"] if x["url"].startswith("https://other.example/")]
    other.sort(key=search._rank)
    s = next(x for x in other if x["url"] == second["url"])
    return {"first": other[0]["url"] == second["url"], "set": s["tier"] == "set",
            "decoy_set": any(x["tier"] == "set" for x in other if x is not s)}


async def pairs(paths: list[str]):
    from hunt import geo

    async def no_net(*a, **k):
        raise ValueError("offline")
    geo._fetch = no_net
    cases = [json.loads(Path(p).read_text()) for p in paths]
    cases = [c for c in cases if c.get("kind") == "match" and c["expect"]["same"]]
    import itertools
    combos = [()] + [(x,) for x in TIES] + [("family", x) for x in TIES if x != "family"] + [("bio", "people"), ("family", "bio", "people")]
    for ties in combos:
        rows = [await pair(c, ties) for c in cases]
        n = len(rows)
        print(f"{' + '.join(TIES[x] for x in ties) or 'no tie':<62} {n:>4} cases | second account first "
              f"{100 * sum(r['first'] for r in rows) / n:.0f}% | in the set {100 * sum(r['set'] for r in rows) / n:.0f}% | "
              f"a decoy in the set {100 * sum(r['decoy_set'] for r in rows) / n:.0f}%")


async def alias_one(c: dict, given: bool) -> dict:
    """--alias-pairs: her true account shows only her other name (a married or stage name) and her town; two accounts
    of that other name elsewhere and one of her own name elsewhere beside it. Is it first, and in the set?"""
    from hunt import geo, search
    from hunt.case import Case
    from hunt.seed import Finding, Seed
    p = json.loads((REPO / "eval" / "people" / f"{c['person']}.json").read_text())
    main, other = c["typed"]["names"][0], f"{p['first']} {'Okafor' if p['last'] != 'Okafor' else 'Lindqvist'}"
    case = Case(f"alias {c['id']} {given}", "offline ranking check")
    case.add_seeds([Seed("name", main), Seed("location", c["typed"]["city"])], typed=True)
    if given:
        case.db.execute("insert or replace into meta values ('subject_file', ?)", (json.dumps({"aliases": [other]}),))
        case.add_seeds([Seed("name", a) for a in search.file_aliases(case)], typed=True)
    rows = [("https://other.example/true", other, c["typed"]["city"]), ("https://other.example/d1", other, "Billings, MT"),
            ("https://other.example/d2", other, "Portland, ME"), ("https://other.example/d3", main, "Boise, ID")]
    for url, name, town in rows[1:] + rows[:1]:  # the true one last: a tie never wins on order
        case.add_finding(Finding("eval", Seed("name", name if given or name == main else main), "Other", url,
                                 {"fullname": name, "location": town}))
    places = await geo.locate(sorted({r[2] for r in rows}))
    cs = sorted((x for x in search.build(case, places)["candidates"] if x["url"].startswith("https://other.example/")),
                key=lambda x: -x["probability"])
    t = next(x for x in cs if x["url"] == "https://other.example/true")
    return {"first": cs[0] is t, "set": t["tier"] == "set", "likely": search.in_person(t), "p": t["probability"],
            "gap": t["probability"] - max(x["probability"] for x in cs if x is not t),
            "decoy": any(search.in_person(x) for x in cs if x is not t)}


async def alias_pairs(paths: list[str]):
    from hunt import geo

    async def no_net(*a, **k):
        raise ValueError("offline")
    geo._fetch = no_net
    cases = [c for c in (json.loads(Path(p).read_text()) for p in paths) if c.get("kind") == "match"
             and (REPO / "eval" / "people" / f"{c['person']}.json").exists()]
    for given in (False, True):
        rows = [await alias_one(c, given) for c in cases]
        n = len(rows)
        pct = lambda k: f"{100 * sum(r[k] for r in rows) / n:.0f}%"
        print(f"{'other name in her file' if given else 'other name not given':<24} {n:>4} cases | true first {pct('first')} | "
              f"likely {pct('likely')} | in the set {pct('set')} | a decoy likely {pct('decoy')} | its score {sum(r['p'] for r in rows) / n:.0%}, "
              f"ahead of the next by {sum(r['gap'] for r in rows) / n:+.0%}")


def main():
    if "--alias-pairs" in sys.argv:
        asyncio.run(alias_pairs(sorted(glob.glob(str(REPO / "eval" / "cases" / "*.json")))))
        return
    if "--pairs" in sys.argv:
        asyncio.run(pairs(sorted(glob.glob(str(REPO / "eval" / "cases" / "*.json")))))
        return
    if "selftest" in sys.argv:
        rows = asyncio.run(run([str(REPO / "eval/cases/C001.json")]))
        assert len(rows) == 1 and rows[0]["tier"] in ("set", "maybe", "no"), rows
        print("ok")
        return
    for name in ("cases", "cases_hard"):
        rows = asyncio.run(run(sorted(glob.glob(str(REPO / "eval" / name / "*.json")))))
        summary(rows, name)
        traps = defaultdict(list)
        for r in rows:
            traps[r["trap"]].append(r)
        if len(traps) > 1:
            for k, rs in sorted(traps.items()):
                summary(rs, f"  {k}")


if __name__ == "__main__":
    main()
