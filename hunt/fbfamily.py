"""Family from a Facebook account, logged out
to find my fucking family").

A dig move, run the moment a Facebook account is chosen or enters the set. Nothing here signs in, follows, likes or opens
anything as a viewer: every read is fbfree's logged-out GET or GraphQL query, paced by the exits budget (exits.GAPS).
The friends list needs a sign-in Hunt never holds, so family comes from what any visitor sees:

  1. the About tabs (Family and relationships, Education) when Facebook shows them logged out
  2. people tagged in its public posts, when a family word or the surname goes with the tag
  3. commenters on its own posts who use family words to them (extract.comments: bare bro/sis/cuz from a stranger don't
     count, the owner's own "happy bday sis" does), read logged out by collect.comments_for
  4. accounts in the case with the same surname and the same town as the Facebook account
Each possible relative is kept with the circle's people (where search.possible_relatives lists them for her) with one
describe-only line, its url and full date, and comes back as a dig fact; the dig then searches their accounts and their
records (detective._dig_one). A possible minor is listed and marked, never searched.

  dig(case, url, emit) -> {"people": [...], "facts": [...], "read": {...}}
"""

import asyncio
import json
import os
import re
from datetime import date

from . import circle, joint, match, pivot

ABOUT = {"about_family_and_relationships": "Family and relationships", "about_education": "Education"}
POSTS = 30  # its newest public posts (3 a page logged out)
COMMENT_POSTS = 12  # posts whose comments are read
NAME = re.compile(r"^[A-ZÁÉÍÓÚÑ][\w'’.-]+(?: [A-ZÁÉÍÓÚÑ][\w'’.-]+){1,3}$")
SCHOOL = re.compile(r"^(?:Studie[sd]|Went to|Goes to|Attended|Graduated from)\s+(?:at\s+|from\s+)?(.{3,80}?)\.?$")
FAMILY_WORD = re.compile(r"(?i)\b(?:my|mi|our)\s+(?:(?:little|lil|big|baby|older|younger|twin|step)\s+)?(\w+)")


def _graph():
    from . import graph
    return graph


def relation_of(text: str) -> tuple[str, bool] | None:
    """('sister', minor?) for a Facebook relation label: "Sister", "Stepmother", "Sister-in-law", "Cousin"."""
    t = re.sub(r"(?i)\s*\(.*\)$", "", str(text or "").strip()).lower()
    t = re.sub(r"^step-?", "", t)
    law = t.endswith("-in-law") or t.endswith(" in law")
    t = re.sub(r"[- ]in[- ]law$", "", t)
    r = _graph().RELATIONS.get(t)
    if not r or r[1] in ("friend", "co-worker"):
        return None
    return (f"{r[0]}-in-law" if law else r[0]), bool(r[2]) and not law


def long_date(iso: str | None) -> str | None:
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return None
    return f"{d:%B} {d.day}, {d.year}"


def about_url(url: str, section: str) -> str:
    return f"{url}&sk={section}" if "profile.php" in url else f"{url.rstrip('/')}/{section}"


def _texts(o, depth=0) -> list[str]:
    """The short texts directly under one object: {"text": ...} values and plain strings, two levels deep."""
    out = []
    if depth > 2 or not isinstance(o, dict):
        return out
    for k, v in o.items():
        if isinstance(v, dict) and isinstance(v.get("text"), str):
            out.append(v["text"].strip())
        elif isinstance(v, str) and k in ("name", "title", "subtitle", "text") and len(v) < 120:
            out.append(v.strip())
        elif isinstance(v, (dict, list)) and k not in ("text",):
            for x in (v if isinstance(v, list) else [v]):
                if isinstance(x, dict) and depth < 2 and not x.get("context_item"):
                    out += _texts(x, depth + 1)
    return out


def _url_in(o) -> str | None:
    if isinstance(o, dict):
        for k in ("url", "profile_url", "uri"):
            if isinstance(o.get(k), str) and "facebook.com/" in o[k] and "/photo" not in o[k]:
                return o[k].split("?")[0] if "profile.php" not in o[k] else o[k].split("&")[0]
        for v in o.values():
            if isinstance(v, (dict, list)) and (u := _url_in(v)):
                return u
    elif isinstance(o, list):
        for v in o:
            if u := _url_in(v):
                return u
    return None


def _json_blocks(html: str):
    for raw in re.findall(r"<script[^>]*>(.*?)</script>", html or "", re.S):
        raw = raw.strip()
        if raw.startswith(("{", "[")):
            try:
                yield json.loads(raw)
            except (ValueError, RecursionError):
                continue


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def _lines(html: str) -> list[str]:
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html or "")
    text = re.sub(r"(?i)<br\s*/?>|</(?:div|span|li|p|a|h\d)>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return [re.sub(r"\s+", " ", x).strip() for x in text.split("\n") if x.strip()]


def about_people(html: str) -> list[dict]:
    """[{name, relation, minor, url}] from an About page's Family and relationships: in its embedded JSON, an item whose
    texts are a person's name and a relation label ("Mara Quill" / "Sister"); else the page's own lines, a name followed by
    its label."""
    out, seen = [], set()

    def add(name, label, url=None):
        rel = relation_of(label)
        if rel and NAME.match(name) and name.lower() not in seen:
            seen.add(name.lower())
            out.append({"name": name, "relation": rel[0], "minor": rel[1], "url": url, "label": label})
    for block in _json_blocks(html):
        for d in _walk(block):
            ts = _texts(d)
            if 2 <= len(ts) <= 4:
                labels = [t for t in ts if relation_of(t)]
                names = [t for t in ts if NAME.match(t) and not relation_of(t)]
                if len(labels) == 1 and len(names) == 1:
                    add(names[0], labels[0], _url_in(d))
    if not out:
        ls = _lines(html)
        for a, b in zip(ls, ls[1:]):
            add(a, b)
    return out


def about_schools(html: str) -> list[str]:
    out = []
    for t in [t for b in _json_blocks(html) for d in _walk(b) for t in _texts(d)] + _lines(html):
        if (m := SCHOOL.match(t)) and m[1] not in out:
            out.append(m[1].strip())
    return out


async def fetch(url: str) -> str | None:
    """One logged-out GET through fbfree's exits (their pace and rests); None on a login wall or a refusal."""
    from . import fbfree
    if os.environ.get("HUNT_OFFLINE") == "1":  # checks and evals never reach Facebook
        return None

    def get(ctx):
        r = ctx.page(url)
        if fbfree._wall(r):
            raise fbfree.Blocked("login wall")
        return r.text
    try:
        return await asyncio.to_thread(fbfree.run, get, fbfree.WALL_TRIES)
    except fbfree.Blocked:
        return None


def _subject(case) -> tuple[str, str]:
    name = next((s.value for s in case.seeds() if s.kind == "name"), "")
    return name, ((pivot._words(name) or [""])[-1] or "").lower()


def _same_surname(name: str, last: str, subject: str) -> bool:
    ws = pivot._words(name)
    return bool(last) and len(ws) >= 2 and ws[-1] == last and not ((r := match.compare_names(name, subject)) and r[0] > 0)


def _town(s: str | None) -> str:
    return re.sub(r"[^a-z ]", "", str(s or "").split(",")[0].lower()).strip()


def _person(name, relation, said, url, minor=False, account=None, city=None, when=None) -> dict:
    return {"name": name, "relation": relation, "source": "their Facebook account", "source_url": url, "said": said,
            "quote": said, "minor": bool(minor), "handles": [], "post_accounts": [account] if account else [], "city": city,
            "date": when}


def _rows(case, url: str) -> list:
    try:
        return case.rows("select p.id, p.url, p.posted_at, p.text, e.extra from posts p left join post_extra e on e.post_id = p.id "
                         "where p.account_url = ?", url)
    except Exception:  # noqa: BLE001  nothing collected yet
        return []


def tagged_family(case, url: str) -> list[dict]:
    """People tagged in its posts with the surname, or with a family word in the same post ("with my brother Kai Quill")."""
    subject, last = _subject(case)
    out = []
    for r in _rows(case, url):
        extra = json.loads(r["extra"] or "{}")
        text = r["text"] or ""
        for t in extra.get("tagged") or []:
            name = t if isinstance(t, str) else (t or {}).get("name") or (t or {}).get("handle") or ""
            acct = None if isinstance(t, str) else (t or {}).get("url")
            first = (name.split() or [""])[0]  # "with my brother Kai Quill": the family word comes just before the name
            word = next((m[1] for m in FAMILY_WORD.finditer(text) if relation_of(m[1]) and first and first in text[m.end():m.end() + 25]), None)
            rel = relation_of(word) if word else None
            if (j := joint.parse(name)) and j["last"].lower() == last:  # "Jim & Rebecca Smith" tagged: two possible people
                when = long_date(r["posted_at"])
                out += [_person(p, joint.relation(text), f"tagged in their Facebook post{' of ' + when if when else ''} as "
                                f"\"{name}\": {joint.REASON}", r["url"] or url, False, acct, when=r["posted_at"]) for p in joint.people(name)]
                continue
            if not (rel or _same_surname(name, last, subject)):
                continue
            when = long_date(r["posted_at"])
            said = f"tagged in their Facebook post{' of ' + when if when else ''}: \"{text[:120]}\"" if text else \
                f"tagged in their Facebook post{' of ' + when if when else ''}"
            out.append(_person(name, rel[0] if rel else "relative", said + ("" if rel else f" (shares the surname {last.title()})"),
                               r["url"] or url, rel[1] if rel else False, acct, when=r["posted_at"]))
    return out


def comment_family(case, url: str) -> list[dict]:
    """What commenters are to them, through extract.comments (the slang rule lives there), on this account's posts."""
    from . import search
    subject, _ = _subject(case)
    try:
        rows = case.rows("select * from comments")
    except Exception:  # noqa: BLE001
        return []
    by_post = {}
    for c in rows:
        by_post.setdefault(c["post_id"], []).append(dict(c))
    handle = url.rstrip("/").split("/")[-1]
    out = []
    for r in _rows(case, url):
        if not by_post.get(r["id"]):
            continue
        post = {"url": r["url"], "posted_at": r["posted_at"], "text": r["text"]}
        for f in search._comment_facts(by_post[r["id"]], post, [subject], [handle]):
            v = f.get("value") or {}
            if f.get("kind") != "relative" or not (v.get("name") or v.get("handle")):
                continue
            who = v.get("name") or f"@{str(v['handle']).lstrip('@')}"
            when = long_date(f.get("date") or r["posted_at"])
            own = f.get("where") == "comment reply"  # their own words to them: the slang rule counts these
            said = (f"their own reply{' of ' + when if when else ''} on their Facebook post says \"{(f.get('quote') or '')[:120]}\""
                    if own else f"a comment{' of ' + when if when else ''} on their Facebook post says \"{(f.get('quote') or '')[:120]}\""
                    + (" (a word friends use too)" if v.get("slang") else ""))
            out.append(_person(who, v.get("relation") or "relative", said, v.get("comment_url") or f.get("url") or r["url"] or url,
                               v.get("possible_minor"), v.get("account_url"), when=f.get("date") or r["posted_at"]))
    return out


def surname_town(case, url: str, report: dict) -> list[dict]:
    """Accounts in the case showing the same surname and the same town as the Facebook account."""
    subject, last = _subject(case)
    by = {match.norm_url(c["url"]): c for c in report["candidates"]}
    me = by.get(match.norm_url(url))
    towns = {_town(x) for x in ((me or {}).get("attrs", {}).get(k) for k in ("location", "hometown")) if x} - {""}
    out = []
    for c in report["candidates"]:
        a = c.get("attrs") or {}
        name = str(a.get("fullname") or a.get("name") or "")
        if c is me or c.get("decision") in ("him", "not him") or joint.parse(name) or not _same_surname(name, last, subject):
            continue
        town = next((t for t in (_town(a.get("location")), _town(a.get("hometown")), _town(match.place_text(a))) if t in towns), None)
        if town:
            out.append(_person(name, "relative", f"{name} shares the surname {last.title()} and the town {town.title()} with their "
                                                 f"Facebook account", c["url"], account=c["url"], city=town.title()))
    return out


def joint_people(case, report: dict) -> list[dict]:
    """Accounts in the case shared by two people with the subject's surname ("Jim & Rebecca Smith", "The Smiths",
    jimrebeccasmith): one account, each person it names as a possible relative; 'possible parents' when the account says
    something of family or age. Never read as the subject's own account."""
    subject, last = _subject(case)
    out = []
    for c in report["candidates"]:
        a = c.get("attrs") or {}
        shown = str(a.get("fullname") or a.get("name") or "")
        handle = c["url"].rstrip("/").split("/")[-1].lstrip("@")
        j = joint.parse(shown, last) or joint.parse(handle, last)
        if not j or j["last"].lower() != last or c.get("decision") == "not him":
            continue
        label = shown or f"@{handle}"
        rel = joint.relation(" ".join(str(a.get(k) or "") for k in match.BIO_KEYS))
        site = c.get("site") or "an"
        said = f"{label} ({site} account): {joint.REASON}"
        city = _town(a.get("location")).title() or None
        names = [f"{f} {j['last']}" for f in j["firsts"]] or [f"{label} (shared account)"]
        out += [{**_person(n, rel, said, c["url"], account=c["url"], city=city), "joint": c["url"], "household": not j["firsts"]}
                for n in names]
    return out


def list_ties(case, people: list[dict], report: dict) -> int:
    """A relative's public friends or followers that hold one of the subject's possible accounts: a strong tie on it."""
    from .detective import add_clue
    rel_urls = {match.norm_url(a) for p in people for a in p.get("post_accounts") or []}
    mine = {match.norm_url(c["url"]): c["url"] for c in report["candidates"] if c.get("decision") != "not him"}
    n = 0
    for c in report["candidates"]:
        if match.norm_url(c["url"]) not in rel_urls:
            continue
        for k in search_keys():
            for e in c.get("attrs", {}).get(k) or []:
                u = match.norm_url(str(e.get("url") if isinstance(e, dict) else e))
                if u in mine and u not in rel_urls:
                    n += add_clue(case, mine[u], {"type": "relative", "weight": match.bits(0.9, 0.01), "url": c["url"],
                                                  "quote": f"listed in the {k} of {c['url']}"})
    return n


def search_keys():
    from .search import FRIEND_KEYS
    return FRIEND_KEYS


def keep(case, people: list[dict]) -> None:
    data = circle.load(case)
    data["people"] = circle.merge((data.get("people") or []) + people)
    circle._save(case, data)


def as_facts(people: list[dict]) -> list[dict]:
    """Dig facts for the steer moves: a relative's name (a son or daughter too: most are adults, and they are searched)."""
    return [{"kind": "relative", "value": p["name"], "text": f"Possible {p['relation']}: {p['said']}", "quote": p["said"],
             "url": p["source_url"], "date": p.get("date"), "relation": p["relation"], "city": p.get("city"), "story": True,
             "why": p["said"]}
            for p in people if not p["name"].startswith("@") and not p.get("household")]


async def dig(case, url: str, emit=lambda e: None) -> dict:
    from . import collect, fbfree, search
    from .recordsmap import lockin
    read, people, facts = {}, [], []
    # checks and evals never reach Facebook: the live readers only run online (a test swaps in its own)
    live = lambda fn: os.environ.get("HUNT_OFFLINE") != "1" or not fn.__module__.startswith("hunt.")  # noqa: E731
    today = long_date(date.today().isoformat())
    for section, title in ABOUT.items():  # 1. the About tabs, when Facebook shows them logged out
        page = about_url(url, section)
        html = await fetch(page)
        read[section] = "walled" if html is None else "read"
        if not html:
            continue
        for p in about_people(html):
            people.append(_person(p["name"], p["relation"], f"their Facebook profile lists {p['name']} as {p['label']} under "
                                  f"{title} (read {today})", page, p["minor"], p.get("url")))
        facts += [{"kind": "school", "value": s, "text": f"Their Facebook profile lists {s} under {title}", "quote": s, "url": page,
                   "story": True} for s in about_schools(html)]
    try:  # 2. its public posts, saved, and who they tag
        got, note = await fbfree.posts(url, None, POSTS) if live(fbfree.posts) else ([], "offline")
        collect._ensure(case)
        for it in got:
            collect.save_meta(case, "facebook", url, it, "Facebook, logged out")
        case.db.commit()
        read["posts"] = len(got)
    except Exception as e:  # noqa: BLE001  walled or refused: the rest still runs
        read["posts"] = f"{type(e).__name__}"
    people += tagged_family(case, url)
    try:  # 3. the comments on them, logged out only
        read["comments"] = (await collect.comments_for(case, "facebook", url, emit, logged_out=True, limit=COMMENT_POSTS)).get("read") \
            if live(collect.comments_for) else 0
    except Exception as e:  # noqa: BLE001
        read["comments"] = f"{type(e).__name__}"
    people += comment_family(case, url)
    report = await search.abuild(case)
    people += surname_town(case, url, report)  # 4. same surname, same town
    people += joint_people(case, report)  # and accounts two people share under the surname
    me = next((c for c in report["candidates"] if match.norm_url(c["url"]) == match.norm_url(url)), None)
    if me and (home := (me.get("attrs") or {}).get("hometown")):  # its "From …": a second place for the ID lock
        lockin.add_hometown(case, home, f"From {home}", url, "their Facebook profile")
        facts.append({"kind": "hometown", "value": home, "text": f"Their Facebook profile says From {home}", "quote": f"From {home}",
                      "url": url, "story": True})
    if people:
        keep(case, people)
    read["ties"] = list_ties(case, people, report)  # 5. a relative's lists that hold the subject
    facts += as_facts(people)
    emit({"type": "log", "message": f"Facebook, logged out: {len(people)} possible relative{'s' * (len(people) != 1)} "
                                    f"from its About tabs, tags and comments"})
    case.audit("facebook family", {"url": url, "read": read, "people": len(people)})
    return {"people": people, "facts": facts, "read": read}
