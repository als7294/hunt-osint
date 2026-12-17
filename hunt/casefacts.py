"""Learn inside the case: what an account she marked as theirs teaches, used for the rest of the case.

    learn(case, url)   facts the confirmed account shows that the file did not have (handles it names elsewhere, a name
                       it goes by, a place, an employer, a birthday, people its posts call family), each with its url, the
                       exact words and one describe-only sentence; saved to the case's fact sheet (meta SHEET_KEY).
                       Returns {learned: [{kind, text, quote, url, say}], digging: [str]}: the shape the check screen's
                       "Learned from @x" card reads off the follow event.
    sheet(case)        every fact learned so far in this case, merged across confirmed accounts.
    apply(case)        the sheet as clues on the OTHER possible accounts (match.py's Clue contract); returns clues added.

Offline: stored attrs and stored posts only, no model, no network. Reuses detective's readers and postleads.family.
"""

import json
import re

from . import detective, graph, match, pivot, postleads
from .seed import Seed

SHEET_KEY = "case_facts"
ADULT = {"parent", "spouse", "grandparent", "uncle or aunt"}  # a sibling, cousin, child or niece may be a minor: never named
SITE = {v: k for k, v in detective.CROSS_SITE.items()} | {"x": "X"}
WORK = re.compile(r"\b(?:works? (?:at|for)|employed (?:at|by)|[A-Z][a-z]+ at)\s+([A-Z][\w&'.-]*(?:\s(?:[A-Z][\w&'.-]*|of|&)){0,3})")
MONTH = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
# Bits each learned fact adds when another account shows it: modest, under what a file fact earns (detective's
# birthday is bits(0.95, 0.003)), since the fact came from one account's own words, not the file.
WEIGHT = {"handle": match.bits(0.7, 0.05), "nickname": match.bits(0.6, 0.05), "city": match.bits(0.6, 0.1),
          "employer": match.bits(0.6, 0.05), "birthday": match.bits(0.7, 0.02), "family": match.bits(0.6, 0.02)}
SAME = {"handle": "username", "nickname": "name", "city": "place", "employer": "workplace", "birthday": "birthday",
        "family": "person"}


def _fold(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _known(case) -> dict:
    """What the file already has, so only new facts count as learned."""
    seeds = case.seeds()
    f = detective._facts(case)
    return {"names": {_fold(s.value) for s in seeds if s.kind == "name"},
            "handles": {_fold(s.value).lstrip("@") for s in seeds if s.kind == "username"},
            "towns": {t for p in f["places"] if (t := detective._town(p))} | {_fold(p) for p in f["places"]},
            "employers": {_fold(s.value) for s in seeds if s.kind == "employer"}, "md": f["md"],
            "last": (f["name"].split() or [""])[-1].lower()}


def _account(case, url: str) -> dict:
    """The confirmed account as detective reads candidates: {url, attrs}, attrs merged over its finding rows."""
    key, attrs = match.norm_url(url), {}
    for r in case.rows("select url, attrs from findings"):
        if match.norm_url(r["url"] or "") == key:
            attrs |= json.loads(r["attrs"] or "{}")
    return {"url": url, "attrs": attrs}


def _posts(case, url: str) -> list[dict]:
    """This account's saved posts, in postleads.gather's shape (gather reads every account in the set; keep this one's)."""
    from . import posts
    key = match.norm_url(url)
    mine = {p["url"] for p in posts.list_posts(case) if match.norm_url(p.get("account_url") or "") == key}
    return [p for p in postleads.gather(case) if p["url"] in mine] if mine else []


def learn(case, url: str) -> dict:
    """What the confirmed account at `url` teaches (see the module doc); merged into the case's sheet."""
    c, known, out = _account(case, url), _known(case), []
    a, bio = c["attrs"], " ".join(str(c["attrs"].get(k) or "") for k in ("bio", "biography", "description", "about"))

    def add(kind, value, text, quote, say, dig, seed=None):
        if quote and not detective.forbidden(say) and not detective.forbidden(text):  # a sentence that breaks the rules is dropped
            out.append({"kind": kind, "value": value, "text": text, "quote": str(quote)[:200], "url": url, "say": say, "dig": dig,
                        "seed": seed})

    for site, h in detective._handles_named(c):
        if h.lower() not in known["handles"]:
            name = SITE.get(site, site.title())
            add("handle", f"{site}:{h.lower()}", f"@{h} on {name}", next((m[0] for m in pivot.CROSS.finditer(bio) if m[2].lower() == h.lower()), f"@{h}"),
                f"The profile names the {name} account @{h}.", f"searching @{h} on {name}", seed=("username", h))
    shown = str(a.get("fullname") or a.get("name") or "").strip()
    if shown and _fold(shown) not in known["names"] and known["last"] and shown.lower().split()[-1:] == [known["last"]] \
            and len(shown.split()) >= 2:  # same surname, another first name: the name it goes by
        add("nickname", _fold(shown), f"goes by {shown}", shown, f'The profile shows the name "{shown}".',
            f"checking the other possible accounts for {shown}", seed=("name", shown))
    place = str(match.place_text(a) or "").strip()
    if place and _fold(place) not in known["towns"] and (detective._town(place) or "") not in known["towns"]:
        add("city", detective._town(place) or _fold(place), place, place, f'The profile shows the place "{place}".',
            f"searching the name with {place}", seed=("location", place))
    for job in [*(str(a[k]) for k in match.EMPLOYER_KEYS if isinstance(a.get(k), str)), *(m[1].rstrip(".") for m in WORK.finditer(bio))]:
        if _fold(job) not in known["employers"] and len(job) >= 4:
            quote = next((m[0].rstrip(".") for m in WORK.finditer(bio) if m[1].rstrip(".") == job), job)
            add("employer", _fold(job), f"works at {job}" if quote != job else job, quote, f'The profile reads "{quote}".',
                f"searching {job} with the name", seed=("employer", job))
    for mo, da, words in detective.birthdays(bio)[:1]:
        words = next((w.strip() for w in re.split(r"[.|·\n]", words) if detective.BDAY.search(w)), words)  # its own phrase
        if (mo, da) != known["md"]:
            add("birthday", f"{mo}/{da}", f"birthday {MONTH[mo - 1]} {da}", words, f'The profile reads "{words}".',
                f"checking the other possible accounts for a birthday on {MONTH[mo - 1]} {da}")
    for p in postleads.family(case, _posts(case, url)):
        ev = p["evidence"][0] if p["evidence"] else {}
        q = ev.get("quote") or ""
        # postleads gives a family word to every handle in the post ("my dad @a and my daughter @b": both parents), so a
        # handle the post names must sit right after an adult family word; a commenter (not named in it) used the word to them
        # (the quote is then just those words, so it never carries anyone else the post names, a child included)
        beside = list(re.finditer(postleads.FAM.pattern + r"\s*@?" + re.escape(p["who"]) + r"(?![\w])", q, re.I))
        named = re.search(rf"(?<![\w.]){re.escape(p['who'])}(?![\w])", q, re.I)
        if named:
            q = beside[0][0] if beside and all(postleads.FAMILY[m[1].lower()] in ADULT for m in beside) else ""
        elif any(postleads.FAMILY[m[1].lower()] not in ADULT for m in postleads.FAM.finditer(q)):
            q = ""  # a comment that also speaks of a child: left out whole
        if q and p["relation"] in ADULT and p["confidence"] != "low" and not graph.AGE_MINOR.search(q):
            who = f"@{p['who']}" if " " not in p["who"] else p["who"].title()
            add("family", _fold(p["who"]), f"a possible {p['relation']}, {who}", q, f'A post reads "{q}".', f"checking the other possible accounts for {who}")
    _save(case, out)
    # what her chosen account taught is searched like anything in the file: a seed, marked as coming from that account, so
    # the matcher never counts it for the account it came from, and coverage.sweep and the records by place pick it up
    seeds = [Seed(*f["seed"]) for f in out if f.get("seed")]
    if seeds:
        case.add_seeds(seeds, sources={x.value: url for x in seeds})
        case.db.commit()
    return {"learned": [{k: f[k] for k in ("kind", "text", "quote", "url", "say")} for f in out],
            "digging": list(dict.fromkeys(f["dig"] for f in out))}


def sheet(case) -> list[dict]:
    """Every fact learned in this case so far: [{kind, value, text, quote, url, say, dig}]."""
    return json.loads(case.meta(SHEET_KEY) or "[]")


def _save(case, facts: list[dict]):
    have = sheet(case)
    seen = {(f["kind"], f["value"]) for f in have}
    have += [f for f in facts if (f["kind"], f["value"]) not in seen and not seen.add((f["kind"], f["value"]))]
    case.db.execute("insert or replace into meta values (?, ?)", (SHEET_KEY, json.dumps(have)))
    case.db.commit()


def _near(text: str, needle: str) -> str | None:
    """The words around `needle` in `text`, as written; None when it isn't there."""
    i = text.lower().find(needle.lower()) if needle else -1
    return text[max(0, i - 30): i + len(needle) + 30].strip() if i >= 0 else None


def apply(case) -> int:
    """Each learned fact another possible account also shows becomes a clue on it (url and quote its own). Accounts she
    already decided on are left alone. Idempotent: add_clue dedupes on url + quote. Returns clues added."""
    from .search import platform_of
    facts, decided, added = sheet(case), case.decisions(), 0
    for r in case.rows("select url, attrs from findings"):
        url = r["url"] or ""
        if not url or decided.get(match.norm_url(url), {}).get("decision") in ("him", "not him"):
            continue
        attrs = json.loads(r["attrs"] or "{}")
        text, handle = detective._text({"attrs": attrs}), detective._handle_of(url)
        for f in facts:
            if f["url"] == url:
                continue
            quote = None
            if f["kind"] == "handle":
                site, h = f["value"].split(":", 1)
                quote = f"@{handle}" if handle == h and platform_of(url) in (site, {"twitter": "x"}.get(site)) else None
            elif f["kind"] == "birthday":
                mo, da = map(int, f["value"].split("/"))
                quote = next((w for m, d, w in detective.birthdays(text) if (m, d) == (mo, da)), None)
            elif f["kind"] == "family":
                quote = _near(text, f["value"])  # it names the same relative; an account that IS the relative is not the subject's
            else:  # nickname, city, employer: the words themselves
                quote = _near(text, f["value"])
            if quote and not any(c.get("url") == url and c.get("quote") == quote[:200] for c in attrs.get("clues", [])):
                say = f'The profile reads "{quote}"; an account the investigator chose shows the same {SAME[f["kind"]]}.'
                if not detective.forbidden(say):
                    added += detective.add_clue(case, url, {"type": f"learned_{f['kind']}", "weight": WEIGHT[f["kind"]],
                                                            "url": url, "quote": quote[:200], "say": say})
                    attrs.setdefault("clues", []).append({"url": url, "quote": quote[:200]})  # counted once per run too
    case.db.commit()
    return added


def selftest():
    """Offline, invented people: learn from a chosen account, then weigh the others."""
    import os
    import tempfile
    os.environ.setdefault("HUNT_HOME", tempfile.mkdtemp())
    from . import posts
    from .case import Case
    from .seed import Finding, Seed
    case = Case.create("casefacts selftest")
    case.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
    case.set_details(subject_dob="1990-03-14")
    seed, ig = Seed("name", "Dorian Quill"), "https://www.instagram.com/dq_boats/"
    case.add_finding(Finding("instagram", seed, "Instagram", ig, {"fullname": "Dory Quill", "location": "Tampa, FL",
                     "bio": "Estimator at Bayline Tile. tiktok @reelquill · bday 7/2"}))
    case.add_finding(Finding("tiktok", seed, "TikTok", "https://www.tiktok.com/@reelquill", {"name": "reel quill"}))
    case.add_finding(Finding("facebook", seed, "Facebook", "https://www.facebook.com/dory.q.77",
                     {"name": "Dory Quill", "bio": "Bayline Tile crew. Birthday: July 2", "location": "Tampa, FL"}))
    case.add_finding(Finding("x", seed, "X", "https://x.com/dquill_other", {"name": "Dorian Quill", "bio": "Portland, OR"}))
    case.decide(ig, "him")
    posts.add_posts(case, [{"source": "instagram", "url": f"{ig}p/{i}", "posted_at": f"2026-0{i}-01",
                            "text": f"Dinner with my dad @hal.quill and my daughter @kiddo.q #{i}", "account_url": ig}
                           for i in (1, 2)])
    case.db.execute("update posts set account_url = ?", (ig,))  # add_posts files them under its own source
    case.db.commit()
    got = learn(case, ig)
    kinds = {f["kind"]: f for f in got["learned"]}
    assert set(kinds) >= {"handle", "nickname", "city", "employer", "birthday", "family"}, kinds
    assert kinds["handle"]["text"] == "@reelquill on TikTok" and "tiktok @reelquill" in kinds["handle"]["quote"].lower()
    assert kinds["employer"]["text"] == "works at Bayline Tile" and kinds["birthday"]["text"] == "birthday July 2"
    assert "hal.quill" in kinds["family"]["text"] and not any("kiddo" in f["text"] for f in got["learned"])  # a child: never
    assert all(f["url"] == ig and f["quote"] and not detective.forbidden(f["say"]) for f in got["learned"])
    assert "searching @reelquill on TikTok" in got["digging"]
    learn(case, ig)
    assert len(sheet(case)) == len(got["learned"])  # merged, not doubled
    n = apply(case)
    assert n >= 4 and apply(case) == 0  # idempotent
    by = {r["url"]: match.clues(json.loads(r["attrs"])) for r in case.rows("select url, attrs from findings")}
    assert any(c["type"] == "learned_handle" for c in by["https://www.tiktok.com/@reelquill"])
    assert {c["type"] for c in by["https://www.facebook.com/dory.q.77"]} >= {"learned_nickname", "learned_city", "learned_employer", "learned_birthday"}
    assert not by["https://x.com/dquill_other"] and not by[ig]  # nothing it shows; the chosen account itself untouched
    return True
