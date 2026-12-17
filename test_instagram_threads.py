"""hunt/sources/instagram_threads.py offline: its fixture selftest (no site is asked), and that it joins search through PLUG."""
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # the exits' resting state stays in a throwaway home
from hunt import sources  # noqa: E402
from hunt.sources import instagram_threads  # noqa: E402

instagram_threads._selftest()
assert instagram_threads in sources.SOURCES, "PLUG = True should register it"
print("ok")
