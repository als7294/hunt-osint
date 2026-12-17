"""Watch this subject: look at a case's confirmed accounts again on a schedule, scan what's new, alert.

Opt-in per case, every 1, 3 or 7 days. While Hunt is open, the app looks for due cases every few
minutes (app.py, _watch_loop). With "Keep watching when Hunt is closed" on, a per-user LaunchAgent
runs `hunt watch` hourly. One run (run()) is recheck.run (profiles, posts, screenshots), then the
media scan on new media only, then alerts: new flagged posts, posts gone, an account that shows no
posts any more or can't be found. Each alert is an audit entry and a row in `alerts`, and one
local macOS notification sums them up (nothing leaves the machine).

Not making the Mac lag: a due check waits while the Mac is on battery, busy (load average), or in
use (keyboard or mouse in the last few minutes; ignored once a check is a day overdue). The
background agent runs at low priority (launchd Background, low-priority I/O, nice 10); in the app,
runs scan under scan.GPU (one scan at a time on the card), so searches and PDF export aren't blocked. One run at a time across processes: the app holds
~/Hunt/.watch.lock while it's open, and `hunt watch` leaves the work to it.

Watching stops by itself when the case is closed.

Windows: "keep watching" is a per-user Scheduled Task ("Hunt watch", hourly) running `hunt watch` through a small
watch-task.cmd in HUNT_HOME; battery and idle come from the Windows API. Key dates (an exam, a deposition, a hearing:
case meta key_dates [{label, date}]) make a case due 3 days before each, watched or not. Each run also asks the
Wayback Machine to save each confirmed profile (best effort). changes() is what's new and gone since she last looked.

Tables, created here: watch (one row: every_days, started, last, next, status, stopped, why) and
alerts (id, ts, kind, text, audit, seen).
"""

import asyncio
import json
import os
import plistlib
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from . import inbox, recheck, search
from .case import HOME, Case, all_cases
from .seed import now

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

SCHEMA = """
create table if not exists watch (id integer primary key check (id = 1), every_days int, started text, last text,
    next text, status text, stopped text, why text);
create table if not exists alerts (id integer primary key, ts text, kind text, text text, audit int, seen int default 0);
"""
STATE = ("every_days", "started", "last", "next", "status", "stopped", "why")
EVERY = (1, 3, 7, 30, 90)  # days between checks; 30 and 90 are her monitoring: every month, every 3 months
PLAIN = {30: "every month", 90: "every 3 months", 7: "every week", 3: "every 3 days", 1: "every day"}
TICK = 600  # seconds between the app's looks at what's due
RETRY = timedelta(hours=1)  # after a failed run
# Calibration knobs for "don't make the Mac lag"
BUSY_LOAD = 0.5  # 1-minute load average per core above which the Mac counts as busy
IDLE_S = 300  # no keyboard or mouse for this long: nobody is using the Mac
OVERDUE = timedelta(days=1)  # this late, a check runs even while someone uses the Mac
LABEL = "io.github.example-user.hunt.watch"
TASK = "Hunt watch"  # the Windows Scheduled Task
KEY_DAYS = 3  # a key date makes the case due this many days before it
WAYBACK = "https://web.archive.org/save/"
AGENTS = Path.home() / "Library" / "LaunchAgents"
LOCK = HOME / ".watch.lock"


def state(case) -> dict:
    """{on, every_days, started, last, next, status, stopped, why, unseen_alerts, background}."""
    case.db.executescript(SCHEMA)
    row = (case.rows(f"select {', '.join(STATE)} from watch") or [dict.fromkeys(STATE)])[0]
    unseen = case.db.execute("select count(*) from alerts where not seen").fetchone()[0]
    return {"on": bool(row["started"] and not row["stopped"]), **row, "unseen_alerts": unseen,
            "background": background()}


def start(case, every_days: int) -> dict:
    """Watch the case every `every_days`, or change how often. The first check is one interval from now
    (or from the last one). ValueError for another interval, or a case that can't be watched any more."""
    if every_days not in EVERY:
        raise ValueError(f"every_days must be one of {', '.join(map(str, EVERY))}")
    if why := _ended(case):
        raise ValueError(f"this case can't be watched: {why}")
    s = state(case)
    started, last = (s["started"], s["last"]) if s["on"] else (now(), None)
    nxt = _iso(_dt(last or now()) + timedelta(days=every_days))
    case.db.execute("insert or replace into watch values (1, ?, ?, ?, ?, ?, null, null)",
                    (every_days, started, last, nxt, s["status"] if s["on"] else None))
    case.audit("watch on", {"every_days": every_days, "next": nxt})
    return state(case)


def stop(case, why: str) -> dict:
    if state(case)["on"]:
        case.db.execute("update watch set stopped = ?, why = ?, next = null", (now(), why))
        case.audit("watch off", {"why": why})
    return state(case)


def due() -> list[Case]:
    """Watched cases whose next check has come, most overdue first. Cases that should stop are stopped."""
    out = []
    for slug in all_cases():
        c = Case.open(slug)
        s = state(c)
        if key := key_date_due(c):
            out.append((key, c))
            continue
        if not s["on"]:
            continue
        if why := _ended(c):
            stop(c, why)
        elif s["next"] <= now():
            out.append((s["next"], c))
    return [c for _, c in sorted(out, key=lambda x: x[0])]


def due_list() -> dict:
    """For the home screen: {count, changed, line, cases: [{slug, label, every_days, every, next, due, changed, news}]} for
    every watched case, the ones with unseen news first, then the due ones ("2 cases changed", "3 cases are due a check")."""
    out, today = [], now()
    for slug in all_cases():
        c = Case.open(slug)
        s = state(c)
        if not s["on"]:
            continue
        due = bool(s["next"] and s["next"] <= today) or bool(key_date_due(c))
        news = [a["text"] for a in alerts(c) if not a["seen"]]
        out.append({"slug": slug, "label": c.details()["label"], "every_days": s["every_days"],
                    "every": PLAIN.get(s["every_days"], f"every {s['every_days']} days"), "next": s["next"], "due": due,
                    "changed": bool(news), "news": news[:5]})
    out.sort(key=lambda x: (not x["changed"], not x["due"], x["next"] or ""))
    changed = sum(x["changed"] for x in out)
    return {"count": sum(x["due"] for x in out), "changed": changed, "cases": out,
            # the home screen's line: news first ("2 cases changed"), else what's due ("3 cases are due a check")
            "line": f"{changed} case{'s' * (changed != 1)} changed" if changed else
            (f"{n} case{'s are' if n != 1 else ' is'} due a check" if (n := sum(x["due"] for x in out)) else None)}


def key_dates(case) -> list[dict]:
    from .report import key_dates as read
    return read(case)


def set_key_dates(case, dates: list[dict]) -> list[dict]:
    """Replace the case's key dates [{label, date YYYY-MM-DD}]. ValueError on a bad one. Audited."""
    clean = []
    for k in dates:
        label, day = str((k or {}).get("label") or "").strip(), str((k or {}).get("date") or "")
        try:
            datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"key date {day!r} must be YYYY-MM-DD")
        if not label or len(label) > 100:
            raise ValueError("each key date needs a label (under 100 characters)")
        clean.append({"label": label, "date": day})
    case.db.execute("insert or replace into meta values ('key_dates', ?)", (json.dumps(clean),))
    case.audit("key dates", {"key_dates": clean})
    return key_dates(case)


def key_date_due(case) -> str | None:
    """The key date a check is due for now (within KEY_DAYS ahead, not yet checked for), or None."""
    if _ended(case) or not key_dates(case):
        return None
    done, today = set(json.loads(case.meta("key_dates_checked") or "[]")), datetime.now(UTC).date()
    for k in key_dates(case):
        d = datetime.strptime(k["date"], "%Y-%m-%d").date()
        if k["date"] not in done and today <= d <= today + timedelta(days=KEY_DAYS):
            return _iso(datetime(d.year, d.month, d.day, tzinfo=UTC) - timedelta(days=KEY_DAYS))
    return None


def changes(case, look: bool = False) -> dict:
    """What's new and what's gone since she last looked: {since, new: [post], gone: [post], alerts}. look=True marks
    now as her last look."""
    tables = {r["name"] for r in case.rows("select name from sqlite_master where type = 'table'")}
    since = case.meta("changes_seen") or ""
    new = case.rows("select id, source, url, account_url, posted_at, fetched_at, text from posts where fetched_at > ? "
                    "order by fetched_at desc", since) if "posts" in tables else []
    gone = case.rows("select p.id, p.source, p.url, p.account_url, p.posted_at, g.noticed from post_gone g join posts p "
                     "on p.id = g.post_id where g.noticed > ? order by g.noticed desc", since) if "post_gone" in tables else []
    out = {"since": since or None, "new": new, "gone": gone, "alerts": [a for a in alerts(case) if a["ts"] > since]}
    if look:
        case.db.execute("insert or replace into meta values ('changes_seen', ?)", (now(),))
    return out


async def wayback(case, urls: list[str]) -> int:
    """Ask the Wayback Machine to save each profile now. Best effort: a refusal or timeout is logged, never fatal.
    Returns how many it saved."""
    import httpx
    saved = 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10), trust_env=False, follow_redirects=False,
                                 proxy=os.environ.get("HUNT_PROXY") or None,
                                 headers={"user-agent": "Hunt (private investigation tool)"}) as client:
        for url in urls:
            try:
                r = await client.get(WAYBACK + url)
                where = r.headers.get("content-location") or r.headers.get("location") or ""
                ok = r.status_code in (200, 302) and "/web/" in where
            except httpx.HTTPError as e:
                ok, where = False, type(e).__name__
            saved += ok
            case.audit("wayback save", {"url": url, "ok": ok, "archived": ("https://web.archive.org" + where)
                                        if ok and where.startswith("/") else where})
    return saved


def busy(overdue: bool = False) -> str | None:
    """Why a check shouldn't run now, or None."""
    if _on_battery():
        return "on battery"
    if _load() > BUSY_LOAD:
        return "the Mac is busy"
    if not overdue and _idle_s() < IDLE_S:
        return "the Mac is in use"
    return None


async def tick(run_one, skip=lambda slug: False) -> list[str]:
    """One round over the due cases, one at a time: `run_one(case)` does the work (the app wraps it in a job).
    The round ends at the first case the Mac is too busy for. Returns a line per case."""
    lines = []
    for c in due():
        label, s = c.details()["label"], state(c)
        if skip(c.name):
            lines.append(f"{label}: another job is running; next round")
            continue
        if why := busy(overdue=datetime.now(UTC) - _dt(s["next"] or key_date_due(c) or now()) > OVERDUE):
            c.db.execute("update watch set status = ?", (f"waiting: {why}",))
            lines.append(f"{label}: waiting ({why})")
            break
        try:
            summary = await run_one(c)
            lines.append(f"{label}: {summary['new_posts']} new posts, {summary['new_flagged']} newly flagged, "
                         f"{summary['changes']} changes")
        except Exception as e:  # the next round tries again
            c.db.execute("update watch set last = ?, next = ?, status = ?",
                         (now(), _iso(datetime.now(UTC) + RETRY), f"failed: {type(e).__name__}: {e}"))
            lines.append(f"{label}: failed, trying again in an hour: {e}")
    return lines


async def run(case, emit, pause: asyncio.Event | None = None) -> dict:
    """One watch run: recheck, scan new media, alert. {new_posts, changes, new_flagged, alerts}."""
    from . import scan  # CLIP and the vision model: loaded only when a run happens
    if pause is None:
        pause = asyncio.Event()
        pause.set()
    accounts = await recheck.confirmed(case)
    if not accounts:
        raise LookupError("no accounts are marked as the subject's")
    changes = []

    def heard(e):
        if e.get("type") == "change":
            changes.append(e)
        if e != {"type": "stage", "stage": "done"}:  # the scan comes next
            emit(e)
    before = {h["id"] for h in scan.hits(case)}
    started = now()
    key = key_date_due(case)
    try:  # her accounts read again through collect's free readers (instaloader, yt-dlp, the Facebook reader)
        if os.environ.get("HUNT_OFFLINE"):  # offline checks never reach a live site
            raise RuntimeError("offline")
        from . import collect
        await collect.run(case, [a["url"] for a in accounts], heard, injury=case.details()["injury_date"])
    except Exception as e:  # collect not merged, or a source down: the re-check below still runs
        emit({"type": "log", "message": f"collect: {type(e).__name__}: {e}"})
    checked = await recheck.run(case, accounts, heard, pause)
    try:
        await wayback(case, [a if isinstance(a, str) else a.get("url") for a in accounts])
    except Exception as e:  # never stops the check
        emit({"type": "log", "text": f"Wayback: {type(e).__name__}"})
    d = case.details()
    await scan.run(case, d["look_for"], d["limits"] or "", d["injury_date"], emit, pause)  # scan takes its own scan.GPU lock
    flagged = [h for h in scan.hits(case) if h["id"] not in before]
    news = new_accounts(case) + new_posts(case, started)
    summary = {"new_posts": checked["new_posts"], "changes": checked["changes"],
               "new_flagged": len({h["post_id"] for h in flagged}), "alerts": len(_alert(case, flagged, changes, news))}
    nxt = _iso(datetime.now(UTC) + timedelta(days=state(case)["every_days"] or 7))
    case.db.execute("update watch set last = ?, next = ?, status = 'ok'", (now(), nxt))
    if key:  # the check before an exam or hearing: once per key date
        today = datetime.now(UTC).date()
        done = set(json.loads(case.meta("key_dates_checked") or "[]")) | {
            k["date"] for k in key_dates(case) if today <= datetime.strptime(k["date"], "%Y-%m-%d").date() <= today + timedelta(days=KEY_DAYS)}
        case.db.execute("insert or replace into meta values ('key_dates_checked', ?)", (json.dumps(sorted(done)),))
    case.audit("watch run", summary)
    return summary


def new_accounts(case) -> list[tuple[str, str, dict]]:
    """Possible accounts (search's 'likely' or better, not ruled out) that weren't there at the last check. The first
    check only remembers them. [(kind, text, cites)]"""
    try:
        cands = search.build(case)["candidates"]
    except Exception:  # a case with no search yet
        return []
    now_ = {c["url"]: c["site"] for c in cands if (c.get("probability") or 0) >= search.LIKELY and c.get("decision") != "not him"}
    had = case.meta("watch_accounts")
    case.db.execute("insert or replace into meta values ('watch_accounts', ?)", (json.dumps(sorted(now_)),))
    if had is None:
        return []
    new = [u for u in now_ if u not in set(json.loads(had))]
    return [("new account", f"a new possible account on {now_[u]}", {"url": u}) for u in new]


def new_posts(case, since: str, few: int = 3) -> list[tuple[str, str, dict]]:
    """Posts read in this check that were posted inside her window (the date of loss forward, else six months back):
    how many per site, and the first few. [(kind, text, cites)]"""
    from .collect import window_start
    if not case.rows("select 1 from sqlite_master where name = 'posts'"):
        return []
    start = window_start(case.details()["injury_date"])
    rows = case.rows("select id, source, url, posted_at from posts where fetched_at >= ? and substr(posted_at, 1, 10) >= ? "
                     "order by posted_at", since, start)
    out = []
    for site in dict.fromkeys(r["source"] for r in rows):
        mine = [r for r in rows if r["source"] == site]
        out.append(("new posts", f"{len(mine)} new post{'s' * (len(mine) != 1)} on {site} since the "
                    + ("date of loss" if case.details()["injury_date"] else "last six months"),
                    {"posts": [r["id"] for r in mine], "first": [{"url": r["url"], "posted_at": r["posted_at"]} for r in mine[:few]]}))
    return out


def alerts(case) -> list[dict]:
    """Newest first, each with the citation of its audit entry."""
    case.db.executescript(SCHEMA)
    return [{**a, "seen": bool(a["seen"]), "cite": f"M-a{a['audit']}"}
            for a in case.rows("select * from alerts order by id desc")]


def mark_seen(case) -> int:
    case.db.executescript(SCHEMA)
    return case.db.execute("update alerts set seen = 1 where not seen").rowcount


def background() -> bool:
    if sys.platform == "win32":
        return _schtasks("/Query", "/TN", TASK).returncode == 0
    return (AGENTS / f"{LABEL}.plist").exists()


def _keep_watching_windows(on: bool) -> bool:
    """A per-user Scheduled Task running `hunt watch` hourly while Hunt is closed (at low priority: Windows gives
    scheduled tasks below-normal priority by default)."""
    script = HOME / "watch-task.cmd"
    if on:
        env = "".join(f'set "{k}={os.environ[k]}"\r\n' for k in ("HUNT_HOME", "HUNT_PROXY", "HUNT_VLM", "HUNT_VLM_HOST",
                                                                   "HUNT_CHAT_HOST", "PYTHONUTF8") if os.environ.get(k))
        py = Path(sys.executable)
        py = py.with_name("pythonw.exe") if py.with_name("pythonw.exe").is_file() else py  # no console window
        script.write_text(f"@echo off\r\n{env}\"{py}\" -c \"from hunt.cli import main; main()\" watch >> \"{HOME / 'watch.log'}\" 2>&1\r\n")
        done = _schtasks("/Create", "/F", "/TN", TASK, "/SC", "HOURLY", "/TR", f'"{script}"')
        if done.returncode:
            raise OSError(f"Task Scheduler couldn't add it: {done.stderr.strip() or done.stdout.strip()}")
    else:
        _schtasks("/Delete", "/F", "/TN", TASK)  # fails harmlessly if it isn't there
        script.unlink(missing_ok=True)
    return on


def _schtasks(*args) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["schtasks", *args], capture_output=True, text=True, timeout=30)
    except OSError as e:
        return subprocess.CompletedProcess(args, 1, "", str(e))


def keep_watching(on: bool) -> bool:
    """Install (or remove) the LaunchAgent that runs `hunt watch` hourly while Hunt is closed. Audited in every
    watched case. Removal unloads it and moves its plist to the Trash. Returns whether it's installed."""
    if sys.platform == "win32":
        if on != background():
            _keep_watching_windows(on)
            for slug in all_cases():
                if state(c := Case.open(slug))["on"]:
                    c.audit("background watching", {"on": on, "task": TASK})
        return on
    plist = AGENTS / f"{LABEL}.plist"
    if on == plist.exists():
        return on
    if on:
        AGENTS.mkdir(parents=True, exist_ok=True)
        log = str(HOME / "watch.log")
        plist.write_bytes(plistlib.dumps({
            "Label": LABEL, "ProgramArguments": [sys.executable, "-c", "from hunt.cli import main; main()", "watch"],
            "StartInterval": 3600, "RunAtLoad": False, "ProcessType": "Background", "LowPriorityIO": True, "Nice": 10,
            # the proxy too: a background check must leave the machine the way the app does
            "EnvironmentVariables": {k: os.environ[k] for k in ("HUNT_HOME", "HUNT_PROXY", "HUNT_VLM") if os.environ.get(k)},
            "StandardOutPath": log, "StandardErrorPath": log}))
        done = _launchctl("bootstrap", f"gui/{os.getuid()}", str(plist))
        if done.returncode:
            inbox._trash(plist)
            raise OSError(f"launchctl couldn't start it: {done.stderr.strip()}")
    else:
        _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")  # fails harmlessly if it isn't loaded
        inbox._trash(plist)
    for slug in all_cases():
        if state(c := Case.open(slug))["on"]:
            c.audit("background watching", {"on": on, "agent": str(plist)})
    return on


def take_lock():
    """One watch run at a time across processes. The open lock file (keep it open to hold the lock), or
    None while another process holds it."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    f = open(LOCK, "a")
    try:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except BlockingIOError if fcntl else OSError:  # msvcrt says "locked" as a plain OSError
        f.close()
        return None


def _alert(case, flagged: list[dict], changes: list[dict], news: list[tuple] = ()) -> list[int]:
    """What an investigator wants to hear about at once. Each is audited; one notification for them all."""
    found = list(news)
    if flagged:
        n = len({h["post_id"] for h in flagged})
        found.append(("flagged", f"{n} new flagged post{'s' * (n != 1)}", {"hits": [h["id"] for h in flagged]}))
    for c in changes:
        site = inbox.from_url(c["account"])["platform"] or urlparse(c["account"]).netloc
        if c["change"] == "posts gone" and c["none_left"]:
            found.append(("no posts", f"{site} shows no posts any more (made private, or emptied)", {"change": c["audit"]}))
        elif c["change"] == "posts gone":
            n = len(c["posts"])
            found.append(("posts gone", f"{n} post{'s' * (n != 1)} gone from {site}", {"change": c["audit"]}))
        elif c["change"] == "account gone":
            found.append(("account gone", f"the {site} account can't be found", {"change": c["audit"]}))
        elif c["change"] == "profile changed":
            found.append(("profile changed", f"the {site} account's {c.get('field') or 'profile'} changed", {"change": c["audit"]}))
        elif c["change"] == "page changed":  # extract's dated line ("Followers: 1,310 on … (was 1,204 on …)")
            found.append(("page changed", f"{site}: {c['text']}", {"change": c["audit"]}))
    ids = []
    for kind, text, cites in found:
        audit = case.audit("alert", {"kind": kind, "text": text, **cites})
        ids.append(case.db.execute("insert into alerts values (null, ?, ?, ?, ?, 0)", (now(), kind, text, audit)).lastrowid)
    if found:
        _notify(f"{case.details()['label']}: {'; '.join(text for _, text, _ in found)}")
    return ids


def _notify(text: str):
    """A local macOS notification. Counts only, never post text or handles: macOS can show it on the lock screen."""
    if sys.platform != "darwin":  # shortcut: no Windows toast yet; the alerts list in the app carries them
        return
    try:  # the text goes in as an argument, never into the script
        subprocess.run(["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Hunt"',
                        "-e", "end run", text], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _launchctl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, timeout=30)


def _on_battery() -> bool:
    if sys.platform == "win32":
        s = _power()
        return bool(s) and s.ACLineStatus == 0
    try:
        return "'Battery Power'" in subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True,
                                                    timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def _load() -> float:
    if not hasattr(os, "getloadavg"):  # shortcut: Windows has no load average; idle and battery still gate it
        return 0.0
    return os.getloadavg()[0] / (os.cpu_count() or 1)


def _idle_s() -> float:
    """Seconds since the last keyboard or mouse input; infinite when it can't be read."""
    if sys.platform == "win32":
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return float("inf")
        return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return float("inf")
    m = re.search(r'"HIDIdleTime" = (\d+)', out)
    return int(m[1]) / 1e9 if m else float("inf")


def _power():
    """Windows' SYSTEM_POWER_STATUS, or None."""
    import ctypes

    class STATUS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
    s = STATUS()
    return s if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)) else None


def _ended(case) -> str | None:
    """Why the case may not be watched any more, or None."""
    return "the case is closed" if case.status()["closed"] else None


def _dt(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")
