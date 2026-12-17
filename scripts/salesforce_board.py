"""Live board: the Salesforce Experience licence searches (NM RLD, IA DIAL, DC Health, MO MOPRO, OH eLicense) through
the source-finder with one common name. Per page: outcome, rows, and how many rows carry a licence number, a name and a
place. Counts only; never prints a row. A throwaway home; the finder paces each site itself.

    uv run python scripts/salesforce_board.py
"""

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-sf-board-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hunt import recordsmap as rm  # noqa: E402
from hunt.recordsmap import finder  # noqa: E402

NAME = "Michael Smith"
PAGES = ("https://nmrldlpi.my.site.com/bcd/s/rld-public-search", "https://ia-plb.my.site.com/LicenseSearchPage",
         "https://dohenterprise.my.site.com/ver/s/", "https://mopro.mo.gov/license/s/license-search",
         "https://elicense.ohio.gov/oh_verifylicense")


def outcome(r: dict) -> str:
    if r.get("needs_human"):
        return "human check"
    if r.get("rows"):
        return "reads"
    return f"error: {r['error'][:70]}" if r.get("error") else "searched, none"


async def main():
    by = {e["url"]: e for e in rm.entries()}
    for url in PAGES:
        t = time.monotonic()
        try:
            r = await finder.run(dict(by[url]), NAME, 240)
        except Exception as e:  # noqa: BLE001
            r = {"rows": [], "error": type(e).__name__}
        rows = r.get("rows") or []
        cnt = lambda k: sum(1 for x in rows if x.get(k))  # noqa: E731
        print(f"{by[url]['state']}  {outcome(r):30} rows={len(rows):3} licence={cnt('licence_number'):3} name={cnt('fullname'):3} "
              f"place={cnt('location'):3}  {time.monotonic() - t:5.0f} s  {by[url]['name'][:40]}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
