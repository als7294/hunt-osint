"""hunt/sources/facebook_people.py offline: its fixture selftest (no site is asked), and that it joins search through PLUG."""
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # the exits' resting state stays in a throwaway home
from hunt import sources  # noqa: E402
from hunt.sources import facebook_people  # noqa: E402

facebook_people._selftest()
assert facebook_people in sources.SOURCES, "PLUG = True should register it"
print("ok")
