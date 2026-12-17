"""Ways out to the internet, shared by every reader: direct (or HUNT_PROXY), plus each proxy in HUNT_EXITS
(comma-separated, each `name=url` or a bare url, e.g. vps1=socks5h://127.0.0.1:1083: the SSH tunnels scripts/exits.ps1 keeps up,
the project notes). One site's limits are per address, so spreading requests over exits multiplies what a site allows.

Each exit keeps its own pace per site (GAPS, seconds between requests to that site from that exit) and rests when a
site blocks it (rest(): REST_S for that site only) or when it can't be reached at all (dead(): DEAD_S, every site).
pick(site) gives the exit free soonest for that site, waiting its gap; run(site, fn) calls fn(exit) and moves the same
request to the next exit on a block or a dead tunnel.

HUNT_EXIT=<name> pins every request to that one exit (a probe measuring one address: scripts/probe_exits.py).

For the libraries: exit.proxy is the URL to hand them (httpx: proxy=, requests: proxies=, yt-dlp: --proxy, ddgs:
proxy=, instaloader: its requests session's proxies). None means direct.
"""

import os
import random
import re
import threading
import time

REST_S = 600  # a site that blocked this exit leaves it alone this long
DEAD_S = 60   # a tunnel that didn't answer is tried again after this
# Seconds between two requests to one site from one exit. A site missing here gets DEFAULT_GAP. HUNT_GAP_<SITE>
# (e.g. HUNT_GAP_FACEBOOK=0.5) overrides one site.
# Measured 2026-12-04 from the Mac's home line (never the office line), short runs stopping at the first block:
# Facebook, Instagram, TikTok, Threads and YouTube pages all held 8 requests at 0.25 s; set at twice that (Instagram at
# four times: it tightens over longer runs). LinkedIn's logged-out page answers once, then 999 even 90 s later: one read
# per exit every 5 minutes, the search result's snippet covers the rest (insite.linkedin). Web search (ddgs) engines
# failed on their own, not by rate: 1 s until measured.
GAPS = {"facebook": 0.5, "instagram": 1.0, "tiktok": 0.5, "threads": 0.5, "youtube": 0.5, "linkedin": 300.0, "websearch": 1.0,
        "wayback": 4.0, "yandex": 5.0,  # Yandex images: a bot check comes quickly on bursts
        "google_lens": 5.0, "bing": 2.0, "tineye": 5.0}  # reverse image searches (photosearch), not measured: gentle  # the Wayback Machine asks readers to keep under ~15 a minute
DEFAULT_GAP = 0.5
# Sites whose pace adapts per exit. It starts at `min`; each block
# (the site's own signal: a 401 "please wait", a 429, a login redirect) doubles the pace up to `max` and rests the exit
# `rest` seconds, doubling with each block in a row up to `rest_max`; every `clean` answered requests in a row ease the
# pace back by a quarter and forget one block. HUNT_GAP_<SITE> set means a flat pace instead (for measuring).
ADAPT = {"instagram": {"min": 0.25, "max": 8.0, "rest": 60, "rest_max": 1800, "clean": 25}}
# Reads one exit may have in flight at once per site (its pace still spaces their starts). A site missing here has no cap.
# HUNT_FLIGHT_<SITE> overrides one site (for measuring).
FLIGHT = {"instagram": 1}
# Datacenter addresses (VPSes) get blocked sooner than home and office lines. HUNT_DATACENTER names the exits that are
# datacenter (on the PC: vps1,vps2); every other exit, the direct line included, counts as residential. LinkedIn
# always tries a residential exit first; Instagram and Facebook prefer one only between exits that are otherwise even.
RESIDENTIAL_FIRST, RESIDENTIAL_TIE = {"linkedin"}, {"instagram", "facebook"}

# One budget per (site, exit) shared by EVERY process on the machine (the service, pc-run jobs, scripts, benches): a
# token bucket and the rests, in one small sqlite (HUNT_HOME/exits.db). 2026-12-04: the scorecard, probes, an orphaned
# bench and the service each paced themselves alone through the same 3 exits, and Instagram blocked all of them, the
# office line included. Figures (vendor and community, unofficial): about 200 requests/h per IP logged out, datacenter
# IPs throttled much harder, blocks last hours to days and grow with repeats; a 401 "please wait" is a block.
# Instagram logged out: 2026-12-04 the paced reader read 30 profiles in 66 s on one line (~1,600/h) without a block; the
# all-lines block that night came from four processes each pacing alone, which this shared budget now prevents. So the
# ceiling sits well above the old 60/h guess, and ADAPT's pace and the rest on the first block keep a line safe
# 2026-12-05: "it was going much faster before it got rate limited").
# 2026-12-05: at 1,000/h plus a day of live tests every line was walled (login redirect) by midday; back to a middle
# rate, spread out (burst 2, each wait varied ±25%: _spaced) instead of bursts of 30
# it out at slightly random intervals").
BUDGET = {"instagram": {"residential": (500, 2), "datacenter": (100, 2)},  # site: (requests per hour, burst) per exit kind
          # her signed-in session (vault): a budget of its own per account, used first when it exists (collect.py)
          "instagram_signed": {"residential": (100, 4), "datacenter": (100, 4)},
          # Meta's own Graph API (Business Discovery, igfree.graph_*): per token, not per address; Meta allows ~200 calls
          # an hour per user (Platform rate limit), kept at 150
          "instagram_graph": {"residential": (150, 10), "datacenter": (150, 10)},
          # Yandex reverse image search, logged out (photosearch): one search plus up to 20 thumbnails a photo
          "yandex": {"residential": (120, 3), "datacenter": (40, 2)},
          "google_lens": {"residential": (60, 2), "datacenter": (20, 1)},  # each search plus its hits' thumbnails
          "bing": {"residential": (120, 3), "datacenter": (40, 2)},
          "tineye": {"residential": (60, 2), "datacenter": (20, 1)}}
EXIT_BUDGET = {("instagram", "homebox"): (500, 2)}  # homebox is the live service's last resort for her searches only, so it gets the full residential share
# Last-resort exits: used only for these sites, only when every other exit is resting or spent, and only by the live
# service (HUNT_HOMEBOX=1, set in C:\Hunt\live\start.ps1; pc-run unsets it): never by jobs, scripts, benches or
# scorecards.
LAST_RESORT = {"homebox": {"instagram"}}
TEST_BUDGET = (6, 1)  # HUNT_BUDGET=test (benches, probes): a small bucket of their own; the rests stay shared
SAME_BUDGET = {"instagram_embed": "instagram"}  # the same address, the same hourly count; but its own rests: Instagram
# limits the embed separately, and a wall on the profile page resting it too left no fallback (2026-12-04)
WALL_ONLY = re.compile(r"login|log in|sign.?in|soft block|without the profile|no profile", re.I)  # an empty logged-out page: Instagram hiding a profile from a stranger, not a block (2026-12-05: counted as one, it stacked 20 h rests)
HARD_BLOCK = re.compile(r"\b(?:401|429)\b|wait a few minutes|too many", re.I)
REST_FIRST, REST_MAX, REST_WINDOW = 3600, 24 * 3600, 24 * 3600  # first sign 1 h, doubling on repeats within 24 h, 24 h max
QUEUE_MAX = 600  # a read waits at most this long for a token; longer means the site is paused until a stated time


def budgeted(site: str) -> bool:
    return SAME_BUDGET.get(site, site) in BUDGET


def off(site: str) -> bool:
    """HUNT_SKIP="instagram,…": the site is switched off and no request goes to it (search's sources._api.off, same
    setting); instagram_embed and instagram_signed are Instagram."""
    skip = {p.strip().lower() for p in os.environ.get("HUNT_SKIP", "").split(",") if p.strip()}
    return SAME_BUDGET.get(site, site).split("_")[0] in skip


def _db():
    import sqlite3
    from pathlib import Path
    # HUNT_EXITS_DB: the machine's one budget, whatever HUNT_HOME a script set (pc-run points every job at the
    # service's, C:\Hunt\home\exits.db; a bench keeps it when it swaps in a throwaway home)
    path = Path(os.environ.get("HUNT_EXITS_DB") or Path(os.environ.get("HUNT_HOME") or Path.home() / "Hunt") / "exits.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30, isolation_level=None)  # one writer at a time across processes
    con.execute("create table if not exists bucket (site text, exit text, pool text, tokens real, at real, primary key (site, exit, pool))")
    con.execute("create table if not exists rest (site text, exit text, until real, streak integer, last real, why text, primary key (site, exit))")
    return con


def _tokens(site: str, e, take: bool) -> float:
    """Seconds until this exit has a token for the site (0: one is there now). take: spend one (an empty bucket goes
    negative, which books the next one: the wait returned is the caller's turn)."""
    pool = "test" if os.environ.get("HUNT_BUDGET") == "test" else "live"
    s = SAME_BUDGET.get(site, site)
    rate, burst = TEST_BUDGET if pool == "test" else EXIT_BUDGET.get((s, e.name)) or BUDGET[s]["residential" if e.residential else "datacenter"]
    con, now = _db(), time.time()
    try:
        con.execute("begin immediate")
        row = con.execute("select tokens, at from bucket where site = ? and exit = ? and pool = ?", (s, e.name, pool)).fetchone()
        tokens = float(burst) if row is None else min(float(burst), row[0] + (now - row[1]) * rate / 3600)
        wait = max(0.0, (1 - tokens) * 3600 / rate)
        con.execute("insert or replace into bucket values (?, ?, ?, ?, ?)", (s, e.name, pool, tokens - 1 if take else tokens, now))
        con.execute("commit")
        return wait
    finally:
        con.close()


def _spaced(wait: float) -> float:
    """A budget wait varied ±25%, so reads come at uneven intervals that average the rate, not on a fixed beat."""
    return wait * random.uniform(0.75, 1.25) if wait > 0 else 0.0


def resting(site: str, e) -> tuple[float, str] | None:
    """(until, why) while this exit rests for the site in the shared record (time.time()), else None."""
    con = _db()
    try:
        row = con.execute("select until, why from rest where site = ? and exit = ?", (site, e.name)).fetchone()
    finally:
        con.close()
    return (row[0], row[1] or "") if row and row[0] > time.time() else None


def _rest_shared(site: str, e, why: str) -> float:
    """Record a block: 1 h, doubling with each repeat within 24 h, up to 24 h. Returns the seconds."""
    s, now, con = site, time.time(), _db()
    try:
        con.execute("begin immediate")
        row = con.execute("select streak, last from rest where site = ? and exit = ?", (s, e.name)).fetchone()
        streak = row[0] + 1 if row and now - row[1] < REST_WINDOW else 1
        secs = min(REST_MAX, REST_FIRST * 2 ** (streak - 1))
        if WALL_ONLY.search(why) and not HARD_BLOCK.search(why) and site in ADAPT:
            # a login wall on one page is that route refusing a signed-out visitor, not the line being limited: the
            # short rest (60 s doubling to 30 min) it had this morning; 1 h doubling benched Instagram for hours (2026-12-04)
            secs = min(ADAPT[site]["rest_max"], ADAPT[site]["rest"] * 2 ** (streak - 1))
        con.execute("insert or replace into rest values (?, ?, ?, ?, ?, ?)", (s, e.name, now + secs, streak, now, why[:200]))
        con.execute("commit")
        return secs
    finally:
        con.close()


def _paused(site: str, candidates) -> "Paused":
    """The one message when a budgeted site has no exit: when the first exit is free again."""
    at = []
    for e in candidates:
        r = resting(site, e)
        at.append(r[0] if r else time.time() + _tokens(site, e, False))
    when = time.strftime("%H:%M", time.localtime(min(at))) if at else "later"
    return Paused(f"{SAME_BUDGET.get(site, site).capitalize()} paused until {when}: every way out is resting or out of its hourly budget")


def flight(site: str) -> int | None:
    n = os.environ.get(f"HUNT_FLIGHT_{site.upper()}") or FLIGHT.get(site)
    return int(n) if n else None


class Blocked(Exception):
    """The site refused this exit (a rate limit, a login wall, its bot page)."""


class Paused(Blocked):
    """Every exit for a budgeted site is resting or out of tokens: "<Site> paused until HH:MM". Callers that catch
    Blocked show it as it is; run() never rests an exit for it (nothing was asked of the site)."""


class Dead(Exception):
    """The exit itself didn't answer (a tunnel down, the Mac asleep)."""


def gap(site: str) -> float:
    return float(os.environ.get(f"HUNT_GAP_{site.upper()}", GAPS.get(site, DEFAULT_GAP)))


class Exit:
    def __init__(self, n: int, proxy: str | None, name: str | None = None):
        self.n, self.proxy, self.name = n, proxy, name or ("direct" if n == 0 and not proxy else f"exit{n}")
        self.residential = self.name not in {x.strip() for x in os.environ.get("HUNT_DATACENTER", "").split(",") if x.strip()}
        self.lock = threading.Lock()
        self.slots: dict[str, threading.BoundedSemaphore] = {}  # site -> its reads in flight (FLIGHT)
        self.last: dict[str, float] = {}  # site -> when its last request went out
        self.rest_until: dict[str, float] = {}  # site (or "*" for every site) -> rest until
        self.state: dict = {}  # per-exit things a reader keeps (a site's tokens, its client)
        self.ok: dict[str, int] = {}  # site -> requests it answered
        self.pace: dict[str, float] = {}  # adaptive sites: this exit's pace now
        self.streak: dict[str, int] = {}  # adaptive sites: blocks without enough clean answers between them
        self.clean: dict[str, int] = {}  # adaptive sites: answers in a row since the pace last changed
        self.blocked: dict[str, int] = {}  # site -> times it blocked this exit

    def block_rate(self, site: str) -> float:
        """How often this site blocks this exit (smoothed: a fresh exit starts at 0). Datacenter addresses (VPSes) get
        blocked more by Instagram and Facebook than an office or home line, so they sink for those sites."""
        b = self.blocked.get(site, 0)
        return b / (b + self.ok.get(site, 0) + 1)

    def rank(self, site: str, at: float | None = None) -> tuple:
        """Which exit goes first: for LinkedIn a residential one; then the one the site blocks least (in tenths); then
        the one free soonest (`at`: when it was last used, for take()); for Instagram and Facebook a residential one
        between exits free at the same moment."""
        ready = round(max(self.free_at(site), time.monotonic()) if at is None else at, 1)
        return (site in RESIDENTIAL_FIRST and not self.residential, round(self.block_rate(site), 1), ready,
                site in RESIDENTIAL_TIE and not self.residential)

    def __repr__(self):
        return f"Exit({self.name}, {'direct' if not self.proxy else self.proxy})"

    def free_at(self, site: str) -> float:
        """When this exit may next ask the site: its pace, or inf while it rests."""
        now = time.monotonic()
        if max(self.rest_until.get(site, 0), self.rest_until.get("*", 0)) > now:
            return float("inf")
        paced = self.last.get(site, 0.0) + self.gap(site)
        if self.name in LAST_RESORT and SAME_BUDGET.get(site, site) not in LAST_RESORT[self.name]:
            return float("inf")
        if budgeted(site):  # the shared record: another process's block, or the hourly budget spent
            if resting(site, self):
                return float("inf")
            wait = _tokens(site, self, False)
            return float("inf") if wait > QUEUE_MAX else max(paced, now + wait)
        return paced

    def gap(self, site: str) -> float:
        """This exit's pace for the site: adaptive (ADAPT) unless HUNT_GAP_<SITE> pins it, else the site's flat gap."""
        a = ADAPT.get(site)
        return self.pace.get(site, a["min"]) if a and f"HUNT_GAP_{site.upper()}" not in os.environ else gap(site)

    def wait(self, site: str):
        """Hold until this exit's gap for the site has passed, then take the slot (a reader pacing each request). A
        budgeted site also takes a token from the shared bucket first (waiting its turn), or raises Paused."""
        if off(site):
            raise Paused(f"{SAME_BUDGET.get(site, site).split('_')[0].capitalize()} is switched off (HUNT_SKIP)")
        if budgeted(site):
            if resting(site, self) or _tokens(site, self, False) > QUEUE_MAX:
                raise _paused(site, [self])
            time.sleep(_spaced(_tokens(site, self, True)))
        with self.lock:
            # the token above was this read's turn: only the pace is left (free_at would wait for the NEXT token too,
            # halving the hourly budget whenever the bucket ran dry)
            due = self.last.get(site, 0.0) + self.gap(site) if budgeted(site) else self.free_at(site)
            time.sleep(max(0.0, due - time.monotonic()))
            self.last[site] = time.monotonic()

    def rest(self, site: str, seconds: float | None = None, why: str = ""):
        """The site blocked this exit: it rests (and, on an adaptive site, slows down and rests longer each time). A
        budgeted site rests in the shared record: 1 h on the first sign, doubling on repeats, so no process asks early."""
        if budgeted(site):
            self.pace[site] = min(ADAPT[site]["max"], self.gap(site) * 2) if site in ADAPT else self.pace.get(site, 0)
            self.rest_until[site] = time.monotonic() + _rest_shared(site, self, why)
            self.blocked[site] = self.blocked.get(site, 0) + 1
            return
        a = ADAPT.get(site) if f"HUNT_GAP_{site.upper()}" not in os.environ else None
        if a:
            self.streak[site] = n = self.streak.get(site, 0) + 1
            self.pace[site] = min(a["max"], self.gap(site) * 2)
            self.clean[site] = 0
            seconds = seconds or min(a["rest_max"], a["rest"] * 2 ** (n - 1))
        self.rest_until[site] = time.monotonic() + (seconds or REST_S)
        self.blocked[site] = self.blocked.get(site, 0) + 1

    def answered(self, site: str):
        self.ok[site] = self.ok.get(site, 0) + 1
        a = ADAPT.get(site)
        if a:
            self.clean[site] = self.clean.get(site, 0) + 1
            if self.clean[site] >= a["clean"]:  # a clean stretch: ease back towards the fastest pace
                self.pace[site] = max(a["min"], self.gap(site) * 0.75)
                self.streak[site] = max(0, self.streak.get(site, 0) - 1)
                self.clean[site] = 0

    def slot(self, site: str):
        """Hold one of this exit's in-flight places for the site (FLIGHT); a no-op for a site without a cap."""
        import contextlib
        n = flight(site)
        if not n:
            return contextlib.nullcontext()
        with self.lock:
            sem = self.slots.get(site)
            if sem is None or sem._initial_value != n:  # first use, or the cap changed (a measurement)
                sem = self.slots[site] = threading.BoundedSemaphore(n)
        return sem

    def dead(self):
        self.rest_until["*"] = time.monotonic() + DEAD_S


_exits: list[Exit] = []
_pick = threading.Lock()


def parse(spec: str) -> list[tuple[str | None, str]]:
    """HUNT_EXITS → [(name, url)]: 'vps1=socks5h://127.0.0.1:1083,socks5h://…' (a bare url gets exitN)."""
    out = []
    for x in (x.strip() for x in spec.split(",")):
        if x:
            name, _, url = x.partition("=") if "=" in x.split("://")[0] else ("", "", x)
            out.append((name.strip() or None, url.strip()))
    return out


def exits() -> list[Exit]:
    if not _exits:
        _exits.append(Exit(0, os.environ.get("HUNT_PROXY") or None))
        _exits.extend(Exit(n, url, name) for n, (name, url) in enumerate(parse(os.environ.get("HUNT_EXITS", "")), start=1)
                      if name not in LAST_RESORT or os.environ.get("HUNT_HOMEBOX") == "1")  # homebox: the service only
        if pin := os.environ.get("HUNT_EXIT"):  # one exit only: a probe measuring that address
            keep = [e for e in _exits if e.name == pin]
            if not keep:
                raise ValueError(f"HUNT_EXIT={pin}: no such exit (have {', '.join(e.name for e in _exits)})")
            _exits[:] = keep
    return _exits


def _ready(site: str, skip=()) -> list:
    """Exits that may ask the site now or soon; a last-resort exit (homebox) only when no other is."""
    ready = [e for e in exits() if e.n not in skip and e.free_at(site) != float("inf")]
    return [e for e in ready if e.name not in LAST_RESORT] or ready


def pick(site: str, skip=(), reserve: bool = True) -> Exit:
    """The exit free soonest for this site (not resting, not in skip); Blocked when none is left. With reserve, its
    next slot is taken and this waits for it; without, the caller paces each request itself (Exit.wait)."""
    with _pick:
        if off(site):
            raise Paused(f"{SAME_BUDGET.get(site, site).split('_')[0].capitalize()} is switched off (HUNT_SKIP)")
        ready = _ready(site, skip)
        if not ready:
            if budgeted(site):
                raise _paused(site, exits())  # every exit, the ones just tried too: the time is when the first is free
            raise Blocked(f"{site} is refusing every exit for now; try again in a few minutes")
        e = min(ready, key=lambda e: e.rank(site))
        if not reserve:
            return e
        e.last[site] = max(e.free_at(site), time.monotonic())  # reserve its next slot before the lock lets go
        slot = e.last[site]
    time.sleep(max(0.0, slot - time.monotonic()))
    if budgeted(site):
        time.sleep(_spaced(_tokens(site, e, True)))
    return e


def take(site: str, skip=()) -> Exit:
    """The exit free soonest for this site, stamped as used now, without waiting: for readers that pace themselves
    (yt-dlp's --sleep-requests, a tool's lock). Spreads their runs over the exits; Blocked when none is left."""
    with _pick:
        if off(site):
            raise Paused(f"{SAME_BUDGET.get(site, site).split('_')[0].capitalize()} is switched off (HUNT_SKIP)")
        ready = _ready(site, skip)
        if not ready:
            if budgeted(site):
                raise _paused(site, exits())  # every exit, the ones just tried too: the time is when the first is free
            raise Blocked(f"{site} is refusing every exit for now; try again in a few minutes")
        e = min(ready, key=lambda e: e.rank(site, e.last.get(site, 0.0)))
        e.last[site] = time.monotonic()
        if budgeted(site):
            _tokens(site, e, True)  # spent now; the tool paces itself
        return e


async def arun(site: str, fn, blocked=(Blocked,)):
    """run() for an async reader that paces itself: await fn(exit) on the exit used longest ago; a block rests that
    exit for the site, a dead one for every site, and the same request goes out the next exit."""
    tried = set()
    while True:
        e = take(site, tried)
        try:
            got = await fn(e)
            e.answered(site)
            return got
        except Paused:
            raise
        except blocked as b:
            e.rest(site, why=str(b))
        except Exception as err:  # noqa: BLE001
            if not is_dead(err, e):
                raise
            e.dead()
        tried.add(e.n)


def ready(site: str) -> bool:
    """Is any exit due for this site now (its pace passed, not resting)? For a reader that would rather skip than wait."""
    return any(e.free_at(site) <= time.monotonic() for e in exits())


def budget_status(site: str, extra=()) -> list[dict]:
    """Per exit (and any extra Exit, e.g. her signed-in session): {exit, resting_until, why, next_in} for the status
    page: resting_until is HH:MM local while it rests, next_in the seconds until its next token."""
    out = []
    for e in [*exits(), *extra]:
        if e.name in LAST_RESORT and SAME_BUDGET.get(site, site) not in LAST_RESORT[e.name]:
            continue
        r = resting(site, e)
        out.append({"exit": e.name, "resting_until": time.strftime("%H:%M", time.localtime(r[0])) if r else None,
                    "why": r[1] if r else None, "next_in": 0 if r else round(_tokens(site, e, False))})
    return out


def stats() -> list[dict]:
    """Per exit: its proxy and, per site, requests answered and blocks (for the bench and the PC's status)."""
    return [{"exit": e.name, "via": e.proxy or "direct", "sites": {site: {"ok": e.ok.get(site, 0), "blocked": e.blocked.get(site, 0)}
                                                                 for site in sorted(set(e.ok) | set(e.blocked))}} for e in exits()]


def is_dead(err: BaseException, e: "Exit | None" = None) -> bool:
    """A failure of the way out, not of the site: connection refused or reset at the proxy, a SOCKS error. On the direct
    line a ConnectError is the one site's host being gone, not the line (it rested direct for every site, 2026-12-05)."""
    name = type(err).__name__
    if e is not None and not e.proxy and not isinstance(err, Dead):
        return False
    return name in ("ProxyError", "ConnectError", "ConnectTimeout", "ProxyConnectionError", "GeneralProxyError",
                    "SOCKSHTTPSConnectionPool") or "socks" in name.lower() or isinstance(err, Dead) \
        or bool(DEAD_SOCKS.search(str(err)))  # requests' ConnectionError names the SOCKS pool only in its message (fbfree)


DEAD_SOCKS = re.compile(r"socks\w*connection.*(?:refused|failed to establish)", re.I | re.S)


def run(site: str, fn, blocked=(Blocked,), reserve: bool | str = True, tries: int | None = None):
    """fn(exit) on the exit free soonest for the site. A block (`blocked` exceptions) rests that exit for this site, a
    dead exit rests for every site; either way the same request goes to the next exit, each at most once.
    reserve: True waits for the site's pace; False only picks (fn paces each request with Exit.wait); "take" spreads
    requests over the exits without waiting (for a tool that paces itself). tries: at most this many exits (a login wall
    is tried once more through the next exit, not through every one)."""
    tried = set()
    while True:
        e = take(site, tried) if reserve == "take" else pick(site, tried, reserve)
        try:
            with e.slot(site):
                got = fn(e)
            e.answered(site)
            return got
        except Paused:
            raise
        except blocked as b:
            e.rest(site, why=str(b))
        except Exception as err:  # noqa: BLE001  only the way out failing moves on; anything else is the caller's
            if not is_dead(err, e):
                raise
            e.dead()
        tried.add(e.n)
        if tries and len(tried) >= tries:
            raise Blocked(f"{site} refused {len(tried)} ways out")


def selftest():
    import tempfile
    saved, home = list(_exits), os.environ.get("HUNT_HOME")
    os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-exits-")  # the shared budget's db: never the real one
    try:
        _exits[:] = [Exit(0, None), Exit(1, "socks5h://127.0.0.1:1081"), Exit(2, "socks5h://127.0.0.1:1082")]
        os.environ["HUNT_GAP_TESTSITE"] = "0.2"
        seen = [pick("testsite").n for _ in range(6)]
        assert sorted(seen[:3]) == [0, 1, 2] and sorted(seen[3:]) == [0, 1, 2], seen  # round the exits before reusing one
        t0 = time.monotonic()
        for _ in range(3):
            pick("testsite")
        assert time.monotonic() - t0 < 0.5, "three exits take three requests in one gap"

        def fn(e):
            if e.n == 0:
                raise Blocked("rate limit")
            if e.n == 1:
                raise ConnectionRefusedError("x") from None
            return e.n
        try:
            run("testsite", fn)
            raise AssertionError("a plain error is the caller's, not a dead exit")
        except ConnectionRefusedError:
            pass
        for i, e in enumerate(_exits):  # tried in order 0, 1, 2 from here
            e.rest_until.clear(), e.blocked.clear(), e.ok.clear()
            e.last = {"testsite": float(i)}

        def fn2(e):
            if e.n == 0:
                raise Blocked("rate limit")
            if e.n == 1:
                raise Dead("tunnel down")
            return e.n
        assert run("testsite", fn2, reserve=False) == 2
        assert _exits[0].free_at("testsite") == float("inf") and _exits[0].free_at("other") != float("inf"), "a block rests one site"
        assert _exits[1].free_at("other") == float("inf"), "a dead exit rests for every site"
        try:
            run("testsite", lambda e: (_ for _ in ()).throw(Blocked("no")))
            raise AssertionError("every exit blocked raises Blocked")
        except Blocked:
            pass
        for e in _exits:
            e.rest_until.clear()
            e.last.clear()
        assert [take("tool").n for _ in range(4)] == [0, 1, 2, 0], "take spreads runs without waiting"
        import asyncio

        async def fn3(e):
            if e.n < 2:
                raise (Blocked if e.n == 0 else Dead)("no")
            return e.n
        for e in _exits:
            e.last.clear()
        assert asyncio.run(arun("asite", fn3)) == 2
        for e in _exits:  # an exit a site keeps blocking goes last for that site, not for others
            e.rest_until.clear(), e.last.clear(), e.ok.clear(), e.blocked.clear()
        _exits[0].blocked["insta"], _exits[0].ok["insta"] = 3, 1
        assert take("insta").n == 1 and take("insta").n == 2 and take("insta").n == 1, "the blocked exit sinks"
        assert take("youtube").n == 0
        # adaptive Instagram: fast at first, slower and longer rests with each block, easing back after a clean stretch
        os.environ.pop("HUNT_GAP_INSTAGRAM", None)
        e = Exit(9, None)
        assert e.gap("instagram") == 0.25
        e.rest("instagram")  # Instagram is budgeted: its rests are the shared ones, 1 h then doubling, 24 h at most
        assert e.gap("instagram") == 0.5 and 3599 < e.rest_until["instagram"] - time.monotonic() <= 3600
        e.rest("instagram")
        assert e.gap("instagram") == 1.0 and 7199 < e.rest_until["instagram"] - time.monotonic() <= 7200
        for _ in range(ADAPT["instagram"]["clean"]):
            e.answered("instagram")
        assert e.gap("instagram") == 0.75
        for _ in range(10):
            e.rest("instagram")
        assert e.gap("instagram") == 8.0 and e.rest_until["instagram"] - time.monotonic() <= REST_MAX
        _exits[:] = [Exit(0, None)]  # at most FLIGHT reads in flight on one exit, starts still spaced by the pace
        os.environ["HUNT_FLIGHT_FLY"], os.environ["HUNT_GAP_FLY"] = "2", "0.01"
        live, peak = [0], [0]

        def slow(e):
            with _pick:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            time.sleep(0.2)
            with _pick:
                live[0] -= 1
        ts = [threading.Thread(target=run, args=("fly", slow)) for _ in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert peak[0] == 2, peak
        os.environ.pop("HUNT_FLIGHT_FLY"), os.environ.pop("HUNT_GAP_FLY")
        os.environ["HUNT_GAP_INSTAGRAM"] = "1"
        assert Exit(10, None).gap("instagram") == 1.0, "a pinned pace is flat"
        os.environ.pop("HUNT_GAP_INSTAGRAM")
        assert parse("vps1=socks5h://127.0.0.1:1083, socks5h://127.0.0.1:1084") == [("vps1", "socks5h://127.0.0.1:1083"), (None, "socks5h://127.0.0.1:1084")]
        _exits.clear()
        os.environ["HUNT_EXITS"], os.environ["HUNT_EXIT"] = "vps1=socks5h://127.0.0.1:1083,vps2=socks5h://127.0.0.1:1084", "vps2"
        assert [(e.name, e.proxy) for e in exits()] == [("vps2", "socks5h://127.0.0.1:1084")], "pinned to one exit by name"
        _exits.clear()
        os.environ["HUNT_EXIT"] = "nope"
        try:
            exits()
            raise AssertionError("an unknown pinned exit must fail, not fall back to the office line")
        except ValueError:
            pass
        os.environ.pop("HUNT_EXITS"), os.environ.pop("HUNT_EXIT")
        _exits.clear()
        assert [e.name for e in exits()] == ["direct"]
        # residential before datacenter: always for LinkedIn, as a tiebreak for Instagram and Facebook
        os.environ["HUNT_DATACENTER"] = "vps1"
        _exits[:] = [Exit(1, "socks5h://127.0.0.1:1083", "vps1"), Exit(0, None)]
        assert [e.residential for e in _exits] == [False, True]
        assert take("linkedin").name == "direct", "LinkedIn goes out the residential line first"
        _exits[1].last["instagram"] = _exits[0].last["instagram"] = 0.0
        assert take("instagram").name == "direct", "an even tie goes to the residential line"
        _exits[1].blocked["instagram"] = 5
        _exits[0].blocked.clear()
        assert take("instagram").name == "vps1", "a residential line Instagram keeps blocking loses to a clean datacenter one"
        os.environ.pop("HUNT_DATACENTER")
    finally:
        _exits[:] = saved
        os.environ.pop("HUNT_GAP_TESTSITE", None)
        if home is None:
            os.environ.pop("HUNT_HOME", None)
        else:
            os.environ["HUNT_HOME"] = home
    print("ok")


if __name__ == "__main__":
    selftest()
