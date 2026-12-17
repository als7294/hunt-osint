"""hunt/sources/mailaccess_users.py offline: its fixture selftest (no site is asked), and that it joins search through PLUG."""
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # the exits' resting state stays in a throwaway home
from hunt import sources  # noqa: E402
from hunt.sources import mailaccess_users  # noqa: E402

mailaccess_users._selftest()
assert mailaccess_users in sources.SOURCES, "PLUG = True should register it"
print("ok")
