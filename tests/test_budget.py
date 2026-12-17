"""exits.py's shared budget: one token bucket and one
rest record per (site, exit) for every process on the machine, in HUNT_HOME/exits.db. Offline: nothing is asked of a site."""
import os
import subprocess
import sys
import tempfile
import time

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-budget-")
os.environ["HUNT_DATACENTER"] = "vps1"
os.environ.pop("HUNT_BUDGET", None)
from hunt import exits  # noqa: E402

office, vps = exits.Exit(0, None), exits.Exit(1, "socks5h://127.0.0.1:1083", "vps1")
assert office.residential and not vps.residential

# the office line: a burst of 2, then 500/h (one per 7.2 s); a VPS: a burst of 2, then 100/h (one per 36 s)
assert [exits._tokens("instagram", office, True) for _ in range(2)] == [0.0] * 2
assert 7.1 < exits._tokens("instagram", office, False) <= 7.2, "the 3rd waits its turn"
assert [exits._tokens("instagram", vps, True) for _ in range(2)] == [0.0] * 2
assert 35.9 < exits._tokens("instagram", vps, False) <= 36

# another process sees the same bucket: it finds the office line's budget spent and the VPS's too
probe = ("import os; os.environ['HUNT_DATACENTER'] = 'vps1'; from hunt import exits; "
         "print(round(exits._tokens('instagram', exits.Exit(0, None), False)), "
         "round(exits._tokens('instagram', exits.Exit(1, 'socks5h://x', 'vps1'), False)))")
out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=os.environ, check=True).stdout.split()
assert out == ["7", "36"], out
# the embed route counts against Instagram's budget (the same address)
assert 7.1 < exits._tokens("instagram_embed", office, False) <= 7.2 and exits.budgeted("instagram_embed")
assert not exits.budgeted("tiktok")

# a reader over budget for longer than QUEUE_MAX is told "paused", never parked for an hour, and the exit doesn't rest
for _ in range(40):  # 40 behind at 18 s each: over QUEUE_MAX
    exits._tokens("instagram", vps, True)
t0 = time.monotonic()
try:
    vps.wait("instagram")
    raise AssertionError("an exhausted budget must say paused")
except exits.Paused as p:
    assert "Instagram paused until" in str(p) and time.monotonic() - t0 < 2, p
assert exits.resting("instagram", vps) is None, "running out of budget is no block"

# the first sign of a block rests that exit 1 h for every process, doubling on repeats within 24 h, 24 h at most
assert exits._rest_shared("instagram", office, "Instagram answered 429") == 3600
assert exits._rest_shared("instagram", office, "a 401 please wait") == 7200
until, why = exits.resting("instagram", office)
assert exits.resting("instagram_embed", office) is None, "a wall on the profile page leaves the embed open"
wall = exits.Exit(5, "socks5h://127.0.0.1:1099", "walltest")
assert exits._rest_shared("instagram", wall, "Instagram refused the logged-out page (Redirected to login page.)") == 60, "a login wall rests a minute"
assert exits._rest_shared("instagram", wall, "Instagram answered 429 after a login page") > 60
empty = exits.Exit(6, "socks5h://127.0.0.1:1098", "emptytest")
assert exits._rest_shared("instagram", empty, "the cookie-free browser got no profile") == 60, "an empty logged-out page rests a minute, not an hour"
assert 7199 < until - time.time() <= 7200 and "401" in why
for _ in range(10):
    last = exits._rest_shared("instagram", office, "again")
assert last == exits.REST_MAX
fresh = exits.Exit(0, None)  # a new process's view of the office line
assert fresh.free_at("instagram") == float("inf"), "another process can't retry a resting exit early"
assert fresh.free_at("tiktok") != float("inf"), "a rest is for that site only"

# every exit resting or spent: pick and run say "Instagram paused until HH:MM" without asking, and rest nothing more
exits._exits[:] = [fresh, vps]
asked = []
try:
    exits.run("instagram", lambda e: asked.append(e.name), reserve=False)
    raise AssertionError("must pause")
except exits.Paused as p:
    assert asked == [] and "paused until" in str(p) and isinstance(p, exits.Blocked), (asked, p)
# the one exit refuses during the read: the pause still names a time, not "later" (the homebox read, 2026-12-04)
import re as _re  # noqa: E402
solo = exits.Exit(3, "socks5h://127.0.0.1:1085", "solo")
exits._exits[:] = [solo]


def walled(e):
    raise exits.Blocked("Redirected to login page")
try:
    exits.run("instagram", walled, reserve=False)
except exits.Paused as p:
    assert _re.search(r"paused until \d\d:\d\d", str(p)), p
assert exits.resting("instagram", vps) is None

# a Paused raised while reading (the budget ran out mid-read) passes through run() and rests nothing
def spent(e):
    raise exits.Paused("Instagram paused until 18:00")
os.environ["HUNT_GAP_INSTAGRAM"] = "0"
other = exits.Exit(2, "socks5h://127.0.0.1:1084", "vps2")
exits._exits[:] = [other]
try:
    exits.run("instagram", spent, reserve=False)
except exits.Paused:
    pass
assert exits.resting("instagram", other) is None and not other.blocked
os.environ.pop("HUNT_GAP_INSTAGRAM")

# benches and probes (HUNT_BUDGET=test) spend a small bucket of their own: the live budget is untouched
lf = exits.Exit(2, "socks5h://127.0.0.1:1084", "vps2")
os.environ["HUNT_BUDGET"] = "test"
assert exits._tokens("instagram", lf, True) == 0.0 and exits._tokens("instagram", lf, False) > 500, "test: 6/h, burst 1"
os.environ.pop("HUNT_BUDGET")
assert exits._tokens("instagram", lf, False) == 0.0, "the live bucket still has its burst"

# HUNT_EXITS_DB: one db for the machine whatever HUNT_HOME a script swapped in (a bench's throwaway home)
shared = os.path.join(tempfile.mkdtemp(prefix="hunt-test-shared-"), "exits.db")
os.environ["HUNT_EXITS_DB"], home = shared, os.environ["HUNT_HOME"]
exits._rest_shared("instagram", vps, "429")
os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-throwaway-")
assert exits.resting("instagram", vps) and os.path.exists(shared), "a script with another home still sees the machine's rests"
os.environ.pop("HUNT_EXITS_DB")
os.environ["HUNT_HOME"] = home

# benches and probes are built to spend the test budget on the real exit's record
from pathlib import Path  # noqa: E402
for f in ("scripts/bench_readers.py",):
    src = Path(f).read_text(encoding="utf-8")
    assert 'os.environ["HUNT_BUDGET"] = "test"' in src, f
br = Path("scripts/bench_readers.py").read_text(encoding="utf-8")
assert br.index('os.environ.setdefault("HUNT_EXITS_DB"') < br.index('os.environ["HUNT_HOME"] = tempfile.mkdtemp'), "keep the real db first"
assert 'os.environ["HUNT_EXIT"]' in br, "the bench pins the exit under its real name"
assert all(7.5 <= exits._spaced(10) <= 12.5 for _ in range(50)) and exits._spaced(0) == 0  # uneven, same average
print("ok")
