"""Offline check for the case type History groups by (hunt/app.py case_type): MediaPuller's media_since, the AI
Investigator's quickscan marker, and anything else, old cases included, as a Hunt search. Run: python test_case_type.py
"""

import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)

from hunt.app import case_type  # noqa: E402
from hunt.case import Case  # noqa: E402


def made(marker=None):
    c = Case.create("Test Person", "", kind="insurance", tool="person")
    if marker:
        c.db.execute("insert or replace into meta values (?, ?)", marker)
        c.db.commit()
    return c


assert case_type(made()) == "hunt"
assert case_type(made(("media_since", "2026-03-02"))) == "media"
assert case_type(made(("quickscan", "on"))) == "detective"
print("ok: case types")
