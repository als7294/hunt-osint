"""search.threaded: case work in a worker thread gets its own sqlite connection, so a step still running past its
deadline never shares the case's connection with the next step (test_e2e's 'SystemError … returned NULL' / 'no such
table: posts' under a loaded suite). Run: uv run python test_threaded.py"""
import asyncio
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)

from hunt import posts, search  # noqa: E402
from hunt.case import Case  # noqa: E402

case = Case("threaded test", "self-check, fictional")
seen = {}


def busy(c, n):
    seen["db"] = c.db
    for i in range(n):  # what similar.same_posts does (posts.list_posts creates the tables), while build() stamps the case
        c.db.executescript(posts.SCHEMA + posts.EXTRA)
        c.db.execute("insert or replace into meta values ('x', ?)", (str(i),))
    return n


async def both():
    # on one shared connection this raised "SystemError: <sqlite3.Connection> returned NULL" 4 runs in 4
    work = asyncio.ensure_future(search.threaded(busy, case, 3000))
    while not work.done():
        search._stamp(case)
        await asyncio.sleep(0)
    return await work


assert asyncio.run(both()) == 3000
assert seen["db"] is not case.db  # its own connection...
try:
    seen["db"].execute("select 1")
    raise AssertionError("the thread's connection should be closed when it ends")
except Exception as e:  # ...closed when the thread ends
    assert "closed" in str(e).lower(), e
assert asyncio.run(search.abuild(case))["candidates"] == []  # build() through it, as the search does
print("ok")
