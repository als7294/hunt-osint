"""hunt/sources/mailaccess.py offline: its fixture selftest (no site is asked), and that it joins search through PLUG."""
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # the exits' resting state stays in a throwaway home
from hunt import sources  # noqa: E402
from hunt.sources import mailaccess  # noqa: E402

mailaccess._selftest()
assert mailaccess in sources.SOURCES or not hasattr(sources, "_plugged"), "PLUG = True should register it"
print("ok")
