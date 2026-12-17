"""Bench for lock-in on made-up cases (offline, every person invented): how often it locks the true record, how often it
locks a namesake, how often it locks nothing. Each case has the subject's seeds (and sometimes her documents' subject
file and a hometown), one true record carrying an identifier, and 0-3 namesake records, with the variations real records
show: nicknames, middle names on one side only, maiden names and aliases, hyphenated surnames, the record in the hometown
rather than the current town, a birth year or an age instead of a date of birth, a street address.

    uv run python scripts/lockin_bench.py [cases=400] [seed=7]
"""

import json
import os
import random
import sys
import tempfile
from collections import Counter
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-lockin-bench-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hunt.case import Case  # noqa: E402
from hunt.recordsmap import lockin  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

FIRST = [("William", "Bill"), ("Robert", "Bob"), ("Elizabeth", "Liz"), ("Katherine", "Kate"), ("Michael", "Mike"),
         ("Jennifer", "Jen"), ("Richard", "Rick"), ("Margaret", "Peggy"), ("Thomas", "Tom"), ("Patricia", "Trish"),
         ("Daniel", "Dan"), ("Susan", "Sue"), ("Joseph", "Joe"), ("Deborah", "Debbie"), ("Anthony", "Tony")]
LAST = ["Quillard", "Vantreck", "Morrowind", "Ashgrove", "Pellham", "Okonedo", "Strand", "Delacroix", "Haverly", "Brisco",
        "Tamsin", "Corvane", "Ellery", "Fairbourne", "Ravell"]
MIDDLE = ["James", "Ann", "Lee", "Marie", "Ray", "Lynn", "Paul", "Grace"]
TOWNS = [("Ocala", "FL"), ("Tampa", "FL"), ("Macon", "GA"), ("Austin", "TX"), ("Fresno", "CA"), ("Toledo", "OH"),
         ("Boise", "ID"), ("Salem", "OR"), ("Mesa", "AZ"), ("Akron", "OH"), ("Tulsa", "OK"), ("Reno", "NV")]
YEAR = 2026


def make(rng: random.Random, i: int) -> tuple[Case, str, dict]:
    full, nick = rng.choice(FIRST)
    last, middle = rng.choice(LAST), rng.choice(MIDDLE)
    town, st = rng.choice(TOWNS)
    home = rng.choice([t for t in TOWNS if t != (town, st)])
    dob = f"{rng.randint(1955, 2000)}-{rng.randint(1, 12):02}-{rng.randint(1, 28):02}"
    v = {"nick": rng.random() < .3, "seed_middle": rng.random() < .4, "rec_middle": rng.random() < .5,
         "maiden": rng.random() < .15, "hyphen": rng.random() < .1, "hometown": rng.random() < .2,
         "dob_seed": rng.random() < .6, "doc": rng.random() < .35, "address": rng.random() < .25,
         "rec_fact": rng.choice(["town", "town", "year", "age", "none", "dob"]),
         "absent": rng.random() < .25}  # namesake negatives: her subject has no record here, only people sharing the name
    c = Case.create(f"bench-{i}")
    seed_first = nick if v["nick"] else full
    seed_name = f"{seed_first} {middle} {last}" if v["seed_middle"] else f"{seed_first} {last}"
    rec_last = last
    doc = {}
    if v["maiden"]:  # her file lists a maiden name; the licence was issued under it
        rec_last = rng.choice([x for x in LAST if x != last])
        doc["aliases"] = [rec_last]
    if v["hyphen"]:  # the record joins two surnames
        rec_last = f"{last}-{rng.choice([x for x in LAST if x != last])}"
    seeds = [Seed("name", seed_name), Seed("location", f"{town}, {st}")]
    if v["dob_seed"]:
        seeds.append(Seed("dob", dob))
    street = f"{rng.randint(10, 9999)} {rng.choice(['Oak', 'Elm', 'Pine', 'Main', 'Lake'])} St"
    if v["doc"]:  # her documents: the full name with middle, the DOB, the address
        doc.update(name=f"{full} {middle} {last}", dob=dob, address=street, city=town, state=st)
    if v["hometown"]:
        c.db.execute("insert or replace into meta values ('hometown', ?)", (json.dumps({"place": f"{home[0]}, {home[1]}"}),))
    if doc:
        c.db.execute("insert or replace into meta values ('subject_file', ?)", (json.dumps(doc),))
    c.add_seeds(seeds)
    where = home if v["hometown"] else (town, st)
    rec = {"fullname": f"{full} {middle[0] if v['rec_middle'] else ''} {rec_last}".replace("  ", " "), "licence_number": f"T{i}"}
    fact = v["rec_fact"]
    if fact == "town":
        rec["location"] = f"{where[0]}, {where[1]}"
    elif fact == "year":
        rec["year_of_birth"], rec["location"] = dob[:4], f"{rng.choice(TOWNS)[0]}, {where[1]}"
    elif fact == "age":
        rec["age"], rec["location"] = str(YEAR - int(dob[:4])), f"{rng.choice(TOWNS)[0]}, {where[1]}"
    elif fact == "dob":
        rec["dob"] = dob
    if v["address"]:
        rec["address"], rec["location"] = street, f"{town}, {st}"
    if not v["absent"]:
        c.add_finding(Finding("licences", seeds[0], "Bench board", f"https://bench.example/true/{i}", rec))
    for k in range(rng.randint(1 if v["absent"] else 0, 3)):  # namesakes: same name, elsewhere or another birth year
        t2 = rng.choice([t for t in TOWNS if t not in ((town, st), home)])
        ns = {"fullname": f"{full} {rng.choice(MIDDLE)[0] if rng.random() < .5 else ''} {last}".replace("  ", " "),
              "licence_number": f"N{i}-{k}", "location": f"{t2[0]}, {t2[1]}"}
        if rng.random() < .4:
            ns["year_of_birth"] = str(int(dob[:4]) + rng.choice([-9, -4, 5, 11]))
        if v["absent"] and k == 0:  # the hard namesakes: same birth year in another state, or a neighbour town, no year
            far = rng.choice([t for t in TOWNS if t[1] not in (st, home[1])])
            ns["fullname"] = f"{full} {last}"
            ns["location"], kind = (f"{far[0]}, {far[1]}", "twin") if rng.random() < .5 else (f"{t2[0]}, {st}", "same state")
            ns.pop("year_of_birth", None)
            if kind == "twin":
                ns["year_of_birth"] = dob[:4]
            v["namesake"] = kind
        c.add_finding(Finding("licences", seeds[0], "Bench board", f"https://bench.example/namesake/{i}/{k}", ns))
    knows_dob = v["dob_seed"] or v["doc"]
    knows_middle = v["seed_middle"] or v["doc"]
    v["achievable"] = bool(("location" in rec and (rec["location"].split(",")[0] in (town, home[0] if v["hometown"] else None)))
                           or (fact in ("year", "age", "dob") and knows_dob) or v["address"]
                           or (v["rec_middle"] and knows_middle))
    return c, (None if v["absent"] else f"T{i}"), v


def main(n: int = 400, seed: int = 7):
    rng, out, why = random.Random(seed), Counter(), Counter()
    for i in range(n):
        c, truth, v = make(rng, i)
        lock = lockin.lock_in(c, save=False)
        got = "right" if lock and lock["identifier"] == truth else "WRONG" if lock else "none"
        if v["absent"]:  # namesake negatives: locking nothing is right
            out["neg"] += 1
            out["neg_wrong"] += got == "WRONG"
            if got == "WRONG":
                why[f"namesake locked:{v.get('namesake')}" + (":dob known" if v["dob_seed"] or v["doc"] else "")] += 1
            continue
        out[got] += 1
        out["achievable"] += v["achievable"]
        out["right_of_achievable"] += got == "right" and v["achievable"]
        if got != "right":
            for k, x in ({} if not v["achievable"] and got == "none" else v).items():
                if x is True or k == "rec_fact":
                    why[f"{got}:{k}={x}" if k == "rec_fact" else f"{got}:{k}"] += 1
    print(f"{out['neg']} namesake-only cases (the subject has no record, 1-3 people share the name, one with the same "
          f"birth year in another state or in the same state): locked a namesake {out['neg_wrong']}")
    n -= out["neg"]
    print(f"{n} made-up cases: locked right {out['right']} ({out['right'] / n:.0%}), locked a namesake {out['WRONG']}, "
          f"none {out['none']}; of {out['achievable']} cases whose record agrees on a pinning fact, locked "
          f"{out['right_of_achievable']} ({out['right_of_achievable'] / max(1, out['achievable']):.0%})")
    print("misses by variation:", dict(why.most_common(12)))


if __name__ == "__main__":
    main(*(int(a) for a in sys.argv[1:3]))
