"""Every page and document Hunt reads, as compact typed JSON with provenance: the investigator (detective.py, the case
board) reads facts, not raw HTML or PDF text.

    page = await extract.read("https://…" | Path | bytes, url=…)   # → Page (see schema.py), cached by content
    extract.parse(html_or_bytes, url=…)                              # the same, readers only: no model, no cache, no fetch
    extract.diff(old_page, new_page)                                 # what changed since the last look (monthly rechecks)
    extract.brief(page)                                              # the facts as a few short lines for a model's prompt

Readers run cheapest first and the model only fills what they left: meta tags, schema.org JSON-LD, the page's own
embedded JSON, the social title/description rule, result tables, then the main text's labelled lists and patterns;
documents through their text layer, OCR, and intake's TLO and sheet parsers.
"""

import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path

from .. import intake
from . import docs, model as llm, places as placesmod, text as textmod, web
from .image import image_text  # noqa: F401  (text in photos and video frames: plates, signs, business names)
from .comments import comments  # noqa: F401  (a comment thread: relations said aloud, birthday wishes, places)
from .speech import transcript, transcripts  # noqa: F401  (what a video says aloud, with its second)
from .bio import bio  # noqa: F401  (a bio or About text, line by line)
from .family import obituary, survivors  # noqa: F401  (an obituary's family, funeral home and town)
from .life import routines, vehicles  # noqa: F401  (an account's vehicles and routines, from its posts)
from . import contact as contactmod, resume as resumemod
from .resume import resume  # noqa: F401  (a CV's name, employers and schools with their years)
from .story import life_story  # noqa: F401  (a creator's own videos read by the model: their life story as quoted facts)
from .story import parts as story_parts, stored as story_stored  # noqa: F401  (those facts in the report's own fields)
from .seen import vehicles_seen  # noqa: F401  (vehicles in their own photos and video frames, read by the describer)


async def story(posts: list[dict], subject: dict | None = None, budget_s: float = 150) -> list[dict]:
    """creator mode's call (collect.learn_from_own): life_story's facts for the creator's own posts (posts.list_posts
    rows). The last run's stats are on story.stats. `subject` ({names, handles}) tells their own posts from ones others
    wrote on their page."""
    facts, story.stats = await life_story(posts, budget_s=budget_s, subject=subject)  # subject: who wrote what on their page
    return facts
story.stats = {}  # noqa: E305
from .leads import from_posts, leads  # noqa: F401  (every fact as a dig lead for steer; an account's posts as facts)
from .contact import contacts, deobfuscate  # noqa: F401  (emails, phones, accounts, domains, each mine or not)
from .schema import KINDS, SINGLE, TYPES, fact  # noqa: F401  (the contract, re-exported)

VERSION = 5  # bump when a reader changes what it returns: cached pages from older readers are read again
TEXT_KEEP = 6000  # characters of main text kept inline on a cached page; the whole text is in page["text_file"] (full_text())
SOCIAL = web.SOCIAL_HOSTS
POST_PATH = re.compile(r"/(p|reel|reels|tv|video|status|posts|watch|shorts|photo|story|permalink)(/|\.php|\?|$)")
OBIT = re.compile(r"(?i)\b(obituary|passed away|survived by|survivors include|preceded in death|predeceased|leaves to mourn|"
                  r"funeral (?:home|service)|celebration of life|in loving memory|visitation will be|went home to be with)\b")
PERSON = re.compile(r"(?i)\b(relatives|associates|previous addresses|possible relatives|address history|phone numbers|related to|has lived in)\b")
RECORD = re.compile(r"(?i)\b(case (?:number|no\.?)|defendant|plaintiff|docket|parcel|booking|inmate|charges?|owner name|grantor|grantee)\b")
EXPECT = {"profile": ["name", "handle", "bio"], "person": ["name", "age", "home", "address", "phone", "relative"],
          "obituary": ["name", "age", "birth", "death", "home", "relative"], "article": ["title", "published", "author"],
          "document": ["name", "birth", "address", "phone"], "post": [], "record": [], "data": [], "page": ["employer", "home"]}  # an about page


def _host(url: str) -> str:
    return re.sub(r"^(www|m|mobile)\.", "", (url.split("/")[2] if "://" in url else "").lower().split(":")[0])


def _site(url: str) -> str | None:
    h = _host(url)
    return next((s.split(".")[0] for s in SOCIAL if h == s or h.endswith("." + s)), h or None)


def _school(f: dict) -> dict:
    """Every school as {name, level, ...}, whichever reader found it."""
    if f["kind"] == "school" and isinstance(f["value"], str):
        from .bio import school_value
        return {**f, "value": school_value(f["value"])}
    return f


def _dedupe(facts: list[dict]) -> list[dict]:
    """One fact per (kind, value), the most certain reader's; a kind's values ordered most certain first."""
    best = {}
    for f in facts:
        if f["value"] in (None, "", [], {}):
            continue
        key = (f.get("person"), f["kind"], json.dumps(f["value"], sort_keys=True, default=str).lower() if not isinstance(f["value"], str)
               else " ".join(f["value"].lower().split()))
        if key not in best or f["confidence"] > best[key]["confidence"]:
            best[key] = f
    order = {k: i for i, k in enumerate(KINDS)}
    return sorted(best.values(), key=lambda f: (order.get(f["kind"], 99), -f["confidence"]))


def _type(kind: str, url: str, raw: dict, ld_types: set, body: str, facts: list[dict]) -> str:
    if kind == "json":
        return "data"
    if kind != "html":
        return "document"
    social = any(_host(url) == s or _host(url).endswith("." + s) for s in SOCIAL)
    if social:
        return "post" if POST_PATH.search(url.split("://")[-1].split("/", 1)[-1] if "/" in url else "") else "profile"
    if OBIT.search(body[:4000]) or OBIT.search(raw.get("title", "")):
        return "obituary"
    if any("Article" in t or t == "BlogPosting" for t in ld_types) or raw.get("og:type") == "article" or raw.get("article:published_time"):
        return "article"
    if sum(1 for f in facts if f["kind"] == "record") >= 1 and RECORD.search(body[:6000]):
        return "record"
    if PERSON.search(body) and any(f["kind"] in ("relative", "address", "age") for f in facts):
        return "person"
    if "Person" in ld_types or "ProfilePage" in ld_types or raw.get("og:type") == "profile":
        return "profile"
    return "page"


PERSONAL = {"name", "handle", "alias", "age", "birth", "birthday", "death", "bio", "job_title", "employer", "school", "home",
            "address", "phone", "email", "link", "physical", "vehicle", "followers", "following", "posts_count", "likes",
            "verified", "private", "joined", "post", "case_number", "claim", "mention", "tagged_person", "place"}


def _about(page: dict) -> None:
    """Who each fact describes, apart from how sure the reader is: "subject" (the one person the page is about: the
    profile's owner, the obituary's person, a people-search card, a document's subject), "other" (a relative's or
    associate's own details), "unknown" (page facts, articles, records, API data, a results list's listings: which
    listing is the claimant is the investigator's call). extract never knows the case's subject; steer matches."""
    one = page["type"] in ("profile", "post", "person", "obituary", "document")
    for f in page["facts"]:
        if f["kind"] in ("relative", "associate") or f["kind"] == "place" and f["value"].get("role") == "relative":
            f["about"] = "other"
        elif f["kind"] == "address" and page["type"] in ("obituary", "post"):
            f["about"] = "unknown"  # an obituary's street address is the chapel's
        elif one and f.get("person") is None and f["kind"] in PERSONAL:
            f["about"] = "subject"
        else:
            f.setdefault("about", "unknown")


def _views(page: dict) -> dict:
    """The page-level types, built from the facts (indexes into page.facts as `f`)."""
    _about(page)
    fs = page["facts"]
    prof = {}
    for i, f in enumerate(fs):
        if f["kind"] in SINGLE and f["kind"] not in prof:
            prof[f["kind"]] = f["value"]
    page["profile"] = prof
    page["relatives"] = [{**f["value"], "f": i} for i, f in enumerate(fs) if f["kind"] in ("relative", "associate")
                         and isinstance(f["value"], dict)]
    page["places"] = [{**f["value"], "f": i} for i, f in enumerate(fs) if f["kind"] == "place"]
    page["records"] = [{**f["value"], "f": i} for i, f in enumerate(fs) if f["kind"] == "record"]
    page["posts"] = [{**f["value"], "f": i} for i, f in enumerate(fs) if f["kind"] == "post"]
    people = {}  # a results page: one per listing (facts carry `person`); else the page's one person
    for i, f in enumerate(fs):
        if f.get("person") is not None:
            people.setdefault(f["person"], []).append(i)
    if not people and page["type"] in ("person", "obituary", "document") and prof.get("name"):
        people = {0: [i for i, f in enumerate(fs) if f["kind"] in ("name", "age", "birth", "death", "home", "relative")]}
    page["people"] = []
    for _, idx in sorted(people.items()):
        p = {"f": idx}
        for i in idx:
            k, v = fs[i]["kind"], fs[i]["value"]
            if k in ("name", "age", "birth", "death", "home") and k not in p:
                p[k] = v
            elif k == "relative" and isinstance(v, dict):
                p.setdefault("relative_names", []).append(v.get("name"))
        page["people"].append(p)
    return page


def _ckey(f: dict) -> tuple:
    v = f["value"]
    return (f["kind"], f"{v.get('platform')}:{str(v.get('handle')).lower()}" if isinstance(v, dict) else str(v).lower())


def _contacts(facts, ptype, url, raw, ld_types, body, html, heading) -> list[dict]:
    """Emails (disguised ones too), phones with their region, accounts and domains from the page's text, its bio, its
    meta description and its links; each `mine` when the page's own owner states it (contact.owner), never when it sits
    in a comment, a footer or a credit (contact.others)."""
    title = raw.get("title") or raw.get("og:title") or heading or ""
    own = resumemod.looks_like_cv(body) if ptype == "document" else contactmod.owner(ptype, title, ld_types, heading, body)
    texts = [(body, "text")] + [(f["value"], "bio") for f in facts if f["kind"] == "bio" and isinstance(f["value"], str)] + \
        [(raw[k], f"meta {k}") for k in ("description", "og:description") if raw.get(k)]
    if html:
        texts.append(("\n".join(h.replace("mailto:", "") for h in re.findall(r"""href=["']((?:https?://|mailto:)[^"'#\s]+)""", html)), "link"))
    elsewhere = contactmod.contacts(contactmod.others(html), url, False, "comments or footer") if html else []
    not_theirs = {_ckey(f) for f in elsewhere}
    found = {_ckey(f): f for f in elsewhere}  # a commenter's email, the platform's help address: on the page, not theirs
    host = re.sub(r"^(?:www|m)\.", "", url.split("://")[-1].split("/")[0].lower()) if url.startswith("http") else ""
    if own and ptype == "page" and host and "." in host and host not in contactmod.SITE_HOSTS and not any(host.endswith("." + h) for h in contactmod.SITE_HOSTS) \
            and not contactmod.PROFILE_URL.match(url):
        found[("domain", host)] = fact("domain", host, url, "the page's own address", "meta", 0.7) | {"mine": True, "url": url}
    for t, where in texts:
        for f in contactmod.contacts(t, url, own, where) if t else []:
            if _ckey(f) in not_theirs:
                f["mine"] = False
            k = _ckey(f)
            if k not in found or found[k].get("mine") and f.get("mine") is False or found[k]["where"] == "the page's own address":
                found[k] = f
    for f in facts:  # a reader already gave this one: it keeps its own quote and gets the owner's mark
        if f["kind"] in ("email", "phone", "account", "domain") and (c := found.pop(_ckey(f), None)):
            f["mine"] = c["mine"]
            if c.get("region"):
                f["region"] = c["region"]
        elif f["kind"] in ("email", "phone", "account", "domain"):
            f.setdefault("mine", own)
    return facts + list(found.values())


def parse(src, url: str = "", name: str = "") -> dict:
    """A page or document (HTML text, or a file's bytes) → Page, readers only."""
    t0 = time.monotonic()
    data = src.encode() if isinstance(src, str) else bytes(src)
    loaded = docs.load(data, name or url)
    url = url or loaded.get("url") or name or ""
    facts, raw, ld_types, body, extra, heading = [], {}, set(), "", {}, None
    if loaded["kind"] == "html":
        page_html = loaded["html"]
        m, raw = web.from_meta(page_html)
        lds, ld_types = web.from_ld(page_html)
        body = intake.strip_ssn(web.main_text(page_html))
        heading = web.heading(page_html)
        facts = lds + web.from_embedded(page_html) + web.social(raw, url) + m + web.from_tables(page_html) + \
            textmod.read(body) + web.links(page_html, url) + \
            [{**f, "where": f"meta {k}", "by": "meta", "quote": v} for k in ("og:description",) if (v := raw.get(k))
             for f in textmod.facts(v) if f["kind"] not in ("age", "mention")]
        url = url or raw.get("canonical") or raw.get("og:url") or ""
    elif loaded["kind"] == "json":  # a source's own data: only the generic account/post rule, never the sheet's labels
        body = loaded["text"]
        facts = web.from_embedded(f'<script type="application/json" id="data">{body}</script>')
    else:
        body = intake.strip_ssn(loaded["text"])  # never read, stored or shown
        by = loaded["by"]
        if intake.is_tlo(body):
            extra["doc_kind"], facts = "tlo", docs.tlo(body, f"{by} text")
        elif docs.looks_like_sheet(body):
            extra["doc_kind"], facts = "sheet", docs.sheet(body, f"{by} text")
        else:
            extra["doc_kind"], facts = "other", []
        if extra["doc_kind"] == "other":  # a TLO or a sheet is read by its own parser; the patterns only add noise there
            facts += textmod.read(body)
        if by == "ocr":  # an OCR read can misspell: no OCR fact is as sure as a text layer's
            facts = [{**f, "confidence": round(min(f["confidence"], 0.6), 2), "by": f"{f['by']}+ocr"} for f in facts]
        extra["pages"] = loaded.get("page_count") or len(loaded.get("pages") or [])
    ptype = _type(loaded["kind"], url, raw, ld_types, body, facts)
    if ptype in ("profile", "post"):  # the bio line by line (employer @handle, degree, cross-links), and an About page's text
        texts = [f["value"] for f in facts if f["kind"] == "bio" and isinstance(f["value"], str)] + ([body] if ptype == "profile" else [])
        facts += [{**f, "where": f"bio: {f['where']}"} for t in texts for f in bio(t, url=url)]
    facts = [_school(f) for f in facts]
    if ptype == "obituary":  # its family comes from text's survivors already: add the funeral home and the deceased's town
        facts += [f for f in obituary(body) if f["kind"] != "relative"]
    if ptype == "document" and resumemod.looks_like_cv(body):  # a CV: its own reader, not the generic lists' guesses
        facts = [f for f in facts if f["kind"] not in ("employer", "job_title", "school", "name")] + resume(body)
        extra["doc_kind"] = "cv"
    facts = _contacts(facts, ptype, url, raw, ld_types, body, loaded.get("html") if loaded["kind"] == "html" else None, heading)
    page = {"url": url, "type": None, "site": _site(url) if url.startswith("http") else None, "title": None,
            "read_at": datetime.now().astimezone().isoformat(timespec="seconds"), "sha256": hashlib.sha256(data).hexdigest(),
            "reader": VERSION, "facts": _dedupe(placesmod.derive(facts, ptype)),  # places first: each keeps its own quote
            "text": body}  # the source's own words, whole: facts never replace the page
    page["type"] = _type(loaded["kind"], url, raw, ld_types, body, page["facts"])
    if page["type"] == "document":
        page["document"] = {"kind": extra.get("doc_kind"), "pages": extra.get("pages"), "read_by": loaded.get("by")}
    if page["type"] in ("person", "obituary", "profile") and not any(f["kind"] == "name" for f in page["facts"]) \
            and heading and re.fullmatch(textmod.NAME, heading):
        page["facts"].insert(0, fact("name", heading, heading, "heading", "text", 0.8) | {"url": url, "read_at": page["read_at"]})
    if page["type"] == "profile" and not any(f["kind"] == "home" for f in page["facts"]):
        lines = [ln.strip() for ln in body.splitlines()[:6] if ln.strip()]
        loc = next((ln for ln in lines if re.fullmatch(r"[A-Z][\w .'-]+,\s*[A-Z][A-Za-z ]+(?:,\s*(?:United States|USA|US))?", ln)), None)
        if loc:  # LinkedIn and others: a location line alone under the name is where the profile says they are
            page["facts"].append(fact("home", loc, loc, "text location line", "text", 0.75) | {"url": url, "read_at": page["read_at"]})
    if page["type"] == "profile" and not any(f["kind"] == "name" for f in page["facts"]) and raw.get("og:title"):
        nm = re.split(r"\s+[|•·-]\s+", raw["og:title"])[0].strip()  # "Port Alder Rowing Club | Facebook" → the name
        if nm and nm.lower() not in ("instagram", "tiktok", "facebook", "x", "log in", "login"):
            page["facts"].insert(0, fact("name", nm, raw["og:title"], "meta og:title", "recipe", 0.7) | {"url": url, "read_at": page["read_at"]})
    for f in page["facts"]:  # an embedded post without its own link is the page's post
        if f["kind"] == "post" and not f["value"].get("url") and f["value"].get("id") and f["value"]["id"] in url:
            f["value"]["url"] = url
    if page["type"] == "obituary" and (m := textmod.OBIT_DATES.search(body)):
        for kind, d in (("birth", textmod.iso(m[1])), ("death", textmod.iso(m[2]))):
            if d and not any(f["kind"] == kind for f in page["facts"]):
                page["facts"].append(fact(kind, d, m[0], f"text @{m.start()}", "text") | {"url": url, "read_at": page["read_at"]})
        page["facts"] = _dedupe(page["facts"])
    page["facts"] = _dedupe(placesmod.derive(page["facts"], page["type"]))  # every place, with its role and date
    for f in page["facts"]:
        f.pop("role", None), f.pop("place_quote", None)
        f.pop("city", None) if f["kind"] != "place" else None
        f["url"], f["read_at"] = url, page["read_at"]
    page["title"] = next((f["value"] for f in page["facts"] if f["kind"] == "title"), None) or raw.get("title")
    for f in page["facts"]:
        f["url"], f["read_at"] = url, page["read_at"]
    page["missing"] = [k for k in EXPECT[page["type"]] if not any(f["kind"] == k for f in page["facts"])]
    page["size"] = {"raw": len(data), "text": len(body), "brief": 0}
    page["seconds"] = round(time.monotonic() - t0, 3)
    _views(page)
    page["size"]["brief"] = len(brief(page))
    return page


ATTRS = {"fullname": "name", "name": "name", "username": "handle", "bio": "bio", "biography": "bio", "description": "bio",
         "location": "home", "follower_count": "followers", "followers": "followers", "following_count": "following",
         "following": "following", "posts_count": "posts_count", "media_count": "posts_count", "is_private": "private",
         "private": "private", "is_verified": "verified", "verified": "verified", "links": "link", "website": "link",
         "employer": "employer", "headline": "job_title", "email": "email", "emails": "email", "phone": "phone",
         "phones": "phone", "birthday": "birth", "created_at": "joined"}


def from_finding(url: str, attrs: dict, site: str = "") -> list[dict]:
    """A source's own structured answer (a finding's attrs) as facts: a thin adapter, no reading again. Clues stay clues."""
    out = []
    for k, kind in ATTRS.items():
        v = attrs.get(k)
        for x in v if isinstance(v, list) else [v]:
            if x in (None, "", [], {}) or isinstance(x, (dict, list)):
                continue
            if kind in ("followers", "following", "posts_count"):
                x = web.number(x)
                if x is None:
                    continue
            out.append(fact(kind, x, str(x), f"finding attrs.{k}", f"source:{site or _site(url) or 'source'}", 0.85)
                       | {"url": url, "read_at": attrs.get("read_at") or attrs.get("seen_at")})
    for k in ("bio", "biography", "description", "about"):  # the bio line by line: its employer, degree, cross-links ...
        if isinstance(attrs.get(k), str) and attrs[k].strip():
            out += [{**f, "read_at": attrs.get("read_at") or attrs.get("seen_at"), "about": "subject"}
                    for f in bio(attrs[k], url=url, site=site) if f["kind"] != "bio"]
    return _dedupe([_school({**f, "url": f.get("url") or url}) for f in out])  # derived places came without one


def brief(page: dict, most: int = 40, chars: int = 2400) -> str:
    """The page as a model should read it: what it is, then one line per fact ([n] kind: value « quote »), most certain
    first; at most `most` facts and about `chars` characters (~chars/4 tokens), saying how many were left out."""
    head = f"{page['type']} {page.get('site') or ''} {page['url']}".strip()
    lines, size, shown = [head], len(head), 0
    for i, f in enumerate(page["facts"][:most]):
        if size > chars:
            break
        shown += 1
        v = f["value"] if isinstance(f["value"], (str, int, float, bool)) else json.dumps(
            {k: x for k, x in f["value"].items() if k not in ("media",)}, ensure_ascii=False, separators=(",", ":"))
        q = f" «{f['quote'][:120]}»" if f.get("quote") and str(f["value"]) not in f["quote"][:len(str(f['value'])) + 40] else ""
        lines.append(f"[{i}] {f['kind']}: {str(v)[:200]}{q}")
        size += len(lines[-1]) + 1
    if len(page["facts"]) > shown:
        lines.append(f"… {len(page['facts']) - shown} more facts on the page (full list in page.facts, its text in page.text_file)")
    if page.get("missing"):
        lines.append("not on the page: " + ", ".join(page["missing"]))
    return "\n".join(lines)


def _handle_of(url: str) -> str | None:
    path = [x for x in re.sub(r"^https?://[^/]+", "", url).split("/") if x]
    return path[0].lstrip("@").lower() if path and path[0] not in ("in", "p", "profile.php", "user", "u") else \
        (path[1].lower() if len(path) > 1 and path[0] in ("in", "user", "u") else None)


def facts_for(url: str, extra: list[dict] = ()) -> list[dict]:
    """Every fact about one account across the pages extract has read: its own page's facts, and on any other page a
    link to it, its handle tagged or mentioned, or a relative fact whose account is it (a commenter). `extra`: facts the
    caller holds (from_finding(), comments()) merged in. Surest first, one per (kind, value); each keeps its own url."""
    from ..match import norm_url
    key, handle = norm_url(url), _handle_of(url)
    out = [f for f in extra if norm_url(f.get("url") or "") == key or norm_url(str((f.get("value") or {}).get("account_url") or "")
                                                                                  if isinstance(f.get("value"), dict) else "") == key]
    # shortcut: reads every cached URL's last page; an index by handle and link once the cache holds thousands of pages
    for p in (_dir() / "urls").glob("*.json"):
        try:
            page = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        except (ValueError, OSError):
            continue
        own = norm_url(page.get("url") or "") == key
        for f in page["facts"]:
            v = f["value"]
            if own:
                out.append(f)
            elif f["kind"] == "link" and norm_url(str(v)) == key:
                out.append(f)
            elif handle and f["kind"] in ("mention", "tagged_person", "handle") and \
                    str(v.get("handle") if isinstance(v, dict) else v).lstrip("@").lower() == handle and page["type"] != "profile":
                out.append(f)
            elif isinstance(v, dict) and v.get("account_url") and norm_url(v["account_url"]) == key:
                out.append(f)
    return _dedupe(out)


KEEP = ("name", "handle", "relative", "place", "employer", "school", "email", "phone", "birth", "birthday", "case_number",
        "alias", "claim", "account", "degree", "city", "hometown", "nickname")  # steer's must-survive kinds (city, hometown,
# nickname: the dig's own names for a current place, a hometown and a nickname) (a place only when current, an account only the
# subject's: a handle their bio links to); trimmed last


def digest(facts: list[dict], tokens: int = 600) -> str:
    """Facts from any number of pages as a few short lines for a model's working notes: one per (kind, value), surest
    first, grouped by kind; each line ends with [uN], its source url listed once at the end. Under `tokens`
    (≈ chars / 4): the must-keep kinds go in first, the rest while room is left; the last line says what was left out."""
    def must(f):
        v = f["value"] if isinstance(f["value"], dict) else {}
        return f["kind"] in KEEP and (f["kind"] != "place" or v.get("role") == "lives" or v.get("when") == "current") \
            and f.get("about") != "unknown" and (f["kind"] != "account" or f.get("about") == "subject") \
            or f["kind"] == "handle" and f.get("about") == "subject"
    # facts from outside extract (the dig's learned list in worknotes: {kind, value, quote, url}) carry no confidence
    facts = _dedupe([{"confidence": 0.5, **f} for f in facts if isinstance(f, dict) and f.get("kind")
                     and f.get("value") not in (None, "", [], {})])
    order = {k: i for i, k in enumerate(KINDS)}

    def text(f):
        v = f["value"]
        if isinstance(v, dict):
            v = ", ".join(f"{k}={x}" for k, x in v.items() if x not in (None, "", False) and k not in ("media", "px", "box", "f"))
        q = f.get("quote") or ""
        return f"{f['kind']}: {str(v)[:160]}" + (f" «{q[:80]}»" if q and str(f["value"])[:40] not in q else "")
    chosen, size = [], 0
    for f in sorted(facts, key=lambda f: (not must(f), -f["confidence"])):
        n = len(text(f)) + 6  # " [uN]" and the newline
        if chosen and size + n > tokens * 4:
            continue
        chosen.append(f)
        size += n
    chosen.sort(key=lambda f: (order.get(f["kind"], 99), -f["confidence"]))
    urls = {}
    lines = [f"{text(f)} [u{urls.setdefault(f.get('url') or '', len(urls) + 1)}]" for f in chosen]
    lines += [f"[u{n}] {u}" for u, n in urls.items()]
    if len(chosen) < len(facts):
        lines.append(f"({len(facts) - len(chosen)} less certain facts left out to stay under {tokens} tokens)")
    return "\n".join(lines)


def _key(f: dict) -> tuple:
    return f["kind"], json.dumps(f["value"], sort_keys=True, default=str).lower()


def diff(old: dict | None, new: dict) -> dict:
    """What a page says now that it didn't at the last read: {since, added, removed, changed: [{kind, before, after}]}.
    A single-valued kind (followers, bio, home …) that moved is `changed`, not an add and a remove."""
    if not old:
        return {"since": None, "added": new["facts"], "removed": [], "changed": []}
    before = {_key(f): f for f in old["facts"]}
    after = {_key(f): f for f in new["facts"]}
    added = [f for k, f in after.items() if k not in before]
    removed = [f for k, f in before.items() if k not in after]
    changed = []
    for kind in SINGLE:
        a = [f for f in removed if f["kind"] == kind]
        b = [f for f in added if f["kind"] == kind]
        if a and b:
            changed.append({"kind": kind, "before": a[0]["value"], "after": b[0]["value"], "quote": b[0]["quote"],
                            "where": b[0]["where"]})
            removed.remove(a[0])
            added.remove(b[0])
    return {"since": old["read_at"], "added": added, "removed": removed, "changed": changed}


WATCH = ("name", "handle", "alias", "bio", "home", "place", "address", "employer", "job_title", "school", "relative",
         "associate", "phone", "email", "link", "followers", "following", "posts_count", "private", "verified", "birthday",
         "birth", "death", "record")  # what a recheck reports; page dressing (title, image, description, ads) never


def _said(v) -> str:
    if isinstance(v, dict):
        if "role" in v and "place" in v:
            return f"{v['place']} ({v['role']})"
        if v.get("address"):
            return str(v["address"])
        return ", ".join(str(x) for k, x in v.items() if x not in (None, "", False) and k in ("name", "relation", "address", "city",
                                                                                           "month", "day", "place"))
    return f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) else str(v)


def changes_text(changes: dict | None, seen: str | None = None) -> list[str]:
    """diff()'s changes as plain sentences for the case's activity and the report: what the page says now and said at the
    last look, with both dates, never why. [] when nothing the recheck watches changed."""
    if not changes or not changes.get("since"):
        return []
    def long(d):  # "December 5, 2026": every date written out with its year (the court rule), never ISO
        try:
            x = datetime.fromisoformat(str(d)[:10])
            return f"{x:%B} {x.day}, {x.year}"
        except ValueError:
            return str(d)
    was, now = long(changes["since"]), long(seen) if seen else "now"
    label = lambda k: {"posts_count": "posts", "home": "where the page says they live", "bio": "the bio"}.get(k, k.replace("_", " "))
    out = [f"{label(c['kind']).capitalize()}: {_said(c['after'])} on {now} (was {_said(c['before'])} on {was})."
           for c in changes.get("changed", []) if c["kind"] in WATCH]
    # a place derived from an address, home, employer or relative is already said by that fact's own line
    told = lambda f: f["kind"] in WATCH and (f["kind"] != "place" or (f["value"] or {}).get("role") in ("from", "born", "visited"))
    out += [f"New on the page since {was}: {label(f['kind'])} {_said(f['value'])}." for f in changes.get("added", []) if told(f)]
    out += [f"No longer on the page since {was}: {label(f['kind'])} {_said(f['value'])}." for f in changes.get("removed", []) if told(f)]
    return out


def _dir() -> Path:
    from ..case import HOME
    d = HOME / "extract"
    (d / "pages").mkdir(parents=True, exist_ok=True)
    (d / "urls").mkdir(parents=True, exist_ok=True)
    return d


def _url_file(url: str) -> Path:
    return _dir() / "urls" / (hashlib.sha1(url.encode()).hexdigest() + ".json")


def full_text(page: dict) -> str:
    """The page's whole main text (a cached page keeps TEXT_KEEP characters inline and the rest in its text_file)."""
    f = page.get("text_file")
    return Path(f).read_text(encoding="utf-8") if f and Path(f).exists() else page.get("text", "")


def last(url: str) -> dict | None:
    """The last page read from `url`, or None."""
    p = _url_file(url)
    return json.loads(p.read_text(encoding="utf-8", errors="replace")) if url and p.exists() else None


async def _fetch(url: str) -> bytes:
    """One logged-out GET through the exits budget, like every live read."""
    import httpx

    from .. import exits, public

    async def go(e):
        async with httpx.AsyncClient(proxy=e.proxy, timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as c:
            r = await c.get(url)
        if r.status_code in (403, 429):
            raise exits.Blocked(f"answered {r.status_code}")
        r.raise_for_status()
        return r.content
    return await exits.arun(public.site(url) or "web", go)


async def read(src=None, *, url: str = "", name: str = "", model: bool = True, cache: bool = True) -> dict:
    """A URL, a file path, HTML text or bytes → Page. Cached by content (and reader version); `changes` is the diff
    against the last read of the same url. `model` fills only what the readers left (page.missing), quoting the text."""
    if isinstance(src, str) and src.startswith(("http://", "https://")) and not url:
        url, src = src, None
    if src is None:
        src = await _fetch(url)
    elif isinstance(src, Path) or isinstance(src, str) and len(src) < 1000 and "\n" not in src and Path(src).exists():
        name = name or str(src)
        src = Path(src).read_bytes()
    data = src.encode() if isinstance(src, str) else bytes(src)
    sha = hashlib.sha256(data).hexdigest()
    cached = _dir() / "pages" / f"{sha}-{VERSION}-{int(model)}.json" if cache else None
    if cached and cached.exists():
        page = json.loads(cached.read_text(encoding="utf-8", errors="replace"))
        page["cached"] = True
        if url and page["url"] != url:
            page["url"] = url
        return page
    page = parse(data, url=url, name=name)
    if model and page["missing"]:
        found, stats = await llm.fill(page["text"], page["missing"])
        for f in found:
            f["url"], f["read_at"] = page["url"], page["read_at"]
        page["facts"] = _dedupe(placesmod.derive(page["facts"] + found, page["type"]))
        page["model"] = stats
        page["missing"] = [k for k in page["missing"] if not any(f["kind"] == k for f in found)]
        _views(page)
        page["size"]["brief"] = len(brief(page))
    return _store(page, cached) if cache else page


def _store(page: dict, cached: Path) -> dict:
    """The shared cache: the page by content hash, its whole main text beside it, and the last read per URL with `changes`
    (the diff against the read before)."""
    prev = last(page["url"]) if page["url"] else None
    page["changes"] = diff(prev, page) if prev else None
    text_file = _dir() / "text" / f"{page['sha256']}.txt"  # the whole main text, for what the schema has no slot for
    text_file.parent.mkdir(exist_ok=True)
    text_file.write_text(page["text"], encoding="utf-8")
    page["text_file"], page["text_truncated"] = str(text_file), len(page["text"]) > TEXT_KEEP
    page["text"] = page["text"][:TEXT_KEEP]
    cached.write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    if page["url"]:
        _url_file(page["url"]).write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
    return page


def keep(src, url: str, name: str = "") -> dict | None:
    """For a reader that already has the page (people-search, records, obituaries, news): parse it and keep it in the
    shared cache, synchronously, with no model and no fetch. Never raises: a reader's own output must never depend on
    extract. → the Page (with `changes` since the last read of `url`), or None if it couldn't be read."""
    try:
        data = src.encode() if isinstance(src, str) else bytes(src)
        cached = _dir() / "pages" / f"{hashlib.sha256(data).hexdigest()}-{VERSION}-0.json"
        if cached.exists():
            return json.loads(cached.read_text(encoding="utf-8", errors="replace")) | {"cached": True}
        return _store(parse(data, url=url, name=name), cached)
    except Exception:  # noqa: BLE001  extract is an extra for the reader that calls it
        return None
