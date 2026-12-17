"""Live board for "lock in an ID": public figures with publicly known licences or federal custody, and made-up names as
negatives. Each runs the ID sources in a throwaway home, then lockin.lock_in(). Prints counts and the ID's kind only.

    uv run python scripts/ids_board.py            (reads go through the machine's shared exits budget)
"""

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("HUNT_EXITS_DB", str(Path.home() / "Hunt" / "exits.db"))  # the machine's one budget
os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-ids-board-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hunt.case import Case  # noqa: E402
from hunt.recordsmap import lockin  # noqa: E402
from hunt.seed import Seed  # noqa: E402
from hunt.sources import ids_boards, ids_national, licences, npi  # noqa: E402

SOURCES = [npi, licences, ids_national, ids_boards]
# (label, name, place, dob or "", expected: True = a public licence/custody record is known to exist)
BOARD = [
    ("doctor, NPI (GA)", "Sanjay Gupta", "Atlanta, GA", "", True),
    ("doctor, NPI (NY)", "Mehmet C Oz", "New York, NY", "", True),
    ("doctor, NPI (MD)", "Anthony S Fauci", "Bethesda, MD", "", True),
    ("doctor, TX Medical Board", "Peter J Hotez", "Houston, TX", "", True),
    ("attorney, NY OCA", "Rudolph W Giuliani", "New York, NY", "", True),
    ("broker, FINRA", "Jordan R Belfort", "New York, NY", "", True),
    ("federal inmate, BOP", "Ghislaine Maxwell", "Bryan, TX", "1961-12-25", True),
    ("federal inmate, BOP", "Elizabeth Holmes", "Bryan, TX", "1984-02-03", True),
    ("negative", "Zebulon Quarterfieldx", "Ocala, FL", "", False),
    ("negative", "Marisol Vantreckel", "Austin, TX", "1980-01-01", False),
    ("negative", "Ottoline Brackwater", "Newark, NJ", "", False),
]


async def one(i, label, name, place, dob, expected):
    c = Case.create(f"idsboard-{i}")
    seed = Seed("name", name)
    c.add_seeds([seed, Seed("location", place)] + ([Seed("dob", dob)] if dob else []))
    found, notes = 0, []
    for src in SOURCES:
        try:
            f, _, note = await asyncio.wait_for(src.search(seed), 120)
        except Exception as e:  # noqa: BLE001  a source down is a row in the board, not the end of it
            notes.append(f"{src.NAME} failed ({type(e).__name__})")
            continue
        for x in f:
            c.add_finding(x)
        found += len(f)
        if "refused" in note:
            notes.append(f"{src.NAME}: refused")
    lock = lockin.lock_in(c)
    if os.environ.get("IDS_DEBUG"):  # why the top records missed: scores and what agreed, never the numbers
        sub = lockin._subject(c)
        for f in c.rows("select source, attrs from findings")[:40]:
            import json as _j
            a = _j.loads(f["attrs"] or "{}")
            print("   ", f["source"], lockin.score(sub, a), bool(lockin._identifier(a)))
    return {"label": label, "expected": expected, "records": found, "with_id": len(lockin.candidates(c)),
            "locked": bool(lock), "kind": lock and lock["kind"], "strength": lock and lock["strength"],
            "agreed": lock and lock["agreed"], "notes": notes}


async def main():
    t = time.monotonic()
    rows = []
    for i, r in enumerate(BOARD):  # one person at a time: the budget paces each site anyway
        rows.append(await one(i, *r))
        x = rows[-1]
        print(f"{x['label']:28} records {x['records']:3}  with an ID {x['with_id']:3}  locked {str(x['locked']):5} "
              f"{x['kind'] or '':24} {x['strength'] or '':8} {','.join(x['agreed'] or [])} {'; '.join(x['notes'])}", flush=True)
    pos = [x for x in rows if x["expected"]]
    neg = [x for x in rows if not x["expected"]]
    print(f"\nlocked in: {sum(x['locked'] for x in pos)}/{len(pos)} known-licensed; false locks: "
          f"{sum(x['locked'] for x in neg)}/{len(neg)} made-up names; {time.monotonic() - t:.0f} s")


if __name__ == "__main__":
    asyncio.run(main())
