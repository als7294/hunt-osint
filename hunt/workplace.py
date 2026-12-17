"""Where they work, and their work email: from a set account's bio to the company's own site.

    got = await workplace.collect(case, report)   # also stored in case meta "workplace"
    # {"employer": {name, role, site, domain, sources: [bio account, site page], quote, on_site: {url, quote} | None},
    #  "emails": [{value, source_url, from_url, why, work: True, possible?: True}]}

1. Job: a set account's bio names a role and a company ("Creative Director - @vellforge.example", extract.bio). The
   company's site is the handle when it is a domain, or a link on their set accounts whose name carries the handle.
   Its home page and its about, team, contact and people pages are read once; the person counts as confirmed there
   when the page names them (first and last name together). Bio plus site is the employer fact; the bio alone is a
   lead too: with its site resolved, it is
   rank's meta "locked_employer" ({…, confirmed: the site names them or two bios agree}) and an employer seed taken
   from the account (match.py counts it on records).
2. Work email, all silent (nothing reaches the person):
   (a) an address on the company's own domain that the site shows and that carries their name: their work email;
   (b) the domain's pattern, learned from the addresses the site shows next to a person's name (first@, first.last@,
       flast@ …);
   (c) up to GUESSES addresses from that pattern and the common ones (first@, first.last@, flast@, firstl@, f.last@ …),
       asked of Google's own account lookup (GHunt through the Google sign-in; no mail, no reset, nothing the person
       sees), all at once within CAP_S, and only when the domain's MX isn't another provider's. Google has no account:
       dropped. Its account shows their name or picture: their work email. Otherwise a possible work email naming
       the check, a label only, never searched (search.search_found_emails skips `possible`).
Describes, never interprets: the employer fact quotes the bio line and the site line.

Run on its own: python -m hunt.workplace selftest
"""

import json
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from . import emailfind, emails, extract, pivot
from .match import name_similarity
from .seed import Seed

KEY = "workplace"
LOCKED = "locked_employer"  # rank reads it: {name, domain?, handle?, role?, sources: [{text, url}]}
DOH = "https://dns.google/resolve"  # the domain's MX, over HTTPS (no DNS library in Hunt): is its mail Google's?
PAGES = re.compile(r"about|team|people|staff|contact|leadership|our-story|who-we-are|crew|founders?", re.I)
MOST_PAGES = 5  # home plus four of its own pages: the step must stay a few seconds
GUESSES = 8  # pattern guesses asked of Google, all at once
CAP_S = 15  # seconds Google's lookups get together: 8 GHunt runs at once took 12-13 s on the host PC (6 s cut every one off)
DOMAIN = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}$", re.I)
PERSON = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-z]+(?:-[A-Z][a-z]+)?)\b")  # "Jane Doe", "Jane Q. Doe"
FORMS = {  # pattern → local part from (first, last)
    "first": lambda f, l: f, "first.last": lambda f, l: f"{f}.{l}", "firstlast": lambda f, l: f + l,
    "flast": lambda f, l: f[0] + l, "f.last": lambda f, l: f"{f[0]}.{l}", "first_last": lambda f, l: f"{f}_{l}",
    "firstl": lambda f, l: f + l[0], "last": lambda f, l: l, "last.first": lambda f, l: f"{l}.{f}"}
DEFAULT = ["first", "first.last", "flast", "firstl", "f.last", "firstlast", "first_last", "last"]  # commonest first
LOOKUP = None  # address -> the Google account's attrs or None (google_account through GHunt); a test sets its own


def _first_last(name: str) -> tuple[str, str] | None:
    w = [re.sub(r"[^a-z]", "", x.lower()) for x in pivot._words(name)]
    w = [x for x in w if x]
    return (w[0], w[-1]) if len(w) >= 2 else None


def jobs(report: dict) -> list[dict]:
    """[{company, handle?, role?, quote, from_url}] from the set accounts' bios."""
    out = []
    for c in report.get("candidates", []):
        if not emails._set(c) or not (bio := (c.get("attrs") or {}).get("bio")):
            continue
        facts = extract.bio(str(bio), c["url"], c.get("site", ""))
        for f in facts:
            if f["kind"] == "employer":
                role = next((g["value"] for g in facts if g["kind"] == "job_title" and g["quote"] == f["quote"]), None)
                out.append({"company": f["value"], "handle": f.get("handle"), "role": role, "quote": f["quote"],
                            "from_url": c["url"]})
    return out


def site_of(job: dict, report: dict) -> str | None:
    """The company's home page: its handle when that is a domain, or a set account's link whose host carries it."""
    h = (job.get("handle") or job["company"]).lower().strip()
    if DOMAIN.match(h) and emails._own_site(f"https://{h}/"):
        return f"https://{h}/"
    key = re.sub(r"[^a-z0-9]", "", h)
    for c in report.get("candidates", []):
        if emails._set(c):
            for f in pivot.facts(c.get("attrs") or {}, c["url"]):
                u = f.get("url") or f["value"]
                host = (urlsplit(u if "://" in u else f"https://{u}").hostname or "").removeprefix("www.")
                if len(key) >= 4 and key in re.sub(r"[^a-z0-9]", "", host.split(".")[0]) and emails._own_site(f"https://{host}/"):
                    return f"https://{host}/"
    return None


def _lines(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    return [" ".join(x.split()) for x in soup.get_text("\n").splitlines() if x.strip()]


def _links(html: str, base: str) -> list[str]:
    host, out = urlsplit(base).hostname, []
    for a in BeautifulSoup(html, "html.parser").select("a[href]"):
        u = urljoin(base, a["href"]).split("#")[0].split("?")[0]
        if urlsplit(u).hostname == host and u.rstrip("/") != base.rstrip("/") and \
                (PAGES.search(urlsplit(u).path) or PAGES.search(a.get_text(" "))) and u not in out:
            out.append(u)
    return out


def names_them(lines: list[str], names: list[str]) -> str | None:
    """The first line that names them: their first and last name together (a middle name or initial between is fine)."""
    for n in names:
        if fl := _first_last(n):
            pat = re.compile(rf"\b{fl[0]}\b(?:\s+\w\.?|\s+\w+)?\s+\b{fl[1]}\b", re.I)
            if line := next((x for x in lines if pat.search(x)), None):
                return line
    return None


def pattern(shown: list[tuple[str, str]]) -> list[str]:
    """The domain's patterns, commonest first, from (address, the line it sits on) pairs whose line names a person."""
    count: dict[str, int] = {}
    for addr, line in shown:
        local = addr.split("@")[0].lower()
        if emails.ROLE.match(local):
            continue
        for person in PERSON.findall(line):
            if fl := _first_last(person):
                for k, make in FORMS.items():
                    if make(*fl) == local:
                        count[k] = count.get(k, 0) + 1
                        break
    return sorted(count, key=lambda k: -count[k])


async def google_accounts(addrs: list[str]) -> dict[str, dict]:
    """{address: its Google account's attrs} for the addresses Google has an account for, asked all at once through
    the Google sign-in (GHunt; nothing reaches the owner) within CAP_S. Empty when Google isn't signed in."""
    import asyncio
    if LOOKUP:
        got = [await LOOKUP(a) for a in addrs]
        return {a: g for a, g in zip(addrs, got) if g}
    from . import lookups
    if not emailfind._google_on():
        return {}

    async def one(a):  # lookups directly: an account whose Workspace profile GHunt can't read still counts as there
        return a, await asyncio.to_thread(asyncio.run, lookups.google_email(a))
    tasks = [asyncio.ensure_future(one(a)) for a in addrs]
    done, late = await asyncio.wait(tasks, timeout=CAP_S)
    for t in late:
        t.cancel()
    return {a: g for t in done if not t.exception() for a, g in [t.result()] if g}


FACE = None  # (accounts [(url, picture url)], picture url) -> tie text or None; a test sets its own


META = re.compile(r"(?:^|\.)(?:cdninstagram\.com|fbcdn\.net|instagram\.com|facebook\.com)$")


async def _picture(url: str):
    """One picture. Instagram's and Facebook's (their CDNs) go through the shared exits budget for Instagram (hunt/exits.py),
    so a face comparison can never out-run what the service is allowed; any other host is read directly."""
    host = (urlsplit(url).hostname or "").lower()
    if not META.search(host):
        async with emails.client(timeout=emails.PAGE_S) as http:
            return await http.get(url)
    import httpx

    from . import exits

    async def go(e):
        async with httpx.AsyncClient(timeout=emails.PAGE_S, proxy=e.proxy, follow_redirects=True) as c:
            r = await c.get(url)
        if r.status_code == 429:
            raise exits.Blocked("instagram picture: 429")
        return r
    return await exits.arun("instagram", go)


async def face_tie(case, accounts: list[tuple[str, str | None]], picture: str | None) -> str | None:
    """Does the Google account's picture show the subject's face? Hunt's face model (face.py: YuNet + AuraFace, local)
    learns the face from their set and chosen accounts' saved posts and profile pictures, then face.check() looks at
    this one picture. A "yes" is the tie, in face.check()'s own words (the same or a similar face, with the score);
    anything else (no face, a drawing, a child, too close to call, someone else) is no tie."""
    import asyncio
    if not picture or not accounts:
        return None
    if FACE:
        return await FACE(accounts, picture)
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        async def fetch(url, name):
            try:
                r = await _picture(url)
            except Exception:  # noqa: BLE001 - a picture that won't download (or Instagram resting) just isn't compared
                return None
            if r.status_code != 200 or not r.content:
                return None
            (p := Path(tmp) / name).write_bytes(r.content)
            return p
        google = await fetch(picture, "google")
        known = [p for i, (_, u) in enumerate(accounts) if u and (p := await fetch(u, f"known{i}"))]
        if google is None:
            return None

        def judge():
            from . import face
            gal = face.gallery(case, accounts=[u for u, _ in accounts], known=known)
            return face.check(gal, [("google", google)])[0] if gal.get("found") else None
        try:
            r = await asyncio.to_thread(judge)
        except Exception:  # noqa: BLE001 - no face model on this computer: no tie, never a guess
            return None
    if not r or r["match"] != "yes":
        return None
    whose = (r.get("tie") or {}).get("to") or accounts[0][0]
    how = r["why"].split(" face ")[0].lower()  # "the same" or "a similar", as face.check() says it
    return f"its Google account's picture shows {how} face {'as' if how.endswith('same') else 'to'} {whose}'s ({r['score']:.2f})"


async def google_mail(http, domain: str) -> bool | None:
    """Does the domain take its mail at Google (Workspace)? True/False from its MX records; None when DNS can't say."""
    try:
        r = await http.get(DOH, params={"name": domain, "type": "MX"})
        answers = r.json().get("Answer") if r.status_code == 200 else None
    except Exception:  # noqa: BLE001 - unknown, not no
        return None
    if answers is None:
        return None
    return any(re.search(r"(?:^|\.)(?:google|googlemail)\.com\.?$", a.get("data", "").split()[-1].lower()) for a in answers
               if a.get("type") == 15)


def confirmed(job: dict, all_jobs: list[dict], employer: dict) -> bool:
    """Beyond the bio: the company's site names them, or two of their set accounts' bios name the same company."""
    key = re.sub(r"[^a-z0-9]", "", job["company"].lower())
    return bool(employer["on_site"]) or len({j["from_url"] for j in all_jobs
                                              if re.sub(r"[^a-z0-9]", "", j["company"].lower()) == key}) >= 2


def locked(employer: dict, job: dict, all_jobs: list[dict]) -> dict:
    """rank's locked_employer: the name, its domain, handle and role, and every line that says so with its page."""
    key = re.sub(r"[^a-z0-9]", "", job["company"].lower())
    srcs = [{"text": j["quote"], "url": j["from_url"]} for j in all_jobs if re.sub(r"[^a-z0-9]", "", j["company"].lower()) == key]
    if employer["on_site"]:
        srcs.append({"text": employer["on_site"]["quote"], "url": employer["on_site"]["url"]})
    out = {"name": job["company"], "domain": employer["domain"], "handle": job.get("handle"), "role": job.get("role"),
           "sources": srcs, "confirmed": confirmed(job, all_jobs, employer)}
    return {k: v for k, v in out.items() if v is not None}


async def collect(case, report: dict, emit=None) -> dict:
    """The employer fact and work emails (module doc); stored in case meta KEY and returned."""
    names = [s["value"] for s in report.get("subject_seeds", []) if s["kind"] == "name"]
    pictures = [str(c["attrs"]["image"]) for c in report.get("candidates", []) if emails._set(c) and (c.get("attrs") or {}).get("image")]
    faces_of = [(c["url"], str(c["attrs"]["image"]) if (c.get("attrs") or {}).get("image") else None)
                for c in report.get("candidates", []) if emails._set(c)]
    out = {"employer": None, "emails": []}
    every = jobs(report)
    for job in every:
        if not (home := site_of(job, report)):
            continue
        host = urlsplit(home).hostname.removeprefix("www.")
        employer = {"name": job["company"], "role": job["role"], "site": home, "domain": host, "quote": job["quote"],
                    "sources": [job["from_url"]], "on_site": None}
        shown: list[tuple[str, str, str]] = []  # (address, line, page)
        async with emails.client(timeout=emails.PAGE_S, Accept="text/html") as http:
            pages, seen = [home], set()
            while pages and len(seen) < MOST_PAGES:
                url = pages.pop(0)
                if url in seen:
                    continue
                seen.add(url)
                try:
                    r = await http.get(url)
                except Exception as e:  # noqa: BLE001 - unreachable: a methodology fact
                    case.audit("workplace page", {"url": url, "status": type(e).__name__})
                    continue
                case.audit("workplace page", {"url": url, "status": r.status_code})
                if r.status_code >= 400 or r.content[:4] == b"%PDF":
                    continue
                lines = _lines(r.text)
                if not employer["on_site"] and (line := names_them(lines, names)):
                    employer["on_site"] = {"url": url, "quote": line}
                    employer["sources"].append(url)
                mails = [m for m in BeautifulSoup(r.text, "html.parser").select('a[href^="mailto:"]')]
                found = [(m["href"][7:].split("?")[0].strip().lower(), " ".join(m.parent.get_text(" ").split())) for m in mails]
                found += [(e.lower(), x) for x in lines for e in pivot.EMAIL.findall(x)]
                shown += [(a, line, url) for a, line in found if a.endswith("@" + host)]
                if url == home:
                    pages += _links(r.text, str(r.url))
            employer["google_mail"] = await google_mail(http, host)
        out["employer"] = employer
        fl = next((x for x in map(_first_last, names) if x), None)
        have = set()
        for addr, line, url in shown:  # (a) shown on their company's site and carrying their name
            local = re.sub(r"[^a-z]", "", addr.split("@")[0])
            if fl and addr not in have and (fl[0] in local or (len(fl[1]) >= 4 and fl[1] in local)) and \
                    (not emails.ROLE.match(addr.split("@")[0]) and (names_them([line], names) or local in (fl[0], fl[0] + fl[1], fl[0][0] + fl[1]))):
                have.add(addr)
                out["emails"].append({"value": addr, "source_url": url, "from_url": job["from_url"], "work": True,
                                      "why": f"work email: listed on {host}, the site of the employer their bio names"})
        if fl and not have:  # (b) the pattern, (c) its guesses, checked silently
            learned = pattern([(a, line) for a, line, _ in shown])
            forms = (learned + [d for d in DEFAULT if d not in learned])[:GUESSES]
            guesses = [f"{FORMS[k](*fl)}@{host}" for k in forms]
            employer["checked"] = 0
            if employer["google_mail"] is not False:  # its mail is Google's (or DNS can't say): ask Google, nothing else
                accounts = await google_accounts(guesses)
                employer["checked"] = len(guesses)
                for k, g in zip(forms, guesses):
                    if (a := accounts.get(g)) is None:
                        continue  # Google has no account for it: dropped
                    how = f"{k}@ is the pattern of {host}'s published addresses" if k in learned else f"{k}@ is a common company pattern"
                    who = a.get("fullname")
                    if who and any(name_similarity(who, n) >= 90 for n in names):  # on their employer's domain: theirs
                        tie = f"its Google account shows the name '{who}'"
                    elif a.get("image") and pictures and await emailfind._same_picture(a["image"], pictures):
                        tie = "its Google account shows the same picture as one of their accounts"
                    else:
                        tie = await face_tie(case, faces_of, a.get("image"))
                    named = f" (named '{who}')" if who else " (its profile can't be read)" if a.get("exists_only") else ""
                    out["emails"].append({"value": g, "source_url": home, "from_url": job["from_url"], "work": True,
                                          **({} if tie else {"possible": True}),
                                          "why": f"work email: {how}; {tie}" if tie else
                                                 f"possible work email: {how}; Google has an account for it{named}"})
        # the owner (2026-12-05): "a locked employer is a clue even if the job title cant be confirmed": a set account's bio
        # naming a company whose site resolves locks it; `confirmed` says whether the site or a second bio backs it
        case.db.execute("insert or replace into meta values (?, ?)", (LOCKED, json.dumps(locked(employer, job, every))))
        case.add_seeds([Seed("employer", job["company"])], {job["company"]: job["from_url"]})  # never counted for that account
        break  # the first company a set account names that has a site
    case.db.execute("insert or replace into meta values (?, ?)", (KEY, json.dumps(out)))
    if emit:
        e = out["employer"]
        emit({"type": "log", "message": "workplace: " + (f"{e['name']} ({'named on its site' if e['on_site'] else 'bio only'}), "
                                                        f"{len(out['emails'])} work email(s)" if e else "no employer site found")})
    return out


def stored(case) -> dict:
    # shortcut: once an employer is found it isn't looked for again; re-run collect() if her set accounts change.
    return json.loads(case.meta(KEY) or '{"employer": null, "emails": []}')


def _selftest():
    import asyncio
    import tempfile
    import os

    import httpx
    os.environ.setdefault("HUNT_HOME", tempfile.mkdtemp())
    from .case import Case

    site = {
        "https://vellforge.example/": '<a href="/about-us">About</a><a href="/team">Our team</a><p>Hello@vellforge.example</p>',
        "https://vellforge.example/about-us": "<p>Founded 2019.</p>",
        "https://vellforge.example/team": "<li>Mira Holt, Producer: <a href='mailto:mira.holt@vellforge.example'>email</a></li>"
                                          "<li>Dorian J. Vell, Creative Director</li>"}

    mx = {"vellforge.example": "10 aspmx.l.google.com.", "otherco.example": "10 mx1.mailhost.example."}

    def handler(req):
        if req.url.host == "dns.google":
            name = req.url.params["name"]
            return httpx.Response(200, json={"Answer": [{"type": 15, "data": mx[name]}]} if name in mx else {})
        return httpx.Response(200, text=site[str(req.url)]) if str(req.url) in site else httpx.Response(404)
    emails.client = lambda timeout=20, **h: httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=h)
    asked = []

    google = {"dorian.vell@vellforge.example": {"fullname": "Dorian Vell"},  # Google: his name on it
              "dvell@vellforge.example": {"fullname": "D. Vell Studio"},  # Google has it, under another name
              "dorian@vellforge.example": {"fullname": None, "exists_only": True}}  # there, profile unreadable

    async def lookup(addr):
        asked.append(addr)
        return google.get(addr)
    global LOOKUP
    LOOKUP = lookup
    acct = {"url": "https://insta.example/dvell", "site": "Instagram", "decision": "him", "probability": 0.9,
            "attrs": {"bio": "Creative Director - @vellforge.example\nDad of two"}}
    likely = {"url": "https://insta.example/other", "site": "Instagram", "probability": 0.95,
              "attrs": {"bio": "CEO - @stranger.example"}}
    report = {"subject_seeds": [{"kind": "name", "value": "Dorian Vell"}], "candidates": [likely, acct]}
    case = Case("workplace test", "self-check, fictional")
    got = asyncio.run(collect(case, report))
    e = got["employer"]
    assert e["name"] == "vellforge.example" and e["role"] == "Creative Director" and e["site"] == "https://vellforge.example/", e
    assert e["on_site"] == {"url": "https://vellforge.example/team", "quote": "Dorian J. Vell, Creative Director"}, e
    assert e["sources"] == ["https://insta.example/dvell", "https://vellforge.example/team"]
    assert asked[0] == "dorian.vell@vellforge.example" and len(asked) == GUESSES == len(set(asked)), asked  # first.last learned from Mira Holt's
    assert {"dorian@vellforge.example", "dvell@vellforge.example", "dorianv@vellforge.example", "d.vell@vellforge.example"} <= set(asked)
    by = {x["value"]: x for x in got["emails"]}
    assert set(by) == {"dorian.vell@vellforge.example", "dvell@vellforge.example", "dorian@vellforge.example"}, by  # none: dropped
    assert by["dorian@vellforge.example"]["possible"] and by["dorian@vellforge.example"]["why"].endswith(
        "Google has an account for it (its profile can't be read)"), by
    assert not by["dorian.vell@vellforge.example"].get("possible") and "first.last@ is the pattern" in by["dorian.vell@vellforge.example"]["why"]
    assert by["dvell@vellforge.example"]["possible"] and by["dvell@vellforge.example"]["why"] == \
        "possible work email: flast@ is a common company pattern; Google has an account for it (named 'D. Vell Studio')", by
    assert e["checked"] == GUESSES
    assert ("employer", "vellforge.example") in {(s.kind, s.value) for s in case.seeds()}
    assert stored(case)["employer"]["domain"] == "vellforge.example" and e["google_mail"] is True  # its MX is Google's
    lock = json.loads(case.meta(LOCKED))
    assert lock == {"name": "vellforge.example", "domain": "vellforge.example", "handle": "vellforge.example",
                    "role": "Creative Director", "sources": [{"text": "Creative Director - @vellforge.example", "url": "https://insta.example/dvell"},
                                                             {"text": "Dorian J. Vell, Creative Director", "url": "https://vellforge.example/team"}],
                    "confirmed": True}, lock
    # (a) an address the site shows that carries their name wins, and nothing is guessed
    site["https://vellforge.example/team"] += "<p>Dorian Vell: dorian@vellforge.example</p>"
    asked.clear()
    got = asyncio.run(collect(Case("workplace test 2", "self-check, fictional"), report))
    assert [x["value"] for x in got["emails"]] == ["dorian@vellforge.example"] and not asked, got
    assert "listed on vellforge.example" in got["emails"][0]["why"]
    # Not named on the site, one bio only: still locked (a clue), marked unconfirmed; two set accounts' bios confirm it
    site["https://vellforge.example/team"] = "<li>Mira Holt, Producer</li>"
    c3 = Case("workplace test 3", "self-check, fictional")
    asyncio.run(collect(c3, report))
    lock3 = json.loads(c3.meta(LOCKED))
    assert lock3["confirmed"] is False and lock3["sources"] == [{"text": "Creative Director - @vellforge.example", "url": "https://insta.example/dvell"}]
    assert stored(c3)["employer"]["on_site"] is None
    tiktok = {**acct, "url": "https://tok.example/dvell", "attrs": {"bio": "Creative Director @ vellforge.example"}}
    c4 = Case("workplace test 4", "self-check, fictional")
    asyncio.run(collect(c4, {**report, "candidates": [acct, tiktok]}))
    lock4 = json.loads(c4.meta(LOCKED))
    assert [x["url"] for x in lock4["sources"]] == ["https://insta.example/dvell", "https://tok.example/dvell"] and lock4["confirmed"]
    # MX answers: Google's, someone else's, or nothing to say
    async def mxs():
        async with emails.client() as h:
            return [await google_mail(h, d) for d in ("vellforge.example", "otherco.example", "nomx.example")]
    assert asyncio.run(mxs()) == [True, False, None]
    # The Google picture shows their face (face model, faked here): a work email, in the model's words
    async def same_face(accounts, picture):
        assert accounts[0][0] == "https://insta.example/dvell", accounts
        return "its Google account's picture shows the same face as https://insta.example/dvell's (0.61)" if picture == "https://lh3.example/dv.jpg" else None
    global FACE
    FACE = same_face
    google["dvell@vellforge.example"] = {"fullname": None, "image": "https://lh3.example/dv.jpg"}  # name hidden, face shown
    google["dorian@vellforge.example"] = {"fullname": None, "image": "https://lh3.example/other.jpg"}  # someone else's face
    c6 = Case("workplace test 6", "self-check, fictional")
    by6 = {x["value"]: x for x in asyncio.run(collect(c6, report))["emails"]}
    assert not by6["dvell@vellforge.example"].get("possible") and by6["dvell@vellforge.example"]["why"] == (
        "work email: flast@ is a common company pattern; its Google account's picture shows the same face as "
        "https://insta.example/dvell's (0.61)"), by6
    assert by6["dorian@vellforge.example"]["possible"], by6  # no face match: stays possible
    FACE = None
    # Mail at another provider: Google isn't asked at all
    mx["vellforge.example"] = "10 mx1.mailhost.example."
    asked.clear()
    c5 = Case("workplace test 5", "self-check, fictional")
    asyncio.run(collect(c5, report))
    assert not asked and stored(c5)["employer"]["checked"] == 0 and stored(c5)["emails"] == []
    LOOKUP = None
    print("ok", json.dumps(e))


if __name__ == "__main__":
    _selftest()
