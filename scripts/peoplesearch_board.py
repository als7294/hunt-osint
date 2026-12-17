"""Live board: every free people-search site in the Hunt browser for one name + age + town (a throwaway case). Per
site: walled or read, listings, listings whose name and age fit, their addresses and relatives. Counts only.

    python scripts/peoplesearch_board.py "First Last" AGE "Town, ST"      (on the PC: through scripts/pc-run.ps1)
"""

import asyncio
import os
import shutil
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-ps-board-")  # its own browser profile, never the service's
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hunt import peoplesearch  # noqa: E402
from hunt.case import HOME, Case, close_all  # noqa: E402
from hunt.extract import parse  # noqa: E402
from hunt.recordsmap import address, lockin  # noqa: E402
from hunt.seed import Seed  # noqa: E402

CANDIDATES = {**peoplesearch.SITES,  # the ones in use, then the other free sites with a name + place URL
              "PeopleSearchNow": "https://www.peoplesearchnow.com/person/{first}-{last}_{city}-{st}",
              "CyberBackgroundChecks": "https://www.cyberbackgroundchecks.com/people/{first}-{last}/{st}/{city}",
              "USPhoneBook": "https://www.usphonebook.com/{first}-{last}/{state}/{city}",
              "SearchPeopleFree": "https://www.searchpeoplefree.com/find/{first}-{last}/{st}/{city}",
              "AdvancedBackgroundChecks": "https://www.advancedbackgroundchecks.com/names/{first}-{last}_{city}-{st}",
              "ClustrMaps": "https://clustrmaps.com/persons/{First}-{Last}",
              "Radaris": "https://radaris.com/p/{First}/{Last}/",
              "ZabaSearch": "https://www.zabasearch.com/people/{first}+{last}/{state}/",
              "PeekYou": "https://www.peekyou.com/{first}_{last}",
              "Nuwber": "https://nuwber.com/search?name={First}%20{Last}&city={City}&state={ST}",
              "FamilyTreeNow": "https://www.familytreenow.com/search/genealogy/results?first={First}&last={Last}&citystatezip={City}%2C+{ST}"}


async def main(name: str, age: int, town: str):
    peoplesearch.SITES = CANDIDATES
    c = Case.create("zz people search board")
    try:
        c.add_seeds([Seed("name", name), Seed("age", str(age)), Seed("location", town)])
        c.set_details(subject_dob=f"{date.today().year - age}-01-01")
        c.db.commit()
        subject = lockin.subject(c)
        links = peoplesearch.links(c)
        t = time.monotonic()
        pages = await asyncio.gather(*(peoplesearch._read(c, x["site"], x["url"], lambda e: None) for x in links))
        print(f"{len(links)} sites in {time.monotonic() - t:.0f} s")
        for got, link in zip(pages, links):
            if not got.get("html"):
                print(f"{link['site']:26} {'walled: ' + got.get('why', '') if got.get('walled') else 'error ' + str(got.get('error'))}")
                continue
            if os.environ.get("BOARD_KEEP"):  # the page, kept on the machine that ran the board, for fixing the reader
                Path(os.environ["BOARD_KEEP"]).mkdir(parents=True, exist_ok=True)
                (Path(os.environ["BOARD_KEEP"]) / f"{link['site']}.html").write_text(got["html"], encoding="utf-8")
            page = parse(got["html"], link["url"])
            people = page.get("people") or []
            fit = [p for p in people if address._fits(subject, {"fullname": p.get("name"), "age": p.get("age"), "location": p.get("home")})]
            addrs = sum(1 for f in page["facts"] if f["kind"] == "address")
            print(f"{link['site']:26} read  listings={len(people):3} fit={len(fit):2} addresses_on_page={addrs:3} "
                  f"relatives_of_fitting={sum(len(p.get('relative_names') or []) for p in fit):3} page_type={page.get('type')}")
    finally:
        close_all(c.name)
        shutil.rmtree(os.environ["HUNT_HOME"], ignore_errors=True)
        shutil.rmtree(HOME / "cases" / c.name, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], int(sys.argv[2]), sys.argv[3]))
