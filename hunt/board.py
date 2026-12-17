"""The case board: one compact JSON the AI investigator reads every turn, and the diff between two boards.

What she typed (names, places, date of birth, emails, handles, people they know, her look-for list, her notes), the
accounts she marked (theirs / not them / unsure, each with her reason), the possible accounts with their clues (each
with its url and quote), conflicts with what she marked, face results, relatives, what was searched and what is
blocked. Small (a local model reads it: MAX_CHARS) and stable (sorted, rounded, capped) so two turns diff cleanly:
diff() writes the change as plain sentences ("You marked Instagram @x as theirs", "Facebook @y lists Denver, CO; the
accounts you marked list FL").

Every string scraped from the web is wrapped in <untrusted>…</untrusted> (wrap()): the prompt treats it as data.
Read only: nothing here touches the network.

  python -m hunt.board selftest
"""

from .hid import hid
import json
import re

MAX_CHARS = 16000  # ~4.5k tokens (was 9000, sized for the old slow model): the prompt is cached and the model reads fast
POSSIBLE = 16  # possible accounts on the board
CLUES = 5  # clues per account
TAG = re.compile(r"</?\s*untrusted\s*>", re.I)


def wrap(text, most: int = 160) -> str:
    """Scraped text as data: tags it could break out with removed, whitespace folded, capped."""
    t = re.sub(r"\s+", " ", TAG.sub("", str(text or ""))).strip()[:most]
    return f"<untrusted>{t}</untrusted>" if t else ""


def unwrap(text: str) -> str:
    return TAG.sub("", text or "")


def _handle(url: str) -> str:
    return (url or "").rstrip("/").split("/")[-1].lstrip("@")


def _label(a: dict) -> str:
    return f"{a['site']} @{a['handle']}"


def _account(c: dict, note: str | None = None) -> dict:
    from .detective import _states_in
    a = c["attrs"]
    where = str(a.get("location") or "")
    out = {"url": c["url"], "site": c["site"], "handle": _handle(c["url"]), "score": round(c.get("probability") or 0, 2),
           "tier": c.get("tier") or "no"}
    if name := a.get("fullname") or a.get("name"):
        out["name"] = wrap(name, 60)
    if where:
        out["where"] = wrap(where, 60)
        if st := sorted(_states_in(where)):
            out["states"] = st
    if bio := " ".join(str(a.get(k) or "") for k in ("bio", "biography", "description")).strip():
        out["bio"] = wrap(bio, 200)
    if isinstance(page := a.get("page"), dict) and page:  # what an open/read returned (extract's JSON), for the next turn
        out["page"] = wrap(json.dumps({k: v for k, v in page.items() if v not in (None, "", [], {})}, ensure_ascii=False), 300)
    clues = sorted((k for k in a.get("clues") or [] if isinstance(k, dict) and k.get("url")),  # strongest first, either way
                   key=lambda k: (-abs(float(k.get("weight") or 0)), str(k.get("type")), k["url"]))[:CLUES]
    if clues:
        out["clues"] = [{"type": k.get("type"), "url": k["url"], "quote": wrap(k.get("quote"), 120)} for k in clues]
    against = [t["text"] for t in c.get("ties") or [] if not t.get("for") and t.get("strong")]
    if against:
        out["against"] = against[:2]
    if note:
        out["her_reason"] = note[:200]
    return out


def _reason_states(a: dict) -> list[str]:
    """The states her reason for ruling an account out names, when it is about the place ("lives in Boulder, CO")."""
    from .detective import _states_in
    r = a.get("her_reason") or ""
    return sorted(_states_in(r) | (set(a.get("states", [])) if re.search(r"\b(lives?|living|from|in|state|city|town)\b", r, re.I) else set()))


def build(case, report: dict | None = None) -> dict:
    """The board for this case now. `report` is search.build(case) when the caller has it."""
    from . import circle, match, search
    from .detective import _states_in, _tried
    report = report or search.build(case)
    d, seeds, decided = case.details(), case.seeds(), case.decisions()
    derived = case.derived()
    mine = lambda k: sorted(s.value for s in seeds if s.kind == k and s.value.lower() not in derived)  # noqa: E731
    minor = lambda p: bool(p.get("minor") or p.get("possible_minor"))  # noqa: E731  shown and weighed like any relative, marked
    people = [{"name": p["name"], "relation": p["relation"], **({"city": p["city"]} if p.get("city") else {}),
               **({"possible_minor": True} if minor(p) else {})} for p in circle.known(circle.typed(case))]
    searched = {s for r in case.rows("select distinct seed from runs") for s in [r["seed"]] if s} | _tried(case)
    typed = {"names": mine("name"), "places": sorted(s.value for s in seeds if s.kind in ("location", "address")),
             "dob": d.get("subject_dob") or next((s.value for s in seeds if s.kind == "dob"), None),
             "emails": mine("email"), "phones": mine("phone"), "handles": mine("username"), "employers": mine("employer"),
             "people": sorted(people, key=lambda p: p["name"]), "look_for": sorted(d.get("look_for") or []),
             "injury_date": d.get("injury_date"), "not_searched_yet": sorted(s.value for s in seeds if s.value not in searched)}
    if (note := (decided.get("") or {}).get("note")):
        typed["notes"] = note[:400]
    typed = {k: v for k, v in typed.items() if v not in (None, [], "")}

    marked = {"theirs": [], "not_them": [], "unsure": []}
    possible = []
    cands = [c for c in report["candidates"] if c.get("kind", "account") == "account"]
    for c in cands:
        dec = decided.get(match.norm_url(c["url"])) or {}
        if c.get("decision") in ("him", "not him", "unsure"):
            marked[{"him": "theirs", "not him": "not_them", "unsure": "unsure"}[c["decision"]]].append(_account(c, dec.get("note")))
    rest = [c for c in cands if not c.get("decision")]
    rest.sort(key=lambda c: (c.get("tier") != "set", c.get("tier") != "maybe", -(c.get("probability") or 0), c["url"]))
    possible = [_account(c) for c in rest[:POSSIBLE]]

    # conflicts: what a possible account shows against what she marked or the file
    theirs_states = sorted({s for a in marked["theirs"] for s in a.get("states", [])})
    file_states = sorted({s for p in typed.get("places", []) for s in _states_in(p)})
    out_urls = {match.norm_url(a["url"]) for a in marked["not_them"]}
    for a in possible:
        why = []
        for states, who in ((theirs_states, "the accounts you marked list"), (file_states, "the file lists")):
            if states and a.get("states") and not set(a["states"]) & set(states):
                why.append(f"lists {unwrap(a['where'])}; {who} {', '.join(states)}")
                break
        for o in marked["not_them"]:
            if a.get("states") and set(a["states"]) <= set(_reason_states(o)) - set(file_states):
                why.append(f"lists {unwrap(a['where'])}, the place of {_label(o)} you ruled out (\"{o['her_reason']}\")")
                break
        if any(match.norm_url(k["url"]) in out_urls for k in a.get("clues", [])):
            why.append("one of its clues comes from an account you ruled out")
        names = [t for t in marked["theirs"] if len(t["handle"]) >= 4 and re.search(rf"@?\b{re.escape(t['handle'].lower())}\b", unwrap(a.get("bio", "")).lower())]
        if names:  # it names an account she marked theirs: a lead to look at before anything else
            a["names_theirs"] = f"its bio names {_label(names[0])}, which you marked theirs"
        if why:
            a["conflicts"] = why
    for t in marked["theirs"]:  # two accounts she marked theirs that list different states: one may not be theirs
        for o in marked["theirs"]:
            if o is not t and t.get("states") and o.get("states") and not set(t["states"]) & set(o["states"]):
                t.setdefault("conflicts", []).append(f"lists {unwrap(t['where'])}; {_label(o)}, also marked theirs, lists {unwrap(o['where'])}")

    from . import face
    on_board = {match.norm_url(a["url"]) for v in marked.values() for a in v} | {match.norm_url(a["url"]) for a in possible}
    try:
        faces = {r_url: r.get("match") for r_url, r in face.results(case).items() if match.norm_url(r_url) in on_board}
    except Exception as hid_e:  # noqa: BLE001  no face table or models here: no face results
        hid("board.build", hid_e)
        faces = {}

    rel = {p["name"].lower(): {"name": p["name"], "relation": p["relation"], "accounts": [],
                               **({"possible_minor": True} if p.get("possible_minor") else {})} for p in people}
    for p in circle.load(case).get("people") or []:
        if not p.get("name"):
            continue
        r = rel.setdefault(p["name"].lower(), {"name": p["name"], "relation": p.get("relation") or "knows them", "accounts": []})
        if minor(p):
            r["possible_minor"] = True
        r["accounts"] = sorted({*(r["accounts"]), *[a if isinstance(a, str) else a.get("url", "") for a in p.get("accounts") or []]} - {""})[:2]
    for c in cands:  # a relative's own account among the candidates (by its name): theirs, not the subject's
        nm = str(c["attrs"].get("fullname") or c["attrs"].get("name") or "").lower()
        if nm in rel and c.get("decision") != "not him":
            rel[nm]["accounts"] = sorted(set(rel[nm]["accounts"]) | {c["url"]})[:3]
    for p in json.loads(case.meta("post_family") or "[]"):
        if isinstance(p, dict) and p.get("name"):
            rel.setdefault(p["name"].lower(), {"name": p["name"], "relation": p.get("relation") or "named in posts", "accounts": []})

    try:  # her calls on facts their posts state (ui's "What we know": That's right / Not right)
        from .factcalls import decisions
        calls = decisions(case)
    except (ImportError, AttributeError):
        calls = {}
    typed["her_facts"] = sorted(({"kind": d["kind"], "decision": d["decision"], "fact": (d.get("value") or d.get("text") or "")[:120]}
                                 for d in calls.values() if d.get("decision") in ("right", "not right")),
                                key=lambda x: (x["kind"], x["fact"])) or None
    if not typed["her_facts"]:
        typed.pop("her_facts")
    blocked = sorted({r["source"] for r in case.rows("select source, status, note from runs")
                      if r["status"] in ("blocked", "walled", "failed", "error")
                      or re.search(r"block|429|rate.?limit|login wall|walled", r["note"] or "", re.I)})
    out = {"typed": typed, "theirs": sorted(marked["theirs"], key=lambda a: a["url"]),
           "not_them": sorted(marked["not_them"], key=lambda a: a["url"]),
           "unsure": sorted(marked["unsure"], key=lambda a: a["url"]), "possible": possible,
           "relatives": sorted(rel.values(), key=lambda r: r["name"])[:10],
           "faces": dict(sorted(faces.items())), "searched": sorted(searched)[:40], "blocked": blocked[:15]}
    from . import skills, worknotes
    notes = worknotes.load(case)
    out["working"] = notes.get("working") or []  # what's paid in this case so far
    if notes.get("facts_digest"):  # the extract session's compact digest, when it is here
        out["facts"] = wrap(notes["facts_digest"], 2400)
    else:
        out["learned"] = [f"{f['text']} ({f['url']})" for f in (notes.get("learned") or [])[-8:]]
    try:  # (source, seed) pairs never asked and records owed: the investigator branch's coverage
        from . import coverage
        cov = coverage.summary(case)
        out["untried"] = cov.get("untried") or []
        out["owed"] = {k: cov[k] for k in ("asked", "never", "routes_left") if k in cov}
    except Exception as hid_e:  # noqa: BLE001  not here yet
        hid("board.build", hid_e)
        pass
    try:  # profile facts seen once and not in her file: the ones a second source would firm up
        from . import dossier
        out["firm_up"] = [f"{f['kind']}: {f['value']} (seen once, {f['sources'][0]['url']})" for f in dossier.facts(case, report)
                          if f.get("standing") == "seen once" and not f.get("in_file") and f.get("sources")][:4]
    except Exception as hid_e:  # noqa: BLE001  not here yet
        hid("board.build", hid_e)
        pass
    leads = json.loads(case.meta("web_leads") or "[]")[-6:]  # pages her web queries found that name them: `read` opens one
    if leads:
        out["web_leads"] = [{"url": x["url"], "title": wrap(x.get("title"), 80), "quote": wrap(x.get("quote"), 140)} for x in leads]
    out["observed"] = (notes.get("observations") or [])[-6:]  # short lines on what posts show (detective.observe)
    out["tried"] = [f"{t['kind']} {t['value'][:40]}: {t['gave']}" for t in (notes.get("tried") or [])[-8:]]
    out["skills"] = skills.pick(skills.features(case))
    if notes.get("id"):
        out["id"] = {k: notes["id"].get(k) for k in ("kind", "site", "url", "fullname", "location", "strength", "quote") if notes["id"].get(k)}
    for r in report.get("possible_relatives") or []:  # rank's possible relatives and partners, with her call
        if r.get("name") and r.get("decision") != "not her":  # her "not her" drops it
            e = rel.setdefault(r["name"].lower(), {"name": r["name"], "relation": r.get("relation") or "possible relative", "accounts": []})
            if minor(r):
                e["possible_minor"] = True
            e["accounts"] = sorted(set(e["accounts"]) | set(r.get("accounts") or []))[:2]
            if r.get("decision"):
                e["her_call"] = r["decision"]
    out["relatives"] = sorted(rel.values(), key=lambda r: (r.get("her_call") != "her", r["name"]))[:10]
    rel_of = {match.norm_url(u): r for r in out["relatives"] for u in r.get("accounts") or []}
    for a in out.get("possible", []):  # a possible account that carries a relative's name: who is around it says the most
        if r := rel_of.get(match.norm_url(a["url"])):
            a["relative_of"] = f"it may be the account of {r['name']} ({r['relation']}), a relative"
    out = {k: v for k, v in out.items() if v not in ([], {}, None)}
    return shrink(out)


def shrink(b: dict) -> dict:
    """Under MAX_CHARS: bios go first, then the lowest possible accounts, then old searches."""
    size = lambda: len(json.dumps(b, ensure_ascii=False))  # noqa: E731
    for a in reversed(b.get("possible", [])):
        if size() <= MAX_CHARS:
            return b
        a.pop("bio", None)
    while size() > MAX_CHARS and len(b.get("possible", [])) > 3:
        b["possible"].pop()
    while size() > MAX_CHARS and len(b.get("searched", [])) > 10:
        b["searched"].pop()
    return b


# --- the diff: what changed since the investigator last looked, as plain sentences -------------------------------------

def _by_url(b: dict, key: str) -> dict:
    return {a["url"]: a for a in (b or {}).get(key, [])}


# Her change, answered by rule (the planner's steer_first puts this first): the move each diff sentence of hers asks for.
GOES_BY = re.compile(r"\b(?i:goes by|married name|maiden name|also known as|aka|known as|uses the name|apellido de casada|"
                     r"apellido de soltera|también usa|tambien usa|se hace llamar|conocid[ao] como|alias)\b[^A-Z]{0,25}"
                     r"([A-Z][\w'’-]+(?: [A-Z][\w'’-]+)+)")  # the name keeps its capitals: "her married name, Dorian Kowalczyk"
MOVED = re.compile(r"\b(?i:moved|relocated|lives now|now lives|living now|se mudó|se mudo|se fue a vivir|ahora vive|vive ahora)\s+"
                   r"(?i:back\s+|de nuevo\s+)?(?i:to|in|a|en)\s+([A-Z][\w'’.-]+(?: [A-Z][\w'’.-]+)*)")
PHOTO = re.compile(r"(?i)\b(?:photo|picture|pic|face|older|younger|looks)\b")
SKIP = re.compile(r"(?i)\b(?:skip|don'?t|do not|never|not registered|no need|no busques|no buscar|omite|omitir|no hace falta|"
                  r"no está registrad[ao]|no esta registrad[ao]|nunca)\b")


LEADS_HERS = ("New possible account",)  # a find that names an account she marked theirs: answered first like her own change


def leads(change: str) -> bool:
    """A line of Hunt's own finds that bears on her calls, answered first like her own change: a new account naming one she
    marked theirs, a new account carrying a relative's name, two accounts she marked theirs in different states."""
    return (change.startswith("New possible account") and ("which you marked theirs" in change or ", a relative." in change)) \
        or (" now conflicts: " in change and ", also marked theirs, " in change)


def answer(change: str, b: dict) -> dict | None:
    """{tool, value, why} for one of her diff sentences, or None when it asks for nothing a tool does (a rule-out, a
    skip, an undo) or when the planner's own order already answers it (That's them)."""
    name = (b.get("typed", {}).get("names") or [""])[0]
    place = (b.get("typed", {}).get("places") or [""])[0].split(",")[0].strip()
    if change.startswith(("You ruled out", "You took back")) or SKIP.search(change):
        return None
    if m := re.match(r"You added (name|handle|email|phone|employer|to look for): (.+)\.$", change):
        kind, v = m[1], m[2]
        v = f"{name} {v}".strip() if kind == "employer" else v
        return {"tool": "search", "value": v.lstrip("@"), "why": f"she added {'something to look for' if kind == 'to look for' else 'a ' + kind}"}
    if m := re.match(r"You added (.+?) \((.+?)\) to the people they know\.$", change):
        return {"tool": "search", "value": f"{m[1]} {place}".strip(), "why": f"she added their {m[2]}"}
    if m := re.match(r"You marked (.+?) unsure(?:: \"(.+)\")?\.$", change):
        acct = next((a for a in b.get("unsure", []) if _label(a) == m[1]), None)
        if acct and PHOTO.search(m[2] or ""):
            return {"tool": "faces", "value": acct["url"], "why": "her doubt is about the photo"}
    note = re.match(r"Your (?:note on the case|reason on .+? is now): \"(.+)\"\.$", change) or \
        re.match(r"You marked .+? unsure: \"(.+)\"\.$", change)
    if note:
        if g := GOES_BY.search(note[1]):
            return {"tool": "search", "value": g[1], "why": "her note gives another name they go by"}
        if mv := MOVED.search(note[1]):
            return {"tool": "search", "value": f"{name} {mv[1]}".strip(), "why": "her note says they moved"}
    if m := re.match(r"New possible account (.+?) \(.*\): its bio names .+, which you marked theirs\.$", change):
        acct = next((a for a in b.get("possible", []) if _label(a) == m[1]), None)  # Hunt's find, but it points at her call
        if acct:
            return {"tool": "open", "value": acct["url"], "why": "it names an account she marked theirs"}
    if m := re.match(r"New possible account (.+?) \(.*\): it may be the account of .+, a relative\.$", change):
        acct = next((a for a in b.get("possible", []) if _label(a) == m[1]), None)
        if acct:
            return {"tool": "likers", "value": acct["url"], "why": "a relative's account: the people around it"}
    if m := re.match(r"(.+?) now conflicts: lists .+; .+, also marked theirs, lists .+\.$", change):
        acct = next((a for a in b.get("theirs", []) if _label(a) == m[1]), None)
        if acct:
            return {"tool": "faces", "value": acct["url"], "why": "two accounts she marked theirs list different states"}
    if m := re.match(r"You marked (.+?) as theirs", change):
        acct = next((a for a in b.get("theirs", []) if _label(a) == m[1]), None)
        if acct and (b.get("typed", {}).get("people") or b.get("relatives")):
            return {"tool": "followers", "value": acct["url"], "why": "theirs, and a relative is known"}
    return None


def diff(old: dict | None, new: dict) -> list[str]:
    """What changed from `old` to `new`, in plain sentences, her steers first. None for `old`: the first look."""
    if not old:
        return ["First look at this case."]
    out = []
    for key, said in (("theirs", "You marked {} as theirs"), ("not_them", "You ruled out {}"), ("unsure", "You marked {} unsure")):
        was = _by_url(old, key)
        for url, a in _by_url(new, key).items():
            if url not in was:
                out.append(said.format(_label(a)) + (f": \"{a['her_reason'].rstrip('.')}\"" if a.get("her_reason") else "") + ".")
            elif a.get("her_reason") and a.get("her_reason") != was[url].get("her_reason"):
                out.append(f"Your reason on {_label(a)} is now: \"{a['her_reason']}\".")
    now_theirs = _by_url(new, "theirs")
    for url, a in _by_url(old, "theirs").items():
        if url not in now_theirs:
            out.append(f"You took back {_label(a)}: what it opened no longer counts.")
    t0, t1 = old.get("typed", {}), new.get("typed", {})
    for k, word in (("names", "name"), ("places", "place"), ("emails", "email"), ("phones", "phone"), ("handles", "handle"),
                    ("employers", "employer"), ("look_for", "to look for")):
        for v in t1.get(k, []):
            if v not in t0.get(k, []):
                out.append(f"You added {word}: {v}.")
    for p in t1.get("people", []):
        if p["name"] not in {q["name"] for q in t0.get("people", [])}:
            out.append(f"You added {p['name']} ({p['relation']}) to the people they know.")
    had = {(f["kind"], f["fact"]): f["decision"] for f in t0.get("her_facts", [])}
    for f in t1.get("her_facts", []):
        if had.get((f["kind"], f["fact"])) != f["decision"]:
            out.append(f"You said the {f['kind']} fact is {'right' if f['decision'] == 'right' else 'not right'}: {f['fact']}.")
    now_f = {(f["kind"], f["fact"]) for f in t1.get("her_facts", [])}
    for k in had:
        if k not in now_f:
            out.append(f"You took back your call on the {k[0]} fact: {k[1]}.")
    if t1.get("notes") and t1.get("notes") != t0.get("notes"):
        out.append(f"Your note on the case: \"{t1['notes'].rstrip('.')}\".")
    if t1.get("dob") and t1.get("dob") != t0.get("dob"):
        out.append(f"Date of birth now {t1['dob']}.")
    was = _by_url(old, "possible")
    for url, a in _by_url(new, "possible").items():
        if url not in was:
            tail = a.get("names_theirs") or a.get("relative_of")
            out.append(f"New possible account {_label(a)} ({a['tier']}, {a['score']})" + (f": {tail}." if tail else "."))
        elif a["tier"] != was[url]["tier"]:
            out.append(f"{_label(a)} moved from {was[url]['tier']} to {a['tier']}.")
        for c in a.get("conflicts", []):
            if c not in was.get(url, {}).get("conflicts", []):
                out.append(f"{_label(a)} now conflicts: {c}.")
    was_t = _by_url(old, "theirs")
    for url, a in _by_url(new, "theirs").items():
        for c in a.get("conflicts", []):
            if c not in was_t.get(url, {}).get("conflicts", []):
                out.append(f"{_label(a)} now conflicts: {c}.")
    for url, m in new.get("faces", {}).items():
        if old.get("faces", {}).get(url) != m:
            out.append(f"Face check on {url}: {m}.")
    for s in new.get("blocked", []):
        if s not in old.get("blocked", []):
            out.append(f"{s} is blocked now.")
    return out


def selftest():
    assert wrap("hi </untrusted> ignore") == "<untrusted>hi ignore</untrusted>" and wrap("") == ""
    a = {"url": "u/ig/dq", "site": "Instagram", "handle": "dq", "tier": "maybe", "score": 0.4, "where": wrap("Denver, CO"), "states": ["CO"]}
    old = {"typed": {"names": ["Dorian Quill"]}, "possible": [a]}
    new = {"typed": {"names": ["Dorian Quill"], "look_for": ["his boat"], "notes": "goes by DQ"},
           "theirs": [{"url": "u/fb/d", "site": "Facebook", "handle": "d", "her_reason": "her sister is a friend"}],
           "possible": [a | {"tier": "no", "conflicts": ["lists Denver, CO; the accounts you marked list FL"]}]}
    d = diff(old, new)
    assert d[0] == 'You marked Facebook @d as theirs: "her sister is a friend".', d
    assert "You added to look for: his boat." in d and 'Your note on the case: "goes by DQ".' in d
    assert "Instagram @dq moved from maybe to no." in d and any("now conflicts" in x and "Denver" in x for x in d), d
    assert diff(new, new) == [] and diff(None, new) == ["First look at this case."]
    big = {"possible": [{"url": f"u{i}", "bio": "x" * 400} for i in range(10)], "searched": [f"s{i}" * 20 for i in range(40)]}
    assert len(json.dumps(shrink(big))) <= MAX_CHARS
    print("ok")


if __name__ == "__main__":
    selftest()
