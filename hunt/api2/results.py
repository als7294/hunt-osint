"""The Results screen's API : who the case's evidence describes, ranked.

The first person is the case's own: everything search.in_person holds. Then the other people the evidence separates:
accounts tied to each other by entity.py's strong ties, and people the people index joined from records. A singleton
account is not a person here: those are the review step's "possible" list.

A match is only ever a score Hunt computed: the person's best account, or their best record when they have no account.
People known only from a local table were never scored, so they carry no number at all. Reasons are match.py's own, in
its order, without their weights.
"""

import asyncio
import hashlib
import io
import json
import os
import re
from collections import Counter
from datetime import date
from urllib.parse import quote

import httpx
from PIL import Image

from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from . import lists
from .. import entity, graph, leads, match, people_index, photo, pivot, profile, report, search
from ..app import _active, _body, _case, _evidence, _flagged, _handle, _hits, _module, _plain, _posts, _profile, _sniff
from ..posts import needs_signin
from ..seed import detect

PERSON = "person"  # the id of the case's own person: stable however its accounts change
ROWS = 3  # phones, emails and usernames shown as facts; the report has the rest
LEAD_IN = [(re.compile(r"^(?:lives?|living|based|located|moved|resides?)\s+(?:in|at|to|near)\s+|^(?:in|near|from)\s+", re.I), "location"),
           (re.compile(r"^(?:works?|working|employed)\s+(?:at|for|by)\s+", re.I), "employer"),
           (re.compile(r"^(?:aka|a\.k\.a\.?|goes by|also known as|maiden name)\s+", re.I), "name")]
SHORT = {"date of birth": "DOB", "street address": "Address", "birth year": "Birth year", "middle initial": "Initial"}


def _tie_word(kind: str) -> str:
    """entity.WHAT's phrase as a label: 'the same email as' → 'Same email'."""
    w = re.sub(r"^the | (?:as|with)$", "", entity.WHAT[kind])
    return w[0].upper() + w[1:]


def _link_word(why: str) -> str:
    """A people-index link's reason as a label: 'Name + Address + Initial'."""
    return " + ".join(["Name", *(s for k, s in SHORT.items() if k in why)])


def _ties(c, candidates: list[dict]) -> dict[str, list]:
    """norm_url → [(other norm_url, kind)]: entity.py's strong ties, over the same pool it corroborates."""
    pool = [x for x in candidates if x.get("decision") != "not him" and (search.in_person(x) or x["probability"] >= entity.FLOOR)
            and not entity._conflicting(x)]
    stored = {r["url"]: r["dhash"] for r in c.rows("select url, dhash from avatars")}
    faces = {x["url"]: stored[u] for x in pool if (u := search.avatar_url(x["attrs"])) in stored}
    return entity._edges(pool, candidates, faces, c.seeds()) if len(pool) > 1 else {}


def _clusters(ties: dict[str, list], taken: set[str]) -> list[set[str]]:
    """Connected groups of two or more accounts, leaving out the case's own person."""
    seen, out = set(taken), []
    for start in ties:
        if start not in seen:
            group, todo = set(), [start]
            while todo:
                if (u := todo.pop()) not in seen:
                    seen.add(u)
                    group.add(u)
                    todo += [o for o, _ in ties.get(u, [])]
            if len(group) > 1:
                out.append(group)
    return out


def _urls(p: dict) -> set[str]:
    return {match.norm_url(r["url"]) for r in p["records"]}


LOOSE = 40  # unsorted hits shown at most


def _people(c, candidates: list[dict], index: list[dict], ties: dict) -> list[dict]:
    """[(id, candidates, the people-index entry or None, is the case's own person)], the case's person first."""
    by_url = {match.norm_url(x["url"]): x for x in candidates if x.get("decision") != "not him"}
    mine = [x for x in candidates if search.in_person(x)]
    urls, out, index = {match.norm_url(x["url"]) for x in mine}, [], list(index)

    def claim(group: set[str]):  # the people-index entry sharing a record with this group, if any
        hit = next((p for p in index if _urls(p) & group), None)
        if hit:
            index.remove(hit)
        return hit
    if mine:
        out.append((PERSON, mine, claim(urls), True))
    for group in _clusters(ties, urls):
        out.append((_id(c, group), [by_url[u] for u in sorted(group) if u in by_url], claim(group), False))
    for p in index:  # a person only the records describe: scored where a record is in the case, and only there
        group = _urls(p) - urls
        if group:  # a record already the case's own person's is not evidence for someone else
            out.append((_id(c, _urls(p)), [by_url[u] for u in sorted(group) if u in by_url], p, False))
    return out


def _id(c, urls: set[str]) -> str:
    return hashlib.sha256(f"{c.name}\n{min(urls)}".encode()).hexdigest()[:10]


def _score(cands: list[dict]) -> float | None:
    """The person's best account, else their best record; None when nothing about them was scored."""
    own = [x for x in cands if not report._record(x)] or cands
    return max((x["probability"] for x in own), default=None)


def _sourced(f: dict) -> str:
    return ", ".join(f["sources"]) + (f", {f['as_of'][:10]}" if f.get("as_of") else "")


def _facts(cands: list[dict], entry: dict | None, facts: dict) -> list[dict]:
    """The rows of a person's card: only what a record or account says, each saying where from."""
    sites = {r["url"]: r["site"] for r in (entry or {}).get("records", [])}
    rows, names = [], facts["names"] or [{"value": n["name"], "sources": [sites.get(u, "") for u in n["cites"]]}
                                         for n in (entry or {}).get("names", [])]
    for i, n in enumerate(names[:3]):
        rows.append({"k": "Name" if i == 0 else "Also", "v": n["value"], "note": _sourced(n) if n.get("sources") else "", "copy": True})
    born = entry["born"] if entry and entry.get("born") else facts["born"][0]["value"] if facts["born"] else None
    if born:
        age = entry["age"] if entry and entry.get("age") else date.today().year - born
        cited = [sites.get(u, "") for u in entry["born_cites"]] if entry and entry.get("born") else facts["born"][0]["sources"]
        rows.append({"k": "Born", "v": f"{born} (age {'' if entry and entry.get('age') else 'about '}{age})",
                     "note": ", ".join(s for s in cited if s), "copy": False})
    addresses = (entry or {}).get("addresses", [])
    for a in addresses:
        rows.append({"k": "Address", "v": a["address"], "copy": True,
                     "note": ", ".join(dict.fromkeys(sites.get(u, "") for u in a["cites"])) + (f", {a['date']}" if a["date"] else "")})
    written = " ".join(a["address"].lower() for a in addresses)
    rows += [{"k": "Place", "v": f["value"], "note": _sourced(f), "copy": False} for f in facts["places"] if f["value"].lower() not in written]
    for key, label in (("phones", "Phone"), ("emails", "Email"), ("usernames", "Username")):
        rows += [{"k": label, "v": f["value"], "note": _sourced(f), "copy": True} for f in facts[key][:ROWS]]
    work = Counter(str(x["attrs"][k]) for x in cands for k in match.EMPLOYER_KEYS if x["attrs"].get(k))
    rows += [{"k": "Work", "v": w, "note": "", "copy": False} for w, _ in work.most_common(2)]
    # D25: people a record puts at the address, in the app only, as the record says
    rows += [{"k": "At the address", "v": h["name"] or h["label"], "note": h["label"] if h["name"] else "", "copy": False}
             for h in (entry or {}).get("household", [])]
    return rows


def _chain(cands: list[dict], entry: dict | None, ties: dict) -> list[dict]:
    """How the person's sources join, strongest first: each with its own reasons, as match.py gave them, and a label
    between two neighbours only where a real tie joins them."""
    links = {frozenset((match.norm_url(l["a"]), match.norm_url(l["b"]))): _link_word(l["why"]) for l in (entry or {}).get("links", [])}
    for u, others in ties.items():
        for o, kind in others:
            links.setdefault(frozenset((u, o)), _tie_word(kind))
    steps = []
    for x in sorted(cands, key=lambda x: -x["probability"]):
        reasons = [_plain(r) for r in x["reasons"]]
        steps.append({"url": x["url"], "label": x["site"], "sub": x["attrs"].get("fullname") if report._record(x) else _handle(x),
                      "reasons": reasons, "scored": True, "link": ""})
    held = {match.norm_url(s["url"]) for s in steps}
    for r in (entry or {}).get("records", []):  # read from a local table, not in the case: no reasons of its own
        if match.norm_url(r["url"]) not in held:
            steps.append({"url": r["url"], "label": r["site"], "sub": r["date"], "reasons": [l["why"] for l in entry["links"] if r["url"] in (l["a"], l["b"])],
                          "scored": False, "link": ""})
    for a, b in zip(steps, steps[1:]):
        a["link"] = links.get(frozenset((match.norm_url(a["url"]), match.norm_url(b["url"]))), "")
    return steps


def _accounts(cands: list[dict], posts: list[dict]) -> list[dict]:
    held = Counter(match.norm_url(p["account_url"]) for p in posts if p.get("account_url"))
    out = []
    for x in cands:
        if report._record(x):
            continue
        n, walled = held[match.norm_url(x["url"])], needs_signin(x["url"])
        got = f"{n} post{'s' * (n != 1)} {'captured' if walled else 'read'}" if n else ""
        seen = " · ".join(s for s in (got, "Open in Hunt Browser" if walled else "") if s) or \
            f"checked {min(e['at'] for e in x['evidence'])[:10]}" if n or walled or x["evidence"] else ""
        out.append({"url": x["url"], "site": x["site"], "handle": _handle(x), "verdict": x["verdict"], "seen": seen, "walled": walled})
    return out


async def _flags(c) -> dict:
    """What there is to review for the case's person: scan hits by category, and leads from captions and records. A
    count of items, never a chance of fraud."""
    hits = _flagged(await _hits(c))
    scan = _module("scan")
    labels = {k: v["label"] for k, v in (scan.CATEGORIES if scan else {}).items()}
    rows = [{"label": labels.get(k, k), "n": n} for k, n in Counter(h["category"] for h in hits).most_common()]
    details, posts, ev, cands = await _evidence(c)
    people = graph.associates(posts, cands, c.seeds(), graph.photo_labels(c), case_key=c.name)["people"]
    said = json.loads(c.meta("lead_status") or "{}")
    other = [x for x in leads.leads(details, posts, ev, cands, people)["leads"]
             if x["kind"] != "scan" and said.get(x["id"], x.get("status")) != "not relevant"]
    if other:
        rows.append({"label": "Stated limits against later evidence", "n": len(other)})
    return {"rows": rows, "to_review": sum(r["n"] for r in rows)}


def _card(pid, cands, entry, own, ties, c, posts, published, flags, saved) -> dict:
    score, people = _score(cands), [x for x in cands if not report._record(x)]
    facts = _profile(cands, published if own else [])
    records = sum(1 for x in cands if report._record(x)) + sum(match.norm_url(r["url"]) not in {match.norm_url(x["url"]) for x in cands}
                                                                for r in (entry or {}).get("records", []))
    name = person_name(c, facts["names"]) if own else None
    name = name or (facts["names"][0]["value"] if facts["names"] else None) or \
        (entry["names"][0]["name"] if entry else _handle(cands[0]) if cands else "Unnamed")
    best = max(cands, key=lambda x: x["probability"], default=None)
    decided = own and any(x.get("decision") == "him" for x in cands)
    rows = _facts(cands, entry, facts)
    born = next((r["v"] for r in rows if r["k"] == "Born"), "")
    age = m[1] if (m := re.search(r"age (?:about )?(\d+)", born)) else ""
    place = next((r["v"] for r in rows if r["k"] in ("Place", "Address")), "")
    counted = " and ".join(s for s in (_many(len(people), "account") if people else "", _many(records, "public record") if records else "") if s)
    verdict = "Confirmed by you" if decided else best["verdict"].capitalize() if best else "Not scored"
    summary = (f"You marked this person as the subject: {counted}." if decided else
               f"{counted.capitalize()} point{'s' * (len(people) + records == 1)} to this person; the strongest is the possible {best['site']} {'record' if search.is_record(best) else 'account'}." if best else
               f"Found only in {_many(records, 'public record')} on this computer, joined by what they share. Hunt hasn't scored it against the case.")
    chain = _chain(cands, entry, ties)
    return {"id": pid, "own": own, "confirmed": decided, "name": name, "initials": "".join(w[0] for w in name.split()[:2]).upper(),
            "meta": " · ".join(s for s in (age, place) if s), "match": None if score is None else round(score * 100), "verdict": verdict,
            "counts": {"accounts": len(people), "records": records}, "summary": summary, "facts": rows, "chain": chain,
            "chain_note": f"{_many(len(chain), 'source')}, strongest first" if chain else "", "accounts": _accounts(cands, posts),
            "flags": flags if own else None, "url": best["url"] if best else None, "saved": bool(best) and best["url"] in saved}


def person_name(c, names: list[dict]) -> str | None:
    """What to call the case's own person, in her own words: the name she typed, else a name the accounts and records
    show, else the handle or email she typed. Results and the report say the same. Never a lead Hunt added itself."""
    found = c.derived()
    typed = {k: [s.value for s in c.seeds() if s.kind == k and s.value.lower() not in found] for k in ("name", "username", "email")}
    return next(iter(typed["name"]), None) or (names[0]["value"] if names else None) or next(iter(typed["username"] + typed["email"]), None)


def _many(n: int, word: str) -> str:
    return f"{n} {word}{'s' * (n != 1)}"


def _headline(top: dict | None) -> str:
    if top is None:
        return "No one found yet."
    if top["confirmed"]:
        return f"{top['name']}, confirmed."
    return f"Possibly {top['name']}."  # the investigator: everything is "possible", her own case's person too


async def get_results(req):
    """{headline, meta, running, kind, description (for Edit search), people: [{id, own, confirmed, name, initials, meta, match, verdict, counts, summary,
    facts, chain, chain_note, accounts, flags, url, saved}], note}, best first. `match` is null when nothing was scored."""
    c = _case(req)
    snap = await search.snapshot(c)
    candidates = snap["candidates"]
    index, note = await asyncio.to_thread(people_index.for_case, c)
    posts, ties = await _posts(c), _ties(c, candidates)
    flags = await _flags(c) if any(search.in_person(x) for x in candidates) else None
    saved = {v["url"] for v in lists._saved(c)}
    published = snap.get("published_emails", [])
    cards = [_card(pid, cs, entry, own, ties, c, posts, published, flags, saved)
             for pid, cs, entry, own in _people(c, candidates, index, ties)]
    # Accounts under a handle or email she typed that nothing else claimed: shown together as what they are, unsorted
    # hits, so a search that found accounts never says "No one found yet". Hers to open and decide, or narrow with a detail.
    shown, derived = {match.norm_url(a["url"]) for p in cards for a in p["accounts"]}, c.derived()
    loose = sorted((x for x in candidates if not report._record(x) and x.get("decision") != "not him" and match.norm_url(x["url"]) not in shown
                    and (x.get("seed") or {}).get("kind") in ("username", "email") and str(x["seed"].get("value", "")).lower() not in derived),
                   key=lambda x: -x["probability"])[:LOOSE]
    if loose:
        typed = sorted({("@" if x["seed"]["kind"] == "username" else "") + x["seed"]["value"] for x in loose})
        card = _card(_id(c, {match.norm_url(x["url"]) for x in loose}), loose, None, False, ties, c, posts, [], None, saved)
        cards.append({**card, "name": ", ".join(typed[:2]), "initials": "@", "facts": [],
                      "summary": f"{_many(len(loose), 'account')} under {' or '.join(typed[:2])}. Hunt can't tell yet which are theirs: "
                                 "open them and decide, or add a detail to narrow it."})
    cards.sort(key=lambda p: (not p["own"], p["match"] is None, -(p["match"] or 0)))  # stable: the index's own order among the unscored
    accounts = len({a["url"] for p in cards for a in p["accounts"]})
    flagged = flags and sum(r["n"] for r in flags["rows"])
    meta = " · ".join(s for s in (_many(len(cards), "person").replace("persons", "people"), _many(accounts, "account"),
                                  _many(flagged, "flagged item") if flagged else "") if s)
    found = c.derived()  # leads Hunt added itself aren't what the investigator typed
    description = ", ".join(("@" if s.kind == "username" else "") + s.value for s in c.seeds() if s.value.lower() not in found and s.kind != "url")
    read = _read(c)
    return JSONResponse({"headline": _headline(cards[0] if cards else None), "meta": meta, "kind": c.details()["kind"], "description": description,
                         "running": job.id if (job := _active(req, c.name)) else None, "people": cards, "note": note,
                         "subject": next((s.value for s in c.seeds() if s.kind == "name" and s.value.lower() not in found), ""),
                         "same_name_records": snap.get("same_name_records", []),  # records with only the name: their own group
                         "asks": search.asks(snap),  # key clues waiting on her (possible relatives): POST /asks/{id}
                         "platforms": [p | {"candidates": [x | {"photo": _local(c.name, x.get("photo"))} | _about(read.get(match.norm_url(x["url"]), {}))
                                                           for x in p["candidates"]]} for p in snap["platforms"]]})


# --- one account, up close: what the search read off the profile, for the card's line and the pop-up ----------------
INFO = {"location": "Location", "country": "Country", "category": "Kind of page", "website": "Website", "links": "Links", "verified_links": "Links",
        "created_at": "Joined", "latest_activity_at": "Last active", "follower_count": "Followers", "followers": "Followers",
        "following_count": "Following", "video_count": "Videos", "heart_count": "Likes", "public_repos_count": "Public repos",
        "reputation": "Reputation", "is_verified": "Verified", "private": "Private", "other_usernames": "Other handles", "gender": "Gender",
        "archived_first": "First archived", "archived_last": "Last archived", "last_working_snapshot": "Archived copy"}
GENERIC = {"archived", "social", "coding", "video", "finance", "gaming", "music", "business", "hobby", "shopping", "dating", "art", "tech", "news", "misc", "blog"}


def _read(c) -> dict[str, dict]:
    """norm url -> everything the search read off that profile, its sources merged (a later source fills gaps only)."""
    out: dict[str, dict] = {}
    for fid, source, url, attrs in c.db.execute("select id, source, url, attrs from findings where url is not null order by id"):
        d = out.setdefault(match.norm_url(url), {"_ids": [], "_sources": []})
        d["_ids"].append(fid)
        d["_sources"].append(source)
        for k, v in json.loads(attrs).items():
            if v not in (None, "", [], "N/A", "None") and k not in d:
                d[k] = v
    return out


def _short(n) -> str:
    try:
        n = float(str(n).replace(",", ""))
    except ValueError:
        return str(n)
    return f"{n / 1e6:.1f}M".replace(".0M", "M") if n >= 1e6 else f"{n / 1e3:.1f}K".replace(".0K", "K") if n >= 1e4 else f"{n:,.0f}"


def _about(a: dict) -> dict:
    """{bio, facts}: the profile's own words on one line, and its numbers and place as short phrases."""
    bio = next((str(a[k]) for k in (*match.BIO_KEYS, "snippet") if a.get(k)), "")
    bio = " ".join(re.sub(r"\s*[-–—_=~*|\s]{3,}\s*", " · ", bio).split()).strip(" ·")
    count = lambda v: (m[1].replace(" ", "") if (m := re.match(r"\s*([\d.,]+\s*[KkMm]?)\b", str(v or ""))) and m[1].strip("0., ") else None)  # "0 followers" is a count of 0
    facts = [f"{_short(n)} {word if _short(n) != '1' else word[:-1]}" for k, word in (("follower_count", "followers"), ("followers", "followers"), ("video_count", "videos"),
                                                       ("public_repos_count", "repos")) if (n := count(a.get(k)))][:3]
    if a.get("location"):
        facts.append(str(a["location"])[:60])
    if a.get("category") and str(a["category"]).lower() not in GENERIC:
        facts.append(str(a["category"])[:40])
    if m := re.match(r"(19|20)\d\d", str(a.get("created_at") or "")):
        facts.append(f"Joined {m[0]}")
    return {"bio": bio[:400], "facts": list(dict.fromkeys(facts))}


def _shot(c, ids: list[int]) -> str | None:
    row = c.db.execute(f"select evidence from captures where kind = 'screenshot' and finding_id in ({','.join('?' * len(ids))}) order by ts desc",
                       ids).fetchone() if ids else None
    return f"/evidence/{quote(c.name)}/{row[0].rsplit('/', 1)[-1]}" if row else None


async def account(req):
    """GET /api/cases/{slug}/account?url=: everything Hunt read off one profile, for the pop-up card."""
    c = _case(req)
    a = _read(c).get(match.norm_url(req.query_params.get("url", "")))
    if a is None:
        raise HTTPException(404, "no such account in this case")
    info = {}
    for k, label in INFO.items():
        if k in a and label not in info and not (k == "category" and str(a[k]).lower() in GENERIC):
            v = a[k]
            info[label] = ", ".join(map(str, v)) if isinstance(v, list) else _short(v) if k.endswith(("count", "followers", "reputation")) else {"True": "Yes", "False": "No"}.get(str(v), str(v).strip("[]").replace("'", ""))
    return JSONResponse(_about(a) | {"info": [[k, v[:300]] for k, v in info.items()], "sources": sorted(set(a["_sources"])), "shot": _shot(c, a["_ids"])})


async def account_shot(req):
    """POST /api/cases/{slug}/account/shot {url}: a picture of the profile page, taken now if the search didn't keep one.
    A logged-out page load, like the search's own captures."""
    c, url = _case(req), (await _body(req)).get("url", "")
    a = _read(c).get(match.norm_url(url))
    if a is None:
        raise HTTPException(404, "no such account in this case")
    if not (shot := _shot(c, a["_ids"])):
        from ..capture import screenshots  # here: Playwright loads only when a picture is asked for
        got = (await screenshots([url])).get(url)  # shortcut: not under search.HEAVY (one page), so it works mid-search; hold it if captures ever batch here
        if not got or isinstance(got, Exception):
            raise HTTPException(502, "couldn't get a picture of that profile")
        c.add_capture(a["_ids"][0], *got)
        c.db.commit()
        shot = _shot(c, a["_ids"])
    return JSONResponse({"shot": shot})


def _local(slug: str, url: str | None) -> str:
    """A candidate's photo as an address on this origin: the page's CSP loads pictures from nowhere else."""
    return f"/api/cases/{quote(slug)}/avatar?u={quote(url, safe='')}" if url else ""


async def avatar(req):
    """GET /api/cases/{slug}/avatar?u=: a candidate's profile photo. The copy the search stored, or fetched and stored
    now (a search still running hasn't reached photos yet). Only a picture one of this case's findings names."""
    c, u = _case(req), req.query_params.get("u", "")
    row = c.db.execute("select evidence from avatars where url = ?", (u,)).fetchone()
    if not row:
        tail = u.split("://", 1)[-1]
        if not tail or not c.db.execute("select 1 from findings where instr(attrs, ?) limit 1", (tail,)).fetchone():
            raise HTTPException(404, "not a photo from this case")
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={"User-Agent": search.UA}, proxy=os.environ.get("HUNT_PROXY")) as client:
                r = await client.get(u)
                r.raise_for_status()
            with Image.open(io.BytesIO(r.content)) as img:
                c.add_avatar(u, r.content, photo.dhash(img))
            c.db.commit()
        except (httpx.HTTPError, OSError):
            raise HTTPException(404, "that photo is gone")
        row = c.db.execute("select evidence from avatars where url = ?", (u,)).fetchone()
    path = c.dir / row[0]
    return FileResponse(path, media_type=_sniff(path), headers={"cache-control": "private, max-age=86400"})


def read_detail(text: str) -> list[str]:
    """One detail typed on the Results bar as seeds ("kind:value", what POST /seeds takes): what a pattern is sure of
    (profile.rules), then a lead-in ("lives in Tampa", "works at Acme"), then seed.detect (a bare word is a username)."""
    text = " ".join(text.split())
    r = profile.rules(text)
    place = lambda p: ", ".join(s for s in (p["city"], p["region"].removeprefix("US-")) if s)
    out = [f"email:{e}" for e in r["emails"]] + [f"username:{h}" for e in r["emails"] if (h := pivot.email_handle(e))] + [f"phone:{p}" for p in r["phones"]] + [f"username:{u}" for u in r["usernames"]] + \
        [f"url:https://{w}" if not w.startswith("http") else f"url:{w}" for w in r["websites"]] + [f"location:{place(p)}" for p in r["places"]]
    if r["birth_date"]:
        out.append(f"dob:{r['birth_date']}")
    elif r["birth_year"] or r["age"]:  # a year alone isn't a date: as an age, which the matcher reads to within a year
        out.append(f"age:{r['age'] or date.today().year - r['birth_year']}")
    if out:
        return list(dict.fromkeys(out))
    for lead, kind in LEAD_IN:
        if m := lead.match(text):
            return [f"{kind}:{text[m.end():].strip(' .')}"]
    return [f"{s.kind}:{s.value}" for s in detect(text)]


async def refine(req):
    """{text}: the seeds it reads as, for POST /seeds and then /search."""
    b = await _body(req)
    if not isinstance(b.get("text"), str) or not b["text"].strip() or len(b["text"]) > 300:
        raise HTTPException(400, "text must be a detail of at most 300 characters")
    return JSONResponse({"seeds": read_detail(b["text"])})


ROUTES = [Route("/api/cases/{slug}/results", get_results), Route("/api/cases/{slug}/avatar", avatar), Route("/api/cases/{slug}/account", account),
          Route("/api/cases/{slug}/account/shot", account_shot, methods=["POST"]), Route("/api/cases/{slug}/results/refine", refine, methods=["POST"])]
