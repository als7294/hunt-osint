"""Search a case's seeds: fan out to every source, place locations, fetch profile photos,
screenshot likely matches, and score everything into one report (build).

Progress goes to `emit(event)` : the app streams it
to the browser, the CLI prints it.
"""

from .hid import hid
import asyncio
import contextlib
import copy
import hashlib
import io
import json
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from dataclasses import asdict
from urllib.parse import urlparse

import httpx
from PIL import Image

from . import emails, entity, enrich, geo, joint, learning, match, news, people_index, photo, pivot
from .capture import screenshots
from .case import Case
from .seed import Finding, Seed, now
from .sources import SOURCES
from .sources._api import Limited
from .sources._page import Refused
from .sources._api import UA  # Hunt's own, honest User-Agent (C7), never a browser's

LIKELY = 0.55  # ICD 203 "likely" or better: screenshot it and pivot from it
HEAVY = asyncio.Lock()  # one heavy job at a time on the machine: Playwright, the media scan
# ponytail: site default avatars recognised by URL only. Upgrade: remember hashes seen on many
# unrelated handles across cases and treat those as defaults too.
DEFAULT_AVATAR = re.compile(r"default|placeholder|blank|anonymous|mystery|[?&]d=mm|identicon|no[-_]?avatar|"
                            r"avatar[-_]?(?:default|missing)|/defaults?/|silhouette|personalProfileImage|"
                            # a forum's letter picture (Discourse's /letter/s/…) or drawn initials: one per first letter
                            r"/letter/|letter[-_]avatar|ui-avatars\.com|/initials/", re.I)
OWN = ("username", "email", "url")  # seeds that name an account outright, as a name never does


SOURCE_S = 45  # seconds one source gets per seed before it is skipped
FANOUT_S = 100  # seconds the whole fan-out gets: what is still running then is skipped, the rest is scored
FIRST_S = 50  # seconds to her first results ("done" stage, first_pass): slower sources keep going behind them. 50, not 60:
# the PC run (12-04) landed at 60.1 s, the fan-out cut (FIRST_S - 15) plus reading pages and placing locations
BUDGET_S = 115  # seconds for the whole search, sharpening included (screenshots aside): under 2 minutes, the slow
# steps running side by side (run()) rather than in one queue
FOLLOW_S = 180  # seconds for following their accounts and the second search it starts
AUTO_PASSES = 2  # accounts the search set itself that get the deep follow-up without her click, per search
TEN_MIN_S = 600  # the owner's whole-search target
SECOND_S = 600  # the whole follow-up after "That's them" (second_pass): at 180 s its last steps (published emails, the
# same post on two accounts, what the account teaches) were cancelled on most cases; it runs behind her, not in her way
# The steps after her first results each run on a clock of their own. They used to count from the search's start against
# BUDGET_S, and only began after the slow sources (100 s) and the name search (180 s), so every one of them got the 3 s
# floor: profiles went unread and nothing was followed (the lead's self-test, 2026-12-05: an account found at 17 s, never
# opened). Planned to fit the owner's 10 minutes for the whole hunt: first results by FIRST_S, finding done by about 290 s,
# faces by about 410 s, which leaves about 190 s for circle.after_search and the detective.
FINDING_S = 240  # reading profiles, handle forms, following their accounts, emails: from her first results
LATE_S = 90  # the same steps again for what the slow sources and the name search brought in
BESIDE_S = 150  # photos, same posts, posts and comments ahead, birthdays, captions, papers: beside the finding
FACES_S = 120  # the face checks and the same-vehicle check
GUESSES = 40  # handles guessed from a name, at most (pivot.handle_guesses)
# Public-record sources: on unless the case says off (Settings "records_always", on by default since the settings-defaults merge)
RECORDS = {"fec", "edgar", "npi", "courtlistener", "courts", "licences", "businesses", "fmcsa", "activity", "athlinks",
           "ultrasignup", "usapl", "crossfit", "utr", "voter", "knot", "parcels", "ucc", "discipline", "registries", "boards",
           "opencorporates", "census1950", "directories", "vitals", "ids_national", "ids_boards", "ids_insurance"}  # ids_*: the ids session's
STATE_SOURCES = {"voter": {"FL", "NC", "OH"}, "parcels": {"FL"}}  # plus every courts_xx: its own state only
GUESS_SOURCES = ("majors", "snapchat", "threads")  # quick logged-out checks of the main platforms, for guessed handles
FIRST = ("signedin", "sidedoor", "threads", "facebook-free", "majors", "snapchat", "facebook")  # free readers before paid ones  # main platforms first
NAME_SOCIAL = {"signedin", "sidedoor", "github", "bluesky", "mastodon", "stackexchange"}  # name searches that only list namesakes


async def run(case: Case, seeds: list[Seed], emit, capture: bool = True, pause: asyncio.Event | None = None) -> dict:
    """Search `seeds` within the case and return build(). Waits on `pause` between steps."""
    async def step(stage):
        if pause:
            await pause.wait()
        emit({"type": "stage", "stage": stage})

    case.add_seeds(seeds)  # a seed taken from a lead keeps its source
    if more := [Seed("name", a) for a in file_aliases(case) if a.lower() not in {s.value.lower() for s in seeds}]:
        case.add_seeds(more, typed=True)  # her file's other names: searched like the name, everywhere the name is
        seeds = seeds + more
        emit({"type": "log", "message": f"Searching {len(more)} other name{'s' * (len(more) > 1)} from the case file too"})
    case.audit("search", {"seeds": [asdict(s) for s in seeds]})
    started = time.monotonic()
    await step("asking")
    from . import followup  # a handle or profile she typed: that account is dug into at once, beside the fan-out
    first = asyncio.ensure_future(_deadline(followup.mine_first(case, seeds, emit), "reading their own account first", emit, 75))
    circle, named = _circle(), None
    if circle and hasattr(circle, "name_search") and not any(s.kind == "username" for s in case.seeds()):
        # no handle to start from: the circle session searches each name in their towns, beside the fan-out
        named = asyncio.ensure_future(_deadline(circle.name_search(case, emit), "searching their name in their towns", emit, 180))

    whole = budget(case)

    def left(cap: float, by: float | None = None) -> float:  # each step gets what is left of `by`, at most its own cap
        return max(3.0, min(cap, (by or whole) - (time.monotonic() - started)))

    def clock(total: float):  # a phase's own clock, started now: each of its steps gets what is left of `total`, at most its cap
        t0 = time.monotonic()
        return lambda cap: max(3.0, min(cap, total - (time.monotonic() - t0)))

    # where the search's time went, kept on the case (audit "search timing"): seconds from the start at which each phase
    # ended, and how many times the results were rebuilt and for how long (a 1,000-account case rebuilds for seconds)
    marks, builds = {}, {"builds": 0, "build_s": 0.0}

    def mark(what: str):
        marks[what] = round(time.monotonic() - started, 1)

    async def fresh(*a):  # the results as they stand, built off the loop on a connection of its own (the case db is WAL:
        t = time.monotonic()  # a reader never waits on the sources still writing), so the loop keeps the deadlines
        try:
            rep = await abuild(*a)
            keep_set(case, rep)
            return rep
        finally:
            builds["builds"] += 1
            builds["build_s"] = round(builds["build_s"] + time.monotonic() - t, 1)
    rest = await fan_out(case, seeds, emit, soft=FIRST_S - 15)  # what answered by then is scored; the rest keeps running

    # Never built on the loop: a 1,000-account case takes 25-30 s to build (the lead, 2026-12-05), and on the loop that froze
    # every source, every deadline and the app's own pages for that long, several times a search. The case db is WAL and
    # abuild reads on a connection of its own, so sources still writing don't matter to it.
    snap = fresh

    def tell(candidates):
        for c in candidates:
            emit({"type": "account", "url": c["url"], "site": c["site"], "verdict": c["verdict"],
                  "probability": c["probability"], "platform": platform_of(c["url"])})
    await step("finding")
    early = (await snap(case))["candidates"]
    tell(early)  # the likely accounts now, from one build: reading their pages and placing them only sharpens these
    mark("first accounts told")
    await _deadline(enrich.run(case, early, emit), "reading profile pages", emit, left(10, FIRST_S))
    if records_on(case):
        await _deadline(people_index.feed(case, emit), "joining local records", emit, left(5, FIRST_S))
    places = await _deadline(geocode(case, emit), "placing locations", emit, left(20, FIRST_S)) or {}
    report = await snap(case, places)
    was = {c["url"]: (c["verdict"], c["probability"]) for c in early}
    tell([c for c in report["candidates"] if was.get(c["url"]) != (c["verdict"], c["probability"])])  # what placing changed
    mark("first results")
    emit({"type": "stage", "stage": "done", "first_pass": True})  # her results stand; what follows only adds and sharpens

    async def lock_early():  # the possible ID from the records already in (the ids session: under a second at 1,000
        try:  # findings), so it locks with her first results and not at the end of the search; the end call upgrades it
            from .recordsmap import lockin
            if await asyncio.wait_for(threaded(lockin.refresh, case), 20):
                mark("id locked")
                emit({"type": "stage", "stage": "id locked"})
        except Exception as hid_e:  # noqa: BLE001  not merged here, no records yet, or it ran long: the end-of-run call still locks
            hid("search.lock_early", hid_e)
            pass
    locking = asyncio.ensure_future(lock_early())
    # Three groups, not one queue (done in about half the time, every step kept): what finds accounts and emails runs in
    # order, each feeding the next; beside it, what reads only her chosen accounts, the case's posts or local papers; then
    # photos for everything found and the face checks (one after another: one GPU), with archived profiles beside them.
    async def finding(total: float, built):
        # `built`: snap while sources still write (the loop's own connection), abuild once they are done. Every step keeps
        # what it has done on the case (profiles_read, followed, the variant cap), so the late pass only does what is new.
        left = clock(total)
        await _deadline(followup.read_candidates(case, await built(case, places), emit), "reading profiles", emit, left(30))
        if step_on(case, "variants"):
            await _deadline(followup.try_variants(case, await built(case, places), emit), "trying handle forms", emit, left(40))
        await _deadline(followup.run(case, await built(case, places), emit, lambda seeds: fan_out(case, seeds, emit)),
                        "following their accounts", emit, left(FOLLOW_S))
        if step_on(case, "emails"):
            await _deadline(emails.collect(case, await built(case, places), emit), "reading their sites for emails", emit, left(20))
            await _deadline(search_found_emails(case, emit), "trying the emails found for them", emit, left(40))
            await _deadline(find_emails(case, emit), "looking for their published emails", emit, left(60))  # set accounts count

    async def beside():
        left = clock(BESIDE_S)

        async def one(make, what, cap):
            await _deadline(make(), what, emit, left(cap))
        await asyncio.gather(
            one(lambda: avatars(case, report, emit), "fetching profile photos", 20),
            one(lambda: same_posts(case, emit), "looking for the same post on two accounts", 30),
            one(lambda: _with_build(collect_ahead), "reading the top possible accounts' posts and comments", 120),
            one(lambda: _with_build(giveaways), "reading birthdays and work", 30),
            one(lambda: _with_build(sidedoor_captions), "searching captions", SOURCE_S),
            *([one(lambda: papers(case, places, emit), "reading local papers", 60),
               one(lambda: _address(case), "working out a possible address", 120)] if records_on(case) else []))

    async def collect_ahead(case, report, emit):  # before she decides: newest posts, comments, tags (collect.look_ahead)
        from .collect import look_ahead
        return await look_ahead(case, report["candidates"], emit)

    async def _with_build(step):
        return await step(case, await abuild(case, places), emit)

    async def faces():
        left = clock(FACES_S)
        await _deadline(avatars(case, await abuild(case, places), emit), "fetching profile photos", emit, left(15))
        await _deadline(compare_faces(case, await abuild(case, places), emit), "comparing faces", emit, left(30))
        await _deadline(gallery_faces(case, await abuild(case, places), emit), "comparing faces with their posts", emit, left(30))
        await _deadline(linkedin_faces(case, await abuild(case, places), emit), "comparing faces with a LinkedIn photo", emit, left(30))
        from .collect import relative_photos
        await asyncio.gather(  # side by side: the describer's calls and the relatives' page reads don't wait on each other
            _deadline(_vehicles(case, emit), "looking for the same vehicle on two accounts", emit, 60),
            _deadline(relative_photos(case, emit), "looking for them in their relatives' photos", emit, 120))

    await step("checking")
    alongside = asyncio.ensure_future(beside())  # needs nothing the slow sources bring: starts with her first results
    # reading and following start with her first results too: an account found in the first seconds is opened then, not
    # after the slow sources and the name search (which only add more to read, in the late pass below)
    reading = asyncio.ensure_future(finding(FINDING_S, fresh))
    if rest:
        await rest  # the slow sources, up to FANOUT_S from the start
    mark("slow sources")
    if named:
        await named
    mark("name search")
    if more := [s for s in (await first or []) if (s.kind, s.value) not in {(x.kind, x.value) for x in seeds}]:
        emit({"type": "log", "message": f"Searching {len(more)} accounts and emails their own account named"})
        await fan_out(case, more, emit)
    if rest or named or more:  # what came in late: scored and told like the first
        late = await abuild(case, places)
        was = {c["url"]: (c["verdict"], c["probability"]) for c in report["candidates"]}
        tell([c for c in late["candidates"] if was.get(c["url"]) != (c["verdict"], c["probability"])])
        report = late
    await reading
    mark("reading and following")

    async def late():  # what came in late is read and followed too
        if rest or named or more:
            await finding(LATE_S, fresh)
            mark("late pass")
    # the late pass (network) and the face checks (the graphics card) don't wait on each other: the search hands over to
    # the family search and the detective by about five minutes, which is their half of the owner's ten
    await asyncio.gather(late(), faces(), alongside, locking,
                         *([_deadline(_with_build(old_handles), "reading archived profiles", emit, clock(FACES_S)(SOURCE_S))]
                           if step_on(case, "archives") else []))
    mark("faces")
    # The deep follow-up without her click: each account the search set itself gets what
    # "That's them" starts (its username everywhere, its lists, what it teaches, published emails), one at a time, inside
    # the ten minutes. Every site read in it goes through the exits budget like any other.
    passed = set(json.loads(case.meta("auto_followed") or "[]"))
    todo = [c for c in (await fresh(case, places))["candidates"] if c.get("tier") == "set" and not c.get("decision")
            and c.get("kind", "account") == "account" and platform_of(c["url"]) != "other"
            and match.norm_url(c["url"]) not in passed][:AUTO_PASSES]
    left = clock(max(60.0, TEN_MIN_S - (time.monotonic() - started)))
    for c in todo:
        passed.add(match.norm_url(c["url"]))
        case.db.execute("insert or replace into meta values ('auto_followed', ?)", (json.dumps(sorted(passed)),))
        await _deadline(second_pass(case, c["url"], emit, hers=False), f"following the {c['site']} account the search set", emit, left(FOLLOW_S))
    if todo:
        mark("set accounts followed")
    if capture:
        async with HEAVY:
            await screenshot(case, await fresh(case, places), emit)
        mark("screenshots")
    report = await fresh(case, places)
    if report["all_private"]:
        n = sum(c["tier"] == "set" for c in report["candidates"] if c["kind"] == "account")
        emit({"type": "log", "message": f"No visible content is available on {'the account' if n == 1 else f'all {n} accounts'}, which may be due to privacy settings."})
    try:  # the ids session's one solid record, kept fresh for the next build's record_* clues
        from .recordsmap import lockin
        if hasattr(lockin, "lock_in"):
            await asyncio.wait_for(asyncio.to_thread(lockin.lock_in, case), 30)
            report = await fresh(case, places)
    except Exception as hid_e:  # noqa: BLE001  (a lock-in that takes over 30 s is left for the next pass)
        hid("search.run", hid_e)
        pass
    mark("finished")
    case.audit("search timing", marks | builds)
    emit({"type": "log", "message": "search timing: " + ", ".join(f"{k} {v:g} s" for k, v in marks.items())
                                    + f"; results rebuilt {builds['builds']} times, {builds['build_s']:g} s"})
    case.audit("search finished", {"accounts": len(report["candidates"])})
    emit({"type": "stage", "stage": "done"})
    return report


async def _vehicles(case: Case, emit):
    """similar.vehicle_clues: the same vehicle on her chosen account and another. A case with no posts
    saved yet has no posts table to look in, and nothing to compare."""
    from .similar import vehicle_clues
    try:
        return await vehicle_clues(case, emit)
    except sqlite3.OperationalError:
        return []


async def _deadline(work, what: str, emit, seconds: float = SOURCE_S):
    """`work` with a deadline: past it, skipped with a log line, never a stalled search."""
    try:
        return await asyncio.wait_for(work, seconds)
    except TimeoutError:
        emit({"type": "log", "message": f"{what} took longer than {seconds:.0f} s; skipped"})


def _circle():
    try:
        from . import circle
        return circle
    except Exception as hid_e:  # not merged here, or it can't load
        hid("search._circle", hid_e)
        return None


AUTO_SET = "auto_set"  # case meta: the accounts the last build set on its own (tier "set", no call from her yet)


def keep_set(case: Case, report: dict) -> None:
    urls = sorted(match.norm_url(c["url"]) for c in report["candidates"] if c.get("tier") == "set" and not c.get("decision")
                  and c.get("kind", "account") == "account" and c.get("url"))
    if json.dumps(urls) != (case.meta(AUTO_SET) or "[]"):
        case.db.execute("insert or replace into meta values (?, ?)", (AUTO_SET, json.dumps(urls)))
        case.db.commit()


def theirs(case: Case) -> set[str]:
    """Norm urls that count as the person's for the unattended steps (face gallery, full reads, relatives' photos): the
    ones she marked "him" plus the ones the search set itself, minus any she ruled out.
    Exports never use this: a report only ever calls an account selected when she selected it."""
    d = case.decisions()
    auto = set(json.loads(case.meta(AUTO_SET) or "[]"))
    return ({u for u, x in d.items() if u and x["decision"] == "him"} | auto) - {u for u, x in d.items() if x["decision"] == "not him"}


async def _address(case: Case):
    """recordsmap.address.find: the address public sources agree on, saved as an address seed (lock-in reads it)."""
    if os.environ.get("HUNT_OFFLINE") == "1":  # offline checks: no live records sites (as recordsmap does)
        return None
    from .recordsmap import address
    return await address.find(case)


def step_on(case: Case, key: str) -> bool:
    """A search step she can switch off for a case (Settings sets how a new case starts): 'variants' other spellings of a
    username, 'emails' searching with emails found on their pages, 'archives' archived copies of profiles. On unless off."""
    return case.meta(key) != "off"


def budget(case: Case) -> float:
    """Seconds for the whole search: twice as long for a case set to dig longer (meta deep = on)."""
    return BUDGET_S * (2 if case.meta("deep") == "on" else 1)


def records_on(case: Case) -> bool:
    return case.meta("records") != "off"  # on unless she turned it off


def subject_states(case: Case) -> set[str]:
    """The subject's US states, two letters, from the location and address seeds ('Tampa, FL', 'Ohio')."""
    from .profile import STATES, US
    out = set()
    for s in case.seeds():
        if s.kind in ("location", "address"):
            out |= {m.upper() for m in re.findall(r"(?:,\s*|\s)([A-Z]{2})\b", s.value) if m.lower() in STATES}
            out |= {code for name, code in US.items() if re.search(rf"\b{re.escape(name)}\b", s.value.lower())}
    return out


def _skip(src, case: Case, states: set[str]) -> str | None:
    """Why a source sits this search out, or None: records are off, or it is another state's."""
    name = src.NAME
    if name in RECORDS or name.startswith("courts_"):
        if not records_on(case):
            return "public records are off for this case"
        st = {name[-2:].upper()} if re.fullmatch(r"courts_[a-z]{2}", name) else STATE_SOURCES.get(name)
        if st and not st & states:
            return f"covers {', '.join(sorted(st))} only" + (f"; the subject is in {', '.join(sorted(states))}" if states else "; no state known")
    return None


async def papers(case: Case, places, emit):
    """news.collect, unless nothing it goes by has changed since it last ran on this case: the names, and the places,
    relatives and employers a story must name beside them (news.known). A round of leads that changes none of those
    would ask the same papers the same questions, a minute's worth, for the same answers."""
    asked = lambda: hashlib.sha256(json.dumps([sorted(s.value for s in case.seeds() if s.kind == "name"),
                                               news.known(case, build(case, places))], sort_keys=True, default=str).encode()).hexdigest()
    if case.meta("news_asked") == asked():
        return
    emit({"type": "log", "message": "asking the newspaper archives for stories that name them (about a minute)"})
    await news.collect(case, build(case, places), emit)
    case.db.execute("insert or replace into meta values ('news_asked', ?)", (asked(),))  # after: its own stories can add a place


def _hometowns(case) -> list[str]:
    try:
        from .recordsmap.lockin import hometowns
        return hometowns(case)
    except Exception:  # noqa: BLE001  a side place: the search runs without it
        return []


async def fan_out(case: Case, seeds: list[Seed], emit, soft: float | None = None, only: set[str] | None = None,
                  fronts: bool = True):
    """Every source at once, each over its seeds in turn: a source's own pacing holds across seeds, and a
    refusal or rate limit fails only that seed (the source retried once already). Each source gets SOURCE_S a seed
    and the whole fan-out FANOUT_S; an account is told (`account` event) the moment its source returns it.
    A name also searches the handles guessed from it (pivot.handle_guesses) on the main platforms only, at low weight.
    With `soft`, it returns after `soft` seconds with an awaitable for the sources still running (they keep going until
    FANOUT_S): search.run scores what answered and shows her that first.
    With `only` (source names), just those sources run and no handles are guessed: coverage.sweep's catch-up runs."""
    subject, states = case.seeds(), subject_states(case)

    def done(source, seed, status, found, checked, note):
        for f in found:
            case.add_finding(f)
        case.add_run(source.NAME, seed, status, len(found), checked, note)
        emit({"type": "source", "source": source.NAME, "seed": seed.value, "status": status,
              "found": len(found), "checked": checked, "note": note})
        for f in found:  # a first, quick score on its own: build() re-scores it with everything else
            if f.url:
                p, verdict, *_ = match.score(f.seed, f.url, f.attrs, subject)
                emit({"type": "account", "url": f.url, "site": f.site, "verdict": verdict, "probability": round(p, 3),
                      "platform": platform_of(f.url), "first": True})

    narrowing = {src.NAME: [s for s in subject if s.kind in src.NARROWS] for src in SOURCES if hasattr(src, "NARROWS")}
    if "voter" in narrowing:  # the roll where they grew up too (a hometown is a place to narrow by)
        narrowing["voter"] += [Seed("location", h) for h in _hometowns(case)]
    left = {}  # source name -> seeds not answered yet, for the fan-out deadline

    async def run(source, mine, guessed_from=None):
        key = f"{source.NAME}#{id(mine)}"  # one source may run several lists (hers, email fronts, guesses)
        left[key] = list(mine)
        for seed in mine:
            emit({"type": "source", "source": source.NAME, "seed": seed.value, "status": "running",
                  "found": 0, "checked": 0, "note": ""})
            try:
                found, checked, note = await asyncio.wait_for(
                    source.search(seed, narrowing[source.NAME]) if source.NAME in narrowing else source.search(seed),
                    getattr(source, "DEADLINE", SOURCE_S))
                status = "found" if found else "nothing found"
            except TimeoutError:
                found, checked, note, status = [], 0, f"took longer than {getattr(source, 'DEADLINE', SOURCE_S)} s; skipped", "failed"
            except Refused as e:  # refused twice (one retry): this seed fails, the source's other seeds still run
                found, checked, note, status = [], 0, str(e), "failed"
            except Limited as e:
                found, checked, note, status = [], 0, f"rate limit reached: {e}", "failed"
            except Exception as e:  # a broken source is a methodology fact, not a crash
                found, checked, note, status = [], 0, f"{type(e).__name__}: {e}", "failed"
                if type(e).__name__ == "Paused":  # collect's shared budget (exits.Paused): the site wasn't asked at all
                    site, said = str(e).split(" paused")[0], case.__dict__.setdefault("_paused_said", set())
                    note, status = f"not asked: {e}" if site not in said else f"not asked: {site} is paused", "skipped"
                    if site not in said:  # one line per site per search, not one per account
                        said.add(site)
                        emit({"type": "log", "message": str(e)})
            if guessed_from:  # a guess is a lead, never a handle the subject is known to use: match.score weighs it low
                for f in found:
                    f.attrs["guessed_from"] = guessed_from
                note = f"a handle guessed from '{guessed_from}'; " + note
            left[key].remove(seed)
            done(source, seed, status, found, checked, note)

    for seed in seeds:
        logged = case.rows("select 1 from runs where source = '-' and seed_kind = ? and seed = ?", seed.kind, seed.value)
        if not logged and not any(seed.kind in src.KINDS for src in SOURCES):
            case.add_run("-", seed, "skipped", 0, 0, "no source searches this kind yet; used to score matches")
    jobs, skipped = [], []
    places = [s.value for s in subject if s.kind in ("location", "address")]
    others = any(s.kind in ("username", "email", "phone", "url") for s in subject)
    crowded = {s.value for s in seeds if s.kind == "name" and others and (why := common_pair(s.value, places))
               and not emit({"type": "log", "message": f"{why[0].upper()}{why[1:]}: skipped the name search, leaning on the other details"})}
    for src in sorted(SOURCES, key=lambda s: s.NAME not in FIRST):
        if only is not None and src.NAME not in only:
            continue
        if mine := [s for s in seeds if s.kind in src.KINDS and not (s.kind == "name" and s.value in crowded and src.NAME in NAME_SOCIAL)]:
            if why := _skip(src, case, states):
                skipped.append(src.NAME)
                continue
            jobs.append(run(src, mine))
    if skipped:
        emit({"type": "log", "message": f"left out {len(skipped)} public-record sources ({_skip_why(case)})"})
    names = [s.value for s in subject if s.kind == "name"]
    lead = {v for v, src in case.derived().items() if str(src).startswith(("lead:", "possible"))}  # guessed or existence-only
    # fronts=False (a possible email searched on its Google tie): its front is no handle; nor a guessed one's (lead)
    good, generic = email_fronts([s for s in seeds if s.value.lower() not in lead], names) if only is None and fronts else ([], [])
    if good:  # a distinctive email front is a handle of theirs: searched like one she typed
        fronts = [Seed("username", h) for h in good if h not in {s.value.lower() for s in subject}]
        case.add_seeds(fronts, {h.value: f"mailto:{next(s.value for s in seeds if s.kind == 'email' and h.value in s.value.lower())}"
                                for h in fronts})
        jobs += [run(src, fronts) for src in SOURCES if "username" in src.KINDS and not _skip(src, case, states)]
        if fronts:
            emit({"type": "log", "message": f"Searching {', '.join(h.value for h in fronts)}: the front of their email"})
    guessed = guesses(case, seeds) if only is None else {}
    for h in generic:  # a generic front: more than one person may use it, so every site, weighed like a guess until something agrees
        jobs += [run(src, [Seed("username", h)], guessed_from=f"the front of an email in the file ({h}@…)")
                 for src in SOURCES if "username" in src.KINDS and not _skip(src, case, states)]
    if guessed:
        case.audit("handle guesses", {"from": {n: hs for n, hs in guessed.items()}})
        by_name = {src.NAME: src for src in SOURCES}
        for name, handles in guessed.items():
            for src in (by_name[n] for n in GUESS_SOURCES if n in by_name):
                jobs.append(run(src, [Seed("username", h) for h in handles], guessed_from=name))
        emit({"type": "log", "message": f"trying {sum(map(len, guessed.values()))} handles guessed from the name on the main platforms"})
    emit({"type": "log", "message": f"searching: {len(jobs)} sources"})
    from . import sidedoor
    sidedoor.CASE.set(case)  # the case the side door works for (the tasks below copy this context)
    tasks = [asyncio.ensure_future(j) for j in jobs]
    if not tasks:
        return None
    began = time.monotonic()
    if soft:
        _, pending = await asyncio.wait(tasks, timeout=soft)
        return asyncio.ensure_future(_finish(case, pending, left, emit, FANOUT_S - (time.monotonic() - began))) if pending else None
    await _finish(case, tasks, left, emit, FANOUT_S)


async def _finish(case: Case, tasks, left: dict, emit, seconds: float):
    """Wait up to `seconds` for the fan-out's `tasks`; skip and log what is still running then."""
    _, pending = await asyncio.wait(tasks, timeout=max(seconds, 0.1))
    for t in pending:
        t.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
        by_name = {src.NAME: src for src in SOURCES}
        for key, rest in left.items():
            for seed in rest:
                name = by_name[key.split("#")[0]].NAME
                case.add_run(name, seed, "failed", 0, 0, f"didn't answer within the search's {FANOUT_S} s; skipped")
                emit({"type": "source", "source": name, "seed": seed.value, "status": "failed", "found": 0, "checked": 0,
                      "note": "didn't answer in time"})
        emit({"type": "log", "message": f"{len(pending)} slow sources skipped at the {FANOUT_S} s deadline"})


# the investigator: name + city only pays when the pair is uncommon. shortcut: the 60 biggest US cities and the 100 commonest
# surnames by hand (Census 2020 / 2010 lists), with match.FIRST_NAMES; upgrade to real frequency tables when a case needs it.
BIG_CITIES = set("""new york|los angeles|chicago|houston|phoenix|philadelphia|san antonio|san diego|dallas|jacksonville|fort worth|
san jose|austin|charlotte|columbus|indianapolis|san francisco|seattle|denver|oklahoma city|nashville|washington|el paso|las vegas|
boston|detroit|portland|louisville|memphis|baltimore|milwaukee|albuquerque|tucson|fresno|sacramento|mesa|atlanta|kansas city|
colorado springs|omaha|raleigh|miami|virginia beach|long beach|oakland|minneapolis|bakersfield|tulsa|tampa|arlington|wichita|
aurora|new orleans|cleveland|honolulu|anaheim|henderson|orlando|lexington|stockton|brooklyn|bronx|queens""".replace("\n", "").split("|"))
SURNAMES = set(match.SURNAME_RANK)


def common_pair(name: str, places: list[str]) -> str | None:
    """Why a name search would only return namesakes ("a common name in a big city"), or None when the pair is uncommon."""
    w = pivot._words(name)
    if len(w) < 2 or w[-1] not in SURNAMES or w[0] not in match.FIRST_NAMES:
        return None
    big = next((p for p in places if p.split(",")[0].strip().lower() in BIG_CITIES), None)
    return f"'{name}' is a common name and {big.split(',')[0].strip()} a big city" if big else None


def email_fronts(seeds: list[Seed], names: list[str]) -> tuple[list[str], list[str]]:
    """(distinctive, generic) handles from the front of each email ("jdoe_fitness@…" → jdoe_fitness). Generic ones
    (first.last, a name with digits, initials and digits) are still searched, weighed low until something else agrees."""
    words = {w for n in names for w in pivot._words(n)}
    good, generic = [], []
    for s in seeds:
        if s.kind != "email" or pivot.role_email(s.value) or not (h := pivot.email_handle(s.value) or s.value.split("@")[0].lower()) \
                or len(h) < 4:
            continue
        bare = re.sub(r"[\d._-]", " ", h).split()
        plain = re.fullmatch(r"[a-z]{1,3}\d+", h) or bare and all(b in words or len(b) <= 2 or b in match.FIRST_NAMES
                                                                  or _of_name(b, words) for b in bare)
        (generic if plain else good).append(h)
    return list(dict.fromkeys(good)), list(dict.fromkeys(generic))


_of_name = match.of_name  # moved to match: links carrying a name-only handle count for nothing there too


def _skip_why(case: Case) -> str:
    return "public records are off for this case" if not records_on(case) else "they cover other states"


def guesses(case: Case, seeds: list[Seed]) -> dict[str, list[str]]:
    """name -> handles guessed from it, for the name seeds being searched: their other names (maiden, married, aka: every
    name seed), nicknames, middle name, initials and birth year. Handles the case already has are left out."""
    names = [s.value for s in seeds if s.kind == "name"]
    if not names:
        return {}
    every = case.seeds()
    years = birth_years(every)
    others = [s.value for s in every if s.kind == "name"]
    have = {s.value.lower() for s in every if s.kind == "username"}
    out, total = {}, 0
    for n in names:
        hs = [h for h in pivot.handle_guesses(n, [o for o in others if o != n], years, limit=GUESSES) if h not in have]
        hs = hs[:max(0, GUESSES - total)]
        total += len(hs)
        if hs:
            out[n] = hs
    return out


def birth_years(seeds: list[Seed]) -> list[int]:
    from datetime import date
    out = [int(s.value[:4]) for s in seeds if s.kind == "dob" and s.value[:4].isdigit()]
    out += [date.today().year - int(s.value) for s in seeds if s.kind == "age" and str(s.value).isdigit()]
    return out


async def geocode(case: Case, emit=None, audit: bool = True, live: bool = True) -> dict:
    """Place every location string in the case, if the subject has a known place to compare with. Not `live`: only
    the strings the cache already answers, with no request, so a screen opened mid-search doesn't queue behind the
    search's own lookups at one a second."""
    texts = {s.value for s in case.seeds() if s.kind in ("address", "location")}
    chosen = {match.norm_url(u) for u, d in case.decisions().items() if u and d["decision"] == "him"}
    if not texts and not chosen:
        return {}
    texts |= {str(v).strip() for r in case.rows("select url, attrs from findings") if match.norm_url(r["url"] or "") in chosen
              for k, _ in AREA_KEYS + HOME_KEYS if (v := json.loads(r["attrs"]).get(k))}  # where her chosen accounts put them
    circle = _circle()
    texts |= {str(p["city"]) for p in ((circle.load(case).get("people") or []) if circle and hasattr(circle, "load") else [])
              if p.get("city")}  # where the people around them are: hometown evidence
    texts |= {str(f["place"]) for f in json.loads(case.meta("photo_places") or "[]") if f.get("place")}  # their pictures
    texts |= {str(f["value"]["place"]) for r in case.rows("select url, attrs, site from findings")  # extract's place facts
              if match.norm_url(r["url"] or "") in chosen
              for f in _place_facts({"url": r["url"], "attrs": json.loads(r["attrs"]), "site": r["site"]})
              if isinstance(f.get("value"), dict) and f["value"].get("place")}
    try:  # the towns their own videos name (extract.life_story's facts kept by creator mode)
        from . import extract
        texts |= {str(f["value"]["place"]) for f in extract.story_stored(case, list(chosen))
                  if f.get("kind") == "place" and isinstance(f.get("value"), dict) and f["value"].get("place")}
    except (ImportError, AttributeError):
        pass
    posted = posted_places(case)
    texts |= {t for r in case.rows("select url, attrs from findings")
              if (t := match.place_text(json.loads(r["attrs"]) | posted.get(match.norm_url(r["url"] or ""), {})))}
    if emit:
        emit({"type": "log", "message": f"placing {len(texts)} locations (US towns on this Mac from GeoNames; the rest OpenStreetMap, 1/s, cached)"})
    if not live:
        cache = geo._load()
        texts = {t for t in texts if _cached(t, cache)}
    places = await _locate(sorted(texts), emit)
    if audit:
        case.audit("geocode", {"strings": len(texts), "placed": sum(p is not None for p in places.values()),
                               "service": "nominatim.openstreetmap.org (uncached strings only)"})
    return places


AREA_KEYS = (("location", "lists the location"), ("studied_at", "lists the school"))  # describe only, never "lives in"


def area_pieces(candidates: list[dict], lock: dict | None = None, photo_places: list | None = None) -> list[dict]:
    """Where her chosen accounts, and the locked record, put the person: [{place, said, url, date}], newest first.
    Where they grew up ("From …") is left out: it isn't where they are now."""
    out = []
    for c in candidates:
        if c.get("decision") != "him":
            continue
        date = (last_active(c["attrs"]) or {}).get("date") or \
            max((str(e["at"])[:10] for e in c.get("evidence") or [] if e.get("at")), default="")
        said = [(str(c["attrs"][k]).strip(), f"the chosen {c['site']} account {how}") for k, how in AREA_KEYS
                if c["attrs"].get(k)]
        if (p := match.place_text(c["attrs"])) and not getattr(p, "said", "").endswith("from"):
            said.append((str(p), f"the chosen {c['site']} account ({getattr(p, 'said', 'location')})"))
        for place, how in {pl: h for pl, h in reversed(said)}.items():  # the first wording of a place wins
            out.append({"place": place, "said": how, "url": c["url"], "date": date,
                        "kind": "education" if "school" in how else "profile", "weight": 1.0})
        for f in _place_facts(c):  # extract's place facts: "current" ones, and check-ins / place tags as weaker, dated ones
            v = f.get("value") or {}
            if not isinstance(v, dict) or not v.get("place") or v.get("when") == "hometown":
                continue
            visited = v.get("role") == "visited"
            if v.get("when") == "current" or visited:
                out.append({"place": str(v["place"]), "said": f"the chosen {c['site']} account's page states '{(f.get('quote') or v['place'])[:80]}'",
                            "url": f.get("url") or c["url"], "date": str(v.get("date") or date or ""),
                            "kind": "place tag" if visited else "profile", "weight": 0.5 if visited else 1.0})
    if lock and (town := lock.get("town") or lock.get("address")) and lock.get("url"):
        out.append({"place": str(town), "said": "the public record selected in this case lists", "url": lock["url"],
                    "date": str(lock.get("date") or ""), "kind": "record", "weight": 1.0})
    for f in photo_places or []:  # research's placeclues on her chosen accounts' pictures (meta photo_places)
        if f.get("place") and f.get("url") and f.get("level") in ("point", "city"):
            out.append({"place": str(f["place"]), "said": f"a picture posted {_long(f.get('posted_at'))}: {f.get('quote') or ''}".strip(),
                        "url": f["url"], "date": str(f.get("posted_at") or "")[:10], "kind": "photo",
                        # weak until research's country-first fix reports: 9 of 30 facts right on 104 photos (a "Florida"
                        # street sign in Buenos Aires read as Florida)
                        "weight": min(PHOTO_PLACE_MOST, float(f.get("confidence") or 0.25))})
    return sorted(out, key=lambda p: p["date"], reverse=True)


def _fresh(date: str) -> float:
    """Newer evidence outweighs older: full weight this year, half every two years back; undated counts as a year old."""
    import datetime as _dt
    try:
        years = (_dt.date.today() - _dt.date.fromisoformat(str(date)[:10])).days / 365.25
    except ValueError:
        years = 1.0
    return 0.5 ** (max(0.0, years) / 2)


PHOTO_PLACE_MOST = 0.25  # a picture's place counts a quarter of a listed location, at most


def current_area(pieces: list[dict], places: dict) -> dict | None:
    """The possible current area, a running estimate:
    the placed pieces grouped by area, each weighed by its kind and how new it is; the heaviest group wins, and it is
    strong once two different kinds of evidence agree. Each piece says whether it agrees."""
    placed = [p for p in pieces if places.get(p["place"])]
    if not placed:
        return None
    groups = []
    for p in placed:
        g = next((g for g in groups if geo.compare(places[g[0]["place"]], places[p["place"]])[0] == "same area"), None)
        (g.append(p) if g else groups.append([p]))
    # a picture's place counts only when two or more pictures from different posts agree on the area (research: 16 of
    # 38 facts right on 104 photos; no rule gets one photo's facts much past half)
    seen = lambda g: len({p["url"] for p in g if p.get("kind") == "photo"}) >= 2
    score = lambda g: sum(p.get("weight", 1.0) * _fresh(p["date"]) for p in g if p.get("kind") != "photo" or seen(g))
    groups = [g for g in groups if score(g) > 0]
    if not groups:
        return None
    best = max(groups, key=lambda g: (score(g), max(p["date"] for p in g)))
    top = max(best, key=lambda p: (p["date"], p.get("weight", 1.0)))
    here = places[top["place"]]
    best = [p for p in best if p.get("kind") != "photo" or seen(best)]
    top = max(best, key=lambda p: (p["date"], p.get("weight", 1.0)))
    here = places[top["place"]]
    return {"place": top["place"], "read": match._short(here),
            "strong": len({p.get("kind") for p in best if p.get("kind") != "photo"}) >= 2,  # a picture never makes it strong
            "count": len(best), "weight": round(score(best), 2),
            "schools": sorted({p["place"] for p in pieces if "school" in p["said"]}),  # compared by name: placed or not
            "pieces": [p | {"agrees": geo.compare(places[p["place"]], here)[0] == "same area"} for p in placed
                       if p.get("kind") != "photo" or p in best]}  # a lone picture's place isn't shown as evidence


def _place_facts(c: dict) -> list[dict]:
    """extract.from_finding's place facts for an account (the extract session's; [] until it merges)."""
    try:
        from .extract import from_finding
        return [f for f in from_finding(c["url"], c["attrs"], c.get("site") or "") or [] if f.get("kind") == "place"]
    except Exception as hid_e:  # noqa: BLE001
        hid("search._place_facts", hid_e)
        return []


AREA_KIND = {"education": "education", "place tag": "place tag", "record": "record", "photo": "place tag", "profile": "profile"}


def _keep_meta(case: Case, key: str, value: dict | None) -> None:
    """Store a build's result for other readers when it changes; a build that works nothing out keeps what was there."""
    if not value or case.meta(key) == (new := json.dumps(value, sort_keys=True, default=str)):
        return
    case.db.execute("insert or replace into meta values (?, ?)", (key, new))
    case.db.commit()


def _keep_area(case: Case, area: dict | None) -> None:
    """the report reads meta possible_area: {place, checked_at, signals: [{kind, what, url, date}]},
    described only (no "lives in"); written when it changes, so the build's cache stays put."""
    if not area:  # nothing worked out this time: what was kept (another reader's, or an earlier build's) stands
        return
    new = {"place": area["read"], "signals": [{"kind": AREA_KIND.get(p.get("kind"), "place tag"),
                                                 "what": p["said"][:160],
                                                 "url": p["url"], "date": p["date"] or None}
                                                for p in area["pieces"] if p.get("agrees") and p.get("url")]}
    try:
        old = json.loads(case.meta("possible_area") or "{}")
    except ValueError:
        old = {}
    if {k: v for k, v in old.items() if k != "checked_at"} != new:
        case.db.execute("insert or replace into meta values ('possible_area', ?)", (json.dumps(new | ({"checked_at": now()} if new else {})),))
        case.db.commit()


async def photo_places(case: Case, emit, most: int = 12) -> int:
    """research's placeclues on her chosen accounts' saved pictures (signs, landmarks, businesses, GPS): kept as meta
    photo_places for the running area. One picture at a time on the describer; 0 until placeclues merges."""
    try:
        from . import placeclues
        rows = case.rows("select m.file, m.source_url, p.url, p.posted_at, p.account_url from media m join posts p on p.id = m.post_id "
                         "where m.kind = 'image' and m.file is not null order by p.posted_at desc")
    except Exception as hid_e:  # noqa: BLE001
        hid("search.photo_places", hid_e)
        return 0
    him = {match.norm_url(u) for u, d in case.decisions().items() if u and d["decision"] == "him"}
    done = {f.get("image") for f in json.loads(case.meta("photo_places") or "[]")}
    todo = [{"path": str(case.dir / r["file"]) if not os.path.isabs(r["file"]) else r["file"], "url": r["url"],
             "image": r["source_url"] or r["file"], "posted_at": r["posted_at"] or ""}
            for r in rows if match.norm_url(r["account_url"] or "") in him and (r["source_url"] or r["file"]) not in done][:most]
    if not todo:
        return 0
    try:
        found = await placeclues.facts(todo)
    except Exception as e:  # noqa: BLE001  the describer is busy or down: the area goes on without pictures
        emit({"type": "log", "message": f"couldn't place pictures ({type(e).__name__})"})
        return 0
    kept = json.loads(case.meta("photo_places") or "[]") + found
    case.db.execute("insert or replace into meta values ('photo_places', ?)", (json.dumps(kept),))
    case.db.commit()
    return len(found)


def area_tie(c: dict, area: dict, subject: list, places: dict) -> tuple | None:
    """An account in the possible current area, or that went to the school her chosen account names: a place reason.
    Only for, never against (the area is a guess from the newest evidence), and not where a typed place already said it."""
    if c.get("decision") == "him":
        return None
    here = places[area["place"]]
    if any((p := places.get(s.value)) and geo.compare(p, here)[0] == "same area" for s in subject if s.kind in ("location", "address")):
        return None  # her typed place is that area: match.score already counted it
    if (s := str(c["attrs"].get("studied_at") or "").strip()) and s.lower() in {x.lower() for x in area["schools"]}:
        return match.PLACE_TIERS["same area"][0], "place", f"went to {s}, the school the chosen account names"
    if (p := match.place_text(c["attrs"])) and (there := places.get(p)) and not getattr(p, "said", "").endswith("from"):
        tier = geo.compare(there, here)[0]
        if tier in ("same area", "same region"):
            w, phrase = match.PLACE_TIERS[tier]
            return w, "place", f"{getattr(p, 'said', 'location')} '{p}' {phrase} the possible current area '{area['read']}'"
    return None


def own_story(case: Case, candidates: list[dict]) -> dict:
    """What the chosen accounts' own videos say about the person (extract.life_story's facts, kept per post by creator
    mode), in this module's own shapes: {relatives, home, area, work, school, vehicles}; each a possible fact, worded
    "A video posted March 3, 2026 says: '…'". Empty when extract or its facts aren't here."""
    empty = {"relatives": [], "home": [], "area": [], "work": [], "school": [], "vehicles": []}
    try:
        from . import extract
    except ImportError:
        return empty
    if not hasattr(extract, "story_parts"):
        return empty
    chosen = [c["url"] for c in candidates if c.get("decision") == "him" and c.get("url")]
    facts = extract.story_stored(case, chosen) if chosen else []
    if case.meta("report_kind") != "mining":  # the investigator: a social media investigation uses only what the claimant posted;
        facts = [f for f in facts if not f.get("written_by")]  # family's and friends' posts are Internet Mining only (kept stored)
    return extract.story_parts(facts) if facts else empty


HOME_KEYS = (("hometown", "lists the hometown"), ("birthplace", "lists the birthplace"), ("born_in", "lists the birthplace"))
HIGH_SCHOOL = re.compile(r"(?i)\b(high school|secondary school|preparatory|prep school|academy)\b")
FAMILY_STRONG = 2  # relatives in one town before family alone makes it the hometown


def home_pieces(case: Case, candidates: list[dict]) -> list[dict]:
    """Where the person may come from, apart from where they are now
    clue from current location"): [{place, text, url, date, kind}]. A chosen account's hometown or birthplace, its "from
    X" in the bio, its high school; a record's birthplace; the place its oldest posts state; and the long-time towns of
    the family (a relative she confirmed or that the circle found: their own accounts' location or their record's town).
    Described only: "lists the hometown", never "is from"."""
    out = []
    chosen = [c for c in candidates if c.get("decision") == "him"]
    for c in chosen:
        for k, how in HOME_KEYS:
            if v := str(c["attrs"].get(k) or "").strip():
                out.append({"place": v, "text": f"the chosen {c['site']} account {how} '{v}'", "url": c["url"], "date": "", "kind": "account"})
        if (p := match.place_text(c["attrs"])) and getattr(p, "said", "").endswith("from"):
            out.append({"place": str(p), "text": f"the chosen {c['site']} account ({p.said}) '{p}'", "url": c["url"], "date": "", "kind": "account"})
        if (s := str(c["attrs"].get("studied_at") or "")) and HIGH_SCHOOL.search(s):
            out.append({"place": s, "text": f"the chosen {c['site']} account lists the school '{s}'", "url": c["url"], "date": "",
                        "kind": "school"})
    try:  # the place its oldest posts state (the oldest third, two or more agreeing)
        rows = case.rows("select p.account_url, p.url, p.text, p.posted_at, e.extra from posts p left join post_extra e "
                         "on e.post_id = p.id where p.account_url is not null and p.posted_at is not null order by p.posted_at")
    except sqlite3.OperationalError:
        rows = []
    mine = {match.norm_url(c["url"]): c for c in chosen}
    for u, c in mine.items():
        ps = [r | {"extra": json.loads(r["extra"]) if r["extra"] else None} for r in rows if match.norm_url(r["account_url"]) == u]
        if len(ps) >= 6 and (said := match.post_place(ps[: len(ps) // 3])):
            out.append({"place": str(said), "text": f"the oldest posts of the chosen {c['site']} account, from "
                                                    f"{_long(ps[0]['posted_at'])}, state '{said}' ({said.said})",
                        "url": ps[0]["url"] or c["url"], "date": str(ps[0]["posted_at"])[:10], "kind": "old posts"})
    people = known_people(case)
    fam = {match.norm_url(a): p for p in people for a in p.get("accounts") or []}
    for c in candidates:  # a relative's own account: its listed location
        p = fam.get(match.norm_url(c["url"])) or c.get("relative_of")
        if p and (pl := match.place_text(c["attrs"])):
            out.append({"place": str(pl), "text": f"{p['name']}'s account ({match.relation_said(p)}) lists the location '{pl}'",
                        "url": c["url"], "date": "", "kind": "family"})
    circle = _circle()
    for s in (circle.load(case).get("people") or []) if circle and hasattr(circle, "load") else []:
        if s.get("city") and s.get("source_url"):
            out.append({"place": str(s["city"]), "text": f"{s['name']}, {match.relation_said(s)} ({s.get('source') or 'a record'}), "
                                                         f"is listed in '{s['city']}'", "url": s["source_url"], "date": "", "kind": "family"})
    out += own_story(case, candidates)["home"]  # "I grew up in Wichita" in their own video
    return out


def hometown(pieces: list[dict], places: dict) -> dict | None:
    """The possible hometown: the placed town the most pieces agree on, the chosen accounts' own pieces first; family
    alone needs FAMILY_STRONG relatives there. Never where they live now, and never overwriting the current area."""
    placed = [p for p in pieces if places.get(p["place"])]
    if not placed:
        return None
    groups = []
    for p in placed:
        g = next((g for g in groups if geo.compare(places[g[0]["place"]], places[p["place"]])[0] == "same area"), None)
        (g.append(p) if g else groups.append([p]))
    own = lambda g: sum(p["kind"] != "family" for p in g)
    best = max(groups, key=lambda g: (own(g) > 0 or len(g) >= FAMILY_STRONG, own(g), len(g)))
    if not own(best) and len(best) < FAMILY_STRONG:
        return None
    first = next((p for p in best if p["kind"] != "family"), best[0])
    return {"place": first["place"], "read": match._short(places[first["place"]]), "strong": len({p["kind"] for p in best}) >= 2,
            "own": own(best) > 0,  # a piece from the person's own accounts or posts; family alone shows, never scores
            "pieces": [{k: p[k] for k in ("text", "url", "date", "place", "kind")} for p in best]}


PAST_BITS = 0.9  # an account in a town they used to live in: below the current town (+1.1 or more), never "lives in"


def past_places(case: Case, candidates: list[dict]) -> list[dict]:
    """Towns the person lived in before, from what the case already holds: ids' address hits (meta address_hits:
    people-search past and current streets, records, property) and the chosen accounts' own life-story words (extract's
    place facts in post_extra, "I grew up in", "we used to live in"). [{city, state, source, url, quote}]."""
    out = []
    for h in json.loads(case.meta("address_hits") or "[]"):
        parts = [x.strip() for x in str(h.get("address") or "").split(",")]
        state = (re.findall(r"\b([A-Z]{2})\b", parts[-1].upper()) or [""])[-1] if len(parts) >= 2 else ""
        if len(parts) >= 3 and parts[-2]:
            out.append({"city": parts[-2], "state": state, "url": h.get("url") or "", "quote": h.get("quote") or "",
                        "source": f"{h.get('site') or h.get('route', 'a record').replace('_', ' ')}" + (" (a past address)" if h.get("past") else "")})
    chosen = {match.norm_url(c["url"]): c for c in candidates if c.get("decision") == "him"}
    try:
        rows = case.rows("select p.account_url, p.url, e.extra from posts p join post_extra e on e.post_id = p.id "
                         "where p.account_url is not null") if chosen else []
    except sqlite3.OperationalError:
        rows = []
    for r in rows:
        if (c := chosen.get(match.norm_url(r["account_url"]))) is None:
            continue
        for f in (json.loads(r["extra"] or "{}") or {}).get("facts") or []:
            v = f.get("value") if isinstance(f, dict) and f.get("kind") == "place" else None
            if isinstance(v, dict) and v.get("city") and v.get("role") in ("from", "lived") and f.get("about", "subject") == "subject":
                out.append({"city": v["city"], "state": v.get("state") or "", "url": r["url"] or c["url"], "quote": f.get("quote") or "",
                            "source": f"the chosen {c['site']} account's own post"})
    return out


def past_tie(c: dict, past: list[dict]) -> tuple | None:
    """An account whose stated place is a town from their history: (PAST_BITS, "place", reason), else None.
    shortcut: town name and state compared as text, not geocoded; geocode the past towns if namesake towns misfire."""
    if c.get("decision") == "him" or not (p := match.place_text(c["attrs"])):
        return None
    low = str(p).lower()
    for x in past:
        if re.search(rf"\b{re.escape(x['city'].lower())}\b", low) and (not x["state"] or not re.search(r",\s*[A-Za-z]{2}\b", str(p))
                                                                        or re.search(rf",\s*{x['state']}\b", str(p), re.I)):
            return PAST_BITS, "place", f"location '{p}' matches a past address from {x['source']}: '{x['quote'][:80]}'" if x["quote"] \
                else f"location '{p}' matches a past address from {x['source']}"
    return None


def home_tie(c: dict, home: dict, places: dict) -> tuple | None:
    """An account whose hometown, birthplace or location is in the possible hometown: a place reason of its own, never
    "lives in", and apart from the current area's (a channel of its own, "hometown")."""
    if c.get("decision") == "him" or not home.get("own"):  # rankcheck --found: family's town alone lifted decoys
        return None
    here = places[home["place"]]
    for k, how in (("hometown", "lists the hometown"), ("location", "lists the location")):
        if (v := str(c["attrs"].get(k) or "").strip()) and (there := places.get(v)) and geo.compare(there, here)[0] == "same area":
            return match.PLACE_TIERS["same area"][0], "hometown", f"{how} '{v}', in the possible hometown '{home['read']}'"
    if (p := match.place_text(c["attrs"])) and (there := places.get(p)) and geo.compare(there, here)[0] == "same area":
        return match.PLACE_TIERS["same area"][0], "hometown", f"{getattr(p, 'said', 'location')} '{p}', in the possible hometown '{home['read']}'"
    return None


async def read_lists(case: Case, url: str, emit) -> int:
    """Its followers (each marked follows_back) through the signed-in reader (collect.circle_reads), bounded to LIST_MOST
    and kept on the account; 0 without a reader or a sign-in. A list read shows nothing to the person."""
    circle = _circle()
    reads = circle._collect_reads(case) if circle and hasattr(circle, "_collect_reads") else None
    if not reads:
        return 0
    n = 0
    for kind in ("followers", "following"):  # ai d8ed2f4: following() on its own (Facebook: the friends list)
        if not hasattr(reads, kind):
            continue
        try:
            people = list(await getattr(reads, kind)(url) or [])[:LIST_MOST]
        except Exception as e:  # noqa: BLE001  a reader that failed: nothing kept, the rest goes on
            emit({"type": "log", "message": f"couldn't read its {kind} ({type(e).__name__})"})
            continue
        if people:
            store_list(case, url, platform_of(url), people, kind)
        n += len(people)
    return n


async def _vehicles(case: Case, emit) -> int:
    """ai's similar.vehicle_clues right after That's them (it already runs in search.run's faces step): the confirmed
    account's vehicle against every other account now, not at the next search. 0 until it merges."""
    try:
        from . import similar
        out = await similar.vehicle_clues(case, emit)
    except Exception as e:  # noqa: BLE001
        if not isinstance(e, ImportError):
            emit({"type": "log", "message": f"vehicle check skipped ({type(e).__name__})"})
        return 0
    return len(out) if isinstance(out, (list, dict)) else int(out or 0)


async def find_emails(case: Case, emit) -> int:
    """research's emailfind after That's them: published addresses (a page or record shows them) become email seeds,
    taken from the page that shows them, and are searched; registered ones (handle@provider that exists) are leads only,
    kept in meta email_leads. Returns the published ones added. 0 until emailfind merges."""
    try:
        from . import emailfind
    except ImportError:
        return 0
    rep = await abuild(case)
    # hers, or one the search itself set: the addresses are found without waiting for her click
    chosen = [c for c in rep["candidates"] if c.get("decision") == "him" or (c.get("tier") == "set" and c.get("decision") != "not him")]
    names = [s.value for s in case.seeds() if s.kind == "name"]
    if not chosen or not names:
        return 0
    from .seed import _handle as handle_of
    handles = [h for c in chosen if (h := handle_of(c["url"]))]
    github = [h for c in chosen if "github" in c["url"] and (h := handle_of(c["url"]))]
    sites = [c["url"] for c in chosen if platform_of(c["url"]) == "other"]
    links = [str(u) for c in chosen for k in ("links", "website", "external_url") for u in
             (c["attrs"].get(k) if isinstance(c["attrs"].get(k), list) else [c["attrs"].get(k)]) if u]
    try:
        found = await emailfind.find(names[0], handles=handles, github=github, sites=sites, links=links)
    except Exception as e:  # noqa: BLE001
        emit({"type": "log", "message": f"email finder skipped ({type(e).__name__})"})
        return 0
    have = {s.value.lower() for s in case.seeds() if s.kind == "email"}
    new = [f for f in found if f.get("kind") == "published" and f.get("value") and f["value"].lower() not in have]
    if new:
        seeds = [Seed("email", f["value"]) for f in new]
        case.add_seeds(seeds, {f["value"]: f.get("source_url") or "" for f in new})  # taken from that page: never vouches for it
        await _deadline(fan_out(case, seeds, emit), "searching the published emails", emit, FANOUT_S)
    leads = [f for f in found if f.get("kind") == "registered"]
    if leads:
        _keep_meta(case, "email_leads", {"leads": leads})
    return len(new)


async def trade_search(case: Case, emit) -> list[str]:
    """'site:instagram.com "Name" <work word>' for the work words her chosen accounts state that weren't asked yet
    (research 2005687: the form that found the owner's Instagram where name + town never did)."""
    from . import sidedoor, websearch
    asked = {r["seed"] for r in case.rows("select seed from runs where source = 'trades'")}
    work = [w for w in sidedoor.trades(case) if w not in asked]
    name = next((s for s in case.seeds() if s.kind == "name"), None)
    if not work or not name:
        return []
    answers = await websearch.search([f'site:instagram.com "{name.value}" {w}' for w in work])
    words = [w for w in re.findall(r"[^\W\d_]+", name.value.lower()) if len(w) > 1]
    found = [f for f in sidedoor.google_findings(name, websearch.as_google(answers), "")
             if all(w in (f.attrs.get("fullname", "") + " " + f.attrs.get("snippet", "")).lower() for w in words)]
    for f in found:
        case.add_finding(f)
    for w in work:
        case.add_run("trades", Seed("trade", w), "found" if found else "none", len(found), 0,
                     f"web search for the name on Instagram with '{w}'")
    emit({"type": "log", "message": f"Instagram with {', '.join(work)}: {len(found)} profiles"})
    return work


async def hometown_family(case: Case, emit) -> int:
    """The surname in the possible hometown:
    obituaries there under their surname that name them (circle.obituaries, free), kept with the circle's people, where
    possible_relatives reads them with a "listed in the possible hometown" reason. Returns the people added."""
    circle = _circle()
    report = await abuild(case)
    if not (home := report.get("hometown")) or not circle or not hasattr(circle, "obituaries"):
        return 0
    typed = {s.value.split(",")[0].strip().lower() for s in case.seeds() if s.kind in ("location", "address")}
    if home["place"].split(",")[0].strip().lower() in typed:
        return 0  # her typed town: the circle's household step already asks there
    name = next((s.value for s in case.seeds() if s.kind == "name"), "")
    found = await circle.obituaries(case, name, home["place"])
    if not found:
        return 0
    for f in found:
        f.setdefault("city", home["place"])
    data = circle.load(case)
    before = len(data.get("people") or [])
    data["people"] = circle.merge((data.get("people") or []) + found)
    circle._save(case, data)
    emit({"type": "log", "message": f"Obituaries in the possible hometown named {len(found)} people"})
    return len(data["people"]) - before


async def area_search(case: Case, emit) -> list[str]:
    """Facebook's people search again with where her chosen accounts put them (their town, their school, when not typed):
    a common name's profile that name + typed town never reached lists near the top."""
    from .sources import facebook_people
    report = await abuild(case)
    typed = {s.value.split(",")[0].strip().lower() for s in case.seeds() if s.kind in ("location", "address")}
    asks = [a for a in dict.fromkeys(p["place"].split(",")[0].strip() for p in area_pieces(report["candidates"], _locked_id(case)))
            if a and a.lower() not in typed][:3]
    try:  # and the work her chosen accounts state: "Dorian Vell filmmaker"
        from .sidedoor import trades
        asks += [w for w in trades(case)[:2] if w not in asks]
    except Exception as hid_e:  # noqa: BLE001
        hid("search.area_search", hid_e)
        pass
    done = []
    for name in [s for s in case.seeds() if s.kind == "name"][:1]:
        for a in asks:
            found, checked, note = await facebook_people.search(name, [Seed("location", a)])
            for f in found:
                case.add_finding(f)
            case.add_run(facebook_people.NAME, name, "found" if found else "none", len(found), checked, note)
            emit({"type": "source", "source": facebook_people.NAME, "seed": f"{name.value} {a}", "status": "found" if found else "none",
                  "found": len(found), "checked": checked, "note": note})
            done.append(a)
    return done


def posted_places(case: Case) -> dict:
    """norm_url(account) → {match.POSTS_PLACE: the place its collected posts state}, for the accounts that have one."""
    try:  # read only: posts.list_posts would create the tables, committing whatever is open
        rows = case.rows("select id, account_url, text from posts where account_url is not null")
    except sqlite3.OperationalError:
        return {}  # nothing collected yet
    try:
        extra = {r["post_id"]: json.loads(r["extra"]) for r in case.rows("select post_id, extra from post_extra")}
    except sqlite3.OperationalError:
        extra = {}  # no imported Facebook posts
    by = defaultdict(list)
    for p in rows:
        by[match.norm_url(p["account_url"])].append(p | {"extra": extra.get(p["id"])})
    return {u: {match.POSTS_PLACE: said} for u, ps in by.items() if (said := match.post_place(ps))}


PLACES_EVERY = 1.0  # seconds: at most one "places" progress event a second


def _cached(text: str, cache: dict) -> bool:
    """Whether geo.locate can answer `text` from its cache alone: its loop, without the requests."""
    for q in geo._queries(text):
        if q not in cache:
            return False
        if geo._place(text, q, cache[q]):
            return True
    return True


async def _locate(texts: list[str], emit=None) -> dict:
    """geo.locate(texts), telling `emit` how far it has got: {type: "places", done, total, left_s}, when the count
    moves and at most once a second. A string counts as placed once its first query has an answer in geo's cache,
    the dict locate itself fills; each one still to ask is at least a second (Nominatim allows one request a
    second), so left_s is a floor. geo.py is untouched: this only reads its cache."""
    job = asyncio.create_task(geo.locate(texts))
    if not emit:
        return await job
    cache, sent = geo._load(), None
    firsts = [qs[0] for t in texts if (qs := geo._queries(t))]
    while True:
        finished = job.done()  # read before counting, so the last count is complete
        left = 0 if finished else sum(q not in cache for q in firsts)
        if left != sent:
            emit({"type": "places", "done": len(texts) - left, "total": len(texts), "left_s": left})
            sent = left
        if finished:
            return job.result()
        await asyncio.wait({job}, timeout=PLACES_EVERY)


async def snapshot(case: Case) -> dict:
    """build() for viewing: places come from the geocoding cache the search filled; nothing is audited."""
    return await abuild(case, await geocode(case, audit=False, live=False))


async def abuild(case: Case, places: dict | None = None) -> dict:
    """build() off the event loop: a big case takes seconds, and the server keeps answering meanwhile."""
    return await threaded(build, case, places)


async def threaded(fn, case: Case, *args, **kw):
    """fn(case, …) in a worker thread on a connection of its own. One sqlite3 connection must never serve two threads at
    once ("SystemError … returned NULL", "no such table: posts" under load), and a step whose deadline passed leaves its
    thread running while the next step uses the case: so the thread gets its own, closed when it ends."""
    own = copy.copy(case)
    own.db = sqlite3.connect(case.dir / "case.db", isolation_level=None, check_same_thread=False)
    own.db.execute("pragma busy_timeout = 5000")

    def run():
        try:
            return fn(own, *args, **kw)
        finally:
            own.db.close()
    return await asyncio.to_thread(run)


_built: dict = {}  # (case dir, places) -> (stamp, report): build() per case, until the case's data changes
STAMPED = ("findings", "decisions", "avatars", "captures", "photos", "runs", "seeds", "meta", "audit", "face_checks", "posts", "post_extra", "comments")


def _stamp(case: Case) -> tuple:
    """What build() reads, as numbers that move whenever it changes: every table's count and last row.
    shortcut: an UPDATE in place of a row moves neither; Hunt's tables are append or replace (a new row). Upgrade to
    a change counter kept by triggers if one starts updating in place."""
    out = []
    for t in STAMPED:
        try:
            out.append(case.db.execute(f"select count(*), max(rowid) from {t}").fetchone())
        except sqlite3.OperationalError:  # a table this case hasn't made yet
            out.append(None)
    try:  # a clue added to a finding is an UPDATE in place (detective.add_clue): its attrs grow, so their total length moves
        out.append(case.db.execute("select total(length(attrs)) from findings").fetchone())
    except sqlite3.OperationalError:
        out.append(None)
    return tuple(out) + (json.dumps(learning.match_scales(), sort_keys=True),)


def build(case: Case, places: dict | None = None) -> dict:
    """_build(), cached per case until its data changes (_stamp): pages and the search ask for it many times."""
    key = (str(case.dir), json.dumps({k: repr(v) for k, v in (places or {}).items()}, sort_keys=True))
    stamp = _stamp(case)
    if (hit := _built.get(key)) and hit[0] == stamp:
        return copy.deepcopy(hit[1])
    report = _build(case, places)
    if len(_built) > 32:
        _built.clear()
    _built[key] = (stamp, report)
    return copy.deepcopy(report)


def _build(case: Case, places: dict | None = None) -> dict:
    subject = case.seeds()
    decided = case.decisions()
    him = {u for u, d in decided.items() if u and d["decision"] == "him"}
    facts = case.details()  # subject_dob, scored against records with the dob, age and employer seeds
    shots = defaultdict(list)
    for c in case.rows("select * from captures"):
        shots[c["finding_id"]].append({"kind": c["kind"], "at": c["ts"], "sha256": c["sha256"], "file": c["evidence"]})

    profiles, attributes = defaultdict(list), []
    for f in case.rows("select * from findings order by id"):
        f["attrs"] = json.loads(f["attrs"])
        if f["url"]:
            profiles[match.norm_url(f["url"])].append(f)  # same profile from several engines → one candidate
        else:
            attributes.append({"source": f["source"], "seed": f["seed"], "facts": f["attrs"]})

    derived = case.derived()  # seeds taken from an account never count for that account (match.score)
    taken = defaultdict(lambda: (0, 0))  # handle → (sites taken, sites answered), for rarity
    for r in case.rows("select seed, found, checked from runs where seed_kind = 'username' and status != 'failed'"):
        t = taken[r["seed"].lower()]
        taken[r["seed"].lower()] = (t[0] + r["found"], t[1] + r["checked"])

    posted = posted_places(case)
    off = clues_off(case)  # her "Not right" on a clue or tie: dropped wherever it comes from (match's own reasons too)

    moved = set()  # accounts in a town of their history (past_tie): "a different region" from now is no evidence against

    def drop(c, tag, why):
        return (c["url"] in moved and "is in a different region from" in why) or bool(off and _is_off(off, c["url"], tag, why))

    def rate(c, extra=None):
        attrs = c["attrs"] | posted.get(match.norm_url(c["url"]), {})  # a copy: the place its posts state, for score only
        p, verdict, reasons, tags = match.score(Seed(**c["seed"]), c["url"], attrs, subject, taken, places, extra, him,
                                                facts, derived=derived, crowd=max(crowd[k] if (k := _listed(c)) else 0,
                                                                                area(c)),
                                                skip=(lambda tag, why: drop(c, tag, why)) if off or c["url"] in moved else None)
        c.update(verdict=verdict, probability=round(p, 3), reasons=reasons, tags=tags)

    candidates = []
    for key, fs in profiles.items():
        first = fs[0]
        candidates.append({
            "site": first["site"], "url": first["url"], "found_by": sorted({f["source"] for f in fs}),
            "seed": {"kind": first["seed_kind"], "value": first["seed"]},
            # every source's clues, not the last one's; each once: add_clue writes a clue into every row at the url, and
            # counting it once per row scored one fact N times (own-url and against clues most: match only collapses others)
            "attrs": {k: v for f in fs for k, v in f["attrs"].items()} | ({"clues": clues} if (clues := list({
                (k.get("type"), k.get("url"), k.get("quote")) if isinstance(k, dict) else id(k): k
                for f in fs for k in f["attrs"].get("clues") or []}.values())) else {}),
            "finding_ids": [f["id"] for f in fs],
            "decision": decided[key]["decision"] if key in decided else None,
            "evidence": [{"kind": "page source", "source": f["source"], "at": f["fetched_at"],
                          "sha256": f["sha256"], "file": f["evidence"]} for f in fs if f["sha256"]]
                        + [s for f in fs for s in shots[f["id"]]],
        })

    # how many a source lists under one searched name: a name-search hit starts at 1 in that many (match.score's crowd).
    # Not the newspaper stories: each was kept for naming the subject beside a place, relative or employer of theirs.
    _listed = lambda c: (c["seed"]["value"].lower(), c["found_by"][0]) \
        if c["seed"]["kind"] == "name" and c["found_by"][0] != news.NAME else None
    crowd = Counter(map(_listed, candidates))
    # The area prior, for profiles found by name: the source shows only some namesakes, the country has match.namesakes of
    # them, and a place that agrees (u = its share of the US) narrows that to those who live there ("1 of ~140 the owner
    # Smiths in Orlando"). Not for records: a state file's own crowd is already its namesakes, and a birth date settles it.
    area = lambda c: match.namesakes(c["seed"]["value"]) if c["seed"]["kind"] == "name" and not is_record(c) else 0
    lock = _locked_id(case)  # the ids session's one solid record: an account repeating its street, employer or town
    try:  # what her documents and chosen accounts say about the subject, worked out once: per candidate it read every
        from .recordsmap import lockin  # finding for each of ~1000 candidates (a 30 s build, a stalled search, 12-05)
        doc_sub, doc_file = lockin._subject(case), lockin._doc(case)
    except Exception as hid_e:  # noqa: BLE001
        hid("search._build", hid_e)
        doc_sub = doc_file = None
    for c in candidates:
        if lock and (more := _lock_clues(lock, c["attrs"])):
            c["attrs"]["clues"] = (c["attrs"].get("clues") or []) + more
        if more := _doc_clues(case, c["attrs"], c["url"], doc_sub, doc_file):  # what her own documents say (ids: DOB, middle name, address, licence)
            c["attrs"]["clues"] = (c["attrs"].get("clues") or []) + more
        if c["attrs"].get("clues"):  # her "Not right" on a clue; a second account found in an account she no longer chose
            c["attrs"]["clues"] = [k for k in c["attrs"]["clues"] if not (isinstance(k, dict) and (
                _is_off(off, c["url"], k.get("type"), f"{k.get('quote') or ''} {k.get('url') or ''}")
                or k.get("type") == "second_account" and match.norm_url(str(k.get("url") or "")) not in him))]
        rate(c)

    # Second pass, one only so evidence can't feed on itself: accounts tied to one already locked (the same photo, a
    # link, an email or phone, a rare display name: hunt/entity.py), and a profile photo that is a case photo.
    stored = {r["url"]: r for r in case.rows("select * from avatars")}
    case_photos = {r["name"]: json.loads(r["analysis"]).get("dhash", "") for r in case.rows("select name, analysis from photos")}
    faces = {}
    for i, c in enumerate(candidates):
        if a := stored.get(avatar_url(c["attrs"])):
            c["evidence"].append({"kind": "profile photo", "at": a["ts"], "sha256": a["sha256"], "file": a["evidence"]})
            faces[i] = a["dhash"]
    extras = defaultdict(list)
    for i, h in faces.items():
        if shot := next((n for n, ph in case_photos.items() if ph and photo.same_image(h, ph)), None):
            extras[i].append((match.bits(0.9, 0.001), "photo", f"profile photo is the case photo '{shot}'"))
    tied = entity.corroborate(candidates, {candidates[i]["url"]: h for i, h in faces.items()}, subject, derived, in_person)
    # records of one person: the same name and address, birth date or middle initial as a locked record (people_index)
    linked = people_index.ties(candidates, derived, in_person)
    for i, c in enumerate(candidates):
        extras[i] += tied.get(c["url"], []) + linked.get(c["url"], [])
    for url, r in (_faces(case) if case.meta("face_basis") != "off" else {}).items():  # a face match is a strong clue; no match, or unclear, is neutral
        i = next((i for i, c in enumerate(candidates) if c["url"] == url), None)
        if i is not None:
            candidates[i]["face"] = {k: r.get(k) for k in ("match", "score", "why", "quality")}
            if r.get("match") == "yes":  # the ai session's weight: +4 the same face, +1.5 a similar one (a weak channel)
                extras[i].append((r["weight"] if isinstance(r.get("weight"), (int, float)) else max(learning.FACE_FOR, 3.0), "face",
                                  ("profile photo shows the same face as your reference photo" if r.get("strong", True)
                                   else "profile photo shows a similar face to your reference photo")
                                  + (f" · {r['score']:.2f}" if isinstance(r.get("score"), (int, float)) else "")))
    for url, tie in friend_ties(case, candidates).items():  # someone she listed under "People they know" among its friends
        i = next(i for i, c in enumerate(candidates) if c["url"] == url)
        extras[i].append(tie)
    if job := employer(case):  # the locked employer, a case fact like a place (research resolves it; the owner: "lock in a job")
        for i, c in enumerate(candidates):
            if c.get("decision") != "him" and match.norm_url(c["url"]) not in {match.norm_url(s["url"]) for s in job.get("sources") or []
                                                                               if s.get("url")} and (t := employer_tie(c, job)):
                extras[i].append(t)
    if ini := initials(case, candidates):  # the owner: "als" is his initials; his GitHub is example-user
        for i, c in enumerate(candidates):
            if c.get("decision") != "him" and (h := _seg(c["url"])) and re.fullmatch(rf"{ini}\d{{0,6}}", h):
                extras[i].append((INITIALS_BITS, "handle", f"its handle '{h}' is the subject's initials ({'. '.join(ini.upper())}.)"
                                  + (" with digits" if h != ini else "")))
    for url, tie in moved_ties(case, candidates).items():  # "moved to <a place the file never lists>": the investigator's rule-out
        i = next(i for i, c in enumerate(candidates) if match.norm_url(c["url"]) == url)
        extras[i].append(tie)
    for url, tie in post_birthdays(case, candidates).items():  # "thank you for the birthday wishes" a day after the file's date
        i = next(i for i, c in enumerate(candidates) if match.norm_url(c["url"]) == url)
        extras[i].append(tie)
    for url, ts in alt_style(case, candidates).items():  # research's altlink: writes like, posts at the hours of, her choice
        i = next(i for i, c in enumerate(candidates) if match.norm_url(c["url"]) == url)
        extras[i] += ts
    overlap = {}
    for url, tie in list_overlap(case, candidates, overlap).items():  # the same close people as her chosen accounts or family
        i = next(i for i, c in enumerate(candidates) if c["url"] == url)
        extras[i].append(tie)
        candidates[i]["overlap"] = overlap[url]  # {of, via, mutual, count, shared: [{handle, url}], relation?} for her report
    sf = _subject_file(case)
    face_ties = json.loads(case.meta("face_ties") or "{}")
    post_ties = json.loads(case.meta("post_ties") or "{}")
    age_ties = json.loads(case.meta("age_ties") or "{}")
    for c in candidates:  # named by an account she has since chosen: as good as her saying so
        for k in c["attrs"].get("clues") or []:
            if isinstance(k, dict) and k.get("type") == "named_by" and not k.get("weak") \
                    and match.norm_url(str(c["attrs"].get("named_by") or "")) in him:  # a plain link (weak) stays a lead
                k["weight"] = match.bits(0.9, 0.01)
    for i, c in enumerate(candidates):
        extras[i] += file_reasons(c, sf)
        if (t := face_ties.get(c["url"])) and isinstance(t, dict):  # the ai session's face.check against their own posts
            # (hunt-ai 899466d): "for" and strong +4.0 (one picture 0.45+ or two 0.40+); "for", not strong +1.5, a weak
            # channel (0.35-0.45 on one picture: 86% of his own pass, but a stranger reached 0.341); "against" -3.0
            w = t.get("weight") if isinstance(t.get("weight"), (int, float)) else (4.0 if t.get("strong", True) else 1.5) if t.get("for") else -3.0
            extras[i].append((w, "face", str(t.get("text") or "the face in their posts")))
        if (t := age_ties.get(c["url"])) and isinstance(t, dict):  # footage's age read against the date of birth
            extras[i].append((1.0 if t.get("for") else -4.0, "age", str(t.get("text") or "the face's age")))
        if (t := post_ties.get(match.norm_url(c["url"]))) and isinstance(t, dict):  # footage's same post on two accounts
            extras[i].append((4.0, "post", str(t.get("text") or "the same post on two accounts")))
    now_area = current_area(sorted(area_pieces(candidates, lock, json.loads(case.meta("photo_places") or "[]"))
                                   + own_story(case, candidates)["area"], key=lambda p: p["date"], reverse=True), places or {})
    _keep_area(case, now_area)
    _PLACES.clear()
    _PLACES.update(places or {})
    home = hometown(home_pieces(case, candidates), places or {})
    _keep_meta(case, "hometown", home)  # ids' lock-in reads its place
    for i, c in enumerate(candidates):
        if now_area and (t := area_tie(c, now_area, subject, places or {})):
            extras[i].append(t)
        if home and (t := home_tie(c, home, places or {})):
            extras[i].append(t)
    past = past_places(case, candidates)
    for i, c in enumerate(candidates):
        if past and (t := past_tie(c, past)):
            extras.setdefault(i, []).append(t)
            moved.add(c["url"])
    for i, extra in extras.items():
        extra = [x for x in extra if not _is_off(off, candidates[i]["url"], x[1], x[2])]
        if extra:
            rate(candidates[i], extra)
    candidates.sort(key=lambda c: -c["probability"])

    same = _same_person(case)  # ids: records and accounts clearly the locked person, {norm url: the tie in words}
    relatives = relatives_view(case, candidates)  # the people around them, each with their own possible accounts
    anchors = {c["site"]: c["url"] for c in candidates if c.get("decision") == "him"}
    loss = (facts or {}).get("injury_date")
    for c in candidates:
        c["kind"] = kind_of(c)
        c["site_kind"], c["counts"], c["last_active"] = site_kind(c), counts(c["attrs"]), last_active(c["attrs"], loss)
        c["ties"] = ties(c, anchors)
        for kind, stored in (("face", face_ties.get(c["url"])), ("post", post_ties.get(match.norm_url(c["url"])))):
            if isinstance(stored, dict) and stored.get("pics"):  # footage's pictures, side by side in the app
                for t in c["ties"]:
                    if t["kind"] == kind and t["text"].rstrip(".") == _say(str(stored.get("text") or "")).rstrip("."):
                        t["pics"] = stored["pics"]
        c["tier"] = "no" if c["kind"] == "registration" else tier(c, c["ties"])
        if c["kind"] == "account" and same_name(c):  # a record of the same name and nothing else: her collapsed pile, never a maybe
            c["tier"], c["same_name"] = "no", True
        if (lk := same.get(match.norm_url(c["url"]))) and c.get("decision") != "not him" and c["tier"] != "set" \
                and not any(t["strong"] and not t["for"] for t in c["ties"]):  # nothing strong against it (a wrong DOB)
            c["ties"].append({"kind": "home", "for": True, "strong": True, "text": lk, "to": None, "url": c["url"],
                              "label": "Same as the locked record", "line": lk} | grade(8.0, True, "home"))
            c["tier"] = "set"  # ids' lockin.same_person: the same name and DOB or street as the locked record or her file
        if c.get("decision") != "him" and any(t.endswith("_conflict") and t.startswith("doc_") for t in c.get("tags", [])):
            c["tier"] = "no"  # her own document contradicts it: a rule-out sinks it (ids), whatever else agrees
            c["ruled_out"] = next(_say(r.partition(" ")[2]) for r, t in zip(c["reasons"], c["tags"]) if t.startswith("doc_") and t.endswith("_conflict"))
        # what she marked "Not right" stays visible, flagged, so she can put it back (it counted for nothing above)
        c["ties"] += [{"kind": r["type"], "for": False, "strong": False, "text": r["quote"] or r["type"], "to": None, "url": c["url"],
                       "label": "Marked not right", "line": r["quote"] or r["type"], "off": True, "type": r["type"], "quote": r["quote"]}
                      for r in off if match.norm_url(r["url"]) == match.norm_url(c["url"])]
    # the set first (the accounts that are this one person), then the maybes, then the rest; score; at the same score
    # (the one-identifier cap) the account with more evidence for it (strong ties, then any), never the order it arrived
    candidates.sort(key=lambda c: (("set", "maybe", "no").index(c["tier"]), -c["probability"],
                                   -sum(t["for"] and t["strong"] and not t.get("off") for t in c["ties"]),
                                   -sum(t["for"] and not t.get("off") for t in c["ties"]), -len(c["found_by"])))
    known = {s.value.lower() for s in subject}
    pivots = sorted({u for c in candidates if in_person(c)
                     for u in c["attrs"].get("other_usernames", []) if u.lower() not in known})
    return {
        "case": case.name,
        "purpose": case.purpose,
        "generated": now(),
        "subject_seeds": [asdict(s) for s in subject],
        "summary": dict(Counter(c["verdict"] for c in candidates)),
        "candidates": candidates,
        "relatives": relatives,
        "possible_relatives": _keep_asked(case, "relative", possible_relatives(case, candidates), relative_decisions(case), candidates),  # key clues for her: That's her / Not her
        "possible_aliases": _keep_asked(case, "alias", possible_aliases(case, candidates), alias_decisions(case), candidates),  # other names, for her yes / no
        "area": now_area,
        "employer": employer(case),  # the one possible employer, with its sources: {name, domain, handle, role, sources}
        "hometown": home,  # possible hometown, apart from the current area: {place, read, pieces: [{text, url, date, place, kind}]}  # possible current area: {place, read, schools, pieces: [{place, said, url, date, agrees}]}
        "platforms": checklist([c for c in candidates if c["kind"] == "account" and not c.get("same_name") and not c.get("relative_of")], case.rows("select source, seed_kind, seed, status, note from runs"),
                               age(subject, facts), (facts or {}).get("kind")),
        # an email's sign-ups (a fact about the address) and web mentions (race results, news, listings): their own piles
        "registrations": [{"email": c["seed"]["value"], "site": c["site"], "url": c["url"]} for c in candidates if c["kind"] == "registration"],
        "mentions": [{"url": c["url"], "site": c["site"], "found_by": c["found_by"]} for c in candidates if c["kind"] == "mention"],
        # records that only share the name (no birth date, age, town or relative): one collapsed group, nearest town first
        "same_name_records": sorted(({"url": c["url"], "site": c["site"], "found_by": c["found_by"], "km": record_km(c)}
                                     for c in candidates if c.get("same_name")), key=lambda r: (r["km"] is None, r["km"] or 0)),
        "all_private": all_private(candidates),
        "attributes": attributes,
        "pivots": pivots,
        "published_emails": emails.stored(case),
        "decision": decided.get("", {}).get("decision"),
        "photos": [{"file": r["name"], "at": r["ts"], "evidence": r["evidence"], **json.loads(r["analysis"])}
                   for r in case.rows("select * from photos order by id")],
        "methodology": case.rows("select rowid, ts, source, seed_kind, seed, status, found, checked, note, audit "
                                 "from runs order by ts, rowid"),
        "audit": case.rows("select rowid, * from audit order by ts"),
    }


FRIEND_KEYS = ("friends", "followers", "following")  # lists a reader may keep on an account: urls, handles or {url, name}


def known_people(case: Case) -> list[dict]:
    """The people around the subject Hunt knows by name: what she typed under "People they know", then the subject
    file's relatives, one entry per name ({name, relation, source}). Full names only; never one sharing the subject's
    name (a namesake parent: whose account is whose can't be told by name)."""
    circle, out, seen = _circle(), [], set()
    typed = circle.known(circle.typed(case)) if circle and hasattr(circle, "known") else []
    filed = [{"name": r["name"], "relation": r.get("relation") or "relative", "source": "the subject file"}
             for r in ranked_relatives(case)]
    subject = [s.value for s in case.seeds() if s.kind == "name"]
    confirmed = [{"name": d["name"], "relation": d.get("relation") or "relative", "source": "her confirmation",
                  "accounts": d.get("accounts") or []} for d in relative_decisions(case).values() if d.get("decision") == "her"]
    rejected = {k for k, d in relative_decisions(case).items() if d.get("decision") == "not her"}
    for p in [{**p, "source": "People they know"} for p in typed] + filed + confirmed:
        key = match._alnum(p["name"])
        if key not in seen and key not in rejected and (p.get("accounts") or len(p["name"].split()) >= 2
                                                        and not p["name"].startswith("@")) \
                and not any(match.name_similarity(p["name"], s) >= 90 for s in subject):
            seen.add(key)
            out.append({"name": p["name"], "relation": p.get("relation") or "relative", "source": p["source"],
                        "accounts": p.get("accounts") or []})
    return out


def clues_off(case: Case) -> list[dict]:
    """Clues she marked "Not right": [{url, type, quote, at}] (meta clues_off; no findings columns)."""
    try:
        return json.loads(case.meta("clues_off") or "[]")
    except ValueError:
        return []


def clue_off(case: Case, url: str, type_: str, quote: str, undo: bool = False) -> list[dict]:
    """Her "Not right" on one clue of an account (or its undo): build and match ignore it from the next build. Covers the
    clues and the ties between accounts (photo, face, relatives, close people, second accounts, records); an account's
    own facts (its name, place, birthday) she settles with That's them / Not them."""
    if not url or not type_:
        raise ValueError("url and type are needed")
    q = " ".join(str(quote or "").split())[:200]
    rows = [r for r in clues_off(case) if not (match.norm_url(r["url"]) == match.norm_url(url) and r["type"] == type_ and r["quote"] == q)]
    if not undo:
        rows.append({"url": url, "type": type_, "quote": q, "at": now()})
    case.db.execute("insert or replace into meta values ('clues_off', ?)", (json.dumps(rows),))
    case.audit("clue undone" if undo else "clue marked not right", {"url": url, "type": type_, "quote": q})
    case.db.commit()
    return rows


def _is_off(off: list[dict], url: str, tag: str | None, text: str) -> bool:
    """Is this clue or tie one she marked "Not right"? By the account, its type (or the ui's tie kind) and its words."""
    u = match.norm_url(url)
    low = " ".join(str(text or "").split()).lower()
    low += " | " + _say(low).lower()  # the ui sends the line as the card says it ("a profile in the file")
    return any(match.norm_url(r["url"]) == u and (r["type"] == tag or _channel(tag or "", text or "", 1.0) and
                                                  r["type"] == _channel(tag or "", text or "", 1.0)[0])
               and (not r["quote"] or r["quote"].lower()[:80] in low) for r in off)


def retract(case: Case, url: str) -> int:
    """That's them on `url` undone: the seeds taken from it stop being searched or counted (their runs and finds stay as
    history); the ties it gave other accounts stop on the next build, as they come from her decision. Returns seeds removed."""
    gone = case.db.execute("delete from seeds where source is not null and lower(source) = lower(?)", (url,)).rowcount
    case.audit("choice undone", {"url": url, "seeds removed": gone})
    case.db.commit()
    return gone


def relative_decisions(case: Case) -> dict:
    """Her calls on possible relatives: key -> {decision: her | not her | unsure, name, relation, accounts}."""
    try:
        return json.loads(case.meta("relative_decisions") or "{}")
    except ValueError:
        return {}


def decide_relative(case: Case, entry: dict, decision: str) -> dict:
    """Store her call on one possible relative (an entry of possible_relatives, or {name, relation, accounts})."""
    if decision not in ("her", "not her", "unsure", None):
        raise ValueError("decision is her, not her, unsure or null")
    key = entry.get("key") or match._alnum(entry["name"])
    ds = relative_decisions(case)
    if decision is None:  # undecided again: her earlier call stops counting
        ds.pop(key, None)
        case.db.execute("insert or replace into meta values ('relative_decisions', ?)", (json.dumps(ds),))
        case.audit("relative call undone", {"name": entry["name"]})
        case.db.commit()
        return {"decision": None, "name": entry["name"]}
    ds[key] = {"decision": decision, "name": entry["name"], "relation": entry.get("relation") or "relative",
               "accounts": entry.get("accounts") or [], "at": now()}
    case.db.execute("insert or replace into meta values ('relative_decisions', ?)", (json.dumps(ds),))
    case.db.commit()
    return ds[key]


# The words people use for family and partners, as Hunt may guess the relation from them (never a finding: "possible …")
KIN = {"mom": "mother", "mommy": "mother", "mama": "mother", "mother": "mother", "madre": "mother", "dad": "father",
       "daddy": "father", "papa": "father", "father": "father", "padre": "father", "sis": "sister", "sister": "sister",
       "hermana": "sister", "bro": "brother", "brother": "brother", "hermano": "brother", "wife": "wife", "esposa": "wife",
       "husband": "husband", "esposo": "husband", "girlfriend": "girlfriend", "gf": "girlfriend", "novia": "girlfriend",
       "boyfriend": "boyfriend", "bf": "boyfriend", "novio": "boyfriend", "fiance": "fiancé", "fiancé": "fiancé",
       "fiancee": "fiancée", "fiancée": "fiancée", "partner": "partner", "grandma": "grandmother", "grandpa": "grandfather",
       "aunt": "aunt", "uncle": "uncle", "cousin": "cousin", "anniversary": "partner", "mother's day": "mother",
       "mothers day": "mother", "father's day": "father", "fathers day": "father", "wifey": "wife", "hubby": "husband"}
KIN_AT = re.compile(r"(?i)\b(" + "|".join(sorted(KIN, key=len, reverse=True)) + r")\b([^@\n.!?]{0,25})@([A-Za-z0-9_](?:[A-Za-z0-9_.]{0,28}[A-Za-z0-9_])?)")
# "proud dad of @x", "wife to @y": the subject is the word, so the person is its other side
KIN_OF = {"mother": "child", "father": "child", "grandmother": "grandchild", "grandfather": "grandchild", "aunt": "nephew or niece",
          "uncle": "nephew or niece", "sister": "sibling", "brother": "sibling", "wife": "spouse", "husband": "spouse"}
KIN_STATUS = re.compile(r"(?i)\b(in a relationship with|married to|engaged to)\s+([A-Z][\w'-]+(?: [A-Z][\w'-]+){1,2})")
YOUNG_KIN = {"child", "son", "daughter", "grandchild", "nephew or niece", "nephew", "niece"}  # a possible minor: marked minor


def possible_relatives(case: Case, candidates: list[dict]) -> list[dict]:
    """The people Hunt found around the subject without her typing them, each a key clue for her to confirm ("Is Rhea
    Smith a possible mother? That's her / Not her"): [{key, name, relation, said, reasons: [{text, url}], accounts,
    decision}]. From the accounts she chose (relationship status, "my sister @x" in bios and posts), accounts with the
    subject's surname in a friends or followers list either way of an account in their name, and the circle's finds
    (records, household, obituaries, their posts). Her file's people are known already; a possible minor is marked
    minor: true and said "possible child (possible minor)"."""
    from .seed import _handle as handle_of
    subject = [s.value for s in case.seeds() if s.kind == "name"]
    surnames = {w for n in subject if len(ws := pivot._words(n)) >= 2 for w in ws[-1:]}
    known = {match._alnum(p["name"]) for p in known_people(case) if p["source"] != "her confirmation"}
    decided = relative_decisions(case)
    out = {}

    def add(name, relation, text, url, accounts=(), minor=False, quiet=False, posts=(), photo=None):
        key = match._alnum(name)
        if not key or key in known or any(match.name_similarity(name, s) >= 90 for s in subject):
            return
        r = out.setdefault(key, {"key": key, "name": name, "relation": relation, "reasons": [], "accounts": [], "minor": False,
                                 "quiet": quiet})
        r["quiet"] = r["quiet"] and quiet  # one real family signal and she is asked
        r["minor"] = r["minor"] or minor or relation in YOUNG_KIN  # the owner, 2026-12-05: included, marked, never hidden
        if r["relation"] == "relative" and relation != "relative":
            r["relation"] = relation  # a word they used beats a shared surname
        said = _quotes(text)  # one quote once: two finders reading the same bio make one reason, not two identical chips
        if len(r["reasons"]) < 4 and text not in {x["text"] for x in r["reasons"]} and \
                not any(q in o or o in q for q in said for x in r["reasons"] for o in _quotes(x["text"])):
            r["reasons"].append({"text": text, "url": url} | ({"posts": list(posts)} if posts else {}))
        if photo and not r.get("photo"):
            r["photo"] = photo
        r["accounts"] += [a for a in accounts if a not in r["accounts"]]

    by_url = {match.norm_url(c["url"]): c for c in candidates}
    shown = lambda c: str(c["attrs"].get("fullname") or c["attrs"].get("name") or "")
    chosen = [c for c in candidates if c.get("decision") == "him"]
    texts = [(c, " ".join(str(c["attrs"].get(k) or "") for k in match.BIO_KEYS + ("relationship",)), c["url"]) for c in chosen]
    try:
        texts += [(by_url[u], p["text"] or "", p["url"] or p["account_url"]) for p in case.rows(
            "select account_url, url, text from posts where account_url is not null")
            if (u := match.norm_url(p["account_url"])) in by_url and by_url[u].get("decision") == "him"]
    except sqlite3.OperationalError:
        pass  # nothing collected yet
    for c, text, url in texts:
        where = f"the possible {c['site']} account"  # exports say possible, never chosen
        for m in KIN_AT.finditer(text):
            word, gap, h = m.groups()
            kin = KIN[word.lower()]
            if re.match(r"\s*(?:of|to|de)\b", gap, re.I):
                kin = KIN_OF.get(kin, kin)
            own = _own_handle_of(c)  # the profile address on the possible account's own host and shape (also .example demos)
            acc = c["url"].replace(own, h, 1) if own and own in c["url"] else circle_profile(platform_of(c["url"]), h)
            add(f"@{h}", kin, f"{where} says \"{_clause(text, m.start(), m.end())}\"", url, [acc] if acc else [])  # their words as written: "proud dad of @x" names x the child, so never "calls @x 'dad'"
        for how, name in KIN_STATUS.findall(text):
            add(name, "spouse" if "married" in how.lower() else "partner", f"{where} says '{how} {name}'", url)
    for r in own_story(case, candidates)["relatives"]:  # "my little brother Theo" in their own video
        add(r["name"], r["relation"], r["text"], r["url"], minor=r["minor"])
    for c, post, thread in _threads(case, by_url):  # what commenters are to them (extract.comments, defensively)
        for f in _comment_facts(thread, post, subject, [_own_handle_of(c)], _size(case, c["url"])):
            v = f.get("value") or {}
            if f.get("kind") != "relative" or not (v.get("name") or v.get("handle")):
                continue
            who = v.get("name") or f"@{str(v['handle']).lstrip('@')}"
            kin = v.get("relation") or "relative"
            slang = " (a word friends use too)" if v.get("slang") else ""
            add(who, kin, f"a comment on a post of the possible {c['site']} account: \"{(f.get('quote') or '')[:120]}\"{slang}",
                v.get("comment_url") or f.get("url") or post.get("url") or c["url"], [v["account_url"]] if v.get("account_url") else [],
                bool(v.get("possible_minor")))
    def lists(c):  # the friends and followers lists' urls, normalised
        return {match.norm_url(str(e.get("url") if isinstance(e, dict) else e)) for k in FRIEND_KEYS
                if isinstance(c["attrs"].get(k), list) for e in c["attrs"][k]}
    named = lambda n: not joint.parse(n) and any((r := match.compare_names(n, s)) and r[0] > 0 for s in subject)

    def sur(n):  # the surname a name carries: a shared account's ("The Vells", "Jo & Kit Vell") or a full name's last word
        ws = pivot._words(n)
        return joint.surname_of(n) or (ws[-1] if len(ws) >= 2 else None)

    def kin_add(n, text, url, accounts, bio="", **kw):
        """A surname relative; a shared account gives each person it names (steer's joint), the account with both."""
        if joint.parse(n):
            rel = "parent" if joint.relation(f"{n} {bio}") == "possible parents" else "relative"
            for person in joint.people(n) or [n]:
                add(person, rel, f"{text}; {joint.REASON}", url, accounts, **kw)
        else:
            add(n, "relative", text, url, accounts, **kw)
    # Each candidate worked out once (was once per pair: 1.4 million name comparisons, a 25 s build on a common name, 12-05):
    # who could be kin (two words, the surname, not chosen, not the subject's own name), and every account's lists.
    kin = {u: (n, s) for u, c in by_url.items() if (n := shown(c)) and (s := sur(n)) and s in surnames
           and c.get("decision") != "him" and not named(n)}
    lists_of = {u: lists(by_url[u]) for u in kin}
    listing = defaultdict(set)  # kin url -> the accounts whose url its own lists hold
    for u, held in lists_of.items():
        for v in held:
            listing[v].add(u)
    for a in candidates:  # a surname in a friends or followers list, either way, of an account in their name or chosen
        if not kin or a.get("decision") == "not him" or not (a.get("decision") == "him" or named(shown(a))):
            continue
        au, listed = match.norm_url(a["url"]), lists(a)
        for u in (listed | listing.get(au, set())) & kin.keys():
            b = by_url[u]
            if b is a:
                continue
            n, surname = kin[u]
            back = au in lists_of[u]
            if u in listed or back:
                how = "each lists the other" if u in listed and back else "it is in the friends or followers of" if u in listed \
                    else "it lists in its friends or followers"
                whose = f"the possible {a['site']} account" if a.get("decision") == "him" else f"a possible {a['site']} account in their name"
                kin_add(n, f"{n} shares the surname {surname.title()}; {how} {whose}" if how != "each lists the other"
                        else f"{n} shares the surname {surname.title()}; it and {whose} each list the other", b["url"], [b["url"]],
                        bio=" ".join(str(b["attrs"].get(k) or "") for k in match.BIO_KEYS))
    # The people seen on their posts (ai's collect.people_seen), weighed by the account's size
    # off the size those are fans probably not family"): on a personal-sized account someone on several posts is a lead;
    # on a big one, being there often says nothing, only a shared surname, following each other with her chosen account,
    # or tagging each other both ways lifts them
    listed = {k: e for c in chosen for k, e in _list_of(c).items()}
    plain = 0  # frequency-only leads kept (people_seen comes most seen first)
    for p in _people_seen(case):
        h, plat = str(p.get("handle") or "").lstrip("@").lower(), str(p.get("platform") or "")
        mine = [c for c in chosen if c["site"].lower() == plat.lower() or platform_of(c["url"]) == plat.lower()]
        if not h or not mine:
            continue
        # ai's collect.is_big is the one measure (followers, TikTok's public count, typical likes and views); without it,
        # an unknown size counts as big: frequency alone stays a fan's
        big = any(_size(case, c["url"]) for c in mine) if _has_is_big() else not all(small(c) for c in mine)
        n = len(p["posts"]) if isinstance(p.get("posts"), (set, list)) else int(p.get("posts") or 0)
        nm = str(p.get("name") or "")
        cues = []
        if (s_ := sur(nm)) and s_ in surnames and not named(nm):
            cues.append(f"shares the surname {s_.title()}")
        e = next((e for k, e in listed.items() if k == h or k.rstrip("/").endswith("/" + h)), None)
        if e is not None and e.get("follows_back"):
            cues.append("follows each other with the possible account")
        if p.get("tagged_them") and p.get("tagged"):
            cues.append("they tag each other")
        if not cues and (big or n < 2 or plain >= SEEN_MOST):
            continue
        plain += not cues
        acc = circle_profile(plat.lower(), h)
        dates = f" between {_long(p.get('first'))} and {_long(p.get('last'))}" if p.get("first") and p.get("last") else ""
        # on posts only, with no family signal: a friend as likely as family, so a quiet lead she can open, not a question;
        # many posts across two or more years is asked
        years = {str(p.get("first") or "")[:4], str(p.get("last") or "")[:4]} - {""}
        quiet = not cues and not (n >= SEEN_ASK and len(years) >= 2)
        seen = _seen_posts(case, p)
        said = f"@{h} appears on {n} post{'s' * (n != 1)} of the possible {mine[0]['site']} account{dates}" + (f"; {', '.join(cues)}" if cues else "")
        kw = dict(quiet=quiet, posts=seen, photo=next((v for k in ("pic", "avatar", "profile_pic", "photo")
                                                       if isinstance(v := p.get(k), str) and v.startswith("http")), None))
        if cues and joint.parse(nm):
            kin_add(nm, said, seen[0] if seen else mine[0]["url"], [acc] if acc else [], **kw)
        else:
            add(nm if len(nm.split()) >= 2 else f"@{h}", "relative" if cues else "relative or friend", said,
                seen[0] if seen else mine[0]["url"], [acc] if acc else [], **kw)
    for c in chosen:  # the surname among a chosen account's own followers or following (a two-way follow says more)
        for key, e in _list_of(c).items():
            n = str(e.get("name") or e.get("full_name") or "")
            if (s_ := sur(n)) and s_ in surnames and not named(n):
                url = str(e.get("url") or "") or (key if "/" in key else "")
                if url:
                    kin_add(n, f"{n} shares the surname {s_.title()} and is in the followers or following of the possible "
                               f"{c['site']} account" + ("; they follow each other" if e.get("follows_back") else ""), url, [url])
    circle = _circle()
    for s in (circle.load(case).get("people") or []) if circle and hasattr(circle, "load") else []:
        if s.get("source") in match.FILED or not s.get("name"):
            continue
        add(s["name"], s.get("relation") or "relative", _circle_said(s),
            s.get("source_url") or "", (s.get("accounts") or []) + (s.get("post_accounts") or []), bool(s.get("minor")))
    if (home := _home_now(case, candidates)) and (hp := home[1].get(home[0]["place"])):  # the hometown finds family
        circle_city = {match._alnum(s.get("name") or ""): s.get("city") for s in
                       ((circle.load(case).get("people") or []) if circle and hasattr(circle, "load") else [])}
        for key, r in out.items():
            towns = [circle_city.get(key)] + [match.place_text(by_url[match.norm_url(a)]["attrs"]) for a in r["accounts"]
                                              if match.norm_url(a) in by_url]
            if any(tw and (pl := home[1].get(str(tw))) and geo.compare(pl, hp)[0] == "same area" for tw in towns) \
                    and (r["relation"] != "relative or friend"):
                r["reasons"].append({"text": f"listed in the possible hometown '{home[0]['read']}'",
                                     "url": home[0]["pieces"][0]["url"]})
                r["hometown"] = True
    rows = []
    for key, r in out.items():
        if not any(x["url"] for x in r["reasons"]):
            continue  # a clue without a link doesn't count
        d = decided.get(key, {})
        rows.append(r | {"said": f"possible {r['relation']}" + (" (possible minor)" if r["minor"] else ""), "decision": d.get("decision")})
    # a rejected one stays listed, last, so she can take her no back (ui); its ties are already gone (known_people)
    return sorted(rows, key=lambda r: (r["decision"] == "not her", r["decision"] != "her", not r.get("hometown"),
                                       r["relation"] == "relative", -len(r["reasons"]), r["name"]))


def _threads(case: Case, by_url: dict) -> list[tuple[dict, dict, list[dict]]]:
    """(chosen account, its post, the post's visible comments) for every collected post of an account she chose."""
    try:
        posts = case.rows("select id, account_url, url, posted_at, text from posts where account_url is not null")
        rows = case.rows("select * from comments")
    except sqlite3.OperationalError:
        return []  # nothing collected yet
    by_post = defaultdict(list)
    for r in rows:
        by_post[r["post_id"]].append(r)
    return [(by_url[u], p, by_post[p["id"]]) for p in posts if by_post.get(p["id"])
            and (u := match.norm_url(p["account_url"])) in by_url and by_url[u].get("decision") == "him"]


def _has_is_big() -> bool:
    try:
        from .collect import is_big  # noqa: F401
        return True
    except Exception as hid_e:  # noqa: BLE001
        hid("search._has_is_big", hid_e)
        return False


def _size(case: Case, url: str):
    """ai's collect.is_big: {followers, likes_typical, views_typical} for a big account, None otherwise or when it can't say."""
    try:
        from .collect import is_big
        return is_big(case, url)
    except Exception as hid_e:  # noqa: BLE001
        hid("search._size", hid_e)
        return None


def _comment_facts(thread: list[dict], post: dict, names: list[str], handles: list[str], size=None) -> list[dict]:
    """extract.comments (the extract session's; [] until it merges, or if it fails); `size` keeps a big account's fans out
    of family unless they share the surname (extract 2bc6b3b2)."""
    try:
        from .extract import comments
        subj = {"names": names, "handles": [h for h in handles if h]}
        try:
            return comments(thread, post, subj, size=size) or []
        except TypeError:  # an extract before size=
            return comments(thread, post, subj) or []
    except Exception as hid_e:  # noqa: BLE001
        hid("search._comment_facts", hid_e)
        return []


def _own_handle_of(c: dict) -> str:
    from .seed import _handle as handle_of
    return handle_of(c["url"]) or ""


ALIASES_MOST = 3  # other names from her file searched like the name (each a full fan-out)


def _other_name(name: str, names: list[str]) -> bool:
    """A full name that isn't a spelling, initial or nickname form of a name already searched."""
    return len(name.split()) >= 2 and all(match.name_similarity(name, n) < 90 and match._alnum(name) != match._alnum(n)
                                          and not ((r := match.compare_names(name, n)) and r[0] > 0) for n in names)


def file_aliases(case: Case) -> list[str]:
    """Her case file's other names (a TLO report's AKA lines: maiden, married, other spellings), not yet searched."""
    names = [s.value for s in case.seeds() if s.kind == "name"]
    out = []
    for a in _subject_file(case).get("aliases") or []:
        a = " ".join(str(a).split()).title() if str(a).isupper() else " ".join(str(a).split())
        if _other_name(a, names + out):
            out.append(a)
    return out[:ALIASES_MOST]


ALIAS_SAID = re.compile(r"(?i)\b(a\.?k\.?a\.?|also known as|formerly|n[ée]e|born as|maiden name)[:\s]+((?-i:[A-Z][\w'-]+)(?: (?-i:[A-Z][\w'-]+)){0,2})")
ALIAS_KEYS = ("aliases", "aka", "other_names", "also_known_as")  # records listing their other names


def alias_decisions(case: Case) -> dict:
    try:
        return json.loads(case.meta("alias_decisions") or "{}")
    except ValueError:
        return {}


def decide_alias(case: Case, entry: dict, decision: str) -> dict:
    """Her call on one possible alias; a yes makes it a name seed (hers now), searched like the name."""
    if decision not in ("yes", "no", "unsure", None):
        raise ValueError("decision is yes, no, unsure or null")
    key = entry.get("key") or match._alnum(entry["name"])
    ds = alias_decisions(case)
    if ds.get(key, {}).get("decision") == "yes" and decision != "yes":  # a yes taken back: its own seed goes too
        case.db.execute("delete from seeds where kind = 'name' and value = ?", (ds[key]["name"],))
        case.audit("alias call undone", {"name": ds[key]["name"]})
    if decision is None:
        ds.pop(key, None)
    else:
        ds[key] = {"decision": decision, "name": entry["name"], "at": now(), "reasons": entry.get("reasons") or [],
               "accounts": entry.get("accounts") or []}
    case.db.execute("insert or replace into meta values ('alias_decisions', ?)", (json.dumps(ds),))
    if decision == "yes":
        case.add_seeds([Seed("name", entry["name"])], typed=True)
    case.db.commit()
    return ds.get(key, {"decision": None, "name": entry["name"]})


def possible_aliases(case: Case, candidates: list[dict]) -> list[dict]:
    """Other names the person may go by that Hunt found, for her yes or no ("Also known as Dana Marsh?"): [{key, name,
    said, reasons: [{text, url}], accounts, decision}]. From "aka", "formerly", "née", "born as" in the bios of the
    accounts she chose and of likely ones, records listing other names, and a chosen account showing another full name
    (a married or stage name). A name already searched, or one she said no to, isn't asked."""
    names = [s.value for s in case.seeds() if s.kind == "name"]
    if not names:
        return []
    first = pivot._words(names[0])[0].title() if pivot._words(names[0]) else ""
    decided, out = alias_decisions(case), {}

    def add(name, text, url, acc):
        name = " ".join(name.split())
        key = match._alnum(name)
        if not _other_name(name, names) and key not in decided:  # a decided one stays listed, for her undo
            return
        r = out.setdefault(key, {"key": key, "name": name, "said": "also known as", "reasons": [], "accounts": []})
        if text not in {x["text"] for x in r["reasons"]} and len(r["reasons"]) < 4:
            r["reasons"].append({"text": text, "url": url})
        if acc not in r["accounts"]:
            r["accounts"].append(acc)
    for c in candidates:
        mine = c.get("decision") == "him"
        if not (mine or in_person(c)) or c.get("decision") == "not him":
            continue
        where = f"the chosen {c['site']} account" if mine else f"a possible {c['site']} account"
        bio = " ".join(str(c["attrs"].get(k) or "") for k in match.BIO_KEYS)
        for how, name in ALIAS_SAID.findall(bio):
            full = name if len(name.split()) >= 2 else f"{first} {name}"  # "née Marsh": the first name with that surname
            add(full, f"{where} says '{how} {name}'", c["url"], c["url"])
        for k in ALIAS_KEYS:
            for a in c["attrs"].get(k) or [] if isinstance(c["attrs"].get(k), list) else []:
                add(str(a), f"{where} lists the other name '{a}'", c["url"], c["url"])
        shown = str(c["attrs"].get("fullname") or c["attrs"].get("name") or "")
        if mine and len(shown.split()) >= 2 and not any((r := match.compare_names(shown, n)) and r[0] > 0 for n in names) \
                and not pivot._words(shown)[-1] in {w for n in names for w in pivot._words(n)[-1:]} | set():
            add(shown, f"{where} shows the name '{shown}'", c["url"], c["url"])
    for k, d in decided.items():  # a yes (a name seed now) or a no not seen again: still listed, for her undo
        if k not in out and d.get("reasons"):
            out[k] = {"key": k, "name": d["name"], "said": "also known as", "reasons": d["reasons"], "accounts": d.get("accounts") or []}
    return sorted(({**r, "decision": decided.get(k, {}).get("decision")} for k, r in out.items()),
                  key=lambda r: (r["decision"] == "no", r["decision"] != "yes", -len(r["reasons"]), r["name"]))


ASKS_OPEN = "asks_open"  # case meta: the asks shown and not yet answered, {kind: {key: entry + from}}


def _keep_asked(case: Case, kind: str, fresh: list[dict], decided: dict, candidates: list[dict]) -> list[dict]:
    """An ask shown once stays in every build until she answers it
    just stay up till the user interacts and wait on that confirm"). The lists are worked out again on each build, so
    un-choosing the account that named someone, a re-rank or a cap could take an open ask away under her. Each open
    ask is remembered with the case accounts it rests on (`from`); one the new build leaves out is put back, undecided,
    unless she has decided it since or every account it rested on has left the case."""
    try:
        was = (json.loads(case.meta(ASKS_OPEN) or "{}") or {}).get(kind) or {}
    except ValueError:
        was = {}
    here = [c["url"].rstrip("/") for c in candidates]
    rests = lambda r: [u for u in here if any(str(x).startswith(u) for x in list(r["accounts"]) + [y["url"] for y in r["reasons"]])]
    is_open = lambda d: (d or "unsure") == "unsure"  # unsure is asked again
    listed = {r["key"] for r in fresh}
    kept = [r for k, r in was.items() if k not in listed and is_open((decided.get(k) or {}).get("decision"))
            and (not r.get("from") or any(u in here for u in r["from"]))]
    now_open = {r["key"]: {k: v for k, v in r.items() if k != "decision"} | {"from": rests(r)} for r in fresh if is_open(r.get("decision"))} \
        | {r["key"]: r for r in kept}
    if now_open != was:
        with contextlib.suppress(sqlite3.Error, ValueError):  # a read-only case still builds
            store = json.loads(case.meta(ASKS_OPEN) or "{}") or {}
            case.db.execute("insert or replace into meta values (?, ?)", (ASKS_OPEN, json.dumps(store | {kind: now_open})))
            case.db.commit()
    out = fresh + [{**{k: v for k, v in r.items() if k != "from"}, "decision": None} for r in kept]
    return sorted(out, key=lambda r: r.get("decision") in ("no", "not her"))  # stable: a no stays last, for her undo


VIDEO_URL = re.compile(r"/(?:video|videos|reel|reels|shorts|tv)/|watch\?v=")
POST_URL = re.compile(r"/(?:p|posts?|status|permalink|photo|photos)(?:/|\.php|\?)")


def _where(text: str, url: str) -> str:
    """Where a reason was seen, for the screen's label: comment, friends, video, post or profile."""
    low, url = text.lower(), url or ""
    return "comment" if "comment" in low else "friends" if "friends" in low else \
        "post" if re.search(r"appears on \d+ posts?|on \d+ posts? of", low) and not VIDEO_URL.search(url) else \
        "video" if low.startswith("a video") or VIDEO_URL.search(url) else "post" if POST_URL.search(url) else "profile"


def asks(report: dict) -> list[dict]:
    """The key clues waiting on her, in the ui's shape (ui-mobile fb98318): [{id, kind, name, relation, photo, answer,
    label, line, url, where, pics}]. Possible relatives for now; aliases join when they're built."""
    out = []
    # the person's picture for the pop-up (ui-polish reads photo, accounts[0].photo or pics[0]): their own account's, when
    # the case has it as a candidate, else the one the people-seen list carried
    pic = {match.norm_url(c["url"]): u for c in report.get("candidates") or [] if (u := avatar_url(c.get("attrs") or {}))}
    for r in sorted(report.get("possible_relatives") or [], key=lambda r: -_strength(r)):
        if r.get("quiet") and not r.get("decision"):
            continue  # a quiet lead (on posts, nothing more): in her list, never a question
        reasons = [dict(x, where=(w := _where(x.get("text") or "", x.get("url") or "")),
                        posts=x.get("posts") or ([x["url"]] if w in ("post", "comment", "video") and x.get("url") else []))
                   for x in r["reasons"]]
        why = reasons[0]
        photo = next((pic[match.norm_url(a)] for a in r["accounts"] if match.norm_url(a) in pic), None) or r.get("photo")
        out.append({"id": f"relative:{r['key']}", "kind": "relative", "name": r["name"], "relation": r["relation"], "minor": r.get("minor", False),
                    "photo": photo, "answer": {"her": "yes", "not her": "no"}.get(r.get("decision")),
                    "label": f"Possible {r['relation']}"[:40], "line": why["text"], "url": why["url"],
                    "where": why["where"], "pics": [photo] if photo else [],
                    "accounts": [{"url": a, "photo": pic.get(match.norm_url(a))} for a in r["accounts"]], "reasons": reasons})
    for r in report.get("possible_aliases") or []:
        why = r["reasons"][0]
        out.append({"id": f"alias:{r['key']}", "kind": "alias", "name": r["name"], "relation": None, "photo": None,
                    "answer": r.get("decision") if r.get("decision") in ("yes", "no") else None, "label": "Possible other name",
                    "line": why["text"], "url": why["url"], "where": "name", "pics": [],
                    "accounts": [{"url": a, "photo": pic.get(match.norm_url(a))} for a in r["accounts"]],
                    "reasons": [dict(x, where="name") for x in r["reasons"]], "_s": _strength(r)})
    for a in out:
        a.setdefault("_s", _strength(a))
    # her answers stay listed (for undo); the open questions: the strongest ASK_MOST, strongest first
    open_ = sorted((a for a in out if a["answer"] is None), key=lambda a: -a["_s"])[:ASK_MOST]
    return [{k: v for k, v in a.items() if k != "_s"} for a in open_ + [a for a in out if a["answer"] is not None]]


async def answer_ask(case: Case, ask_id: str, answer: str) -> dict:
    """Her yes or no on one ask; the next build re-scores with it. {started, found, moved} as the ui expects."""
    kind, _, key = ask_id.partition(":")
    if kind not in ("relative", "alias") or answer not in ("yes", "no", "unsure", None):
        raise ValueError("an ask is relative:<key> or alias:<key>, answered yes, no, unsure or null (undecided again)")
    before = await abuild(case)
    if kind == "alias":
        if not (entry := next((r for r in before.get("possible_aliases") or [] if r["key"] == key), None)
                or ((d := alias_decisions(case).get(key)) and {"key": key, "name": d["name"]})):  # a decided one, to undo
            raise ValueError("no such possible alias")
        decide_alias(case, entry, answer if answer != "unsure" else None)
        return {"started": [f"Searching '{entry['name']}' like the name"] if answer == "yes" else [], "found": [], "moved": [],
                "search": [entry["name"]] if answer == "yes" else []}  # the route runs that search as a job
    entry = next((r for r in before.get("possible_relatives") or [] if r["key"] == key), None) \
        or ((d := relative_decisions(case).get(key)) and {"key": key, **{k: d[k] for k in ("name", "relation", "accounts") if k in d}})
    if not entry:
        raise ValueError("no such possible relative")
    decide_relative(case, entry, {"yes": "her", "no": "not her"}.get(answer))
    after = await abuild(case)
    was = {c["url"]: c["probability"] for c in before["candidates"]}
    moved = [{"url": c["url"], "from": was[c["url"]], "to": c["probability"]} for c in after["candidates"]
             if c["url"] in was and abs(c["probability"] - was[c["url"]]) >= 0.05]
    started = [f"Using {entry['name']}'s accounts to re-score the possible accounts"] if answer == "yes" and entry["accounts"] else []
    return {"started": started, "found": [c["url"] for c in after["candidates"] if c["url"] not in was], "moved": moved}


SEEN_MOST = 8  # people kept on frequency alone (a small account's regulars), most seen first
SEEN_ASK = 5  # posts, across two or more years, before frequency alone is worth asking her about
ASK_MOST = 5  # questions waiting on her at once: the strongest; the rest stay in the lists she can open


def _seen_posts(case: Case, p: dict, most: int = 3) -> list[str]:
    """The newest of the posts someone appears on (at most `most`), so the reason opens a post, not the profile."""
    ps = p.get("posts")
    ids = sorted(int(i) for i in (ps if isinstance(ps, (set, list, tuple)) else []) if str(i).isdigit())  # a bare count: none
    if not ids:
        return []
    try:
        rows = case.rows(f"select url from posts where id in ({','.join('?' * len(ids))}) and url is not null "
                         f"order by posted_at desc limit {int(most)}", *ids)
    except sqlite3.OperationalError:
        return []
    return [r["url"] for r in rows]


def _strength(r: dict) -> float:
    """How much a possible relative or other name has going for it, for the order of the questions."""
    texts = " ".join(x.get("text") or "" for x in r.get("reasons") or []).lower()
    return (3 * (r.get("relation") not in (None, "relative", "relative or friend")) + 2 * ("shares the surname" in texts)
            + 2 * ("tag each other" in texts or "follow each other" in texts or "each list the other" in texts)
            + len(r.get("reasons") or []))


_PLACES: dict = {}  # the places dict of the build in progress (possible_relatives runs inside it)


def _home_now(case: Case, candidates: list[dict]):
    """(hometown, places) for the build in progress, or None."""
    h = hometown(home_pieces(case, candidates), _PLACES)
    return (h, _PLACES) if h else None


def _circle_said(s: dict) -> str:
    """How a circle find reads in her report : an obituary names them, a people-search or record lists
    them; never a kinship fact of Hunt's own."""
    if s.get("said"):  # a find that carries its own describe-only line (fbfamily: the post, comment or tab, with its date)
        return s["said"]
    src, q = str(s.get("source") or "the circle search"), (s.get("quote") or "")[:120]
    if "obituary" in src.lower():
        return f"named in an obituary ({src})" + (f": \"{q}\"" if q else "")
    if s.get("source") == "their posts":
        return f"named in their posts: \"{q}\"" if q else "named in their posts"
    if not re.search(r"[A-Z.]", src):  # a finder's own word (named, tagged, bio), not a place: say only that the page names them
        src = PLACE_OF.get(src.lower(), "a page")
        return f"named on {src}" + (f": \"{q}\"" if q else "")
    return f"listed with them on {src}" + (f": \"{q}\"" if q else "")


def _people_seen(case: Case) -> list[dict]:
    """collect.people_seen (ai, afec720): [] until it merges, or if it fails."""
    try:
        from .collect import people_seen
        return people_seen(case) or []
    except Exception as hid_e:  # noqa: BLE001
        hid("search._people_seen", hid_e)
        return []


def _long(d) -> str:
    """'2026-03-03' -> 'March 3, 2026': every date with its year."""
    import datetime as _dt
    try:
        x = _dt.date.fromisoformat(str(d)[:10])
        return f"{x:%B} {x.day}, {x.year}"
    except ValueError:
        return str(d)


PLACE_OF = {"bio": "their profile", "profile": "their profile", "post": "a post", "comment": "a comment", "photo": "a photo",
            "record": "a public record", "named": "a page", "tagged": "a post", "mentioned": "a post"}  # where a circle find was read


def _quotes(text: str) -> list[str]:
    """The quoted words in a reason ('…', "…", “…”), folded, 8 letters or more."""
    return [x.casefold().strip() for g in re.findall(r"[\"“]([^\"”]{8,})[\"”]|'([^']{8,})'", text) for x in g if x]


def _clause(text: str, start: int, end: int) -> str:
    """The piece of a bio or post a match sits in, between separators (· | , ; line breaks): their own words, whole."""
    a = max(text.rfind(ch, 0, start) for ch in "·|•;,\n") + 1
    b = min([i for ch in "·|•;,\n" if (i := text.find(ch, end)) >= 0] or [len(text)])
    return text[a:b].strip()[:160]


def _around(text: str, needle: str, span: int = 40) -> str:
    i = text.find(needle)
    return text[max(0, i - span):i + len(needle) + span].strip() if i >= 0 else text[:2 * span]


def circle_profile(platform: str, handle: str) -> str:
    return {"instagram": f"https://www.instagram.com/{handle}/", "tiktok": f"https://www.tiktok.com/@{handle}",
            "facebook": f"https://www.facebook.com/{handle}", "x": f"https://x.com/{handle}"}.get(platform, "")


def _person_of(name: str, people: list[dict]) -> dict | None:
    """The person `name` is, by a full match of first and last name (a nickname counts: "Mike" for Michael); a shared
    surname or nickname alone never ("Michael C. Sanders" is not "Ricky Sanders")."""
    return next((p for p in people if name and match.name_similarity(name, p["name"]) >= 90
                 and (r := match.compare_names(name, p["name"])) and r[0] > 0), None)


def relatives_view(case: Case, candidates: list[dict]) -> list[dict]:
    """The people around the subject as their own list, each with the possible accounts showing their name:
    [{name, relation, source, accounts: [{url, site}]}]. Marks each such candidate's `relative_of`."""
    people = known_people(case)
    out = [{**p, "accounts": []} for p in people]
    circle = _circle()
    for s in (circle.load(case).get("people") or []) if circle and hasattr(circle, "load") else []:
        # the circle's own finds: records, posts, tax roll and obituaries, with the accounts it found for each by name and town
        if not (r := next((r for r in out if match._alnum(r["name"]) == match._alnum(s.get("name") or "")), None)):
            if not s.get("name") or s.get("minor") or relative_decisions(case).get(match._alnum(s["name"]), {}).get("decision") == "not her":
                continue
            r = {"name": s["name"], "relation": s.get("relation") or "relative", "source": s.get("how") or "the circle search",
                 "accounts": []}
            out.append(r)
        r["accounts"] += [{"url": u, "site": platform_of(u)} for u in s.get("accounts") or []
                          if u not in {a["url"] for a in r["accounts"]}]
    for c in candidates:
        if (p := _person_of(str(c["attrs"].get("fullname") or c["attrs"].get("name") or ""), people)) and c.get("decision") != "him":
            c["relative_of"] = {"name": p["name"], "relation": p["relation"]}
            next(r for r in out if r["name"] == p["name"])["accounts"].append({"url": c["url"], "site": c["site"]})
    return out


def friend_ties(case: Case, candidates: list[dict]) -> dict[str, tuple[float, str, str]]:
    """url -> (bits, "relative", reason) for an account tied to someone around the subject (known_people) through a
    friends or followers list, either way: its own list includes them, or their possible account's list includes it. A list entry counts by the name it
    shows, or by the name on that account when Hunt has it. Never on a relative's own account."""
    people = known_people(case)
    if not people:
        return {}
    named = {match.norm_url(c["url"]): str(c["attrs"].get("fullname") or c["attrs"].get("name") or "") for c in candidates}
    url_of = lambda e: match.norm_url(str(e.get("url") or "") if isinstance(e, dict) else str(e)) if "/" in str(e) else ""

    def who(entry) -> str:
        if isinstance(entry, dict):
            return str(entry.get("full_name") or entry.get("name") or "") or named.get(url_of(entry), "")
        return named.get(url_of(entry), "")
    lists = {match.norm_url(c["url"]): [e for k in FRIEND_KEYS if isinstance(c["attrs"].get(k), list) for e in c["attrs"][k]]
             for c in candidates}
    theirs = {u: p for u, n in named.items() if (p := _person_of(n, people))}  # relatives' own possible accounts
    theirs |= {match.norm_url(a): p for p in people for a in p.get("accounts") or []}  # and the ones she confirmed
    by_acc = {match.norm_url(a): p for p in people for a in p.get("accounts") or []}
    hits = {}
    for c in candidates:
        u = match.norm_url(c["url"])
        if u in theirs or any(t == "name" and r.startswith("-") for r, t in zip(c.get("reasons", []), c.get("tags", []))):
            continue  # a relative's own account, or one showing another real name: family's friends are family too
        mine = {p["name"]: (p, "its friends or followers include") for e in lists[u]
                if (p := by_acc.get(url_of(e)) or _person_of(who(e), people))}
        mine |= {p["name"]: (p, "is in the friends or followers of a possible account of") for r, p in theirs.items()
                 if p["name"] not in mine and any(url_of(e) == u for e in lists.get(r, []))}
        if mine:
            said = "; ".join(f"{'it ' if how.startswith('is') else ''}{how} {n} ({match.relation_said(p)})"
                             for n, (p, how) in sorted(mine.items())[:3])
            hits[c["url"]] = (match.CLUE_BITS["relative"], "relative", said)
    return hits


LIST_MOST = 500  # entries of each followers / following / friends list that count
MUTUAL_BITS = 2.0  # two accounts that follow each other
OVERLAP_MOST = 6.0


def _list_of(c: dict) -> dict:
    """An account's followers, following and friends: comparable key -> entry ({} for a bare url or handle)."""
    out = {}
    for k in FRIEND_KEYS:
        for e in (c["attrs"].get(k) or [])[:LIST_MOST] if isinstance(c["attrs"].get(k), list) else []:
            if key := entity._who(e):
                out.setdefault(key, e if isinstance(e, dict) else {})
    return out


def _rarity(e: dict, n: int) -> float:
    """What one shared person says: a private account a lot, an unknown one some, a public figure nothing; and less the
    more accounts in the case list them (a namesake crowd all following one local page)."""
    if e.get("verified") or (e.get("followers") or 0) >= 100_000:
        return 0.0
    base = 1.5 if e.get("private") else 0.4 if (e.get("followers") or 0) >= 5_000 else 1.0
    return base / max(1, n - 1)


def _tag(key: str, e: dict) -> str:
    h = e.get("handle") or e.get("username") or (match._handle(key) if "/" in key else key)
    return f"@{str(h).lstrip('@')}" if h else key


COMPANY_WORDS = re.compile(r"(?i)\b(?:llc|inc|incorporated|co|corp|corporation|company|ltd|limited|group|the|and|&)\b|[.,]")
ROLE_WORDS = ("director", "filmmaker", "developer", "engineer", "designer", "editor", "producer", "manager", "founder", "owner",
              "videographer", "photographer", "nurse", "teacher", "driver", "technician", "mover", "consultant", "analyst")


def employer(case: Case) -> dict | None:
    """The one possible employer: meta locked_employer (research: a chosen account's bio names a company, confirmed on the
    company's own site) {name, domain?, handle?, role?, sources: [{text, url}]}; else an employer she typed. None without."""
    try:
        e = json.loads(case.meta("locked_employer") or "null")
    except ValueError:
        e = None
    chosen = {u for u, d in case.decisions().items() if u and d.get("decision") == "him"}
    if isinstance(e, dict) and e.get("name") and (not (us := [s.get("url") for s in e.get("sources") or [] if s.get("url")])
                                                  or any(match.from_chosen(u, chosen) for u in us)):
        return e  # from her file or a chosen account; one learned only from a possible account would confirm that account
    src = case.derived()
    typed = next((s.value for s in case.seeds() if s.kind == "employer" and (not (f := src.get(s.value.lower()))
                  or match.from_chosen(f.removeprefix("lead:").removeprefix("link:"), chosen))), None)
    return {"name": typed, "sources": [{"text": "the employer in the file", "url": None}]} if typed else None


def _company(s: str) -> str:
    return match._alnum(COMPANY_WORDS.sub(" ", s or ""))


def employer_tie(c: dict, job: dict) -> tuple | None:
    """An account naming the locked employer (its name, a form of it, its domain or its handle) is a strong work tie; one
    that names another employer outright a weak one against; the role words alone a weak one for."""
    a = c.get("attrs") or {}
    text = " ".join(str(a.get(k) or "") for k in ("works_at", "employer", "company", "headline", "bio", "description", "about",
                                                   "website", "links", "external_url", "occupation"))
    low, flat = text.lower(), match._alnum(text)
    name, dom, h = _company(job["name"]), str(job.get("domain") or "").lower().removeprefix("www."), \
        str(job.get("handle") or "").lstrip("@").lower()
    if (name and len(name) >= 4 and name in flat) or (dom and dom in low) or (h and re.search(rf"@{re.escape(h)}\b", low)):
        return EMPLOYER_BITS, "employer_locked", f"names the employer '{job['name']}', the possible employer in this case"
    stated = str(a.get("works_at") or a.get("employer") or a.get("company") or "").strip()
    if stated and name and _company(stated) and name not in _company(stated) and _company(stated) not in name:
        return -1.5, "employer_locked", f"lists the employer '{stated}', not '{job['name']}'"
    role = str(job.get("role") or "").lower()
    if role and any(w in role and re.search(rf"\b{w}\b", low) for w in ROLE_WORDS):
        return 1.0, "employer_locked", f"states the same kind of work as the possible employer's role ('{job['role']}')"
    return None


EMPLOYER_BITS = 4.0
INITIALS_BITS = 1.0  # a weak name form: never enough alone (many people share three initials)


def _seg(url: str) -> str:
    """A profile address's own handle, letters and digits only."""
    return match._alnum(urlparse(url).path.strip("/").split("/")[0].lstrip("@"))


def initials(case: Case, candidates: list[dict]) -> str:
    """The subject's three initials ("als" for Dorian L Vell), once the middle initial is known: a name she typed with a
    middle name, her subject file, or an account she chose showing first, middle and last; "" before that."""
    names = [s.value for s in case.seeds() if s.kind == "name"]
    if not names or len(base := pivot._words(names[0])) < 2:
        return ""
    first, last = base[0], base[-1]
    full = names + [str(_subject_file(case).get("name") or "")] + \
        [str(c["attrs"].get("fullname") or "") for c in candidates if c.get("decision") == "him"]
    for n in full:
        w = pivot._words(n)
        if len(w) >= 3 and w[0] == first and w[-1] == last and w[1][:1].isalpha():
            return first[0] + w[1][0] + last[0]
    return ""


def alt_style(case: Case, candidates: list[dict]) -> dict[str, list[tuple[float, str, str]]]:
    """norm url -> [(bits, "style" | "hours", reason)] from altlink.link over the posts Hunt already collected (research
    e72729e: style puts the true other half first 36 of 40, 0 of 3,120 false pairs over its bar; hours is support only).
    [] until altlink merges, or when no account she chose has posts."""
    chosen = {match.norm_url(c["url"]) for c in candidates if c.get("decision") == "him"}
    if not chosen:
        return {}
    try:
        from . import altlink
        rows = case.rows("select account_url, url, text, posted_at from posts where account_url is not null")
    except Exception as hid_e:  # noqa: BLE001  not merged, or nothing collected yet
        hid("search.alt_style", hid_e)
        return {}
    by = defaultdict(list)
    for r in rows:
        by[match.norm_url(r["account_url"])].append({"url": r["url"], "text": r["text"], "posted_at": r["posted_at"]})
    have = {match.norm_url(c["url"]) for c in candidates}
    try:
        found = altlink.link({u: ps for u, ps in by.items() if u in have}, sorted(chosen & set(by)))
    except Exception as hid_e:  # noqa: BLE001
        hid("search.alt_style", hid_e)
        return {}
    return {match.norm_url(u): [(float(k["weight"]), k["type"], k["quote"]) for k in ks] for u, ks in found.items()
            if match.norm_url(u) in have}


# a post thanking people near the word birthday is about the poster's own ("thank you all for the birthday wishes
# yesterday", "belated birthday dinner, thank you all"); "Happy birthday Mom!" is someone else's and never counts
THANKED = re.compile(r"\bthank(?:s| you)\b.{0,40}\b(?:birth ?day|b-?day)\b|\b(?:birth ?day|b-?day)\b.{0,40}\bthank(?:s| you)\b", re.I)


# "moved to Denver", "just moved here to Austin", "relocated to Reno", "our new home in Boise": the place it names
MOVED = re.compile(r"\b(?i:(?:just\s+|finally\s+)?moved(?:\s+here)?\s+to|relocat(?:ed|ing)\s+to|our\s+new\s+(?:home|place|city)\s+in|"
                   r"new\s+city[:,]?|now\s+living\s+in)\s+((?:[A-Z][\w'.-]+)(?:[ ,]+(?:[A-Z][\w'.-]+)){0,2})")


def moved_ties(case: Case, candidates: list[dict]) -> dict[str, tuple[float, str, str]]:
    """norm url -> (bits, "moved", reason) for an account whose own bio or posts say it moved to a place the file never
    lists. The file's places: what she typed,
    the subject file's cities, and the address history (past_places). Nothing without any of those."""
    from .profile import STATES, US
    sf = _subject_file(case)
    known = [s.value for s in case.seeds() if s.kind in ("location", "address")] + \
        [", ".join(x for x in (c.get("city"), c.get("state")) if x) for c in sf.get("cities") or [] if isinstance(c, dict)] + \
        [f"{p['city']}, {p['state']}" for p in past_places(case, candidates)]
    known = [k.lower() for k in known if k]
    if not known:
        return {}
    states = {m.lower() for k in known for m in re.findall(r"\b([a-z]{2})\b", k) if m in STATES} | \
        {code.lower() for name, code in US.items() if any(name in k for k in known)}

    def fits(place: str) -> bool:
        words = [w.lower().strip(".,") for w in re.split(r"[ ,]+", place) if w]
        city = words[0] if words else ""
        if any(city and re.search(rf"\b{re.escape(city)}\b", k) for k in known):
            return True
        named = {w for w in words if w in STATES} | {code.lower() for name, code in US.items() if name in place.lower()}
        only_state = all(w in STATES or any(w in name.split() for name in US) for w in words)
        return only_state and bool(named & states)  # a bare state they lived in ("moved to Ohio")
    try:
        rows = case.rows("select account_url, url, text, posted_at from posts where account_url is not null")
    except sqlite3.OperationalError:
        rows = []
    said = defaultdict(list)
    for r in rows:
        said[match.norm_url(r["account_url"])].append((r["text"] or "", r["url"], r["posted_at"]))
    out = {}
    for c in candidates:
        u = match.norm_url(c["url"])
        if c.get("decision") == "him":
            continue
        texts = [(" ".join(str(c["attrs"].get(k) or "") for k in match.BIO_KEYS), c["url"], None)] + said.get(u, [])
        for text, url, when in texts:
            if (m := MOVED.search(text)) and not fits(place := m[1].strip(" ,.")):
                out[u] = (-3.0, "moved", f"{'a post' if when else 'its bio'}{f' from {_long(when)}' if when else ''} says "
                                         f"'{' '.join(m[0].split())}', a place not in the file")
                break
    return out


def _bday_window(md: tuple[int, int], born: tuple[int, int]) -> bool:
    """insite.in_window: the day before through BDAY_AFTER days after; the live read and this one count the same."""
    from .insite import in_window
    return in_window(md, born)


def post_birthdays(case: Case, candidates: list[dict]) -> dict[str, tuple[float, str, str]]:
    """norm url -> (bits, "birthday", reason) from the account's own posts Hunt already collected that mark its own
    birthday ("my birthday", "thank you for the birthday wishes"), against the month and day of the file's date of birth:
    from the day itself to a week after
    zones), weighed as insite.birthday_ties weighs a live read (+3.5 in two years or in its own words, +1.8 once); only in
    another month -3.5, a rule-out; only on other days of the same month -1.5.
    Accounts already carrying a birthday tie are left to it."""
    from . import insite
    born = insite.month_day(next((s.value for s in case.seeds() if s.kind == "dob"), ""))
    if not born:
        return {}
    try:
        rows = case.rows("select account_url, url, text, posted_at from posts where account_url is not null")
    except Exception as hid_e:  # noqa: BLE001  nothing collected yet
        hid("search.post_birthdays", hid_e)
        return {}
    by = defaultdict(list)
    for r in rows:
        if insite.is_birthday(r["text"] or "") and (insite.FIRST_PERSON.search(r["text"] or "") or THANKED.search(r["text"] or "")) \
                and (md := insite.month_day(r["posted_at"])):
            by[match.norm_url(r["account_url"])].append((md, r))
    out = {}
    for c in candidates:
        u = match.norm_url(c["url"])
        if c.get("decision") == "him" or u not in by or any(
                isinstance(k, dict) and str(k.get("type") or "").endswith("birthday") for k in c["attrs"].get("clues") or []):
            continue
        on = [r for md, r in by[u] if _bday_window(md, born)]
        if on:
            strong = len({r["posted_at"][:4] for r in on}) >= 2 or any(insite.FIRST_PERSON.search(r["text"] or "") for r in on)
            said = "; ".join(f"'{' '.join((r['text'] or '').split())[:70]}', posted {_long(r['posted_at'])}" for r in on[:2])
            out[u] = (3.5 if strong else 1.8, "birthday", f"{len(on)} of its own posts mark a birthday within a week of "
                      f"{insite._say_md(born)}, the month and day of the file's date of birth: {said}")
        else:
            days = sorted({_long(r["posted_at"]) for _, r in by[u]})
            other_month = all(md[0] != born[0] for md, _ in by[u])
            out[u] = (-3.5 if other_month else -1.5, "birthday", f"its own posts mark a birthday on {', '.join(days[:3])}; "
                      f"the file's date of birth is {insite._say_md(born)}")
    return out


def list_overlap(case: Case, candidates: list[dict], details: dict | None = None) -> dict[str, tuple[float, str, str]]:
    """url -> (bits, "overlap", reason) for an account sharing close people with an account she chose or a relative she
    confirmed: each shared person weighed by how rare (private > unknown > big; nothing for a public figure), and two
    accounts that follow each other. The shared people are named by handle only."""
    people = known_people(case)
    fam = {match.norm_url(a): p for p in people for a in p.get("accounts") or []}
    anchors = [(c, f"the chosen {c['site']} account", None) for c in candidates if c.get("decision") == "him"]
    anchors += [(c, f"{p['name']}'s account ({match.relation_said(p)})", p) for c in candidates if (p := fam.get(match.norm_url(c["url"])))]
    if not anchors:
        return {}
    lists = {match.norm_url(c["url"]): _list_of(c) for c in candidates}
    freq = Counter(k for l in lists.values() for k in l)
    out = {}
    for c in candidates:
        u = match.norm_url(c["url"])
        if c.get("decision") or u in fam or not lists[u] and not any(u in lists[match.norm_url(a["url"])] for a, _, _ in anchors):
            continue
        best = None
        for a, who, person in anchors:
            au = match.norm_url(a["url"])
            if au == u:
                continue
            shared = sorted(set(lists[u]) & set(lists[au]) - {u, au})
            w = sum(_rarity(lists[u][k] or lists[au][k], freq[k]) for k in shared)
            mutual = au in lists[u] and u in lists[au]
            w += MUTUAL_BITS if mutual else 0
            if w >= 1.0 and (not best or w > best[0]):
                names = ", ".join(_tag(k, lists[u][k] or lists[au][k]) for k in shared[:5]) + (" and more" if len(shared) > 5 else "")
                said = (f"it and {who} follow each other" if mutual else "") + \
                    ("; " if mutual and shared else "") + (f"it shares {len(shared)} of the same people in its followers or "
                                                         f"following with {who}: {names}" if shared else "")
                best = (round(min(w, OVERLAP_MOST), 2), "overlap", said)
                detail = {"of": a["url"], "via": "family" if person else "chosen", "mutual": mutual, "count": len(shared),
                          "shared": [{"handle": _tag(k, lists[u][k] or lists[au][k]), "url": (lists[u][k] or lists[au][k]).get("url")
                                      or (k if "/" in k else None)} for k in shared[:20]]}
                if person:
                    detail |= {"person": person["name"], "relation": match.relation_said(person)}
        if best:
            out[c["url"]] = best
            if details is not None:
                details[c["url"]] = detail
    return out


def keep_finding(case: Case, f: Finding) -> None:
    """A finding, unless one is already at its url: then only its clues are added to it (detective.add_clue, once each),
    and its other facts only if that url doesn't show them yet. Re-runs no longer stack rows (investigator audit)."""
    if not f.url:
        case.add_finding(f)
        return
    key = match.norm_url(f.url)
    have = [json.loads(r["attrs"] or "{}") for r in case.rows("select url, attrs from findings where url is not null")
            if match.norm_url(r["url"]) == key]
    if not have:
        case.add_finding(f)
        return
    from .detective import add_clue
    for k in f.attrs.get("clues") or []:
        add_clue(case, f.url, k)
    rest = {k: v for k, v in f.attrs.items() if k != "clues" and not any(h.get(k) == v for h in have)}
    if rest:
        case.add_finding(Finding(f.source, f.seed, f.site, f.url, rest))


def store_list(case: Case, account_url: str, site: str, people: list[dict], kind: str = "followers") -> None:
    """Keep a read list on the account (a finding of its own, merged into the account by build), bounded to LIST_MOST."""
    name = next((s for s in case.seeds() if s.kind == "name"), Seed("name", "?"))
    case.add_finding(Finding("lists", name, site, account_url, {kind: [dict(p) for p in people[:LIST_MOST]]}))
    case.db.commit()


SECOND_MOST = 10  # possible second accounts kept per chosen account


def second_accounts(case: Case, candidates: list[dict]) -> int:
    """Accounts in a chosen account's own lists that fit a second account of the same person: a handle of the same
    family or carrying their name, the same name or initials, private, followed by family she confirmed. Each joins the
    case as a "possible second account" with its reasons (never called a burner). Returns how many were added."""
    names = [s.value for s in case.seeds() if s.kind == "name"]
    words = [w for n in names[:1] for w in pivot._words(n)]
    have = {match.norm_url(c["url"]) for c in candidates}
    fam_lists = [_list_of(c) for c in candidates if any(match.norm_url(c["url"]) == match.norm_url(a)
                                                        for p in known_people(case) for a in p.get("accounts") or [])]
    added = 0
    for c in candidates:
        if c.get("decision") != "him":
            continue
        mine = entity._stem(entity._own_handle(c))
        found = []
        for key, e in _list_of(c).items():
            url = str(e.get("url") or "") or (key if "/" in key else "")
            h = match._alnum(str(e.get("handle") or e.get("username") or match._handle(url) or ""))
            if not url or not h or match.norm_url(url) in have:
                continue
            why, w = [], 0.0
            if len(mine) >= 5 and (entity._stem(h) == mine or mine in h) and h != entity._own_handle(c):
                why.append(f"its handle @{h} is of the same family as @{entity._own_handle(c)}")
                w += 2.0
            elif len(words) >= 2 and words[-1] in h and (words[0] in h or h.startswith(words[0][0])):
                why.append(f"its handle @{h} carries the name {' '.join(words).title()}")
                w += 1.5
            shown = str(e.get("name") or e.get("full_name") or "")
            if shown and any((r := match.compare_names(shown, n)) and r[0] > 0 for n in names):
                why.append(f"it shows the name '{shown}'")
                w += 2.0
            if not why:
                continue
            if e.get("private"):
                why.append("no visible content is available, which may be due to privacy settings")
                w += 0.5
            if e.get("follows_back"):
                why.append("they follow each other")
                w += 1.0
            if fam := sum(key in l for l in fam_lists):
                why.append(f"{fam} account{'s' * (fam > 1)} of family she confirmed follow{'s' * (fam == 1)} it too")
                w += 1.5
            if w >= 2.0:
                found.append((w, url, h, shown, why))
        for w, url, h, shown, why in sorted(found, reverse=True)[:SECOND_MOST]:
            clue = {"type": "second_account", "weight": round(min(w, 5.0), 2), "url": c["url"],
                    "quote": f"Possible second account: in the lists of the chosen {c['site']} account; " + "; ".join(why)}
            case.add_finding(Finding("lists", Seed("name", names[0] if names else h), c["site"], url,
                                     _api_tidy({"username": h, "fullname": shown or None, "private": None, "clues": [clue]})))
            have.add(match.norm_url(url))
            added += 1
    case.db.commit()
    return added


def _api_tidy(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in (None, "", [])}


def _locked_id(case: Case) -> dict | None:
    try:
        return json.loads(case.meta("locked_id") or "null")
    except ValueError:
        return None


def _lock_clues(lock: dict, attrs: dict) -> list[dict]:
    """recordsmap.lockin.clues: record_address 4, record_employer 3, record_town 1 bits; [] where it isn't merged."""
    try:
        from .recordsmap import lockin
        return [c for c in lockin.clues(lock, attrs) or [] if isinstance(c, dict) and c.get("url")]
    except Exception as hid_e:  # noqa: BLE001
        hid("search._lock_clues", hid_e)
        return []


def _same_person(case: Case) -> dict:
    """recordsmap.lockin.same_person (ids 150ea247): {norm url: tie} for the records and accounts that are clearly the
    locked person; {} where it isn't merged or nothing is locked."""
    try:
        from .recordsmap import lockin
        return {match.norm_url(u): str(t) for u, t in (lockin.same_person(case) or {}).items() if u and t}
    except Exception as hid_e:  # noqa: BLE001
        hid("search._same_person", hid_e)
        return {}


def _doc_clues(case: Case, attrs: dict, url: str, sub: dict | None = None, doc: dict | None = None) -> list[dict]:
    """recordsmap.lockin.doc_clues (ids 897d727): doc_dob +5 / doc_dob_conflict -8, doc_middle +2 / -6, doc_address +5,
    doc_town +1, doc_licence_number +8; [] where it isn't merged or there's no file."""
    try:
        from .recordsmap import lockin
        once = {"sub": sub, "doc": doc} if sub is not None else {}  # what build worked out once, when it could
        return [c for c in lockin.doc_clues(case, attrs, url, **once) or [] if isinstance(c, dict) and c.get("url")]
    except Exception as hid_e:  # noqa: BLE001
        hid("search._doc_clues", hid_e)
        return []


DOC_CHANNEL = {"doc_dob": "age", "doc_middle": "name", "doc_address": "home", "doc_town": "place", "doc_licence_number": "email"}


def _faces(case: Case) -> dict:
    """face.results, or {} when the face module can't load (hunt/face.py is the footage session's: called defensively)."""
    try:
        from . import face
        return face.results(case)
    except Exception as hid_e:
        hid("search._faces", hid_e)
        return {}


# --- the platform checklist: what the Results and review screens lead with --------------------------------------------

MAIN = [("instagram", "Instagram", ("instagram.com",)), ("facebook", "Facebook", ("facebook.com", "fb.com")),
        ("tiktok", "TikTok", ("tiktok.com",)), ("x", "X", ("x.com", "twitter.com")), ("youtube", "YouTube", ("youtube.com",)),
        ("snapchat", "Snapchat", ("snapchat.com",)), ("linkedin", "LinkedIn", ("linkedin.com",)),
        ("threads", "Threads", ("threads.net", "threads.com"))]
# which sources can answer for a platform (a run of one that didn't fail means the platform was checked)
CHECKS = {"instagram": {"signedin", "variants", "majors", "sidedoor", "maigret", "whatsmyname", "social-analyzer"},
          "facebook": {"signedin", "facebook-free", "majors", "facebook", "sidedoor"},
          "tiktok": {"signedin", "sidedoor", "maigret", "whatsmyname", "social-analyzer"},
          "x": {"sidedoor", "maigret", "whatsmyname", "social-analyzer"},
          "youtube": {"sidedoor", "maigret", "whatsmyname", "social-analyzer"},
          "snapchat": {"snapchat", "sidedoor", "maigret", "whatsmyname"},
          "linkedin": {"sidedoor"},
          "threads": {"threads", "majors", "sidedoor"}}
NOT_CHECKED = {"linkedin": "LinkedIn doesn't answer a logged-out check: the side door finds it by name and city through web search",
               "x": "X doesn't answer a logged-out check: a username or the side door's web search finds it"}
PRIVATE = ("private", "is_private", "privateAccount")


def platform_of(url: str) -> str:
    """'instagram', 'x', … for a main platform's address; 'other' for every other site."""
    host = (urlparse(url if "://" in url else "https://" + url).hostname or "").lower()
    host = re.sub(r"^(?:www|m|mobile|web)\.", "", host)
    return next((k for k, _, hosts in MAIN if any(host == h or host.endswith("." + h) for h in hosts)), "other")


def _why(c: dict) -> str:
    """One plain sentence from the candidate's strongest reasons for it."""
    said = [r.split(" ", 1)[1] for r in c.get("reasons", []) if r.startswith("+") and not r.startswith("+0.0")][:3]
    if not said:
        return "Found under a name or handle searched; nothing else on the page agrees yet."
    out = "; ".join(said)
    return out[0].upper() + out[1:] + "."


def _entry(c: dict) -> dict:
    from .seed import _handle
    attrs = c.get("attrs", {})
    own = [{"type": k["type"], "quote": k["quote"], "url": k["url"]} for k in match.clues(attrs)]
    tagged = {k["type"] for k in own}
    own += [{"type": t, "quote": r.split(" ", 1)[1], "url": c["url"]}
            for r, t in zip(c.get("reasons", []), c.get("tags", [])) if r.startswith("+") and not r.startswith("+0.0") and t not in tagged]
    return {"url": c["url"], "handle": "" if attrs.get("gaia_id") else _handle(c["url"]) or (c["seed"]["value"] if c["seed"]["kind"] == "username" else ""),
            "name": attrs.get("fullname") or attrs.get("name") or "", "photo": avatar_url(attrs), "score": c.get("probability"),
            "verdict": c.get("verdict"), "why": _why(c), "clues": own, "confirmed": c.get("decision") == "him",
            "decision": c.get("decision"), "private": any(attrs.get(k) is True for k in PRIVATE), "found_by": c.get("found_by", []),
            "tier": c.get("tier", "no"), "ties": c.get("ties", []), "site_kind": c.get("site_kind") or site_kind(c),
            "counts": counts(attrs), "last_active": c.get("last_active"), "friends_list": friends_list(attrs)}


def friends_list(attrs: dict) -> str:
    """Its friends or followers list as far as Hunt knows: "listed" (read: see the relative ties), "private" (hidden from
    visitors), "not listed" (public account, nothing shown), or "not read" (no signed-in read has looked: says nothing)."""
    if any(isinstance(attrs.get(k), list) for k in FRIEND_KEYS):
        return "listed"
    return attrs.get("friends_status") if attrs.get("friends_status") in ("listed", "private", "not listed") else "not read"


def _rank(c: dict) -> tuple:
    """Inside a platform: hers first, rejected last, then score; ties go to two engines agreeing, then a page that
    shows a name, a photo or a place."""
    a = c.get("attrs", {})
    shows = bool(a.get("fullname") or a.get("name")) + bool(avatar_url(a)) + bool(match.place_text(a))
    return (c.get("decision") != "him", c.get("decision") == "not him", ("set", "maybe", "no").index(c.get("tier", "no")),
            -c.get("probability", 0), -_nearness(c),
            -min(len(c.get("found_by", [])), 2), -shows)


def _nearness(c: dict) -> float:
    """How close the place it states is to hers, for ordering namesakes the one-identifier cap leaves at one score (200
    Facebook "Dorian Vell"s): lives in her area 3, her region 2, grew up in her area 1.5, her country 0.5, elsewhere -1."""
    text = " ".join(r for r, t in zip(c.get("reasons", []), c.get("tags", [])) if t == "place")
    near = 3 if "same area" in text else 2 if "same region" in text else 0.5 if "same country" in text else -1 if "different" in text else 0
    return near / 2 if near > 0 and "they're from" in text else near


ECHOES = ("barely counts", "was guessed from the name")  # reasons every namesake (or a made-up handle) has


def support(c: dict) -> float:
    """Bits for the candidate from anything beyond being listed: a search listing (search_engine, site_search), the name
    searched for and a guessed handle don't count; a second thing agreeing does."""
    return sum(max(float(r.split(" ", 1)[0]), 1.0 if "capped, a place" in r else 0.0)  # a place that fits, capped, still agrees
               for r, t in zip(c.get("reasons", []), c.get("tags", []))
               if r.startswith("+") and t not in match.LISTED and not any(e in r for e in ECHOES))


NAMESAKES = 200  # left-out namesakes listed per platform (the rest stay counted in `hidden`)


def _left_out(c: dict) -> str:
    """Why a namesake isn't listed among the possible accounts, in one plain sentence (describe, never interpret)."""
    against = next((r.split(" ", 1)[1] for r, t in zip(c.get("reasons", []), c.get("tags", [])) if r.startswith("-")
                    and t != "crowd"), None)
    if against:
        return _say(against) + "."
    if support(c) < 1.0:
        return "Only the name or handle searched for is shared; nothing else on the page agrees."
    return "Little beyond the name agrees, and it is on a smaller site."


def noise(c: dict, key: str) -> bool:
    """A namesake: undecided, not theirs, and nothing but a listing behind it; elsewhere than the main platforms, also
    anything under one in three."""
    return not c.get("decision") and not in_person(c) and not _named_form(c) and (
        support(c) < 1.0 or key == "other" and c.get("probability", 0) < 0.3 and "site_name" not in c.get("tags", []))  # a personal site: a lead


def _named_form(c: dict) -> bool:
    """A handle form made from the name that exists and shows the subject's name (instagram_threads, followup's variants):
    a handful per name, not a crowd, so it is listed as a possible account at its own low score, never hidden; one that
    shows another name is someone else's handle."""
    tags, reasons = c.get("tags", []), c.get("reasons", [])
    return "variant" in tags and any(t == "name" and r.startswith("+") for r, t in zip(reasons, tags)) \
        and not any(t == "name" and r.startswith("-") for r, t in zip(reasons, tags))


MENTION_SOURCES = {"news", "athlinks", "ultrasignup", "usapl", "crossfit", "utr", "activity", "directories", "knot",
                   "hudsonrock", "ahmia"}  # an infostealer log, an .onion page in Ahmia's index


# the investigator's Internet Mining report totals results by kind of site
SITE_KINDS = [("picture and video sharing", r"instagram|tiktok|youtube|snapchat|flickr|pinterest|vimeo|twitch|kick|imgur|deviantart|"
               r"vsco|500px|behance|dribbble|soundcloud|spotify|bandcamp|letterboxd|untappd|goodreads|poshmark|depop|mercari|etsy|ebay"),
              ("business connection", r"linkedin|github|gitlab|crunchbase|angel|about\.me|medium|substack|dev\.to|stackexchange|"
               r"stackoverflow|huggingface|keybase|npi|opencorporates|edgar|bizapedia|yelp|bbb\.org"),
              ("sports enthusiast", r"strava|athlinks|ultrasignup|usapl|crossfit|utr|runsignup|garmin|chess|openpowerlifting|"
               r"mapmyrun|alltrails"),
              ("news and local media", r"news|patch\.com|gazette|times|tribune|herald|journal|post\.com|legacy\.com"),
              ("search engine", r"google\.|bing\.|duckduckgo|yahoo\."),
              ("meta search/deep web", r"archive\.org|archive\.ph|whitepages|spokeo|truepeoplesearch|fastpeoplesearch|"
               r"radaris|beenverified|peekyou|thatsthem|intelius"),
              ("social networking", r"facebook|twitter|x\.com|threads|bsky|bluesky|mastodon|reddit|vk\.com|tumblr|discord|"
               r"telegram|myspace|nextdoor|quora")]
COUNTS = {"followers": ("followers", "followersCount", "follower_count", "followers_count", "fans"), "following": ("following", "followsCount", "following_count"),
          "posts": ("posts", "postsCount", "media_count", "videos", "video"), "boards": ("boards", "board_count"),
          "listings": ("listings", "listing_count"), "playlists": ("playlists", "playlist_count")}
LAST = ("last_active", "latest_activity_at", "last_post", "last_post_at", "last_update", "last_modified", "updated", "archived_last")


def site_kind(c: dict) -> str:
    where = f"{urlparse(c['url']).hostname or ''} {c.get('site', '')}".lower()
    return next((k for k, pat in SITE_KINDS if re.search(pat, where)), "other")


def counts(attrs: dict) -> dict:
    """What the page shows it holds: {followers, following, posts, boards, listings, playlists}, numbers only."""
    out = {}
    for k, keys in COUNTS.items():
        v = next((attrs[x] for x in keys if isinstance(attrs.get(x), (int, float)) or str(attrs.get(x) or "").isdigit()), None)
        if v is not None:
            out[k] = int(v)
    return out


def last_active(attrs: dict, loss: str | None = None) -> dict | None:
    """{date, before_loss}: the newest date the page shows activity on (YYYY-MM-DD), and whether that is before the
    date of loss (so nothing after it can be seen there). None when the page shows no date."""
    dates = [m[0] for k in LAST if (v := attrs.get(k)) and (m := re.search(r"\d{4}-\d\d-\d\d", str(v)))]
    if not dates:
        return None
    d = max(dates)
    return {"date": d, "before_loss": bool(loss) and d < str(loss)[:10]}


def kind_of(c: dict) -> str:
    """account (a profile to review), registration (an email's sign-up on a site) or mention (race results, news,
    listings: the Internet Mining Search pile)."""
    if c["attrs"].get("kind") == "registration":
        return "registration"
    return "mention" if set(c.get("found_by", [])) <= MENTION_SOURCES else "account"


def all_private(candidates: list[dict]) -> bool:
    """Every account in the set is private."""
    theirs = [c for c in candidates if c.get("tier") == "set" and c.get("kind") == "account"]
    return bool(theirs) and all(any(c["attrs"].get(k) is True for k in PRIVATE) for c in theirs)


def age(subject: list, facts: dict | None) -> int | None:
    from datetime import date
    dob = str((facts or {}).get("subject_dob") or "")
    years = birth_years(subject) + ([int(dob[:4])] if dob[:4].isdigit() else [])
    return date.today().year - years[0] if years else None


PHYSICAL = ["instagram", "tiktok", "facebook", "youtube"]  # where an injury claim's physical posts usually are


def _order(age_: int | None, kind: str | None = None) -> list:
    """The main platforms in the order she checks them: older claimants live on Facebook, younger ones on
    Instagram, TikTok and Snapchat; on an insurance claim the platforms with physical posts (video, photos) come first."""
    first = ["facebook"] if age_ and age_ >= 45 else ["instagram", "tiktok", "snapchat"] if age_ and age_ < 35 else []
    if kind == "insurance":
        first += [k for k in PHYSICAL if k not in first]
    return sorted(MAIN, key=lambda m: first.index(m[0]) if m[0] in first else len(first))


def _subject_file(case: Case) -> dict:
    """The TLO subject file (report session's hunt/intake.py), {} without one."""
    try:
        from .intake import subject_file
        return subject_file(case) or {}
    except Exception as hid_e:
        hid("search._subject_file", hid_e)
        return {}


def ranked_relatives(case: Case) -> list[dict]:
    """The subject file's relatives in the order the investigator searches them: an uncommon first name first (a common last name is
    usual), each with their own city, then the rest. [{name, relation, city, state, uncommon, why}] for the circle search."""
    out = []
    for r in _subject_file(case).get("relatives") or []:
        w = pivot._words(r.get("name") or "")
        if not w:
            continue
        uncommon = w[0] not in match.FIRST_NAMES  # the 200 commonest US first names
        out.append({"name": r["name"], "relation": r.get("relation"), "city": r.get("city"), "state": r.get("state"),
                    "uncommon": uncommon, "why": ("an uncommon first name" if uncommon else "a common first name")
                    + (f", searched in {r['city']}" if r.get("city") else ", no city of their own on file")})
    return sorted(out, key=lambda r: (not r["uncommon"], not r["city"]))


def file_reasons(c: dict, sf: dict) -> list[tuple[float, str, str]]:
    """the investigator's rule-outs and confirmations from the subject file: the middle name (a wrong one rules an account out,
    "especially in Hispanic communities") and the cities they've lived in (a city they never lived in counts against)."""
    if not sf:
        return []
    out, attrs = [], c["attrs"]
    parts = sf.get("name_parts") or {}
    shown = match._clean(str(attrs.get("fullname") or attrs.get("name") or "")).split()
    first, last = (parts.get("first") or "").lower(), (parts.get("last") or "").lower()
    middles = [m.lower().strip(".") for m in sf.get("middle_names") or [] if m]
    if len(shown) >= 3 and first and last and match._aliases(shown[0]) & match._aliases(first) \
            and shown[-1] in (last, (parts.get("second_surname") or "").lower()) and middles:
        mid = shown[1]
        if any(mid == m or (len(mid) == 1 or len(m) == 1) and mid[0] == m[0] for m in middles):
            out.append((2.0, "name", f"middle name '{mid.title()}' is theirs"))
        elif mid not in (last, (parts.get("second_surname") or "").lower()):
            out.append((-4.0, "name", f"middle name '{mid.title()}' isn't theirs ({middles[0].title()})"))
    # the report's employers (her TLO) against the account's current or past ones (a LinkedIn page's experience)
    jobs = [str(e if isinstance(e, str) else (e or {}).get("name") or "") for e in sf.get("employers") or []]
    theirs = [str(attrs.get(k) or "") for k in match.EMPLOYER_KEYS + ("works_at",)] + \
        [str(x.get("company") or x.get("name") or "") if isinstance(x, dict) else str(x)
         for k in ("employers", "experience", "past_employers") if isinstance(attrs.get(k), list) for x in attrs[k]]
    if (hit := next(((j, w) for j in jobs for w in theirs if j and w and len(_company(j)) >= 3 and len(_company(w)) >= 3
                     and (_company(j) == _company(w) or _company(j) in _company(w) or _company(w) in _company(j))), None)):
        out.append((3.0, "linkedin", f"lists the employer '{hit[1]}', an employer in the file ({hit[0]})"))
    lived = [x for x in sf.get("cities") or [] if x.get("city") or x.get("state")]
    place = match.place_text(attrs)
    if lived and place:
        low = place.lower()
        if hit := next((x for x in lived if x.get("city") and x["city"].lower() in low), None):
            out.append((1.5, "place", f"shows {hit['city']}, where they've lived"))
        else:
            from .profile import STATES, US
            says = {m.upper() for m in re.findall(r"(?:,\s*|\s)([A-Z]{2})\b", place) if m.lower() in STATES} | \
                   {code for name, code in US.items() if re.search(rf"\b{re.escape(name)}\b", low)}
            states = {str(x.get("state") or "").upper() for x in lived}
            # (not when the detective already noted the same wrong place as a clue: one fact, counted once)
            if says and not says & states and not any(isinstance(k, dict) and k.get("type") == "detective_city"
                                                      for k in attrs.get("clues") or []):
                out.append((-2.5, "place", f"says '{place}'; they never lived in {', '.join(sorted(says))}"))
    return out


BLOCKED = re.compile(r"(?i)\b(?:blocked|block|walled|login wall|refus\w*|rate[- ]?limit\w*|429|too many requests|captcha|"
                     r"challenge|resting|rests|not checked|checkpoint)\b")


def checklist(candidates: list[dict], runs: list[dict], age_: int | None = None, kind: str | None = None) -> list[dict]:
    """[{key, name, status, why_not, candidates}] for the main platforms in order, then 'other'. Status: found (an account
    that is theirs, or the only one there), private, several (more than one to choose from), none (checked, nothing),
    blocked (the site refused or walled every read: never "nothing there"),
    off (switched off on this computer, HUNT_SKIP: never "nothing there"), not_checked (why_not says why). Candidates ranked; namesakes (noise(): nothing but a listing agrees) are not
    listed but counted in `hidden`, so 300 namesakes are a number, not 300 cards."""
    from .exits import off
    from .report import _record
    by = defaultdict(list)
    for c in candidates:
        if not _record(c):
            by[platform_of(c["url"])].append(c)
    ran = defaultdict(list)  # source -> its runs
    for r in runs:
        ran[r["source"]].append(r)
    out = []
    for key, name, _ in _order(age_, kind) + [("other", "Other sites", ())]:
        every = sorted(by.get(key, []), key=_rank)
        cs = [c for c in every if not noise(c, key)]
        hidden = len(every) - len(cs)
        live = [c for c in cs if c.get("decision") != "not him"]
        theirs = [c for c in live if in_person(c)]
        why_not = None
        if theirs or len(live) == 1:
            top = (theirs or live)[0]
            status = "private" if any(top["attrs"].get(k) is True for k in PRIVATE) else "found"
        elif live:
            status = "several"
        elif off(key):  # nothing was asked of it: "nothing on Instagram" would say something untrue
            status, why_not = "off", f"{name} is switched off on this computer"
        else:
            checks = CHECKS.get(key, set(ran))
            # an answer that says it couldn't look is no "nothing there" (the competitors' study: blocked apart from none)
            unread = lambda r: r["status"] == "failed" or BLOCKED.search(str(r.get("note") or "")) and not r.get("found")
            done = [r for s in checks for r in ran.get(s, []) if not unread(r)]
            failed = [r for s in checks for r in ran.get(s, []) if unread(r)]
            blocked = [r for r in failed if BLOCKED.search(str(r.get("note") or ""))]
            if done or hidden:
                status = "none"
                why_not = f"{hidden} namesake{'s' * (hidden != 1)} found; nothing else ties any of them to the subject" if hidden else None
            elif blocked:
                status = "blocked"  # the site refused or walled every read: not looked at, not "nothing there"
                why_not = f"{name} refused the read ({blocked[0]['source']}: {blocked[0]['note']})"  # never a lookup for her to do
            else:
                status = "not_checked"
                why_not = (f"{failed[0]['source']}: {failed[0]['note']}" if failed else
                           NOT_CHECKED.get(key, "no search reached it yet: add a username, or a name and city for the side door's web search"))
        out.append({"key": key, "name": name, "status": status, "why_not": why_not, "candidates": [_entry(c) for c in cs],
                    "hidden": hidden,  # "Other people with this name": each left-out namesake and the one reason why
                    "namesakes": [{"url": c["url"], "site": c["site"], "name": c["attrs"].get("fullname") or c["attrs"].get("name") or "",
                                   "why": _left_out(c)} for c in every if noise(c, key)][:NAMESAKES]})
    return out


# --- the set: which accounts are this one person, on independent channels -----------------------------------------------

STRONG = {"photo", "face", "link", "post", "email", "phone"}  # one of these, with a second channel, puts an account in the set
LISTINGS = {"search_engine", "site_search", "web", "variant", "crowd", "confirmed"}  # not a channel of evidence


def _channel(tag: str, text: str, w: float) -> tuple[str, bool] | None:
    """(channel, strong) for one of match.score's reasons; None when it isn't evidence about this account."""
    if tag in LISTINGS or w == 0 or "was guessed from the name" in text:
        return None
    if tag.startswith("detective_"):  # hunt/detective.py: the investigator's giveaways and rule-outs, each strong; a cross-link by its weight
        kind = tag.removeprefix("detective_")
        return ("link", w >= match.CORROBORATES) if kind == "cross_link" else ({"city": "city"}.get(kind, kind), True)
    if tag.startswith(("post_", "learned_")):  # evidence.py (a caption or comment) and casefacts.py (what her chosen account
        # taught): scored before, but never shown on the card or counted for the tier
        ch = {"birthday": "birthday", "age": "age", "relative": "circle", "family": "circle", "employer": "work", "town": "place",
              "city": "place", "name": "name", "nickname": "name", "handle": "link"}.get(tag.split("_", 1)[1])
        return (ch, abs(w) >= 3.0) if ch else None
    if tag == "breach":  # a breach lookup lists it beside their email or phone: a lead, never strong
        return "email", False
    if tag == "username":
        return ("link", True) if text.startswith("bio names") else ("handle", False)
    if tag in ("named_by", "link", "ai_link"):
        return "link", w >= match.CORROBORATES
    if tag == "email" and ("is registered to" in text or "a lead" in text):
        return "email", False  # a site's sign-up check: no profile to compare
    if tag == "face":  # a similar face (1.5) is a weak channel; the same face (4.0) or a different one (-3.0) strong
        return "face", abs(w) >= 3.0
    if tag in ("photo", "email", "phone"):
        return tag, True
    if tag == "identifier":
        return "email", True
    if tag == "post":  # footage's same post on two accounts
        return "post", True
    if tag == "moved":  # moved_ties: "moved to" a place the file never lists, a rule-out
        return "city", abs(w) >= 3.0
    if tag == "birthday":  # collect's insite.giveaway_ties: 3 bits or more when strong
        return "birthday", abs(w) >= 3.0
    if tag == "linkedin":
        return "work", abs(w) >= 3.0
    if tag in ("relative", "circle"):  # circle.tie: 3 bits or more only for a mutual follow or 2+ relatives among followers
        return "circle", abs(w) >= 3.0
    if tag == "employer":
        return "circle", False
    if tag.startswith("doc_"):  # her documents (ids): a conflict is a rule-out, an agreeing DOB, address or licence strong
        kind = tag.removesuffix("_conflict")
        return DOC_CHANNEL.get(kind, "name"), abs(w) >= 3.0 or tag.endswith("_conflict")
    if tag == "employer_locked":  # employer_tie: the locked employer named is strong; another employer or the role weak
        return "work", abs(w) >= 3.0
    if tag == "hometown":  # home_tie: where they may come from, its own weak channel (never "lives in")
        return "hometown", False
    if tag in ("style", "hours"):  # altlink: a lead, never strong (two people can write alike; many share a time zone)
        return tag, False
    if tag == "overlap":  # list_overlap: the same close people, or a mutual follow
        return "circle", abs(w) >= 3.0
    if tag == "second_account":  # second_accounts: an alt-shaped account in a chosen account's own lists
        return "link", abs(w) >= 3.0
    if tag == "bio":  # entity: a five-word phrase two accounts' bios share
        return "bio", abs(w) >= 3.0
    if tag == "site_name":  # sidedoor: a personal website whose address carries the name searched for
        return "name", False
    if tag in ("record_address", "record_employer", "record_town"):  # the ids session's locked record, repeated
        return {"record_address": "home", "record_employer": "work", "record_town": "place"}[tag], abs(w) >= 3.0
    if tag == "dob":  # the very date of birth (13 bits) is a hard definite, for or against; a birth year that fits is not
        return "age", abs(w) >= 8.0 or w < 0 and text.lower().startswith("date of birth")  # a different full DOB rules out
    if tag == "age":  # footage: looks decades older than the date of birth = strong against; about right = a weak for
        return "age", w < 0
    if tag == "name" and text.startswith("middle name"):
        return "name", True  # the investigator: a middle name that isn't theirs rules an account out
    if tag in ("place", "name"):
        return tag, False
    if "caption" in text:
        return "post", True
    return None


def _say(text: str) -> str:
    """A reason as the card says it: no weights, no notes about capping, a capital first letter."""
    text = re.sub(r"; capped[^;]*", "", text.split(" (the name searched for")[0])
    if m := re.match(r"(?:another account names it|a model reading both pages linked it|people around the subject [^:]*|birthday|linkedin): '(.*)'$", text):
        text = m[1]  # the clue's own words: "Their TikTok bio in 2023 names the Instagram account 'x'"
    for said, plain in FILE_WORDS:  # what she typed, in her words ("in the file"), not "the subject's"
        text = re.sub(said, plain, text)
    return text[:1].upper() + text[1:]


FILE_WORDS = ((r"the subject's known profile", "a profile in the file"), (r"the subject's employer", "the employer in the file"),
              (r"the subject's email", "the email in the file"), (r"the subject's username", "a username in the file"),
              (r"the subject's name", "the name in the file"), (r"the subject's place", "the place in the file"),
              (r"the subject's birth year", "the birth year in the file"), (r"the subject's '", "the file's '"),
              (r"a username the subject uses", "a username in the file"), (r"is one the subject uses", "is in the file"),
              (r"the subject's$", "the one in the file"), (r"\bthe subject's\b", "the file's"))


def ties(c: dict, anchors: dict[str, str]) -> list[dict]:
    """[{kind, for, strong, text, to, url}] for this account, from its own reasons and face result: specific to it.
    `anchors` maps an anchor's site name to its URL (her confirmed accounts), to say which one it was compared with."""
    out, seen = [], set()
    for r, tag in zip(c.get("reasons", []), c.get("tags", [])):
        w, _, text = r.partition(" ")
        try:
            w = float(w)
        except ValueError:
            continue
        ch = _channel(tag, text, w)
        if not ch or (key := (ch[0], w > 0, text)) in seen:
            continue
        seen.add(key)
        kind, strong = ch
        say = _say(text)
        if kind == "name" and "barely counts" in text:
            say = NAMESAKE
        to = next((u for site, u in anchors.items() if site and re.search(rf"\b(?:as|to|with) (?:the (?:possible |chosen )?)?{re.escape(site)}\b", text)), None)
        t = {"kind": kind, "for": w > 0, "strong": strong and (w > 0 or kind in ("photo", "face", "name", "birthday", "city", "age")),  # a wrong middle name rules out
             "text": say, "to": to, "url": _source(c, text), "label": _label(kind, w > 0, text, to, anchors), "line": say}
        t |= grade(w, t["strong"], kind)
        if kind == "circle" and "comment" in text.lower():
            t["where"] = "comment"
        out.append(t)
    f = c.get("face") or {}
    if f.get("match") == "no":
        out.append({"kind": "face", "for": False, "strong": True, "text": "A different face from their reference pictures",
                    "to": None, "url": c["url"]})
    return out


# The 2-4 words a tie shows at a glance (ui): what it describes, never a verdict. (kind, for) -> label
LABELS = {("photo", True): "Same profile photo", ("face", True): "Same face", ("face", False): "A different face",
          ("name", True): "Same name", ("name", False): "Another name", ("handle", True): "Same username",
          ("link", True): "Linked accounts", ("email", True): "Same email", ("email", False): "Unconfirmed email", ("phone", True): "Same phone number",
          ("post", True): "Same post on both", ("birthday", True): "Birthday matches", ("birthday", False): "Another birthday",
          ("work", True): "Same workplace", ("work", False): "Another workplace", ("circle", True): "Tied to people they know",
          ("bio", True): "Same bio phrase", ("home", True): "Same home address", ("place", True): "Same area",
          ("place", False): "Another area", ("city", False): "A town never lived in", ("age", True): "Age fits",
          ("age", False): "Age doesn't fit", ("username", True): "Same username family",
          ("age", True): "Age fits", ("home", False): "Another home address",
          ("style", True): "Writes alike", ("hours", True): "Posts at the same hours", ("hometown", True): "In their hometown"}


def _label(kind: str, pro: bool, text: str, to: str | None, anchors: dict) -> str:
    low = text.lower()
    site = next((s for s, u in anchors.items() if u == to), None) if to else None
    if kind == "photo" and site:
        return f"Same photo as {site}"
    if kind == "circle" and "friends or followers" in low:
        return "Relative in friends" if pro else "Not in their friends"
    if "possible second account" in low:
        return "Possible second account"
    if kind == "circle" and "follow each other" in low:
        return "Follow each other"
    if kind == "circle" and "of the same people" in low:
        return "Same close people"
    if kind == "circle" and "comment" in low:
        return "Comments on family's posts"
    if kind == "place" and "possible current area" in low:
        return "In their current area"
    if kind == "place" and "school" in low:
        return "Same school"
    if kind == "birthday" and "bio" in low:
        return "Birthday in bio"
    return LABELS.get((kind, pro)) or ("Fits" if pro else "Doesn't fit") + f": {kind}"


def _source(c: dict, text: str) -> str:
    """The exact page a tie came from when one of its clues is quoted in it (a post, a comment, a record), else the account."""
    low = text.lower()
    for k in c["attrs"].get("clues") or []:
        if isinstance(k, dict) and k.get("url") and (q := str(k.get("quote") or "").strip().lower()) and len(q) >= 8 and q[:60] in low:
            return k["url"]
    m = re.search(r"https?://\S+", text)
    return m[0].rstrip(".,;)'\"") if m else c["url"]


def grade(w: float, strong: bool, kind: str) -> dict:
    """Each fact's grade by a visible rule (Maltego's Admiralty grades, Skopenow's per-fact confidence): its weight in bits
    (how many times likelier it is for the subject than for a stranger, as a power of two) and what that makes it."""
    g = ("strong" if strong else "moderate" if abs(w) >= match.CORROBORATES else "weak") if w > 0 else \
        ("rules out" if strong else "against")
    times = 2 ** abs(w)
    odds = f"{times:,.0f} times" if times >= 10 else f"{times:.1f} times"
    rule = (f"{w:+.1f} bits: {odds} likelier " + ("for the subject than for someone else" if w > 0 else "for someone else than for the subject")
            + "; strong: 3 bits or more on its own, moderate: 2 or more, weak: under 2")
    return {"grade": g, "bits": round(w, 2), "rule": rule}


NAMESAKE = "Shows the name searched for, as every namesake does"  # a tie every namesake has: never a reason for "maybe"


RULE_OUTS = ("age", "birthday", "name", "city")


def tier(c: dict, ts: list[dict]) -> str:
    """set: her yes, or two independent channels for with a strong one and nothing strong against; maybe: something for
    it short of that; no: nothing for it, or her 'not them'."""
    if c.get("decision") == "not him":
        return "no"
    if c.get("decision") == "him":
        return "set"
    pro = {t["kind"] for t in ts if t["for"] and t["text"] != NAMESAKE}
    against = any(t["strong"] for t in ts if not t["for"])
    if any(t["strong"] and not t["for"] and t["kind"] in RULE_OUTS for t in ts):
        return "no"  # the investigator's rule-outs (another date of birth, birthday, middle name, a town never lived in) sink it
    if len(pro) >= 2 and any(t["strong"] for t in ts if t["for"]) and not against:
        return "set"
    # A personal-sized account: one strong
    # tie to what she confirmed (the same photo or face, a link, a mutual follow or close people) is enough; a big account
    # needs two kinds, as it is more often a namesake or a fan. Not name + town alone: in eval/ the look-alikes share both.
    # Once she confirms one, a small account or a record that is "clearly mine" goes in with no question: a strong
    # tie to what she confirmed (a link either way, the same photo or face, close people, an email or phone it shares),
    # or a handle of the same family as a confirmed handle plus one more fact that agrees; and nothing at all against it
    # (no other region, age, name or birthday, however weak)
    if (small(c) or is_record(c)) and not against and not any(not t["for"] and t["kind"] in CONFLICTS for t in ts):
        if any(t["for"] and t["strong"] and t["kind"] in TIE_KINDS + ("email", "phone") for t in ts):
            return "set"
        if any(t["for"] and t["kind"] == "handle" and VARIANT in t["text"] for t in ts) and pro - {"handle", "name"}:
            return "set"
    return "maybe" if pro else "no"


CONFLICTS = ("place", "city", "age", "name", "birthday")  # any of these against an account stops it going in unasked
VARIANT = "username of the same family as the chosen"  # entity's handle-family tie, straight to a chosen account (not via one)


SMALL = 1_000  # followers at or under which an account is personal-sized
TIE_KINDS = ("photo", "face", "link", "circle")  # ties to a confirmed account or person, not facts any namesake may share


def small(c: dict) -> bool:
    """A personal-sized account: its follower count is known and small, and it isn't verified."""
    a = c.get("attrs") or {}
    n = next((a[k] for k in ("followers_count", "followers", "follower_count") if isinstance(a.get(k), (int, float))), None)
    return n is not None and n <= SMALL and not a.get("verified") and not a.get("is_verified")


def in_person(c: dict) -> bool:
    """The person: likely or better, minus accounts marked 'not him' and records that only share the name, plus those
    marked 'him'."""
    return c.get("decision") == "him" or (c["probability"] >= LIKELY and c.get("decision") != "not him" and not c.get("same_name"))


def is_record(c: dict) -> bool:
    """Found only by public-record sources (property, business, licence, court…)."""
    by = set(c.get("found_by", []))
    return bool(by) and all(s in RECORDS or s.startswith("courts") for s in by)


def same_name(c: dict) -> bool:
    """A record that agrees with the file on the name alone: no birth date or age, town, relative or anything else for it,
    and not her pick."""
    return not c.get("decision") and is_record(c) and not any(t["for"] and t["kind"] != "name" for t in c.get("ties", [])) \
        and not any(t not in ("name", "crowd", "place") and _bits(r) > 0 for r, t in zip(c.get("reasons", []), c.get("tags", [])))


def _bits(reason: str) -> float:
    """The weight a reason line starts with ("+12.0 same name and …" → 12.0); 0 when it has none."""
    return float(m[0]) if (m := re.match(r"[+-]\d+(?:\.\d+)?", reason)) else 0.0


def record_km(c: dict) -> float | None:
    """How far the record's place is from theirs, from its place reason ("… (12 km; …)"); None when it names none."""
    for r, t in zip(c.get("reasons", []), c.get("tags", [])):
        if t == "place" and (m := re.search(r"\((\d[\d,.]*) km", r)):
            return float(m[1].replace(",", ""))
    return None


def avatar_url(attrs: dict) -> str | None:
    """The profile's own picture, unless its URL says it's the site's default one."""
    url = attrs.get("image") or attrs.get("avatar")
    if isinstance(url, str) and url.startswith("//"):  # a page's protocol-relative link, as Maigret sometimes parses it
        url = "https:" + url
    return url if isinstance(url, str) and url.startswith("http") and not DEFAULT_AVATAR.search(url) else None


async def avatars(case: Case, report: dict, emit, top: int = 40, most: int = 260):
    """Fetch and hash profile photos, so a reused photo can link accounts (hunt/entity.py): the best `top`, and every
    account that is locked or "possibly theirs" (a handle-only hit), up to `most` in all. Hits from the subject's own
    handle, email or URL go first: in a name-and-handle case the top by probability can be all namesakes."""
    have = {r["url"] for r in case.rows("select url from avatars")}
    cands = [c for c in report["candidates"] if c["decision"] != "not him"]
    ordered = sorted(cands, key=lambda c: c["seed"]["kind"] not in OWN)  # stable: by probability within each half
    # plus every main-platform profile a people search listed (Facebook's own lists 200 "Dorian Vell"s): its picture is
    # the one thing that can tie a namesake-ranked profile to an account already locked (his Facebook = his Instagram's photo)
    listed = [c for c in ordered[top:] if platform_of(c["url"]) != "other" and any(k.get("type") == "site_search"
              for k in c["attrs"].get("clues") or [] if isinstance(k, dict))]
    pick = ordered[:top] + [c for c in ordered[top:] if in_person(c) or c["probability"] >= 0.2] + listed
    todo = list(dict.fromkeys(u for c in pick if (u := avatar_url(c["attrs"])) and u not in have))[:most]
    if not todo:
        return
    emit({"type": "log", "message": f"fetching {len(todo)} profile photos"})
    sem = asyncio.Semaphore(8)
    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={"User-Agent": UA},
                                 proxy=os.environ.get("HUNT_PROXY")) as client:
        async def one(url):
            async with sem:
                try:
                    r = await client.get(url)
                    r.raise_for_status()
                    with Image.open(io.BytesIO(r.content)) as img:
                        case.add_avatar(url, r.content, photo.dhash(img))
                except (httpx.HTTPError, OSError):  # gone, blocked or not an image: no photo evidence
                    pass
        await asyncio.gather(*map(one, todo))


async def compare_faces(case: Case, report: dict, emit):
    """Compare each likely account's stored profile photo with what the subject looks like (face.subject_photos: her
    reference photos, then the confirmed accounts' profile photos), once per account. On unless turned off for the case:
    a match is a strong clue, no match is neutral. Under HEAVY: it loads two models."""
    if case.meta("face_basis") == "off":
        return
    try:
        from . import face
    except Exception as e:  # not installed here
        emit({"type": "log", "message": f"face comparison skipped: {e}"})
        return
    stored = {r["url"]: r for r in case.rows("select url, evidence from avatars")}
    try:
        if not face.subject_photos(case):  # no reference photo and no confirmed account with a picture yet
            emit({"type": "log", "message": "faces: nothing to compare with yet (no reference photo, and no chosen account's picture is saved)"})
            return
        done = {u for u, r in face.results(case).items() if not str(r.get("why", "")).startswith("no usable reference photo")}
        todo = [(c["url"], case.dir / a["evidence"]) for c in report["candidates"]
                if (in_person(c) or c["probability"] >= 0.2) and c.get("decision") != "not him" and c["url"] not in done
                and (a := stored.get(avatar_url(c["attrs"])))][:60]
        if not todo:
            emit({"type": "log", "message": f"faces: no possible account has a saved profile picture to compare ({len(stored)} pictures saved)"})
            return
        async with HEAVY:
            out = await threaded(face.verify_all, case, todo)
        emit({"type": "log", "message": f"compared faces on {len(out)} profile photo{'s' * (len(out) != 1)}"})
    except Exception as e:  # not installed, no model, an unreadable picture: the search goes on without faces
        emit({"type": "log", "message": f"face comparison skipped: {e}"})


COVERS_ACCOUNTS = 6  # undecided TikTok accounts whose newest post covers are fetched for the face check


async def tiktok_covers(case: Case, report: dict, emit) -> dict:
    """{account url: [(post url, file)]}: the newest post covers of the top undecided TikTok accounts (ai's collect.covers_of,
    logged out through the exits budget), so the face is checked across their posts, not only a profile picture that may
    be a logo or someone else (ai: his own profile picture found 0% of his posts). {} when collect can't load."""
    try:
        from .collect import covers_of
    except Exception as hid_e:  # noqa: BLE001
        hid("search.tiktok_covers", hid_e)
        return {}
    accs = [c["url"] for c in report["candidates"] if platform_of(c["url"]) == "tiktok" and c.get("decision") is None
            and c.get("tier") in ("set", "maybe")][:COVERS_ACCOUNTS]
    out = {}
    for url in accs:
        folder = case.dir / "covers" / hashlib.sha1(match.norm_url(url).encode()).hexdigest()[:12]
        folder.mkdir(parents=True, exist_ok=True)
        try:
            got = await covers_of(url, folder)
        except Exception as e:  # noqa: BLE001  a listing that failed: that account keeps its profile-picture check
            emit({"type": "log", "message": f"couldn't fetch TikTok covers ({type(e).__name__})"})
            continue
        if got:
            out[url] = [(post, path) for post, path in got]  # face.others: (post url, picture)
    if out:
        emit({"type": "log", "message": f"Checking the face across the newest posts of {len(out)} TikTok accounts"})
    return out


async def gallery_faces(case: Case, report: dict, emit, most: int = 30):
    """The subject's face, learned from their confirmed accounts' saved posts (footage's face.gallery), against the
    profile photos of the top other accounts (face.check): a 'yes' is a strong tie for, one clear different face a
    strong tie against, unclear nothing. Stored per account (meta face_ties) so every build reads them."""
    if case.meta("face_basis") == "off":
        return
    try:
        from . import face
        gal = await threaded(face.gallery, case)
    except Exception as e:  # models not installed here, or no saved posts
        emit({"type": "log", "message": f"face gallery skipped: {type(e).__name__}"})
        return
    if not gal.get("found"):
        emit({"type": "log", "message": "faces in their posts: no face learned yet from the chosen accounts' saved posts or pictures"})
        return
    done = json.loads(case.meta("face_ties") or "{}")
    stored = {r["url"]: r for r in case.rows("select url, evidence from avatars")}
    todo = [(c["url"], case.dir / a["evidence"]) for c in report["candidates"]
            if c.get("tier") in ("set", "maybe") and c.get("decision") != "him" and c["url"] not in done
            and (a := stored.get(avatar_url(c["attrs"])))][:most]
    if not todo:
        emit({"type": "log", "message": "faces in their posts: no set or maybe account has a saved profile picture"})
        return
    emit({"type": "log", "message": f"Comparing {len(todo)} profile pictures with the face in {gal.get('posts', 0)} of their own posts"})
    try:
        import inspect
        born = case.details().get("subject_dob")  # footage's age read rides on the same photo check
        kw = {"born": born} if born and "born" in inspect.signature(face.check).parameters else {}
        out = await asyncio.to_thread(face.check, gal, todo, **kw)
    except Exception as e:
        emit({"type": "log", "message": f"face check skipped: {type(e).__name__}"})
        return
    ages = json.loads(case.meta("age_ties") or "{}")
    for (url, _), r in zip(todo, out):
        done[url] = r.get("tie")  # None: unclear, no evidence
        if (age := (r.get("age") or {}).get("tie")):
            ages[url] = age
    case.db.execute("insert or replace into meta values ('age_ties', ?)", (json.dumps(ages),))
    if hasattr(face, "others"):  # footage's check of the other accounts' own posts: a "yes" there beats an unclear photo
        try:
            import inspect
            items = await tiktok_covers(case, report, emit) if "items" in inspect.signature(face.others).parameters else {}
            for acc, r in (await threaded(face.others, case, gal, **({"items": items} if items else {}))).items():
                key = next((c["url"] for c in report["candidates"] if match.norm_url(c["url"]) == match.norm_url(acc)), acc)
                if r.get("tie") and (done.get(key) is None or r["tie"].get("for")):
                    done[key] = r["tie"]
        except Exception as e:
            emit({"type": "log", "message": f"face check of their posts skipped: {type(e).__name__}"})
    case.db.execute("insert or replace into meta values ('face_ties', ?)", (json.dumps(done),))


LINKEDIN_FACES = 30  # Facebook, Instagram and TikTok pictures compared with a fitting LinkedIn photo, her town first


def linkedin_reference(report: dict) -> dict | None:
    """The LinkedIn profile whose photo may stand for the subject's face: it shows her name and a second tie
    (a place or an employer that agrees), never the name alone, and isn't "not him"."""
    for c in sorted([c for c in report["candidates"] if platform_of(c["url"]) == "linkedin" and c.get("decision") != "not him"],
                    key=_rank):
        tags = [t for r, t in zip(c.get("reasons", []), c.get("tags", [])) if r.startswith("+") and not r.startswith("+0.0")]
        if "name" in tags and {"place", "employer"} & set(tags) and avatar_url(c["attrs"]):
            return c
    return None


async def linkedin_faces(case: Case, report: dict, emit) -> int:
    """A fitting LinkedIn profile's photo against the Facebook, Instagram and TikTok candidates' pictures, through the ai
    session's face.match_reference (one known picture: "the same face" or "a similar face", never a rule-out). Each tie
    goes into meta face_ties, which every build reads. Returns how many were compared."""
    if case.meta("face_basis") == "off" or not (ref := linkedin_reference(report)):
        return 0
    try:
        from . import face
        if not hasattr(face, "match_reference"):
            return 0
    except Exception as hid_e:  # noqa: BLE001  the face models aren't installed here
        hid("search.linkedin_faces", hid_e)
        return 0
    stored = {r["url"]: r for r in case.rows("select url, evidence from avatars")}
    if not (pic := stored.get(avatar_url(ref["attrs"]))):
        return 0
    done = json.loads(case.meta("face_ties") or "{}")
    items = [(c["url"], case.dir / a["evidence"]) for c in sorted(report["candidates"], key=_rank)
             if platform_of(c["url"]) in ("facebook", "instagram", "tiktok") and c.get("decision") is None
             and c["url"] not in done and (a := stored.get(avatar_url(c["attrs"])))][:LINKEDIN_FACES]
    if not items:
        return 0
    place = next((r.split("'")[1] for r, t in zip(ref.get("reasons", []), ref.get("tags", [])) if t == "place" and "'" in r), "")
    whose = f"the LinkedIn photo of {ref['attrs'].get('fullname') or ref['attrs'].get('name') or 'the possible LinkedIn account'}" + \
        (f" in {place}" if place else "")
    emit({"type": "log", "message": f"Comparing {len(items)} profile pictures with {whose}"})
    try:
        ties = await asyncio.to_thread(face.match_reference, case, case.dir / pic["evidence"], whose, items)
    except Exception as e:  # noqa: BLE001
        emit({"type": "log", "message": f"LinkedIn face check skipped: {type(e).__name__}"})
        return 0
    done |= {u: t for u, t in ties.items() if t}
    case.db.execute("insert or replace into meta values ('face_ties', ?)", (json.dumps(done),))
    return len(items)


async def match_faces(case: Case, report: dict, emit) -> int:
    """The face the case knows (her chosen accounts' posts and pictures, any reference photo) against the open
    Facebook, Instagram and TikTok candidates' saved pictures, her town first, through the ai session's face.match
    ({url: tie or None}, children never compared). Ties go into meta face_ties, scored by their own weight on the next
    build. Run after each That's them. Returns how many were compared."""
    if case.meta("face_basis") == "off":
        return 0
    try:
        from . import face
        if not hasattr(face, "match"):
            return 0
    except Exception as hid_e:  # noqa: BLE001  the face models aren't installed here
        hid("search.match_faces", hid_e)
        return 0
    stored = {r["url"]: r for r in case.rows("select url, evidence from avatars")}
    items = [(c["url"], case.dir / a["evidence"]) for c in sorted(report["candidates"], key=_rank)
             if platform_of(c["url"]) in ("facebook", "instagram", "tiktok") and c.get("decision") is None
             and (a := stored.get(avatar_url(c["attrs"])))][:LINKEDIN_FACES]
    if not items:
        open_ = sum(platform_of(c["url"]) in ("facebook", "instagram", "tiktok") and c.get("decision") is None for c in report["candidates"])
        emit({"type": "log", "message": f"face match: none of the {open_} open Facebook, Instagram and TikTok accounts has a saved picture "
                                        f"({len(stored)} pictures saved in all)"})
        return 0
    try:
        ties = await asyncio.to_thread(face.match, case, items)
    except Exception as e:  # noqa: BLE001
        emit({"type": "log", "message": f"face match skipped: {type(e).__name__}"})
        return 0
    done = json.loads(case.meta("face_ties") or "{}") | {u: t for u, t in ties.items() if t}
    case.db.execute("insert or replace into meta values ('face_ties', ?)", (json.dumps(done),))
    return len(items)


async def same_posts(case: Case, emit) -> list[dict]:
    """The same picture or video posted on a chosen account and on another one (footage's similar.same_posts, over
    every account with saved posts): a strong tie for the other account, stored per account (meta post_ties) so every
    build reads it. Returns what it found, for the follow event: [{url, to, text, post}]."""
    try:
        from . import similar
        pairs = await threaded(similar.same_posts, case)
    except Exception as e:  # ffmpeg or the picture model missing here: the search goes on without it
        emit({"type": "log", "message": f"same-post check skipped: {type(e).__name__}"})
        return []
    him = {match.norm_url(u) for u, d in case.decisions().items() if u and d["decision"] == "him"}
    ties, found = {}, []  # made afresh every time: a post that is gone, or an account no longer chosen, leaves no tie behind
    for pair in pairs:
        for account, tie in pair["ties"].items():
            # only against an account she chose: two possible accounts sharing a post says nothing about whose they are
            if match.norm_url(tie["to"]) in him and match.norm_url(account) not in him:
                ties[match.norm_url(account)] = tie
                found.append({"url": account, "to": tie["to"], "text": tie["text"], "post": tie["url"]})
                emit({"type": "log", "message": f"Same {pair['what']} posted on both accounts: {account} and {tie['to']}"})
    case.db.execute("insert or replace into meta values ('post_ties', ?)", (json.dumps(ties),))
    return found


async def giveaways(case: Case, report: dict, emit) -> int:
    """the investigator's dead giveaways, read by the collect session (insite.giveaway_ties): birthday posts and wishes against the
    file's birth date, and a LinkedIn page's employers against the file's. Each tie becomes a clue on that account."""
    try:
        from . import insite
        if not hasattr(insite, "giveaway_ties"):
            return 0
        cands = [c for c in report["candidates"] if c.get("kind", "account") == "account" and c.get("tier") != "no"
                 and platform_of(c["url"]) in ("facebook", "instagram", "tiktok", "linkedin")]
        # insite reads the first 8 by `score`: in the platform order (her town first), not the order they arrived in, so
        # among 200 Facebook namesakes at one score the one living in her town gets its birthday posts read
        cands = [dict(c, score=1 - i / 10000) for i, c in enumerate(sorted(cands, key=_rank))]
        found = await insite.giveaway_ties(case, cands, emit)
    except Exception as e:  # never stops the search
        emit({"type": "log", "message": f"birthday and work checks skipped: {type(e).__name__}"})
        return 0
    by = {c["url"]: c for c in cands}
    n = 0
    for t in found or []:
        c = by.get(t.get("to"))
        if c and t.get("type") and t.get("url"):
            keep_finding(case, Finding("giveaway", Seed(c["seed"]["kind"], c["seed"]["value"]), c["site"], c["url"], {"clues": [
                {k: t[k] for k in ("type", "weight", "url", "quote") if k in t}]}))
            n += 1
    return n


async def search_found_emails(case: Case, emit):
    """Emails a page of theirs showed during this search (emails.stored, followup's contact emails): each becomes a seed
    taken from that account and is searched now, its front as a username on the big sites and the username checkers.
    A guessed address (possible: true) is never searched, never seeds a username and never ties an account: existence
    proves nothing for a common name. The one
    exception is a Gmail whose own Google account shows their name or picture (emailfind.TIE): searched as an email only,
    under that label, never its front."""
    from .emailfind import TIE
    have = {s.value.lower() for s in case.seeds()}
    fresh = [e for e in emails.stored(case) if e["value"].lower() not in have and e.get("from_url")]
    google = "its Google account"  # a guess Google's own account lookup tied (TIE, or a work domain's name on it)
    shown = {e["value"].lower(): e["from_url"] for e in fresh if not e.get("possible") and google not in e.get("why", "")}
    tied = {e["value"].lower(): e for e in fresh if (e.get("possible") and TIE in e.get("why", ""))
            or (not e.get("possible") and google in e.get("why", ""))}
    if shown:
        seeds = [Seed("email", e) for e in shown]
        case.add_seeds(seeds, shown)
        emit({"type": "log", "message": f"Searching {', '.join(shown)}: found on a page of theirs"})
        await fan_out(case, seeds, emit)
    if tied:
        seeds = [Seed("email", e) for e in tied]
        case.add_seeds(seeds, {a: e["from_url"] for a, e in tied.items()})
        for a, e in tied.items():
            label = next(w for w in e["why"].split(": ", 1)[-1].split("; ") if w.startswith(google))
            kind = "work email" if e.get("work") else "possible email" if e.get("possible") else "email"
            emit({"type": "log", "message": f"Searching {a}: {kind} ({label})"})
        await fan_out(case, seeds, emit, fronts=False)


async def old_handles(case: Case, report: dict, emit, most: int = 8):
    """For the main-platform accounts that are theirs: the Wayback Machine's older copies of the profile, the bios and
    handles it showed then (a finding on the same URL, so the account carries them), and every old handle fed back in
    as a seed taken from that account, then searched."""
    from .sources import wayback
    from .sources._api import client
    theirs = [c for c in report["candidates"] if in_person(c) and platform_of(c["url"]) != "other"][:most]
    have = {r["url"] for r in case.rows("select url from findings where source = 'wayback-profile'")}
    theirs = [c for c in theirs if c["url"] not in have]
    if not theirs:
        return
    new, sources = [], {}
    async with client() as cl:
        for c in theirs:
            try:
                old = await wayback.old_profile(cl, c["url"])
            except Exception as e:  # the archive is slow or refusing: that account only
                emit({"type": "log", "message": f"archive of {c['url']} not read: {type(e).__name__}"})
                continue
            if not old:
                continue
            from .seed import Finding, Seed as S
            case.add_finding(Finding("wayback-profile", S(c["seed"]["kind"], c["seed"]["value"]), c["site"], c["url"], old))
            for h in old.get("old_handles", []):
                if h.lower() not in {s.value.lower() for s in case.seeds()}:
                    new.append(Seed("username", h))
                    sources[h] = c["url"]
    if new:
        case.add_seeds(new, sources)  # taken from that account: never evidence for it (match.score)
        emit({"type": "log", "message": f"old handles from archived profiles: {', '.join(s.value for s in new)}"})
        await fan_out(case, new, emit)


async def sidedoor_captions(case: Case, report: dict, emit):
    """hunt/sidedoor.captions, once accounts are confirmed and their posts collected (posts are the collect session's)."""
    from . import sidedoor
    await sidedoor.captions(case, report, emit)


async def screenshot(case: Case, report: dict, emit):
    """Screenshot the person's accounts (never one marked 'not him'). Hold HEAVY around this."""
    todo = {c["url"]: c["finding_ids"][0] for c in report["candidates"]
            if in_person(c) and c["seed"]["kind"] != "email"  # email hits are site homepages
            and not any(e["kind"] == "screenshot" for e in c["evidence"])}
    if not todo:
        return
    emit({"type": "log", "message": f"capturing {len(todo)} likely matches"})
    try:
        shots = await screenshots(list(todo))
    except Exception as e:  # usually: Chromium not installed yet
        emit({"type": "log", "message": f"screenshots skipped: {str(e).splitlines()[0]} "
                                        "(fix: uv run playwright install chromium)"})
        return
    for url, shot in shots.items():
        if isinstance(shot, Exception):
            emit({"type": "log", "message": f"could not capture {url}: {str(shot).splitlines()[0]}"})
        else:
            case.add_capture(todo[url], *shot)
    case.audit("capture", {"attempted": len(todo), "saved": sum(not isinstance(s, Exception) for s in shots.values())})


def printer(stream):
    """emit() for the CLI: one readable line per event."""
    def emit(e):
        t = e["type"]
        if t == "source" and e["status"] != "running":
            line = f"{e['source']:>13}  {e['seed']}: {e['status']}; {e['note']}"
        elif t in ("log", "error"):
            line = e["message"]
        elif t == "stage" and e["stage"] != "done":
            line = f"[{e['stage']}]"
        else:
            return
        print(line, file=stream, flush=True)
    return emit



async def after_confirm(case: Case, url: str, emit) -> list:
    """She chose this account: record it, then second_pass(). Returns the new seeds searched (Seed)."""
    case.decide(url, "him")
    return await second_pass(case, url, emit)


async def second_pass(case: Case, url: str, emit, hers: bool = True) -> list:
    """What choosing an account sets off: it is read again as hers (even if the search already read it as a typed handle),
    so what it names now counts strongly; what it names is searched; photos are fetched and faces compared with her
    accounts' own posts. The checklist re-tiers on the next build. Returns the new seeds searched (Seed)."""
    from . import followup
    followed = [u for u in json.loads(case.meta("followed") or "[]") if match.norm_url(u) != match.norm_url(url)]
    case.db.execute("insert or replace into meta values ('followed', ?)", (json.dumps(followed),))
    emit({"type": "stage", "stage": "following"})
    if not hers:  # a follow-up the search started on its own: said as such, and she can still rule it out
        site = {"tiktok": "TikTok", "youtube": "YouTube", "github": "GitHub", "linkedin": "LinkedIn"}.get(platform_of(url), platform_of(url).title())
        emit({"type": "log", "message": f"Following up on the possible {site} account Hunt linked. You can still rule it out on Accounts."})
    was = {c["url"]: (c["probability"], c.get("tier")) for c in (await abuild(case))["candidates"]}
    out = await followup.run(case, await abuild(case), emit, lambda seeds: fan_out(case, seeds, emit))
    started = [f"read it again as hers and searched the {len(out['seeds'])} accounts and emails it names"]
    # Its own handle everywhere: an account found by name (or one she pasted) had never been searched by its handle
    # (live 12-05: confirming his TikTok started no new search at all)
    from .seed import _handle as handle_of
    if (own := handle_of(url)) and own.lower() not in {s.value.lower() for s in case.seeds()} and not own.isdigit():
        case.add_seeds([Seed("username", own)], {own: url})  # taken from it: it never vouches for itself
        emit({"type": "log", "message": f"Searching the username '{own}' on every site"})
        await _deadline(fan_out(case, [Seed("username", own)], emit), "searching its username everywhere", emit, FANOUT_S)
        out["seeds"] = [*out["seeds"], own]
        started.append(f"searched its username '{own}' on every site")
    taught = {"learned": [], "digging": []}
    with contextlib.suppress(Exception):  # what her chosen account teaches, used on the other possible accounts at once
        from . import casefacts
        taught = await threaded(casefacts.learn, case, url)
        await threaded(casefacts.apply, case)
    if em := await _deadline(find_emails(case, emit), "looking for their published emails", emit, 90):
        started.append(f"found {em} published email{'s' * (em > 1)} and searched {'them' if em > 1 else 'it'}")
    from . import photosearch  # the same picture elsewhere: Google Lens, Bing, TinEye, Yandex (only the photo's address is sent)
    if n := await _deadline(read_lists(case, url, emit), "reading its followers and following", emit, 120):
        started.append(f"read {n} of its followers and following")
    if k := second_accounts(case, (await abuild(case))["candidates"]):
        started.append(f"found {k} possible second account{'s' * (k > 1)} in its lists")
    if work := await _deadline(trade_search(case, emit), "searching Instagram with the work its page states", emit, 60):
        started.append(f"searched Instagram for the name with {', '.join(work)}")
    if fam := await _deadline(hometown_family(case, emit), "looking for family in their possible hometown", emit, 90):
        started.append(f"looked for family in the possible hometown: {fam} people named in obituaries there")
    if pl := await _deadline(photo_places(case, emit), "placing their pictures", emit, 120):
        started.append(f"placed {pl} things in their pictures (signs, landmarks, businesses)")
    if asked := await _deadline(area_search(case, emit), "searching Facebook where they are now", emit, 90):
        started.append(f"searched Facebook's people search with {', '.join(asked)}, where her chosen accounts put them")
    pic = await _deadline(photosearch.run(case, url, emit), "searching its profile photo", emit, 60) or {}
    if pic.get("searched"):
        started.append(f"searched its profile photo on {len(photosearch.ENGINES)} engines ({len(pic.get('candidates') or [])} profiles found)")
    await avatars(case, await abuild(case), emit)
    await _deadline(gallery_faces(case, await abuild(case), emit), "comparing faces with their posts", emit, 120)
    n = await _deadline(match_faces(case, await abuild(case), emit), "comparing her chosen face with the open accounts", emit, 120)
    if v := await _deadline(_vehicles(case, emit), "comparing the vehicles in her chosen account's posts", emit, 60):
        started.append(f"compared the vehicles in its posts with the other accounts ({v} ties)")
    if n:
        started.append(f"compared the face on her chosen accounts with {n} open profile pictures")
    shared = await _deadline(same_posts(case, emit), "looking for the same post on two accounts", emit, 120) or []
    await _deadline(giveaways(case, await abuild(case), emit), "reading birthdays and work", emit, 120)
    await _deadline(_vehicles(case, emit), "looking for the same vehicle on two accounts", emit, 90)  # it does nothing until
    # an account is hers, so her choice is when it can first work
    new = set(out["seeds"])
    report = await abuild(case)
    sets = sum(c.get("tier") == "set" for c in report["candidates"])
    emit({"type": "log", "message": f"{'After your choice' if hers else 'After following it up'}: {sets} account{'s' * (sets != 1)} in the set, "
                                    f"{len(out['accounts'])} named by it, {len(new)} new leads searched"})
    said = {s["url"]: s["text"] for s in shared}  # the same post on both accounts is the reason to give, when there is one
    moved = [{"url": c["url"], "site": c["site"], "platform": platform_of(c["url"]), "from": was[c["url"]][0], "to": c["probability"],
              "tier_from": was[c["url"]][1], "tier": c.get("tier"),
              "why": said.get(c["url"]) or next((t["text"] for t in c.get("ties", []) if t["for"]), "")}
             for c in report["candidates"] if c["url"] in was and c["url"] != url
             and (abs(c["probability"] - was[c["url"]][0]) >= 0.05 or c.get("tier") != was[c["url"]][1])]
    emit({"type": "follow", "auto": not hers, **taught, "started": started, "accounts": out["accounts"], "emails": sorted(set(out["emails"])), "seeds": sorted(new),
          "set": [c["url"] for c in report["candidates"] if c.get("tier") == "set"],
          "new": [c["url"] for c in report["candidates"] if c["url"] not in was],
          "same_posts": shared,  # [{url, to, text, post}]: the same picture or video on this account and one she chose
          "moved": sorted(moved, key=lambda m: (m["tier"] != "set", -abs(m["to"] - m["from"])))})
    return [s for s in case.seeds() if s.value in new]
