"""Live board: the source-finder on every state's free licence page in the records map, with one common name. Prints
per page what happened (rows read, searched with none, no name search, wants more, a human check, an error) and writes
the result into a JSON beside the log for marking the map. Counts only; never prints a row.

    uv run python scripts/licence_board.py [out.json]      (a throwaway home; the finder paces each site itself)
"""

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-licence-board-")
os.environ.setdefault("HUNT_FINDER_GAP", "3")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hunt import recordsmap as rm  # noqa: E402
from hunt.recordsmap import finder, readers  # noqa: E402

NAME = "Michael Smith"  # common in every state: a working name search returns rows
AT_ONCE = 3


def outcome(r: dict) -> str:
    if r.get("needs_human"):
        return "human check"
    if r.get("rows"):
        return "reads"
    if r.get("error"):
        e = r["error"]
        return "no name search" if "no name search" in e else "wants more" if "wants more" in e else f"error: {e[:60]}"
    return "searched, none"


async def main(out: Path):
    pages = [e for e in rm.entries() if e["type"] == "license" and not e["county"] and e["state"] != "US"
             and readers.for_entry(e) == "Any name search"]
    gate, got, t = asyncio.Semaphore(AT_ONCE), {}, time.monotonic()

    async def one(e):
        async with gate:
            try:
                r = await finder.run(dict(e), NAME, 240)
            except Exception as err:  # noqa: BLE001  one page failing is a row in the board
                r = {"rows": [], "error": f"{type(err).__name__}"}
            got[e["url"]] = {"state": e["state"], "name": e["name"], "outcome": outcome(r), "rows": len(r.get("rows") or [])}
            x = got[e["url"]]
            print(f"{x['state']}  {x['outcome']:22} {x['rows']:3}  {e['name'][:60]}", flush=True)
    await asyncio.gather(*(one(e) for e in pages))
    out.write_text(json.dumps(got, indent=1))
    tally = {}
    for x in got.values():
        tally[x["outcome"].split(":")[0]] = tally.get(x["outcome"].split(":")[0], 0) + 1
    reads = sorted({x["state"] for x in got.values() if x["outcome"] == "reads"})
    print(f"\n{len(got)} pages in {len({x['state'] for x in got.values()})} states, {time.monotonic() - t:.0f} s: {tally}")
    print(f"states with a licence page the finder reads: {len(reads)} {reads}")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1] if len(sys.argv) > 1 else "licence_board.json")))
