"""The report screen's data (hunt/static/v2/screens/report.js, the project notes): the case's person in one response,
built from the handlers the classic app already uses, so both say the same thing. Family comes from /people; the
exports are the existing /report.{html,pdf,json} and /evidence.zip.
"""

import json
from collections import Counter
from datetime import date

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from starlette.exceptions import HTTPException

from .. import extension, report as reportmod, watch
from ..app import _body, _case, _posts, get_person, get_timeline, get_worklist
from ..posts import needs_signin
from .lists import _saved
from .results import person_name


def _key(url: str | None) -> str | None:
    """One name for an account however its URL is written, on the login-walled platforms."""
    acct = extension.account_of(url) if url else None
    return extension.where(acct) if acct else None


def _facts(profile: dict, name: str) -> list[dict]:
    """Overview's facts: only what the accounts and records judged to be them show, each with its sources."""
    out = []

    def add(label, items):
        if items:
            out.append({"k": label, "v": " · ".join(str(f["value"]) for f in items),
                        "sources": list(dict.fromkeys(s for f in items for s in f["sources"]))})

    fold = lambda n: " ".join(sorted(str(n).lower().split()))
    add("Also known as", [f for f in profile["names"] if fold(f["value"]) != fold(name)][:4])
    if profile["born"]:
        year, born = date.today().year, profile["born"][0]
        out.append({"k": "Age", "v": f"{year - born['value'] - 1} or {year - born['value']}, born {born['value']}",
                    "sources": born["sources"]})
    add("Lives in", profile["places"][:1])
    add("Previously", profile["places"][1:4])
    add("Phone", profile["phones"][:3])
    add("Email", profile["emails"][:3])
    add("Usernames", profile["usernames"][:6])
    return out


def _summary(name: str, accounts: list, records: list, lines: list, places: list) -> str:
    many = lambda n, word: f"{n} {word}" if n == 1 else f"{n} {word}s"
    if not accounts and not records:
        return f"Nothing Hunt found has been judged to be {name} yet."
    sure = sum(a["decision"] == "him" for a in accounts + records)
    return " ".join(filter(None, [
        f"{many(len(accounts), 'account')} and {many(len(records), 'public record')} are judged to be {name}"
        + (f", {sure} confirmed by you." if sure else ", none confirmed by you yet."),
        f"{lines[0]['text']}." if lines else "", f"Most recent place: {places[0]['value']}." if places else ""]))


async def report_view(req: Request):
    c = _case(req)
    background = c.details()["kind"] == "background"
    person = json.loads((await get_person(req)).body)
    events = json.loads((await get_timeline(req)).body)["events"]
    work = {_key(w["account"]): w for w in json.loads((await get_worklist(req)).body)["worklist"]}
    every = await _posts(c)
    posts = Counter(k for p in every if (k := _key(p.get("account_url"))))
    profile, accounts, records = person["profile"], person["accounts"], person["records"]
    # the case's own name first: the profile leaves out a name that only repeats a handle (dorian.vell, "Dorian Vell")
    name = person_name(c, profile["names"]) or c.details().get("label") or c.name
    best = max((a["probability"] for a in accounts or records), default=None)  # the person's best-supported account
    saved = {v["url"] for v in _saved(c)}
    top = max(accounts, key=lambda a: a["probability"], default=None)  # what Save keeps; a record is never saved
    save_url = next((a["url"] for a in accounts if a["url"] in saved), top and top["url"])
    meta = []
    if profile["born"]:
        meta.append(f"about {date.today().year - profile['born'][0]['value']}")
    if profile["places"]:
        meta.append(profile["places"][0]["value"])
    rows = []
    for a in sorted(accounts, key=lambda a: (a["decision"] != "him", -a["probability"])):
        walled, key, w = needs_signin(a["url"]), _key(a["url"]), None
        w = work.get(key) if walled else None
        rows.append({**{k: a[k] for k in ("url", "site", "handle", "verdict", "probability", "reasons", "decision", "avatar")},
                     "walled": walled, "captured_posts": posts[key] if walled else None,
                     "last_capture": w["last_capture"] if w else None, "on_worklist": bool(w)})
    return JSONResponse({"name": name, "meta": meta, "match": round(best * 100) if best is not None else None,
                         "summary": _summary(name, accounts, records, person["summary"], profile["places"]),
                         "facts": _facts(profile, name), "accounts": rows, "records": len(records), "timeline": events,
                         "background": background, "save_url": save_url, "saved": save_url in saved})


async def whats_new(req: Request):
    """GET: {since, new: [post], gone: [post], alerts} since her last look; POST: the same, and now is her last look.
    (GET /api/cases/{slug}/changes, in hunt/app.py, keeps the full change log.)"""
    return JSONResponse(watch.changes(_case(req), look=req.method == "POST"))


async def key_dates(req: Request):
    """GET: {key_dates: [{label, date}]}; POST {key_dates: [...]} replaces them. Hunt re-checks 3 days before each."""
    c = _case(req)
    if req.method == "POST":
        b = await _body(req)
        if not isinstance(b.get("key_dates"), list):
            raise HTTPException(400, "key_dates must be a list of {label, date}")
        try:
            watch.set_key_dates(c, b["key_dates"])
        except ValueError as e:
            raise HTTPException(400, str(e))
    return JSONResponse({"key_dates": watch.key_dates(c)})


async def report_kind(req: Request):
    """GET: {kind, kinds: [{id, title}]}; POST {kind: "social"|"mining"} chooses which report this case gets."""
    c = _case(req)
    if req.method == "POST":
        b = await _body(req)
        try:
            reportmod.set_report_kind(c, b.get("kind"))
        except ValueError as e:
            raise HTTPException(400, str(e))
    return JSONResponse({"kind": reportmod.report_kind(c),
                         "kinds": [{"id": k, "title": t} for k, t in reportmod.KINDS_OF_REPORT.items()]})


async def report_template(req: Request):
    """GET: her template for a report kind ({} if none); POST {title?, sections?: {id: heading}, synopsis?}: drop one in."""
    kind = req.path_params["kind"]
    if kind not in reportmod.KINDS_OF_REPORT:
        raise HTTPException(404, "report kinds: " + ", ".join(reportmod.KINDS_OF_REPORT))
    if req.method == "POST":
        b = await _body(req)
        try:
            if "from_clean" in b:  # "Use as my report template" after Clean a document: the cleaned copy Hunt already holds
                from .sanitize import cleaned_path
                path = cleaned_path(str(b["from_clean"]))
                if not path:
                    raise HTTPException(404, "no such cleaned file")
                reportmod.template_from_file(kind, path)
            else:
                reportmod.save_template(kind, b)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return JSONResponse({**reportmod.template(kind), "found": reportmod.template_found(kind)})
    return JSONResponse({**reportmod.template(kind), "found": reportmod.template_found(kind)})


async def report_options(req: Request):
    """The Report tab's choices. GET: {kind, kinds, preserve_videos, videos: {worth, line}}; POST {kind?, preserve_videos?}.
    line is the one sentence she can pass to the client ("14 videos may be worth preserving."), or null."""
    c = _case(req)
    if req.method == "POST":
        b = await _body(req)
        try:
            if "kind" in b:
                reportmod.set_report_kind(c, b["kind"])
            if "person_word" in b:
                if not isinstance(b["person_word"], str):
                    raise ValueError("person_word must be text")
                reportmod.set_person_word(c, b["person_word"])
            if "preserve_videos" in b:
                if not isinstance(b["preserve_videos"], bool):
                    raise ValueError("preserve_videos must be true or false")
                reportmod.set_preserve_videos(c, b["preserve_videos"])
        except ValueError as e:
            raise HTTPException(400, str(e))
    hits = await __import__("hunt.app", fromlist=["_hits"])._hits(c)
    vids = {h.get("media_id") or h.get("file") for h in hits if reportmod.media_kind(h) == "video" and h.get("status") != "not relevant"
            and h.get("category") not in reportmod.FACE}
    return JSONResponse({"kind": reportmod.report_kind(c), "kinds": [{"id": k, "title": t} for k, t in reportmod.KINDS_OF_REPORT.items()],
                         "preserve_videos": reportmod.preserve_videos(c), "person_word": reportmod.person_word(c),
                         "videos": {"worth": len(vids), "line": f"{len(vids)} videos may be worth preserving."
                                    if len(vids) >= reportmod.VIDEOS_WORTH else None}})


async def keep_account(req: Request):
    """GET: {from_default, accounts: [{url, site, handle, posts, keep, from}]}, the possible accounts and given links that
    have saved posts. POST {url, keep, from?: "YYYY-MM-DD" | "all"}: every saved post from that account on or after `from` ("all": every one; default
    the date of loss, else six months back) goes in the report, or all come back out → {url, keep, from, kept}."""
    from ..app import _posts
    from ..match import norm_url
    c = _case(req)
    every = await _posts(c)
    count = Counter(norm_url(p.get("account_url") or "") for p in every)
    if req.method == "POST":
        b = await _body(req)
        if not isinstance(b.get("url"), str) or not isinstance(b.get("keep"), bool) or not isinstance(b.get("from") or "", str):
            raise HTTPException(400, "send {url, keep: true|false, from?: YYYY-MM-DD}")
        try:
            have = reportmod.set_keep_account(c, b["url"], b["keep"], b.get("from") or None)
        except ValueError as e:
            raise HTTPException(400, str(e))
        start = next((k["from"] for k in have if norm_url(k["url"]) == norm_url(b["url"])), None)
        kept = sum(1 for p in every if norm_url(p.get("account_url") or "") == norm_url(b["url"])
                   and (start == "all" or not p.get("posted_at") or p["posted_at"][:10] >= start)) if b["keep"] else 0
        return JSONResponse({"url": b["url"], "keep": b["keep"], "from": start, "kept": kept})
    snap = await __import__("hunt.search", fromlist=["snapshot"]).snapshot(c)
    keep = {norm_url(k["url"]): k["from"] for k in reportmod.kept_accounts(c)}
    accounts = [{"url": x["url"], "site": x["site"], "handle": x["url"].rstrip("/").rsplit("/", 1)[-1].lstrip("@")}
                for x in snap["candidates"] if x["decision"] == "him"]
    accounts += [{"url": s_["value"], "site": None, "handle": s_["value"].rstrip("/").rsplit("/", 1)[-1].lstrip("@")}
                 for s_ in snap["subject_seeds"] if s_["kind"] == "url"]
    seen, out = set(), []
    for a in accounts:
        k = norm_url(a["url"])
        if k in seen or not count.get(k):
            continue
        seen.add(k)
        out.append({**a, "posts": count[k], "keep": k in keep, "from": keep.get(k)})
    return JSONResponse({"from_default": reportmod.default_keep_from(c), "accounts": out})


async def aerial_views(req: Request):
    """GET: the dated aerial photographs kept for this case. POST {address, around?}: look the address up (hunt/aerial.py,
    research's: US Census geocoder, USDA NAIP via Microsoft Planetary Computer, public domain) and keep up to four dated
    views, nearest before and after `around` (default the date of loss) and the newest, as evidence her report prints with
    the date each was taken and its source. Nothing is sent to the subject; only the address leaves the machine."""
    c = _case(req)
    have = json.loads(c.meta("aerial_views") or "[]")
    try:
        from .. import aerial
    except ImportError:  # GET says it too, so the screen can hide its button
        raise HTTPException(501, "aerial photographs aren't installed with this copy of Hunt")
    if req.method == "GET":
        return JSONResponse({"views": have})
    b = await _body(req)
    address = str(b.get("address") or "").strip()
    if not address or len(address) > 300:
        raise HTTPException(400, "address is required")
    pt = await aerial.geocode(address)
    if not pt:
        raise HTTPException(404, "the address couldn't be placed on a map")
    around = str(b.get("around") or c.details().get("injury_date") or date.today().isoformat())[:10]
    kept = []
    for shot in await aerial.history(pt[0], pt[1], around=around):
        data = await aerial.image(shot)
        if not data:
            continue
        _, file = c._store(data, "png")
        kept.append({"address": address, "date": shot.get("date"), "source": shot.get("source"), "quote": shot.get("quote"),
                     "url": shot.get("url"), "item": shot.get("item"), "gsd_m": shot.get("gsd_m"), "file": file})
    views = [v for v in have if v.get("address") != address] + kept
    c.db.execute("insert or replace into meta values ('aerial_views', ?)", (json.dumps(views),))
    c.db.commit()
    c.audit("aerial photographs", {"address": address, "around": around, "kept": len(kept)})
    return JSONResponse({"views": views, "kept": len(kept)})


ROUTES = [Route("/api/cases/{slug}/aerial", aerial_views, methods=["GET", "POST"]),
          Route("/api/cases/{slug}/report-options", report_options, methods=["GET", "POST"]),
          Route("/api/cases/{slug}/keep-account", keep_account, methods=["GET", "POST"]),
          Route("/api/cases/{slug}/report-kind", report_kind, methods=["GET", "POST"]),
          Route("/api/report-templates/{kind}", report_template, methods=["GET", "POST"]),
          Route("/api/cases/{slug}/v2/report", report_view), 
          Route("/api/cases/{slug}/whats-new", whats_new, methods=["GET", "POST"]),
          Route("/api/cases/{slug}/key-dates", key_dates, methods=["GET", "POST"])]
