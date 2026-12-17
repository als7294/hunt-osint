"""People-search sites, under the hood: the Hunt browser opens the prefilled
search links itself, one tab per site, and reads what each page shows; a site that puts up a bot check is never solved
or dodged, and never handed to her either: it is skipped and noted quietly in the case's
people_search meta (walled). She can still paste a page back.
What a page gives: the people listed with their age, towns, phones, emails and usernames. Only a listing whose name fits and whose age fits the date of birth (a year either way)
becomes leads; those are leads to check, not facts (these sites are not consumer reports).

    links(case)              [{site, url}] for the subject's name and town
    parse(text, case)        [{name, age, places, phones, emails, usernames, age_fits}] for the people the page lists
    take(case, site, text)   parse(), then the fitting listings' details as new seeds (source: that site's search link)
    run(case, emit, wait)    every site in the Hunt browser at once; the seeds read within `wait` seconds are returned,
                             a slow site searches its own seeds when it finishes; a walled site is skipped
"""

import asyncio

import html as _html
import json
import re
from datetime import date
from urllib.parse import quote, quote_plus

SITES = {
    "TruePeopleSearch": "https://www.truepeoplesearch.com/results?name={name_q}&citystatezip={town_q}",
    "FastPeopleSearch": "https://www.fastpeoplesearch.com/name/{first}-{last}_{city}-{st}",
    "ThatsThem": "https://thatsthem.com/name/{First}-{Last}/{City}-{ST}",
    "IDCrawl": "https://www.idcrawl.com/{first}-{last}",
    "ZabaSearch": "https://www.zabasearch.com/people/{first}+{last}/{state}/",  # statewide; its listings are schema.org records
}
AGE = re.compile(r"\b(?:Age:?\s*(\d{2,3})|(\d{2,3})\s*(?:years old|yrs?\b))", re.I)
PLACE = re.compile(r"\b((?:[A-Z][a-z.'-]+ ?){1,3}),\s*([A-Z]{2})\b")  # "Hialeah, FL", "Port St. Lucie, FL": capitalised words only
PHONE = re.compile(r"(?<!\d)\(?(\d{3})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})(?!\d)")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
USER = re.compile(r"(?:(?<![\w.])@|\b(?:username|user name|handle)s?:?\s+)([A-Za-z0-9_][A-Za-z0-9_.]{2,29})", re.I)
KEY = "people_search"
FIT = 1  # years: a site's age is this year minus the birth year, or a year stale
NEAR = 3  # years: a listing this close is kept as a lead to confirm (a stale listing, a typo'd birth year), never dropped
CHECK = re.compile(r"just a moment|checking your browser|verif(?:y|ying) (?:that )?you are (?:a )?human|security verification|"
                   r"captcha|are you a robot|access denied|you(?:'ve| have) been blocked|unusual traffic", re.I)
SHELL = 1000  # characters: a real results page has several thousand; less is a block or check page (TruePeopleSearch, PC)
WALL_S = 20  # seconds a check or empty shell gets to clear by itself before the site is skipped
_late: set = set()  # background reads of slow sites (kept so they aren't collected)


def _subject(case) -> tuple[str, str, str | None]:
    seeds = case.seeds()
    name = next((s.value for s in seeds if s.kind == "name"), "")
    town = next((s.value for s in seeds if s.kind == "location"), "")
    dob = case.details().get("subject_dob") or next((s.value for s in seeds if s.kind == "dob"), None)
    return name, town, dob


def _state_name(st: str) -> str:
    from .recordsmap import _STATE_NAME
    return next((n for n, c in _STATE_NAME.items() if c == st), st.lower())


def links(case) -> list[dict]:
    """The prefilled searches for her browser: name, and the town when the file has one."""
    name, town, _ = _subject(case)
    w = name.split()
    if len(w) < 2:
        return []
    first, last = w[0], w[-1]
    m = re.match(r"\s*([^,]+?)\s*,\s*([A-Za-z]{2})\b", town or "")
    city, st = (m[1], m[2].upper()) if m else ("", "")
    out = []
    for site, tpl in SITES.items():
        if "{city}" in tpl.lower() and not city:
            tpl = re.split(r"[_/]\{city\}|[_/]\{City\}|/\{st\}|/\{state\}", tpl)[0]
        out.append({"site": site, "url": tpl.format(name_q=quote_plus(name), town_q=quote_plus(f"{city}, {st}" if city else ""),
                                                    first=first.lower(), last=last.lower(), First=quote(first.title()),
                                                    Last=quote(last.title()), city=city.lower().replace(" ", "-"), st=st.lower(),
                                                    City=quote(city.title().replace(" ", "-")), ST=st,
                                                    state=_state_name(st).replace(" ", "-"))})
    return out


def _text(page: str) -> str:
    """A pasted page or a saved HTML file as plain lines."""
    if "<" in page and ">" in page:
        page = re.sub(r"(?is)<(script|style).*?</\1>", " ", page)
        page = re.sub(r"(?i)<br\s*/?>|</(?:p|div|li|tr|h\d|section|article)>", "\n", page)
        page = _html.unescape(re.sub(r"<[^>]+>", " ", page))
    return "\n".join(x.strip() for x in page.splitlines() if x.strip())


def _age_now(dob: str | None) -> int | None:
    try:
        b = date.fromisoformat(str(dob)[:10])
    except (TypeError, ValueError):
        return None
    t = date.today()
    return t.year - b.year - ((t.month, t.day) < (b.month, b.day))


def parse(page: str, case) -> list[dict]:
    """The people a results or profile page lists: a block starts at a line with the subject's last name, and runs to the
    next one. Each block's age, "Town, ST" places, phones, emails and usernames; age_fits is True/False against the date
    of birth (a year either way), None when the page shows no age."""
    from . import detective
    name, _, dob = _subject(case)
    s = detective.case_subject(case)
    last = (name.split() or [""])[-1].lower()
    want = _age_now(dob)
    blocks, cur = [], None
    for line in _text(page).splitlines():
        words = re.findall(r"[A-Za-z]+", line)
        lead = " ".join(words[:4]).lower()
        if last and last in lead.split() and len(words) <= 8 and detective.name_fits(s, [x.lower() for x in words[:4]]):
            cur = {"name": " ".join(words[:4]).title(), "lines": []}
            blocks.append(cur)
        if cur is not None:
            cur["lines"].append(line)
    out = []
    for b in blocks:
        text = "\n".join(b["lines"])
        ages = [int(a or c) for a, c in AGE.findall(text)]
        age = ages[0] if ages else None
        emails = sorted({e.lower() for e in EMAIL.findall(text)})
        off = None if age is None or want is None else abs(age - want)
        out.append({"name": b["name"], "age": age, "age_off": off,
                    "age_fits": None if off is None else off <= FIT,
                    "places": list(dict.fromkeys(f"{c.strip()}, {st}" for c, st in PLACE.findall(text))),
                    "phones": list(dict.fromkeys(f"({a}) {b_}-{c}" for a, b_, c in PHONE.findall(text))),
                    "emails": emails,
                    "usernames": list(dict.fromkeys(u for u in USER.findall(text)
                                                    if not any(u.lower() in e for e in emails)))})
    return sorted(out, key=lambda p: 99 if p["age_off"] is None else p["age_off"])  # nearest age first


def _keep(html: str, url: str) -> None:
    """hunt/extract's typed facts from the page (relatives, addresses, dates, each with its quote) for the case board;
    a no-op where extract isn't merged yet, and never raises."""
    try:
        from .extract import keep
        keep(html, url=url)
    except Exception:  # noqa: BLE001
        pass


def take(case, site: str, page: str) -> dict:
    """Read a page: the listings whose age fits the date of birth (FIT years either way) give their details as seeds; one
    within NEAR years gives them as leads to confirm (source marked detective.LEAD, counted weakly); further off, or with
    no age shown while the file has a date of birth, nothing. Every listing is counted. The people-search route is marked
    done. {listings, fitting, near, no_age, seeds: [{kind, value, lead}]}"""
    from . import detective
    from .seed import Seed
    found = parse(page, case)
    _, _, dob = _subject(case)
    keep = [p for p in found if p["age_fits"] or (p["age_fits"] is None and not dob)]
    near = [p for p in found if p["age_off"] is not None and FIT < p["age_off"] <= NEAR]
    src = next((x["url"] for x in links(case) if x["site"] == site), site)
    _keep(page, src)
    have = {x.value.lower() for x in case.seeds()}
    new, srcs = [], {}
    for p in keep + near:  # nearest first: a value both give keeps the closer listing's source
        for kind, vals in (("location", p["places"]), ("phone", p["phones"]), ("email", p["emails"]), ("username", p["usernames"])):
            for v in vals:
                if v.lower() not in have:
                    have.add(v.lower())
                    new.append(Seed(kind, v))
                    srcs[v.lower()] = src if p in keep else detective.LEAD + src
    if new:
        case.add_seeds(new, srcs)  # from that page: never evidence for it; a near listing's are leads
    detective._mark(case, ["route:people_search"])
    counts = {"listings": len(found), "fitting": len(keep), "near": len(near),
              "no_age": sum(p["age"] is None for p in found)}
    held = json.loads(case.meta(KEY) or "[]") + [{"site": site, **counts}]
    case.db.execute("insert or replace into meta values (?, ?)", (KEY, json.dumps(held)))
    case.audit("people-search page read", {"site": site, **counts, "seeds": len(new)})
    case.db.commit()
    return {**counts, "seeds": [{"kind": x.kind, "value": x.value, "lead": srcs[x.value.lower()].startswith(detective.LEAD)}
                                for x in new]}


async def _read(case, site: str, url: str, emit) -> dict:
    """One site in its own Hunt browser tab: take() of its page, with the page's HTML (html) for the address route; a
    bot check or a near-empty shell is skipped quietly ({"walled": True}, noted in the people_search meta)."""
    from . import browser

    async def go():
        t = await browser.tab(site, url)
        await t.page.wait_for_timeout(2500)  # results fill in after the first paint
        text = await t.page.inner_text("body", timeout=10_000)
        end = asyncio.get_running_loop().time() + WALL_S
        while CHECK.search(text[:5000]) or len(text) < SHELL:  # a check, or a near-empty shell where one is loading
            if asyncio.get_running_loop().time() > end:
                return {"site": site, "walled": True, "why": "check" if CHECK.search(text[:5000]) else f"short ({len(text)})"}
            await t.page.wait_for_timeout(2000)  # never touches the page: a slow shell fills in, a JS check may pass itself
            text = await t.page.inner_text("body", timeout=10_000)
        return {"site": site, "html": await t.page.content()}
    try:
        got = await browser.call(go)
    except Exception as e:  # noqa: BLE001  a site that failed to load: the others go on
        emit({"type": "log", "message": f"{site}: did not load ({type(e).__name__})"})
        return {"site": site, "error": type(e).__name__}
    if "html" not in got:
        held = json.loads(case.meta(KEY) or "[]") + [{"site": site, "walled": True}]
        case.db.execute("insert or replace into meta values (?, ?)", (KEY, json.dumps(held)))
        case.db.commit()
        return got
    took = take(case, site, got["html"])
    emit({"type": "source", "source": site, "count": took["fitting"],
          "message": f"{site}: {took['listings']} listed, {took['fitting']} fit the date of birth"})
    return {**got, **took}


async def run(case, emit, wait: float = 45) -> list:
    """Every site at once in the Hunt browser. Returns the Seeds read within `wait` s; a site still walled then keeps
    loading in the background, and when it finishes its seeds are searched and the detective thinks again."""
    from .seed import Seed
    tasks = [asyncio.ensure_future(_read(case, x["site"], x["url"], emit)) for x in links(case)]
    if not tasks:
        return []
    done, pending = await asyncio.wait(tasks, timeout=wait)
    for t in pending:  # slow sites: searched on their own when read
        async def later(t=t):
            got = await t
            if got.get("seeds"):
                from . import detective, search
                await search.fan_out(case, [Seed(x["kind"], x["value"]) for x in got["seeds"]], emit)
                await detective.think(case, emit, f"after {got['site']}")
        _late.add(task := asyncio.ensure_future(later()))
        task.add_done_callback(_late.discard)
    return [Seed(x["kind"], x["value"]) for t in done for x in (t.result().get("seeds") or [])]
