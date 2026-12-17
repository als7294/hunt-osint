"""Self-check for hunt/ids.py: identifier pivots. Offline: the free web search is faked; the email and phone are fictional."""

import asyncio
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # leave no temp case data behind

from hunt import ids  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402

assert ids.phone_forms("+1 (352) 555-0134") == ["352-555-0134", "(352) 555-0134", "3525550134"]
assert ids.profile("https://www.instagram.com/dq_boats/?hl=en") == ("Instagram", "https://www.instagram.com/dq_boats")
assert ids.profile("https://www.instagram.com/p/abc/") is None
assert ids.profile("https://www.linkedin.com/in/dorian-quill") == ("LinkedIn", "https://www.linkedin.com/in/dorian-quill")


def via_web(fn):  # the fakes below take (actor, payload) as the old Google rows did; web_rows hands them the queries
    async def rows(queries):
        return await fn("google", {"queries": "\n".join(queries)})
    return rows


async def fake(actor, payload, **kw):
    assert actor == "google" and '"dq@example.test"' in payload["queries"]
    return [{"organicResults": [
        {"url": "https://www.instagram.com/dq_boats/", "title": "Dorian (@dq_boats)", "description": "Charters: dq@example.test"},
        {"url": "https://www.tiktok.com/@other", "title": "x", "description": "no address here"},
        {"url": "https://example.test/contact", "title": "Contact", "description": "dq@example.test"}]}]


ids.web_rows = via_web(fake)
case = Case.create("ids")
case.add_seeds([Seed("email", "dq@example.test")])
got = asyncio.run(ids.web(case, Seed("email", "dq@example.test"), lambda e: None))
assert [g["url"] for g in got] == ["https://www.instagram.com/dq_boats"], got
clue = json.loads(case.rows("select attrs from findings")[0]["attrs"])["clues"][0]
assert clue["type"] == "identifier" and "dq@example.test" in clue["quote"], clue
print("ok")

# a pivot's email from an unconfirmed account is never searched; a typed one is
searched = []


async def count(actor, payload, **kw):
    searched.append(payload["queries"])
    return []


ids.web_rows = via_web(count)
case2 = Case.create("ids trust")
case2.add_seeds([Seed("email", "typed@example.test")])
case2.add_seeds([Seed("email", "junk@example.test")], {"junk@example.test": "https://example.test/minecraft"})
asyncio.run(ids.run(case2))
assert searched == ['"typed@example.test"'], searched
print("ok trust")
