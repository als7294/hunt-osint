"""Every source is a module with NAME, KINDS (seed kinds it searches) and
`async def search(seed) -> (findings, checked, note)`.

`checked` counts sites that gave a definite yes/no answer (it feeds username
rarity); `note` is a one-line methodology summary. Network calls honour the
`HUNT_PROXY` environment variable (unset = direct). `_api` and `_socrata` are
shared plumbing, not sources.

For `health()`, a source may also set HEALTH (a URL, or a list of them, that answers a
HEAD cheaply), HEALTH_NOTE (why there is nothing to probe), KEY (the env var holding its
key or setting), KEY_REQUIRED, KEY_URL (where to get a free key), KEY_FREE (what it unlocks),
and `headers()` (headers its requests need, e.g. EDGAR's
User-Agent).
"""

import asyncio
import os

from . import (activity, bluesky, businesses, courtlistener, courts, courts_az, courts_ct, courts_fl, courts_ga, courts_mi, courts_oh,
               courts_ok, courts_pa, courts_tx, courts_wi, edgar, facebook, fec, fmcsa, github, gravatar, holehe,
               keybase, licences, maigret, mastodon, npi, openpgp, phone, social_analyzer, stackexchange, user_scanner, voter,
               wayback, wmn)
from . import athlinks, crossfit, ultrasignup, usapl, utr  # published results, read logged out (_results)
from ._api import client, probe

SOURCES = [maigret, wmn, social_analyzer, user_scanner, holehe, phone, facebook,
           github, keybase, bluesky, mastodon, stackexchange, wayback,  # username / name → profiles
           gravatar, openpgp,  # email → verified name and accounts
           fec, edgar, npi, courtlistener, courts,  # name → public records (courts.search_links: portals opened by hand)
           licences, businesses, fmcsa,  # name → work and driving records
           activity,  # name → published competition results (a local copy of OpenPowerlifting; activity.search_links for the rest)
           athlinks, ultrasignup, usapl, crossfit, utr,  # name → race finishes, ultras, USAPL meets, CrossFit ranks, UTR ratings
           voter,  # name → registered voters, from a state's own files indexed on this Mac (FL, NC, OH)
           # court portals read logged out: public, no login, no CAPTCHA
           courts_fl, courts_pa, courts_ct, courts_ok, courts_tx, courts_mi, courts_ga, courts_oh, courts_az, courts_wi]

# Family-tree sources: name → wedding registries, read logged out, with the family each lists. Their relatives reach the
# tree only once the record matches the subject by name plus place or date.
from . import knot  # noqa: E402

SOURCES += [knot]  # name → The Knot wedding registries

# Public profiles read logged out (_page.py: one retry on a refusal, then that page is skipped): username → the
# profile's own fields and, where public, its latest posts. One block, so other sources' registrations don't collide.
from . import (aboutme, deviantart, flickr, goodreads, kick, letterboxd, medium, pinterest,  # noqa: E402
               majors, snapchat, soundcloud, substack, telegram, threads, twitch, untappd)
SOURCES += [majors,  # username → a public profile on Instagram, Threads, Facebook (one logged-out look each)
            snapchat, threads, telegram, pinterest,  # threads: free
            medium, substack, aboutme, twitch, kick, soundcloud,
            flickr, deviantart, letterboxd, untappd, goodreads]

# Per-state records work : one block, so merges stay simple
from . import boards, discipline, opencorporates, parcels, registries, ucc  # noqa: E402
SOURCES += [parcels,  # name → property owned (assessors' rolls; Florida's statewide roll indexed on this Mac)
            ucc,  # name → UCC financing statements and liens naming the person (debtor or secured party)
            discipline,  # name → board actions and federal health-program exclusions (the OIG list indexed on this Mac)
            registries,  # name → state business registries read as public pages, logged out (robots.txt-only by-hand ones)
            boards,  # name → state licensing boards' lookups read as public pages, logged out
            opencorporates]  # name → company officers in every state (optional: the investigator's own key)

# The free, logged-out records genealogy sites are built on (_page.py). FamilySearch and Ancestry need sign-in. Strict matches only: a full name plus a place or date the case knows. One block.
from . import census1950, directories, vitals  # noqa: E402
SOURCES += [census1950,  # name → the subject's line in NARA's 1950 Census index, linked to the page
            directories,  # name → their listing in their town's city directories, year by year (Internet Archive)
            vitals]  # name → state death indexes that are free and logged out (Utah)

from . import google_account, x_signedin  # noqa: E402
SOURCES += [google_account,  # email → the Google account behind it (GHunt), once a Google sign-in is in Settings
            x_signedin]  # username → the X profile, read with the X sign-ins in Settings (twscrape)


# The side door (hunt/sidedoor.py): name + town -> the main platforms' profiles through search engines and their own
# web search (free). One block.
from .. import sidedoor  # noqa: E402
from . import facebook_free  # noqa: E402  username → facebook.com/<username>, free and logged out (hunt/fbfree.py)
SOURCES += [sidedoor, facebook_free]

# Breach lookups (hunt/sources/_breach.py): email, username or phone → the breaches, infostealer logs and .onion pages
# that list it. Leads to confirm, never proof; passwords and hashes are dropped at the parser. One block.
from . import ahmia, hudsonrock, leakcheck, xposedornot  # noqa: E402
SOURCES += [leakcheck, xposedornot, hudsonrock, ahmia]
# The collect session's signed-in people search (hunt/insite.py), loaded on first use: importing it here would loop
# (insite → browser → posts → public → keys → sources).
import types  # noqa: E402


async def _signedin(seed, narrowing=()):
    from .. import insite
    return await insite.search(seed, narrowing)
_shim = types.ModuleType("signedin")  # a module-shaped stand-in, like every other source
_shim.__dict__.update(NAME="signedin", KINDS={"name"}, NARROWS=("location", "address"), DEADLINE=90, search=_signedin,
                      HEALTH_NOTE="the platforms' own people search, through the accounts signed in to Hunt's browser")
SOURCES += [_shim]


def _plugged() -> list:
    """New source files that set PLUG = True join the search without an edit here (the research session's integrations,
    the project notes §8). A file that fails to import is left out with a log line, never a broken search."""
    import importlib
    import logging
    import pkgutil
    have, out = {getattr(s, "NAME", None) for s in SOURCES}, []
    for m in pkgutil.iter_modules(__path__):
        if m.name.startswith("_") or m.name in {s.__name__.rsplit(".", 1)[-1] for s in SOURCES if hasattr(s, "__name__")}:
            continue
        try:
            text = open(os.path.join(__path__[0], m.name + ".py"), encoding="utf-8").read()
            if "\nPLUG = True" not in text:  # read first: importing every file would load plumbing and heavy libraries
                continue
            mod = importlib.import_module(f"{__name__}.{m.name}")
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).warning("source %s left out: %s", m.name, e)
            continue
        if mod.NAME not in have:
            out.append(mod)
    return out


SOURCES += _plugged()


def _key_status(src, is_set: bool) -> str:
    if not getattr(src, "KEY", None):
        return "none needed"
    if is_set:
        return "set"
    if getattr(src, "KEY_REQUIRED", False):
        return "not set (required)"
    return "not set (free key available)" if getattr(src, "KEY_URL", None) else "not set (optional)"


async def health(timeout: float = 8) -> list[dict]:  # the CDX server can take 5 s
    """Per source, in registry order: can Hunt reach it right now (one HEAD per URL, through
    HUNT_PROXY), and is its key set? `ready` = reachable (or nothing to reach) and no missing key."""
    gate = asyncio.Semaphore(64)  # 130+ probes at once overflow a listen queue (macOS caps it at 128): proxies refuse the rest

    async def probe_one(c, u):
        async with gate:
            return await probe(c, u)

    async def one(src):
        key = getattr(src, "KEY", None)
        need = getattr(src, "KEY_REQUIRED", False)
        is_set = bool(key and os.environ.get(key))
        row = {"source": src.NAME, "kinds": sorted(src.KINDS), "key": key, "key_set": is_set, "key_required": need,
               "key_status": _key_status(src, is_set), "key_url": getattr(src, "KEY_URL", None),
               "key_free": getattr(src, "KEY_FREE", None)}
        urls = getattr(src, "HEALTH", None)
        if not urls:
            reach = {"reachable": None, "detail": getattr(src, "HEALTH_NOTE", "nothing to probe"), "checks": []}
        else:
            async with client(timeout=timeout, **getattr(src, "headers", dict)()) as c:
                checks = await asyncio.gather(*(probe_one(c, u) for u in ([urls] if isinstance(urls, str) else urls)))
            bad = [p for p in checks if not p["ok"]]
            reach = {"reachable": not bad, "checks": checks,
                     "detail": "ok" if not bad else "; ".join(f"{p['url']}: {p['detail']}" for p in bad)}
        return row | reach | {"ready": reach["reachable"] is not False and (row["key_set"] or not need)}

    return list(await asyncio.gather(*map(one, SOURCES)))
