"""Lock-in from the Florida voter roll on a made-up case: name + age + "Orlando, FL", against a made-up file in the
Division's 38-column layout (Orange and Seminole counties, namesakes of other ages and towns, one true voter in Winter
Park with two others at the same address). Prints counts only: voters found, what locked, who the household lists.

    uv run python scripts/voter_lockin.py
"""

import asyncio
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-voter-lockin-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hunt.case import Case  # noqa: E402
from hunt.recordsmap import lockin  # noqa: E402
from hunt.seed import Seed  # noqa: E402
from hunt.sources import voter  # noqa: E402

born = date.today().year - 24


def row(county, vid, last, first, middle, addr, city, zip_, dob):
    r = [""] * 38
    r[0], r[1], r[2], r[4], r[5], r[6], r[7], r[9], r[11] = county, vid, last, first, middle, "N", addr, city, zip_
    r[21], r[22], r[28] = dob, "01/02/2020", "ACT"
    return "\t".join(r)


lines = {"ORA": [], "SEM": []}
n = 0
for county, city in (("ORA", "ORLANDO"), ("ORA", "APOPKA"), ("SEM", "SANFORD")):  # namesakes: other birth years
    for y in (1958, 1971, 1985, born + 6):
        n += 1
        lines[county].append(row(county, str(100 + n), "VELL", "DORIAN", "", f"{n} Pine St", city, "32801", f"05/05/{y}"))
lines["ORA"] += [row("ORA", "900", "VELL", "DORIAN", "K", "12 Lake Ave", "WINTER PARK", "32789", f"04/01/{born}"),
                 row("ORA", "901", "VELL", "MARA", "", "12 Lake Ave", "WINTER PARK", "32789", "02/02/1970"),
                 row("ORA", "902", "VELL", "OTIS", "", "12 Lake Ave", "WINTER PARK", "32789", "03/03/1968")]
d = voter.DIR / "FL"
d.mkdir(parents=True)
for c, ls in lines.items():
    (d / f"{c}_20261016.txt").write_text("\n".join(ls) + "\n", encoding="latin-1")
m = asyncio.run(voter.update("FL"))
print(f"made-up FL file: {m['rows']} rows in {m['files']} county files")

c = Case.create("voter-lockin")
seeds = [Seed("name", "Dorian Vell"), Seed("age", "24"), Seed("location", "Orlando, FL")]
c.add_seeds(seeds)
found, _, note = asyncio.run(voter.search(seeds[0], seeds[1:]))
for f in found:
    c.add_finding(f)
print(f"voter search: {len(found)} kept ({note.split(': ', 1)[-1]})")
lock = lockin.lock_in(c)
print(f"lock-in: {'voter ' + lock['identifier'] if lock else 'none'}" + (f" ({', '.join(lock['agreed'])})" if lock else ""))
hh = voter.household(lock["url"]) if lock else []
print(f"household at the locked address: {len(hh)} other voters (possible relatives)")
assert lock and lock["identifier"] == "900" and len(hh) == 2, (lock, hh)
print("ok")
