"""The Ask screen and the shell's nav .

POST /api/v2/ask/read turns the description into clues as she types. The patterns (profile.rules, seed.detect and the
few here) answer at once; with `deep`, once she pauses, the local model reads it too and profile.grounded keeps only
what the text really says. Nothing leaves this Mac and nothing is stored until she presses Investigate.
"""

import asyncio
import re
from datetime import date

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import lists
from .. import geo, pivot, profile, report, vlm
from ..app import _body
from ..case import Case, all_cases, residence
from ..seed import detect

MAX_TEXT = 2000
# A description isn't a self-description: the same reading, about someone else
PROMPT = profile.PROMPT.replace("Someone describes themselves below", "Someone describes a person they are looking for below") + (
    "\nCopy only what the text says. Never interpret it, and never say that an account or profile is theirs.\n\n")
PLATFORMS = {p.lower(): p for p in ("Instagram", "Facebook", "TikTok", "Twitter", "LinkedIn", "YouTube", "Reddit", "Strava", "Snapchat",
                                    "Threads", "Pinterest", "Tumblr", "Twitch", "GitHub", "Telegram", "Venmo", "Medium", "SoundCloud",
                                    "Flickr", "Goodreads", "Letterboxd", "Substack", "Bluesky", "Mastodon")}
PLATFORM = re.compile(r"\b(" + "|".join(PLATFORMS) + r")\b", re.I)
COUNTRIES = {"United Kingdom": "GB", "UK": "GB", "England": "GB", "Scotland": "GB", "Wales": "GB", "Canada": "CA", "France": "FR",
             "Germany": "DE", "Ireland": "IE", "Spain": "ES", "Italy": "IT", "Netherlands": "NL", "Belgium": "BE", "Sweden": "SE",
             "Norway": "NO", "Denmark": "DK", "Finland": "FI", "Poland": "PL", "Portugal": "PT", "Austria": "AT", "Greece": "GR",
             "Romania": "RO", "Hungary": "HU", "Czechia": "CZ", "Czech Republic": "CZ", "Bulgaria": "BG", "Croatia": "HR",
             "Slovakia": "SK", "Slovenia": "SI", "Estonia": "EE", "Latvia": "LV", "Lithuania": "LT", "Luxembourg": "LU",
             "Malta": "MT", "Cyprus": "CY", "Iceland": "IS", "Liechtenstein": "LI"}
COUNTRY = re.compile(r"\b(" + "|".join(sorted(COUNTRIES, key=len, reverse=True)) + r")\b")
EMAILS = re.compile(r"[\w.+-]+@[\w.-]+")
REST = r"[^\W\d_'’-][^\W\d_]*(?:['’-][^\W\d_]+)*"  # a word after its capital
WORD = r"[^\W\d_]+(?:['’-][^\W\d_]+)*"
NAME = re.compile(rf"\b[A-Z]{REST}(?:\s+[A-Z]\.?)?(?:\s+[A-Z]{REST}){{1,2}}\b")
NEAR = re.compile(rf"\b(?:in|from|near|around)\s+([A-Z]{REST}(?:\s+[A-Z]{REST}){{0,2}})")
TITLED = re.compile(rf"[A-Z]{REST}(?:\s+[A-Z]{REST}){{0,2}}")
WORK = re.compile(r"\bworks?\s+(?:at|for)\s+([A-Z][\w&'’. -]*?)(?=\s+(?:as|in|on|and)\b|[,.;]|$)")
# a handle she names: "username vellmedia", "goes by VellMedia", "IG: vellmedia", "twitter realvell"
SAID_HANDLE = re.compile(r"\b(?:user ?name|handle|screen ?name|goes by|aka|a\.k\.a\.?|ig|insta|yt|fb|snap|bsky|" + "|".join(PLATFORMS) +
                         r")\b(?:\s+(?:is|name|handle|user ?name|account|profile))?\s*[:=]?\s*@?([A-Za-z0-9_][A-Za-z0-9_.-]{2,29})", re.I)
NOT_HANDLE = set("and or is on in at the a an posts post account accounts page profile model user username handle link bio with but for "
                 "name too also only maybe probably not no none unknown private public".split())
DOB = re.compile(r"\b(?:dob|d\.o\.b\.?|date of birth|birthday|bday)\b[:\s]*([A-Za-z0-9 ,./-]{4,24})", re.I)
UNIT = re.compile(r"(?:suite|ste|apt|unit|room|box|lot|route|hwy|highway|floor|no\.?|#)\s*$", re.I)  # "Suite 40" isn't an age
BARE_AGE = re.compile(r"(?:[,;(]\s*|(?<=[A-Za-z])\s+)(\d{2})\s*(?=[,;)]|$)", re.M)  # a number on its own in the list: "Dorian Vell, 41, Mesa", "(41)"
NOT_NAME = {*PLATFORMS, *profile.US, *"""january february march april may june july august september october november december jan feb mar
apr jun jul aug sep sept oct nov dec monday tuesday wednesday thursday friday saturday sunday lives live lived born works worked
posts posted age aged email phone city street road the a an in on at from near my his her their and or who""".split()}
_reading = asyncio.Lock()  # one model reading at a time; a request that finds it busy gets the patterns' answer


def _town(words: str) -> bool:
    """Is this a place somewhere, by the offline GeoNames table?"""
    return (geo._key(words), "*") in geo._table()


def clues(text: str, found: dict) -> list[dict]:
    """[{k, v, seed, res?}]: `k` is the slot on the screen, `seed` what the search is given (None for a
    platform she named, which narrows nothing), `res` the subject_residence a place implies."""
    out, seen = [], set()

    def add(k, v, seed=None, **more):
        if (key := (k, str(v).lower())) not in seen and str(v).strip():
            seen.add(key)
            out.append({"k": k, "v": str(v), "seed": seed, **more})

    parts = [p.strip() for p in re.split(r"[,;\n]", text) if p.strip()]
    # "Sam Lee, Florida" opens with a name, not a town: the pattern's "town, state" only stands there if the table knows the town
    places = [p for p in found.get("places") or [] if not (p["city"] and parts and p["city"].lower() == parts[0].lower()
                                                            and not geo._local(f"{p['city']}, {p['region'][-2:]}".lower()))]
    if not any(p["city"] for p in places):  # "Mesa AZ", "lives in Tampa FL", "portland oregon": a town and its state with no comma
        for part in parts:
            words = part.split()
            typed = part if not part.islower() else " ".join(w.upper() if len(w) == 2 and w is words[-1] else w.title() for w in words)
            if (said := geo.bio_place(typed)) and "," in said and (place := profile._place(*said.rsplit(", ", 1), "US")):
                places = [place] + [p for p in places if p["region"] != place["region"]]
                break
    cities = {p["region"] for p in places if p["city"]}
    for p in places:
        if p["city"] or p["region"] not in cities:  # "Tucson, Arizona" is one place, not a town and a state
            st = p["region"].removeprefix("US-")
            v = f"{p['city']}, {st}" if p["city"] and st else p["city"] or p["named"].title()
            add("City", v, f"location:{v}", res=p["region"] if p["region"].startswith("US-") else residence(p["country"] or ""))
    taken = " ".join(c["v"].lower() for c in out)

    names = [*(found.get("names") or [])]
    if not names:
        pairs = [m for m in NAME.finditer(text) if not set(m[0].lower().split()) & NOT_NAME and m[0].lower() not in taken]
        # a pair that's also a town counts only if it opens the description and nothing better follows ("Jackson Hill, 40")
        names += [m[0] for m in [*[m for m in pairs if not _town(m[0])], *[m for m in pairs if not m.start()]][:1]]
    if not names and parts and re.fullmatch(rf"{WORD}(?:\s+{WORD}){{1,2}}", parts[0]) and not (set(parts[0].lower().split()) & NOT_NAME) \
            and parts[0].lower() not in taken and not _town(parts[0]):
        names.append(parts[0].title())  # "jordan ellis, portland": a name, as a friend would type it
    loose_age = 0
    if not names and all(c["k"] == "City" for c in out) and parts and (words := parts[0].split()) and len(words) >= 3 and "@" not in parts[0]:
        if re.fullmatch(r"\d{2}", words[-1]) and 14 <= int(words[-1]) <= 99:  # "dorian vell tampa fl 35": no commas, as typed in a hurry
            loose_age, words = int(words.pop()), words
        for n in (3, 2, 1):
            tail = words[-n:]
            typed = " ".join(w.upper() if len(w) == 2 and w is tail[-1] else w.title() for w in tail)
            if len(words) - n >= 2 and (said := geo.bio_place(typed)) and (place := profile._place(*(said.rsplit(", ", 1) if "," in said else ("", said)), "US")):
                st = place["region"].removeprefix("US-")
                v = f"{place['city']}, {st}" if place["city"] else place["named"].title()
                out[:] = [c for c in out if c["k"] != "City"]  # a state the patterns saw on its own, now with its town
                seen.difference_update({k for k in seen if k[0] == "City"})
                add("City", v, f"location:{v}", res=place["region"])
                words = words[:-n]
                break
        if 2 <= len(words) <= 3 and all(re.fullmatch(WORD, w) for w in words) and not set(w.lower() for w in words) & NOT_NAME:
            names.append(" ".join(words).title())
    for n in names:
        add("Name", n, f"name:{n}")
    who = " ".join(names).lower()

    for m in COUNTRY.finditer(text):
        add("City", m[1], f"location:{m[1]}", res=COUNTRIES[m[1]])
    for m in NEAR.finditer(text):
        if m[1].lower() not in taken and not set(m[1].lower().split()) & NOT_NAME and m[1].lower() not in who and _town(m[1]):
            add("City", m[1], f"location:{m[1]}")
    for part in parts[1:]:  # "Jordan Ellis, Portland"
        if TITLED.fullmatch(part) and part.lower() not in taken and part.lower() not in who \
                and not set(part.lower().split()) & NOT_NAME and part not in COUNTRIES and _town(part):
            add("City", part, f"location:{part}")

    said_dob = next((d for m in DOB.finditer(text) for n in range(4, 0, -1) if (d := profile._dob(" ".join(m[1].split()[:n]).strip(" .,")))), "")
    if born := found.get("birth_date") or said_dob:
        add("Born", born, f"dob:{born}")
    elif found.get("birth_year"):  # a year alone is an age to the matcher: a bare year in `dob` would read as a wrong date
        add("Born", found["birth_year"], f"age:{date.today().year - found['birth_year']}")
    elif age := found.get("age") or loose_age or next((int(m[1]) for m in BARE_AGE.finditer(text) if 14 <= int(m[1]) <= 99 and not UNIT.search(text[:m.start(1)])), 0):
        add("Born", f"Age {age}", f"age:{age}")

    for u in found.get("usernames") or []:
        add("Online", f"@{u}", f"username:{u}")
    for m in SAID_HANDLE.finditer(EMAILS.sub(" ", text)):
        if m[1].lower() not in NOT_HANDLE and m[1].lower() not in PLATFORMS and m[1].lower() not in who.split():
            add("Online", f"@{m[1].rstrip('.-')}", f"username:{m[1].rstrip('.-')}")
    if len(parts) == 1 and not out and re.fullmatch(r"@?[A-Za-z0-9_][A-Za-z0-9_.-]{2,29}", parts[0]) \
            and not re.fullmatch(r"[A-Z][a-z]+", parts[0]) and not _town(parts[0]):  # not "Tampa" or "John"
        add("Online", f"@{parts[0].lstrip('@')}", f"username:{parts[0].lstrip('@')}")  # one word and nothing else: a handle
    for part in parts:
        if " " not in part and re.search(r"[_\d]", part) and re.search(r"[^\W\d_]", part) and "@" not in part and "." not in part \
                and not re.fullmatch(r"\d+[A-Za-z]{0,3}", part):  # not "30s", "41yo", "5ft"
            for s in detect(part):  # a bare handle
                if s.kind == "username":
                    add("Online", f"@{s.value}", f"username:{s.value}")
    for w in found.get("websites") or []:
        add("Online", w, w if w.startswith("http") else f"https://{w}")
    for m in PLATFORM.finditer(text):
        add("Online", PLATFORMS[m[1].lower()])
    for e in found.get("emails") or []:
        add("Email", e, f"email:{e}")
        if h := pivot.email_handle(e):  # people reuse it as a username: shown as its own chip, hers to remove
            add("Online", f"@{h}", f"username:{h}")
    for ph in found.get("phones") or []:
        add("Phone", ph, f"phone:{ph}")
    for e in found.get("employers") or [m[1].strip() for m in WORK.finditer(text)]:
        add("Work", e, f"employer:{e}")

    return out


async def read(req: Request):
    """{text, deep?} → {clues, read_by, model}: `model` false once the local model can't be reached."""
    b = await _body(req)
    text = str(b.get("text") or "")[:MAX_TEXT]
    found, read_by, model = profile.rules(text), "rules", True
    if b.get("deep") and text.strip() and not _reading.locked():
        async with _reading:
            try:
                raw, used = await vlm.chat({"model": vlm.MODEL, "stream": False, "format": profile.SCHEMA, "keep_alive": "2m",
                                            "options": {"temperature": 0}, "messages": [{"role": "user", "content": PROMPT + text}]})
                if raw:  # her model computer when HUNT_CHAT_HOST is set, this Mac's otherwise
                    found, read_by = profile.merge(found, profile.grounded(raw, text)), f"rules and {used}"
            except vlm.VLMUnavailable:
                model = False  # the patterns' answer stands
    return JSONResponse({"clues": clues(text, found), "read_by": read_by, "model": model})


async def shell(req: Request):
    """What the nav shows on every screen: the investigator's initials from the report settings ("" when none is set), and
    how many are saved in the Vault."""
    words = str(report.settings().get("investigator") or "").split()
    vault = await asyncio.to_thread(lambda: sum(len(lists._saved(Case.open(s))) for s in all_cases()))
    return JSONResponse({"initials": "".join(w[0] for w in words[:2]).upper(), "vault": vault})


ROUTES = [Route("/api/v2/shell", shell), Route("/api/v2/ask/read", read, methods=["POST"])]
