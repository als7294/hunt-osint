"""Emails the subject publishes: on the sites their accounts link to, and in those sites' public RDAP records.

Collected, never made up: an address counts only if a page or record shows it. No permutations of a name, no
probing whether an invented address exists.

  - Sites the subject runs: for each website an account she marked as theirs or Hunt set by strong ties (decision "him" or tier "set", never one only scored likely) lists, its home
    page and the contact or about page it links to, read once, logged out. A 403, 429, login wall, CAPTCHA or bot wall
    gets one retry after a short back-off (sources._api.again); refused again, that page is skipped. Big shared
    platforms and people-search hosts are skipped (an address there is the platform's, not the subject's).
  - Link-in-bio pages (Linktree, Beacons, bio.link, ...) a chosen account lists: the owner's own emails (extract.parse,
    `mine`), and the owner's own site the page names, read like any other.
  - Résumé or CV PDFs a site's home page links: the owner's emails (extract.parse reads the text layer, or OCR).
  - Addresses written out to dodge scrapers ("name (at) site (dot) com") on a site's pages (extract.parse).
  - RDAP (rdap.org): a registrant or administrative contact email, unless it's a privacy or proxy address.
  - Records judged to be the subject already carry theirs (attrs "email"): pivot.facts and the person card read them.

Never someone else's (C13): an address in a sentence about someone else, or a staff or other person's address on a
business site. An address counts only if it's a role address (info@, hello@), carries the subject's name or handle,
or sits on a line that names the subject.

Every address found becomes a lead (pivot.suggestions), searched only when the investigator ticks it, and the person
card lists it with where it was shown. A ticked lead is then checked by the email sources Hunt already has (openpgp,
gravatar, user-scanner). RDAP is rdap.org's plain JSON. SpiderFoot (MIT) was read for edge cases: retina image names
("logo@2x.png") and URL-encoded mailto: links.
"""

import json
import os
import re
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

from . import match, people_search, pivot
from .capture import wall
from .seed import _handle
from .sources import _api
from .sources._api import client

KEY = "published_emails"  # case meta: {"pages": [url read], "emails": [{value, source_url, why, from_url}]}
RDAP = "https://rdap.org/domain/"
PLATFORMS = set(pivot.SOCIAL) | set(pivot.SUBDOMAIN) | {  # shared hosts: an address there is the platform's
    "youtu.be", "google.com", "sites.google.com", "linktr.ee", "wix.com", "squarespace.com", "carrd.co", "amazon.com",
    "apple.com", "spotify.com", "discord.gg", "discord.com", "paypal.me", "paypal.com", "ko-fi.com", "buymeacoffee.com",
    "etsy.com", "ebay.com", "t.co", "bit.ly", "wikipedia.org", "archive.org", "cash.app", "venmo.com", "calendly.com"}
LINKINBIO = {"linktr.ee", "beacons.ai", "bio.link", "lnk.bio", "campsite.bio", "solo.to", "taplink.cc", "linkin.bio",
             "carrd.co", "stan.store", "hoo.be", "msha.ke", "koji.to", "allmylinks.com"}
RESUME = re.compile(r"r[eé]sum[eé]|\bcv\b|curriculum", re.I)
CONFIRM = None  # emailfind.confirm; a test sets its own
PAGE_S = 8  # seconds a page may take: the whole step must fit a few seconds once an account is known
FILE = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|avif|ico|css|js|woff2?)$", re.I)  # "logo@2x.png" (as SpiderFoot drops)
CONTACT = re.compile(r"contact|about|impressum|kontakt", re.I)
ROLE = re.compile(r"^(?:info|contact|hello|hi|hey|mail|email|office|admin|studio|team|me|inbox|bookings?|enquir(?:y|ies)|"
                  r"inquir(?:y|ies)|business|press|media|support|sales|shop|orders?|work|jobs?)$", re.I)
PRIVACY = re.compile(r"privacy|proxy|redacted|protect|guard|whois|withheld|anonymi[sz]|domainsbyproxy|contactprivacy|"
                     r"registrar|abuse|not ?disclosed|data ?protected|gdpr", re.I)


async def collect(case, report: dict, emit=None) -> list[dict]:
    """Read the subject's sites, link-in-bio pages, résumé PDFs and RDAP records; store and return what they publish.
    Every site at once, so it takes seconds once an account is known."""
    import asyncio

    held = json.loads(case.meta(KEY) or "{}")
    read, found = set(held.get("pages", [])), {(e["value"], e["source_url"]): e for e in held.get("emails", [])}
    subject = report.get("subject_seeds", [])
    sites, links, handles = {}, {}, {}  # home page / link-in-bio page / handle -> the account that lists it
    for c in report.get("candidates", []):
        if _set(c):
            if h := _handle(c["url"]):
                handles.setdefault(h, c["url"])
            for f in pivot.facts(c["attrs"], c["url"]):
                if _link_page(u := f.get("url") or f["value"]):  # pivot names a link page as its account ("username")
                    links.setdefault(u, c["url"])
                elif f["kind"] == "url" and _own_site(f["value"]):
                    sites.setdefault(_home(f["value"]), c["url"])

    def add(e, url, from_url, why):
        found.setdefault((e, url), {"value": e, "source_url": url, "from_url": from_url, "why": why})

    async with client(timeout=PAGE_S, Accept="text/html,application/json") as http:
        async def get(url, audit="email page"):
            if url in read:
                return None
            read.add(url)
            try:
                r = await http.get(url)
                if r.content[:4] != b"%PDF" and wall(r.status_code, str(r.url), r.text):
                    r = await _api.again(http, "GET", url)
            except Exception as e:  # unreachable: a methodology fact, not a crash
                case.audit(audit, {"url": url, "status": f"{type(e).__name__}"})
                return None
            if r.content[:4] != b"%PDF" and (blocked := wall(r.status_code, str(r.url), r.text)):
                case.audit(audit, {"url": url, "status": r.status_code, "skipped": blocked[1]})
                return None  # refused twice: this page is skipped
            case.audit(audit, {"url": url, "status": r.status_code})
            return r if r.status_code < 400 else None

        async def link_page(url, from_url):
            if (r := await get(url)) is None:
                return
            for f in _owned(r.text, url):
                if f["kind"] == "email":
                    add(f["value"], url, from_url, f"on the link-in-bio page {urlsplit(url).hostname}")
                elif f["kind"] == "domain" and "@" not in f.get("quote", "") and (home := f"https://{f['value']}/") not in sites \
                        and _own_site(home):  # a site the page links as theirs (not an email's domain: mail.com isn't theirs)
                    sites[home] = from_url
                    await site(home, from_url)  # the owner's own site, named on their link page

        async def site(home, from_url):
            host, pages = urlsplit(home).hostname or "", [home]
            while pages:
                url = pages.pop(0)
                if (r := await get(url)) is None:
                    continue
                kind = "home page" if url == home else "contact page"
                for e in published(r.text, subject):
                    add(e, url, from_url, f"listed on {host}'s {kind}")
                for f in _owned(r.text, url):  # what published() can't read: "name (at) site (dot) com"
                    if f["kind"] == "email" and f.get("written") == "disguised":
                        add(f["value"], url, from_url, f"written out on {host}'s {kind}")
                if url == home:
                    pages += [m for m in [_contact_link(r.text, str(r.url))] if m]
                    for pdf in _resumes(r.text, str(r.url)):
                        if (p := await get(pdf)) is not None and p.content[:4] == b"%PDF":
                            for f in _owned(p.content, pdf, "resume.pdf"):
                                if f["kind"] == "email":
                                    add(f["value"], pdf, from_url, f"written in the résumé on {host}")
            if (domain := _domain(host)) and (r := await get(RDAP + domain, "email rdap")) is not None:
                for e in registrant(r.json(), subject):
                    add(e, RDAP + domain, from_url, f"the registrant contact in {domain}'s public RDAP record")

        await asyncio.gather(*[link_page(u, f) for u, f in links.items()], *[site(h, f) for h, f in list(sites.items())])
    from . import workplace
    work = workplace.stored(case) if workplace.stored(case)["employer"] else await workplace.collect(case, report, emit)
    for e in work["emails"]:  # the employer's site: their work email, or a possible one (a label)
        found.setdefault((e["value"], e["source_url"]), e)
    pictures = [str(c["attrs"]["image"]) for c in report.get("candidates", []) if _set(c) and c["attrs"].get("image")]
    subject_names = subject + [{"kind": "name", "value": n} for n in _known_middle(case)]
    faces_of = [(c["url"], str(c["attrs"]["image"]) if c["attrs"].get("image") else None) for c in report.get("candidates", []) if _set(c)]
    asked = await _from_handles(case, found, [s["value"] for s in subject_names if s["kind"] == "name"], handles, pictures, faces_of)
    await _possible(found, subject_names, handles, pictures, skip=asked)
    emails = list(found.values())
    case.db.execute("insert or replace into meta values (?, ?)", (KEY, json.dumps({"pages": sorted(read), "emails": emails})))
    if emit:
        emit({"type": "log", "message": f"published emails: read {len(sites)} site(s) and {len(links)} link page(s), "
                                        f"{len(emails)} address(es) shown"})
    return emails


def _set(c: dict) -> bool:
    """An account she marked as theirs, or one Hunt set itself by strong ties (tier "set"). Only these lead to sites
    read and handles guessed from: a namesake Hunt merely scored likely led to a stranger's site in the owner's self-test,
    and its address was kept as his."""
    return c.get("decision") == "him" or c.get("tier") == "set"


HANDLE_MOST = 16  # handle-built guesses checked
HANDLE_S = 15  # seconds they get together (GHunt runs at once take ~12 s on the host PC)
HANDLE_DOMAINS = ("gmail.com", "outlook.com", "icloud.com")
GMAIL_LOCAL = re.compile(r"[a-z0-9][a-z0-9.]{4,28}[a-z0-9]")  # Gmail's own rule: 6-30 letters, digits and dots
LOCAL = re.compile(r"[a-z0-9][a-z0-9._]{1,62}[a-z0-9]")
BRAND_BEFORE = ("real", "its", "the", "im", "official", "iam")  # how people build a personal-brand address from a handle
BRAND_AFTER = ("official", "tv", "media", "hq")


def handle_forms(h: str) -> list[str]:
    """A handle's address forms, likeliest first: as written, without dots and underscores, without digits, with its
    last word dropped (smith_media → smith), then the personal-brand forms (realX, Xofficial, Xtv …)."""
    flat = re.sub(r"[._]", "", h)
    words = [w for w in re.split(r"[._]+", h) if w]
    base = [h, flat, re.sub(r"\d+", "", h).strip("._"), re.sub(r"[._\d]", "", h)]
    if len(words) >= 2:
        base.append("".join(words[:-1]))
    core = re.sub(r"\d+$", "", flat) or flat
    brand = [] if len(core) < 3 else \
        [f"{c}{core}" for c in BRAND_BEFORE] + [f"{core}{c}" for c in BRAND_AFTER if not core.endswith(c)]  # never "officialx"
    return list(dict.fromkeys(f for f in base + brand if f))


def handle_guesses(handles: list[str], most: int = HANDLE_MOST) -> list[tuple[str, str, bool]]:
    """[(address, the handle it was built from, exact)], at most `most`: every Gmail form first (the handle as Gmail
    allows it, then its other forms, one handle at a time in turn), then Outlook and iCloud, the handle as written first."""
    hs = [x.lower().lstrip("@") for x in handles]
    tiers: list[list[tuple[str, str, bool]]] = [[], [], [], []]  # gmail as written, gmail forms, others as written, others forms
    per = {h: handle_forms(h) for h in hs}
    for i in range(max((len(f) for f in per.values()), default=0)):  # round-robin: each handle's likeliest forms first
        for h in hs:
            if i >= len(per[h]):
                continue
            f = per[h][i]
            for d in HANDLE_DOMAINS:
                if not (GMAIL_LOCAL if d == "gmail.com" else LOCAL).fullmatch(f) or (d == "gmail.com" and "." in f):
                    continue  # Gmail ignores dots: the flat form is the same mailbox
                exact = f == h or (d == "gmail.com" and f == re.sub(r"[._]", "", h))  # Gmail ignores dots, forbids "_"
                tiers[(d != "gmail.com") * 2 + (not exact)].append((f"{f}@{d}", h, exact))
    seen, out = set(), []
    for a in (x for t in tiers for x in t):
        if a[0] not in seen:
            seen.add(a[0])
            out.append(a)
    return out[:most]


def _brand(local: str, handle: str) -> str | None:
    """The personal-brand word when the address is one around their exact handle (realvellmedia → "real"), else None."""
    flat = re.sub(r"[._]", "", handle.lower())
    for core in dict.fromkeys([flat, re.sub(r"\d+$", "", flat)]):
        if len(core) >= 3:
            for c in BRAND_BEFORE:
                if local == c + core:
                    return c
            for c in BRAND_AFTER:
                if local == core + c and not core.endswith(c):
                    return c
    return None


def _bare_name(local: str, names: list[str]) -> bool:
    """The address is just their name (smith@, dorianvell@): strangers own those, so a matching name proves nothing."""
    flat = re.sub(r"[^a-z]", "", local.lower())
    parts = [[re.sub(r"[^a-z]", "", w.lower()) for w in pivot._words(n)] for n in names]
    return any(flat in {p[0], p[-1], "".join(p), p[0][0] + p[-1], p[0] + p[-1][0]} for p in parts if len(p) >= 2)


async def _from_handles(case, found: dict, names: list[str], handles: dict[str, str], pictures: list[str],
                        faces_of: list[tuple[str, str | None]]) -> set[str]:
    """Their own handles as addresses
    his handles): handle_guesses, Gmail asked of Google's account lookup (GHunt, nothing reaches the owner), Outlook and
    iCloud of the stage-1 silent checks only. A Google account showing their name (the address is their own handle, so a
    name is enough), the same picture, or their face (workplace.face_tie) makes it their email, searched as an email
    only under that label; anything else that exists is a possible email, a label never searched. Exact handles of a
    set account come first. Returns the addresses asked, so the name guesses don't ask them again."""
    import asyncio

    from . import emailfind, workplace
    if not handles or (CONFIRM is None and os.environ.get("HUNT_OFFLINE") == "1"):
        return set()
    shown = {e["value"] for e in found.values()}
    guesses = [g for g in handle_guesses(list(handles)) if g[0] not in shown]
    gmail = [a for a, _, _ in guesses if a.endswith("@gmail.com")]
    rest = [a for a, _, _ in guesses if not a.endswith("@gmail.com")]
    check = CONFIRM or emailfind.confirm
    try:
        google, said = await asyncio.wait_for(asyncio.gather(
            workplace.google_accounts(gmail) if gmail else asyncio.sleep(0, {}),
            (check(rest) if CONFIRM else check(rest, stage2=False)) if rest else asyncio.sleep(0, {})), HANDLE_S + 5)
    except TimeoutError:
        google, said = {}, {}
    rows = []  # (rank, key, entry): tied, then a brand form of their own handle, then the handle as written, then the rest
    for addr, h, exact in guesses:
        url = handles.get(h) or next(iter(handles.values()))
        brand = _brand(addr.split("@")[0], h)
        built = (f"'{brand}' with their own handle {h} on {url}, a common way to build a personal address" if brand else
                 f"its own handle {h} on {url}" if exact else f"a form of the handle {h} on {url}")
        tie, says = None, said.get(addr) or []
        if (a := google.get(addr)) is not None:
            who = a.get("fullname")
            if who and any(match.name_similarity(who, n) >= 90 for n in names) and \
                    (not _bare_name(addr.split("@")[0], names) or emailfind._middle_agrees(who, names)):
                tie = f"{emailfind.TIE} the name '{who}'"
            elif a.get("image") and pictures and await emailfind._same_picture(a["image"], pictures):
                tie = f"{emailfind.TIE} the same picture as one of their accounts"
            else:
                tie = await workplace.face_tie(case, faces_of, a.get("image"))
            says = [f"Google has an account for it{f' (named {chr(39)}{who}{chr(39)})' if who else ''}"]
        if tie:
            rows.append((0, (addr, url), {"value": addr, "source_url": url, "from_url": url, "handle_built": True,
                                          "why": f"email: {built}; {tie}"}))
        elif says:
            core = addr.split("@")[0].removeprefix(brand or "") if brand in BRAND_BEFORE else addr.split("@")[0].removesuffix(brand or "")
            # Google itself says the brand form of their own handle exists; never on a short stub or just their name
            # (realdorianvell from a Facebook vanity is a stranger's as often as theirs)
            strong = bool(brand) and a is not None and len(core) >= 5 and not _bare_name(core, names)
            rows.append((1 if strong else 2 if exact else 3, (addr, "possible"),
                         {"value": addr, "source_url": url, "from_url": url, "possible": True, "handle_built": True,
                          **({"strength": "strong"} if strong else {}),
                          "why": f"possible email{' (strong)' if strong else ''}: {built}; {'; '.join(says)}"}))
    for _, key, entry in sorted(rows, key=lambda r: r[0]):
        found.setdefault(key, entry)
    return {a for a, _, _ in guesses}


async def _possible(found: dict, subject: list[dict], handles: dict[str, str], pictures: list[str] = (),
                    skip: set[str] = frozenset()) -> None:
    """When their set accounts publish no address of their own: at most 10 likely addresses (their handles at the big
    providers; the name's forms when it isn't a common one), each checked only where asking never tells the owner
    (emailfind.confirm: Hunt's own email sources, staged). One that two checks confirm is a possible email naming both:
    a lead, never "theirs". search_found_emails then searches it like any address found on their pages."""
    from . import emailfind
    confirm = CONFIRM or emailfind.confirm
    if not handles or (CONFIRM is None and os.environ.get("HUNT_OFFLINE") == "1"):  # offline checks: no live reads
        return
    names = [s["value"] for s in subject if s["kind"] == "name"]
    shown = {e["value"] for e in found.values()}
    asked = [a for a in emailfind.candidates(names, list(handles)) if a not in shown and a not in skip]
    if not asked:
        return
    first = next(iter(handles.values()))
    said = await (confirm(asked) if CONFIRM else emailfind.confirm(asked, names=names, pictures=pictures, handles=list(handles)))
    for addr, says in emailfind.possible(said).items():
        from_url = handles.get(addr.split("@")[0], first)
        found.setdefault((addr, "possible"), {"value": addr, "source_url": from_url, "from_url": from_url, "possible": True,
                                              "why": "possible email: " + "; ".join(says)})


def _known_middle(case) -> list[str]:
    """The subject's name with the middle name Hunt has learned, when she typed only two words: from her documents and
    the records she marked (lockin._subject), the locked record, and records the lock-in scores strongly (name + age or
    town agree). Read here, after the records ran, so guesses get the first+middle initial+last forms untyped."""
    try:
        from .recordsmap import lockin
        sub = lockin._subject(case)
        if not (sub["first"] and sub["last"]):
            return []
        middles = [sub["middle"]]
        saved = lockin._saved(case) or {}
        middles.append(lockin.name_parts(saved.get("record_name") or saved.get("fullname") or "")[1])
        middles += [lockin.name_parts(c.get("record_name") or c.get("fullname") or "")[1]
                    for c in lockin.candidates(case) if c["score"] >= lockin.STRONG]
    except Exception:  # noqa: BLE001 - no records read: no middle name, never a broken email step
        return []
    first, last = sub["first"].title(), sub["last"].title()
    return list(dict.fromkeys(f"{first} {m.title()} {last}" for m in middles if m))


def _link_page(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return host in LINKINBIO and len(urlsplit(url).path.strip("/")) > 0


def _resumes(html: str, base: str) -> list[str]:
    """Résumé or CV PDFs the page links (at most 2)."""
    out = [urljoin(base, a["href"]) for a in BeautifulSoup(html, "html.parser").select("a[href]")
           if ".pdf" in a["href"].lower() and (RESUME.search(a["href"]) or RESUME.search(a.get_text(" ")))]
    return list(dict.fromkeys(out))[:2]


def _owned(src, url: str, name: str = "") -> list[dict]:
    """extract's contact facts on a page or document that are its owner's own (mine): not a footer, an agency's,
    "Brand deals:" or the platform's. [] when extract isn't there."""
    try:
        from . import extract
        page = extract.parse(src, url=url, name=name)
    except Exception:  # noqa: BLE001 - a page extract can't read gives nothing, never a crash
        return []
    return [f for f in page.get("facts", []) if f.get("mine") is True and f.get("kind") in ("email", "domain")]


def stored(case) -> list[dict]:
    """What collect() found so far: [{value, source_url, why, from_url}]."""
    return json.loads(case.meta(KEY) or "{}").get("emails", [])


def published(html: str, subject: list[dict]) -> list[str]:
    """The addresses a page shows (mailto: links and plain text) that are the subject's by the C13 rules."""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    shown = [unquote(a["href"][7:].split("?")[0]) for a in soup.select('a[href^="mailto:"]')]  # "mailto:%20x@y"
    lines = [" ".join(l.split()) for l in soup.get_text("\n").splitlines() if l.strip()]
    shown += [e for l in lines for e in pivot.EMAIL.findall(l)]
    out = []
    shown = [x.strip().lower() for x in shown if pivot.EMAIL.fullmatch(x.strip()) and not FILE.search(x.strip())]
    for e in dict.fromkeys(shown):
        line = " ".join(l for l in lines if e in l.lower()) or next((a.get_text(" ") for a in soup.select(f'a[href^="mailto:{e}" i]')), "")
        if not pivot._about_someone(line, e) and _theirs(e, line, subject):  # its own line: a page's lines aren't sentences
            out.append(e)
    return out


def registrant(rdap: dict, subject: list[dict]) -> list[str]:
    """A registrant or administrative contact's email from an RDAP answer, if it isn't a privacy or proxy service
    and the contact isn't someone other than the subject."""
    out = []

    def walk(entities):
        for ent in entities or []:
            card = {f[0]: f[3] for f in (ent.get("vcardArray") or [None, []])[1] if len(f) > 3}
            if {"registrant", "administrative"} & set(ent.get("roles", [])) and isinstance(card.get("email"), str):
                e, who = card["email"].strip().lower(), " ".join(str(card.get(k) or "") for k in ("fn", "org"))
                if pivot.EMAIL.fullmatch(e) and not PRIVACY.search(e + " " + who) and _theirs(e, who, subject, role_ok=not who.strip()):
                    out.append(e)
            walk(ent.get("entities"))
    walk(rdap.get("entities"))
    return list(dict.fromkeys(out))


def _theirs(email: str, context: str, subject: list[dict], role_ok: bool = True) -> bool:
    """C13: a role address, or one carrying the subject's name or handle, or shown beside the subject's name.
    Anyone else's (a staff member, a web designer) is never the subject's."""
    local = match._alnum(email.split("@")[0])
    names = [s["value"] for s in subject if s["kind"] == "name"]
    words = {w for n in names for w in match._clean(n).split() if len(w) >= 3} | \
        {match._alnum(s["value"]) for s in subject if s["kind"] == "username"}
    if any(w and w in local for w in words):
        return True
    if any(re.search(rf"\b{re.escape(w)}\b", match._clean(context)) for n in names for w in [match._clean(n)] if w):
        return True
    return role_ok and bool(ROLE.match(email.split("@")[0])) and not _names_someone(context, names)


def _names_someone(context: str, names: list[str]) -> bool:
    """The line names a person (two capitalised words) who isn't the subject: "Jane Roe, office manager: info@…"."""
    people = re.findall(r"\b[A-Z][a-z]+ [A-Z][a-z]+\b", context)
    return any(not any((c := match.compare_names(p, n)) and c[0] > 0 for n in names) for p in people)


def _own_site(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return bool(host) and not people_search.host_of(url) \
        and not any(host == p or host.endswith("." + p) for p in PLATFORMS)


def _home(url: str) -> str:
    s = urlsplit(url)
    return f"{s.scheme or 'https'}://{s.netloc}/"


def _contact_link(html: str, base: str) -> str | None:
    """The page's own contact or about link, on the same site."""
    host = urlsplit(base).hostname
    for a in BeautifulSoup(html, "html.parser").select("a[href]"):
        url = urljoin(base, a["href"]).split("#")[0]
        if urlsplit(url).hostname == host and url.rstrip("/") != base.rstrip("/") and \
                (CONTACT.search(urlsplit(url).path) or CONTACT.search(a.get_text(" "))):
            return url
    return None


def _domain(host: str) -> str | None:
    # ponytail: the last two labels, so "shop.example.co.uk" asks for "co.uk" and RDAP answers 404; use the public
    # suffix list if a site under a two-part suffix matters.
    parts = host.lower().removeprefix("www.").split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else None
