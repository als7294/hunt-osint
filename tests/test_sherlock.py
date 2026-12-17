"""hunt/sources/sherlock.py offline: its fixture selftest (no site is asked), and that it joins search through PLUG."""
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # the exits' resting state stays in a throwaway home
from hunt import sources  # noqa: E402
from hunt.sources import sherlock  # noqa: E402

sherlock._selftest()
assert sherlock in sources.SOURCES or not hasattr(sources, "_plugged"), "PLUG = True should register it"
print("ok")
