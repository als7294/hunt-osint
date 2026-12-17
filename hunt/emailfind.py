"""Every email a person uses: the free, silent routes Hunt didn't have yet.

Hunt already reads: a confirmed GitHub account's own-repo commits (ids.commit_emails, followup), the subject's own site
and its contact page plus the domain's RDAP (emails.collect), emails written in bios (pivot.facts), and an email it is
given against Gravatar, keys.openpgp.org and the account checkers. This adds, all logged out, nothing that emails or
notifies the person:

  published  (an address a page or record shows)
    github_more  a confirmed GitHub account's public events (pushes to anyone's repos) and its public GPG keys' emails
    keyserver    keyserver.ubuntu.com's name search: keys whose user id carries the subject's name
    (résumé PDFs and link-in-bio pages are read by emails.collect, through extract.parse)
  registered (an address that exists, made from the name and handles: a lead, never shown as theirs)
    guesses      local parts from the name and handles × the big free providers, each asked only where asking is silent:
                 Gravatar (does a picture exist for its hash), keys.openpgp.org (a published key), and mailcat's
                 sign-up checks (AOL, Yahoo, Microsoft, Proton: "is this name taken"). Never a password reset, never mail.

YouTube's About email sits behind a CAPTCHA and a sign-in: not read.
Every read goes through the shared exits budget, one site name per host.

    found = await emailfind.find(name="Jane Doe", handles=["janedoe"], github=["janedoe"])
    # [{"value", "kind": "published"|"registered", "source_url", "why"}]

Run on its own: python -m hunt.emailfind selftest
"""

import asyncio
import hashlib
import os
import re
from urllib.parse import unquote, urlsplit

import httpx

from . import pivot
from .sources import _api

PROVIDERS = ("gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "aol.com", "proton.me")
NOREPLY = re.compile(r"noreply|no-reply", re.I)
GUESSES = 6  # local parts tried: each costs ~10 silent checks


async def _get(site: str, url: str, transport=None, **kw) -> httpx.Response:
    from . import exits

    async def go(e):
        async with httpx.AsyncClient(timeout=20, transport=transport, proxy=e.proxy, follow_redirects=True,
                                     headers={"User-Agent": _api.UA}) as c:
            r = await c.get(url, **kw)
        if r.status_code == 429:
            raise exits.Blocked(f"{site}: 429")
        return r
    return await exits.arun(site, go)


def _hit(value, kind, url, why):
    return {"value": value.lower(), "kind": kind, "source_url": url, "why": why}


async def github_more(login: str, transport=None) -> list[dict]:
    out = []
    r = await _get("github", f"https://api.github.com/users/{login}/events/public", transport, params={"per_page": 100})
    for ev in r.json() if r.status_code == 200 else []:
        if ev.get("type") != "PushEvent":
            continue
        for cm in (ev.get("payload") or {}).get("commits") or []:
            a = cm.get("author") or {}
            e = a.get("email") or ""
            if "@" in e and not NOREPLY.search(e) and not e.endswith("noreply.github.com"):
                out.append(_hit(e, "published", f"https://github.com/{ev['repo']['name']}/commit/{cm.get('sha')}",
                                f"the author of a commit {login} pushed to {ev['repo']['name']}"))
    r = await _get("github", f"https://api.github.com/users/{login}/gpg_keys", transport)
    for k in r.json() if r.status_code == 200 else []:
        for em in k.get("emails") or []:
            if em.get("email") and not NOREPLY.search(em["email"]):
                out.append(_hit(em["email"], "published", f"https://github.com/{login}.gpg", f"a public GPG key on {login}'s GitHub"))
    return out


async def keyserver(name: str, transport=None) -> list[dict]:
    from .match import name_similarity
    url = "https://keyserver.ubuntu.com/pks/lookup"
    r = await _get("keyserver", url, transport, params={"search": name, "op": "index", "options": "mr"})
    out = []
    for line in r.text.splitlines() if r.status_code == 200 else []:
        if line.startswith("uid:"):
            uid = unquote(line.split(":")[1])
            m = re.match(r"\s*(.*?)\s*(?:\([^)]*\))?\s*<([^>]+)>", uid)
            if m and name_similarity(m[1], name) >= 90:
                out.append(_hit(m[2], "published", f"{url}?search={m[2]}&op=index", f"a public key on keyserver.ubuntu.com for '{m[1]}'"))
    return out


def guesses(name: str, handles: list[str], name_forms: bool = False) -> list[str]:
    """Local parts to try: her confirmed handles, and with name_forms the name's usual forms. Off by default: for a common
    name the forms exist at every provider and belong to strangers ("Dorian Vell": 23 of 23 hits someone else's)."""
    w = pivot._words(name)
    forms = [h.lower().lstrip("@") for h in handles]
    if name_forms and len(w) >= 2:
        f, l = w[0].lower(), w[-1].lower()
        forms += [f"{f}{l}", f"{f}.{l}", f"{f[0]}{l}", f"{f}_{l}", f"{l}{f}", f"{f}{l[0]}"]
    return [x for x in dict.fromkeys(forms) if re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,30}", x)][:GUESSES]


MOST = 30  # guesses checked: stage 1 on all of them fits ~10 s through the exits budget
CAP_S = 6  # seconds each stage gets: the step returns within ~12 s whatever the slow sites do
STAGE2 = 5  # guesses a stage-1 check confirmed that go on to the heavy checkers
NEED = 2  # checks that must confirm a guess before it is a possible email
HANDLE_FORMS = ("{h}", "real{h}", "the{h}", "{h}official", "{h}tv", "{h}media", "{h}films")


def common(name: str) -> bool:
    """A name millions share ("Dorian Vell"): its plain forms exist at every provider and belong to strangers."""
    from .namefreq import FIRST_PERCENT, SURNAME_PER_100K
    w = [x.lower() for x in pivot._words(name)]
    return len(w) >= 2 and (SURNAME_PER_100K.get(w[-1], 0) >= 50 or FIRST_PERCENT.get(w[0], 0) >= 0.3)


def candidates(names: list[str] | str, handles: list[str], most: int = MOST) -> list[str]:
    """The addresses people actually use, most common forms first, at most `most`: the set accounts' handles at Gmail;
    the name as first.last, firstlast, first+middle initial+last, initial+last and first.mi.last at Gmail, each also
    with one trailing digit (the old Gmail habit once the plain name is taken); then the same at Yahoo and Outlook; then
    the handle's dressed forms (real-, the-, -official, -tv, -media, -films)."""
    names = [names] if isinstance(names, str) else list(names)
    hs = list(dict.fromkeys(h.lower().lstrip("@") for h in handles if re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,30}", h.lower().lstrip("@"))))
    full = max((pivot._words(n) for n in names), key=len, default=[])
    w = [x.lower() for x in full]
    plain, digits = [], []
    if len(w) >= 2:
        f, l, mi = w[0], w[-1], (w[1][0] if len(w) >= 3 else "")
        forms = [f"{f}.{l}", f"{f}{l}"] + ([f"{f}{mi}{l}"] if mi else []) + [f"{f[0]}{l}"] + ([f"{f}.{mi}.{l}"] if mi else [])
        plain = forms
        lead = ([f"{f}{mi}{l}"] if mi else []) + [f"{f}{l}", f"{f}.{l}"]  # the digit habit is on the run-together forms
        digits = [f"{x}{d}" for x in lead for d in range(10)]
    out = [f"{h}@gmail.com" for h in hs] + [f"{x}@gmail.com" for x in plain] + [f"{x}@gmail.com" for x in digits]
    out += [f"{x}@{dom}" for dom in ("yahoo.com", "outlook.com") for x in hs + plain]
    out += [f"{form.format(h=h)}@gmail.com" for h in hs for form in HANDLE_FORMS[1:]]
    out += [f"{h}@{dom}" for h in hs for dom in ("icloud.com", "hotmail.com", "proton.me", "aol.com")]
    return list(dict.fromkeys(out))[:most]


def _google_on() -> bool:
    try:
        from . import lookups
        return bool(lookups.google_status()["connected"])
    except Exception:  # noqa: BLE001
        return False


def _source(name: str):
    from . import sources
    return next((s for s in sources.SOURCES if s.NAME == name), None)


async def _by_source(name: str, addr: str) -> bool:
    """Does Hunt's own email source `name` find anything for the address (an account, a breach, a key)? Keyed sources
    run only when their key is set."""
    from .seed import Seed
    src = _source(name)
    if src is None or (getattr(src, "KEY", None) and getattr(src, "KEY_REQUIRED", False) and not os.environ.get(src.KEY)):
        return False
    # its own thread and loop: some sources block while they work, which would hold every other check (and the cap) up
    found, _, _ = await asyncio.to_thread(asyncio.run, src.search(Seed("email", addr)))
    return bool(found)


TIE = "its Google account shows"  # a label that ties the address to the subject by itself (possible())


async def google_tie(addr: str, names: list[str], pictures: list[str], handles: list[str] = ()) -> str | None:
    """Google's own account lookup (google_account, through the optional Google sign-in) for a Gmail guess: a label, or
    None when the account doesn't agree with the subject. Existence alone proves nothing for a common name, nor does a
    common name on the account: a TIE label (searchable) needs their set account's picture on it, or its name with the
    guess built from a set account's handle, or a name that isn't common, or the middle initial the case knows.
    A matching common name on a bare-name guess (dorianvell@) is a plain label: counted, never searched."""
    from .match import name_similarity
    from .seed import Seed
    src = _source("google_account")
    if src is None:
        return None
    found, _, _ = await asyncio.to_thread(asyncio.run, src.search(Seed("email", addr)))
    if not found:
        return None
    a = found[0].attrs or {}
    if a.get("image") and pictures and await _same_picture(a["image"], pictures):
        return f"{TIE} the same picture as one of their accounts"
    if not (a.get("fullname") and any(name_similarity(a["fullname"], n) >= 90 for n in names)):
        return None
    if _middle_agrees(a["fullname"], names) is False:  # John K Smith when the case knows John R: another person
        return None
    if _from_handle(addr, handles) or not any(common(n) for n in names) or _middle_agrees(a["fullname"], names):
        return f"{TIE} the name '{a['fullname']}'"
    return f"its Google account is named '{a['fullname']}', a common name"


def _flat(x: str) -> str:
    return re.sub(r"[^a-z0-9]", "", x.lower())


def _from_handle(addr: str, handles: list[str]) -> bool:
    """The guess was built from one of their set accounts' handles (realvellmedia@ from vellmedia), not the name."""
    local = _flat(addr.split("@")[0])
    return any(len(h := _flat(x)) >= 4 and h in local for x in handles)


def _middle_agrees(fullname: str, names: list[str]) -> bool | None:
    """True: the Google name's middle starts with the middle initial the case knows; False: it carries another one;
    None: no middle on one side, so nothing either way."""
    known = {w[1][0].lower() for n in names if len(w := pivot._words(n)) >= 3}
    g = pivot._words(fullname)
    if not known or len(g) < 3:
        return None
    return any(x[0].lower() in known for x in g[1:-1])


async def _same_picture(url: str, pictures: list[str]) -> bool:
    """photo.same_image on the Google picture and each set account's picture (dHash, small downloads)."""
    import io

    from PIL import Image

    from .photo import dhash, same_image

    async def hash_of(u):
        r = await _get(urlsplit(u).hostname or "image", u)
        return dhash(Image.open(io.BytesIO(r.content))) if r.status_code == 200 else None
    try:
        g = await hash_of(url)
        return bool(g) and any(h and same_image(g, h) for h in await asyncio.gather(*map(hash_of, pictures[:4]), return_exceptions=True)
                               if isinstance(h, str))
    except Exception:  # noqa: BLE001
        return False


async def confirm(addresses: list[str], transport=None, names: list[str] = (), pictures: list[str] = (),
                  handles: list[str] = (), any_domain: bool = False, stage2: bool = True) -> dict[str, list[str]]:
    """{address: [the checks that say it exists]}, using the checks Hunt already has that never tell the owner.
    Stage 1, every address at once: Gravatar (a picture for its hash), keys.openpgp.org, the provider's own sign-up
    check (mailcat), the breach indexes (xposedornot, hudsonrock; leakcheck when keyed) and, with the Google sign-in,
    google_account. Stage 2, for the few stage 1 confirmed: holehe's silent modules, user-scanner's audited silent
    checks, MailAccess and GitHub. Each stage within CAP_S seconds; never a password reset, a sign-in or a message."""
    from .sources import mailcat
    from .sources.sherlock import _Ways as Ways
    said: dict[str, list[str]] = {}
    ways = Ways(transport)

    async def one(addr, label, coro):
        try:
            if await coro:
                said.setdefault(addr, []).append(label)
        except Exception:  # noqa: BLE001 - a check that fails says nothing either way
            pass

    async def gravatar(addr):
        h = hashlib.sha256(addr.encode()).hexdigest()
        return (await _get("gravatar", f"https://gravatar.com/avatar/{h}", transport, params={"d": "404", "s": "8"})).status_code == 200

    async def pgp(addr):
        return (await _get("openpgp", f"https://keys.openpgp.org/vks/v1/by-email/{addr}", transport)).status_code == 200

    async def provider(addr):
        lp, dom = addr.split("@")
        key = {"hotmail.com": "outlook.com"}.get(dom, dom)
        if key not in mailcat.CHECKS:
            return False
        return addr in (await ways(key, lambda c: mailcat.CHECKS[key](c, lp)) or [])

    async def tie(addr):
        try:
            if label := await google_tie(addr, list(names), list(pictures), list(handles)):
                said.setdefault(addr, []).append(label)
        except Exception:  # noqa: BLE001
            pass

    async def stage(jobs):
        if not jobs:  # nothing to ask (stage 1 confirmed none): asyncio.wait refuses an empty set
            return
        tasks = [asyncio.ensure_future(j) for j in jobs]
        try:
            await asyncio.wait(tasks, timeout=CAP_S)  # what has answered by then; the slow ones say nothing
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    google = _google_on()
    try:
        jobs = []
        for addr in addresses:
            jobs += [one(addr, "Gravatar has a picture for it", gravatar(addr)),
                     one(addr, "keys.openpgp.org has a public key for it", pgp(addr)),
                     one(addr, f"{addr.split('@')[1]}'s sign-up page says the name is taken", provider(addr))]
            jobs += [one(addr, f"{n} lists it", _by_source(n, addr)) for n in ("xposedornot", "hudsonrock", "leakcheck")]
            if google and (any_domain or addr.endswith("@gmail.com")):  # any_domain: a company's Workspace
                jobs.append(tie(addr))
        await stage(jobs)
        second = [a for a in addresses if a in said][:STAGE2] if stage2 else []  # stage2=False: never user-scanner
        # (its silent set includes Instagram's own check_email)
        await stage([one(a, f"{n} finds an account for it", _by_source(n, a))
                     for a in second for n in ("holehe", "user-scanner", "mailaccess", "github")])
    finally:
        await ways.aclose()
    return said


def possible(said: dict[str, list[str]], need: int = NEED) -> dict[str, list[str]]:
    """The guesses at least `need` checks confirmed."""
    return {a: w for a, w in said.items() if len(set(w)) >= need or any(x.startswith(TIE) for x in w)}


async def registered(locals_: list[str], transport=None) -> list[dict]:
    """Which made-up addresses exist, asked only where asking is silent (every provider for each local part)."""
    said = await confirm([f"{lp}@{d}" for lp in locals_ for d in PROVIDERS], transport)
    return [_hit(a, "registered", "https://gravatar.com/", "; ".join(w)) for a, w in said.items()]


async def find(name: str = "", handles: list[str] = (), github: list[str] = (), guess: bool = True, name_forms: bool = False,
               transport=None) -> list[dict]:
    jobs = [github_more(g, transport) for g in github] + ([keyserver(name, transport)] if name else [])
    got = await asyncio.gather(*jobs, return_exceptions=True)
    out = [h for g in got if isinstance(g, list) for h in g]
    if guess:
        out += await registered(guesses(name, list(handles), name_forms), transport)
    seen, keep = set(), []
    for h in sorted(out, key=lambda h: h["kind"] != "published"):  # a shown address beats a guessed one
        if h["value"] not in seen:
            seen.add(h["value"])
            keep.append(h)
    return keep


def _selftest():
    import json
    import os
    os.environ.setdefault("HUNT_BUDGET", "test")
    def answer(req):
        u = str(req.url)
        if "/events/public" in u:
            return httpx.Response(200, json=[{"type": "PushEvent", "repo": {"name": "other/repo"}, "payload": {"commits": [
                {"sha": "abc", "author": {"email": "dq@quellfilms.com"}}, {"sha": "def", "author": {"email": "x@users.noreply.github.com"}}]}}])
        if "/gpg_keys" in u:
            return httpx.Response(200, json=[{"emails": [{"email": "dorian@quell.dev"}]}])
        if "keyserver.ubuntu.com" in u:
            return httpx.Response(200, text="info:1:2\npub:ABC:1:4096:1:\nuid:Dorian%20Quell%20%3Cdq%40oldmail.net%3E:1::\n"
                                            "uid:Someone%20Else%20%3Cse%40x.com%3E:1::\n")
        if "gravatar.com/avatar/" + hashlib.sha256(b"dorianquell@gmail.com").hexdigest() in u:
            return httpx.Response(200, content=b"img")
        return httpx.Response(404)
    try:
        from .sources import mailcat
        checks, mailcat.CHECKS = mailcat.CHECKS, {}
        got = asyncio.run(find("Dorian Quell", ["dorianquell"], ["dquell"],
                               transport=httpx.MockTransport(answer)))  # handle "dorianquell" checked; name forms off
    finally:
        mailcat.CHECKS = checks
    vals = {h["value"]: h["kind"] for h in got}
    assert vals == {"dq@quellfilms.com": "published", "dorian@quell.dev": "published", "dq@oldmail.net": "published",
                    "dorianquell@gmail.com": "registered"}, vals
    assert all(h["source_url"].startswith("http") and h["why"] for h in got)
    assert "dorianquell" in guesses("Dorian Quell", [], True) and "d.quell" not in guesses("Dorian Quell", [], True)
    assert guesses("Dorian Quell", ["dq_films"]) == ["dq_films"]
    print("ok", len(got), json.dumps(got[0]))


if __name__ == "__main__":
    _selftest()
