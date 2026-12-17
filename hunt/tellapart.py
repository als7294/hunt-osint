"""Telling look-alikes apart: which fact would separate the possible accounts that share a name and a place, and the one
question for the investigator when the file can't.

A live run ends with many "maybe" accounts that all fit the name and town. gaps() groups them by what they share and
says, per fact in the file (birthday, relative, employer, middle name, age), which accounts don't show it yet and the
cheapest move that could (in the planner's tool names). question() asks her for the one thing only she can supply, from
templates (no model), never twice. answer() turns her reply into a seed or a typed person, so the next pass uses it.

Pure code: no model, no network. Checked by test_tellapart.py.
"""

import json
import re

from . import circle, detective, pivot
from .case import now
from .seed import Seed, detect

KEY = "tellapart_asked"  # case meta: {qid: {kind, text, about, status: answered|dismissed, answer, at}}
GROUPS = 5  # groups shown to the model
ACCOUNTS = 8  # accounts per group
POOL = 40  # possible accounts looked at
FACTS = ("birthday", "relative", "middle_name", "employer", "age")  # her dead giveaways and rule-outs, surest first
ORDER = ("nickname", "city", "relative", "birthday", "employer", "photo")  # what to ask her, most useful first
YES = re.compile(r"^\s*(?:y|yes|yeah|yep|correct|right|true)\b", re.I)
NO = re.compile(r"^\s*(?:n|no|nope|not|false|don'?t know|unknown)\b", re.I)


def _place(c: dict) -> str:
    """'Ocala, FL' (the town as shown) or 'FL', from the account's location; '' when it shows none."""
    loc = str(c["attrs"].get("location") or "")
    if town := detective._town(loc):
        st = sorted(detective._states_in(loc))
        return f"{town.title()}, {st[0]}" if st else town.title()
    return ", ".join(sorted(detective._states_in(loc)))


def _pool(case, report: dict, s: dict) -> list[tuple[dict, list[str]]]:
    """(candidate, name words) for the top possible accounts whose name can be theirs, not ruled out by her or a fact."""
    out = []
    for c in report.get("candidates", [])[:POOL]:
        if c.get("kind", "account") != "account" or c.get("tier") not in ("set", "maybe") or c.get("decision") in ("him", "not him"):
            continue  # an account she already decided on is no look-alike: there is nothing left to tell apart
        if any(not t.get("for") and t.get("strong") for t in c.get("ties") or []):
            continue
        words = pivot._words(str(c["attrs"].get("fullname") or c["attrs"].get("name") or ""))
        if detective.name_fits(s, words):
            out.append((c, words))
    return out


def _shown(c: dict, words: list[str], s: dict) -> set[str]:
    """The facts this account already shows (for or against): nothing left to learn there."""
    got = detective.judge(s, detective._as_account(c))
    kinds = {t["kind"] for t in got["ties"] + got["rule_outs"]}
    kinds |= {str(k.get("type", "")).removeprefix("detective_") for k in c["attrs"].get("clues") or [] if isinstance(k, dict)}
    kinds |= {t.get("kind") for t in c.get("ties") or []}
    if kinds & {"circle", "friend", "friends", "family"}:
        kinds.add("relative")
    if kinds & {"face"}:
        kinds.add("age")
    if len(words) > 2:
        kinds.add("middle_name")
    if detective.STATED.search(str(c["attrs"].get("bio") or "")):
        kinds.add("age")
    return kinds


def _relative_account(case, s: dict) -> str | None:
    """An account of a relative in the file, found by the circle: its followers are the surest tie."""
    names = {r["name"].lower() for r in s["relatives"]}
    for p in circle.load(case).get("people") or []:
        if str(p.get("name") or "").lower() in names and not p.get("minor"):
            for a in p.get("accounts") or []:
                if url := a if isinstance(a, str) else (a or {}).get("url"):
                    return url
    return None


def gaps(case, report: dict) -> list[dict]:
    """[{accounts: [url], share: [str], would_settle: [{fact, in_file, seen_on: [url], move: {tool, value} | None}]}]:
    groups of two or more possible accounts that share the name and place, biggest first; per fact, the accounts that
    already show it and the cheapest move that could show it on the rest (None when the file lacks the fact)."""
    s = detective.case_subject(case)
    name = detective._facts(case)["name"]
    groups: dict[tuple, list] = {}
    for c, words in _pool(case, report, s):
        groups.setdefault((words[0], words[-1]), []).append((c, words))  # the same name: where they say they live may differ
    rel_url = _relative_account(case, s) if s["relatives"] else None
    in_file = {"birthday": bool(s["md"]), "relative": bool(s["relatives"]), "middle_name": bool(s["middle"]),
               "employer": bool(s["employers"]), "age": bool(s["dob"])}
    out = []
    for (first, last), members in groups.items():
        if len(members) < 2:
            continue  # one account alone has no look-alike to tell apart
        members.sort(key=lambda m: m[0]["url"])
        members = members[:ACCOUNTS]
        urls = [m[0]["url"] for m in members]
        shown = {m[0]["url"]: _shown(m[0], m[1], s) for m in members}
        settle = []
        for fact in FACTS:
            seen = [u for u in urls if fact in shown[u]]
            if len(seen) == len(urls):
                continue  # every account already shows it: it can't separate them further
            unseen = next(u for u in urls if u not in seen)
            move = None
            if in_file[fact]:
                move = {"birthday": {"tool": "open", "value": unseen}, "middle_name": {"tool": "open", "value": unseen},
                        "age": {"tool": "faces", "value": unseen},
                        "employer": {"tool": "search", "value": f"{name} {s['employers'][0] if s['employers'] else ''}".strip()},
                        "relative": {"tool": "followers", "value": rel_url} if rel_url else {"tool": "circle", "value": ""}}[fact]
            settle.append({"fact": fact, "in_file": in_file[fact], "seen_on": seen, "move": move})
        settle.sort(key=lambda x: not x["in_file"])  # stable: FACTS order within each half
        places = sorted({p for m in members if (p := _place(m[0]))})
        same = len(places) == 1 and all(_place(m[0]) for m in members)  # every one of them shows that one place
        out.append({"accounts": urls, "share": [f"name {first.title()} {last.title()}"] + ([f"place {places[0]}"] if same else []),
                    "places": places, "would_settle": settle})
    out.sort(key=lambda g: (-len(g["accounts"]), g["share"]))
    return out[:GROUPS]


# --- the one question for her -----------------------------------------------------------------------------------------

def asked(case) -> dict:
    return json.loads(case.meta(KEY) or "{}")


def _save(case, state: dict):
    case.db.execute("insert or replace into meta values (?, ?)", (KEY, json.dumps(state, ensure_ascii=False, sort_keys=True)))
    case.db.commit()


def _opened(c: dict) -> bool:
    """The profile was already read in full (open/read put what they saw in attrs): opening it again shows nothing new."""
    return bool(c["attrs"].get("page") or c["attrs"].get("read"))


def question(case, report: dict) -> dict | None:
    """{id, text, kind, about: [url]}: one plain question for her, only when the look-alikes can't be separated with what
    the file holds; None otherwise, or when everything worth asking was answered or dismissed."""
    g = gaps(case, report)
    if not g:
        return None
    by_url = {c["url"]: c for c in report.get("candidates", [])}
    tried = detective._tried(case) | {r["seed"].lower() for r in case.rows("select distinct seed from runs") if r["seed"]}
    def open_move(m):  # a move in the file still worth running
        if not m:
            return False
        if m["tool"] in ("open", "faces"):
            return not _opened(by_url.get(m["value"], {"attrs": {}}))
        if m["tool"] == "circle":
            return not circle.load(case).get("people")
        return m["value"].lower() not in tried
    if any(x["in_file"] and open_move(x["move"]) for grp in g for x in grp["would_settle"]):
        return None  # the file can still settle it: the planner's job, not hers
    s = detective.case_subject(case)
    name = detective._facts(case)["name"] or "the subject"
    done = asked(case)
    top = g[0]["accounts"]
    ask = []
    # a nickname: the look-alikes go by another first name than the file's
    for grp in g:
        shown = grp["share"][0].split()[1].lower()
        if shown != s["first"] and len(shown) >= 3:  # 'D. Quill' is an initial, not a nickname
            ask.append({"id": f"nickname:{shown}", "kind": "nickname", "about": grp["accounts"],
                        "text": f"Does {name} go by {shown.title()}?"})
    # a city: the groups differ by a place the file doesn't hold
    places = [p for grp in g for p in grp["places"]]
    file_towns = {t for p in detective._facts(case)["places"] if (t := detective._town(p))}
    new = list(dict.fromkeys(p for p in places if detective._town(p) not in file_towns and p.lower() not in file_towns))
    if len(new) >= 2 or (new and not file_towns):
        two = new[:2]
        ask.append({"id": "city:" + "|".join(sorted(two)), "kind": "city", "options": two,  # a button each: "yes" can't say which
                    "about": [u for grp in g if set(grp["places"]) & set(two) for u in grp["accounts"]],
                    "text": f"Has {name} lived in {' or '.join(two)}?"})
    if not s["relatives"]:
        ask.append({"id": "relative", "kind": "relative", "about": top,
                    "text": f"Who are {name}'s close relatives, and which city does each live in?"})
    if not s["md"]:
        ask.append({"id": "birthday", "kind": "birthday", "about": top, "text": f"What is {name}'s date of birth?"})
    if not s["employers"]:
        ask.append({"id": "employer", "kind": "employer", "about": top, "text": f"Where has {name} worked in the last ten years?"})
    ask.append({"id": "photo", "kind": "photo", "about": top, "text": f"Do you have a photo of {name}?"})
    for q in sorted(ask, key=lambda q: ORDER.index(q["kind"])):
        if q["id"] not in done and not detective.forbidden(q["text"]):
            return q | {"about": q["about"][:ACCOUNTS]}
    return None


OPEN = "question_open"  # case meta: the question on her screen, until she answers or skips it


def question_kept(case, report: dict) -> dict | None:
    """question(), but the one already shown stays until she answers or skips it
    user interacts"), or every account it is about has left the case. question() is worked out again on each build."""
    q = question(case, report)
    try:
        was = json.loads(case.meta(OPEN) or "null")
    except ValueError:
        was = None
    here = {c["url"] for c in report.get("candidates", [])}
    if was and was["id"] not in asked(case) and (not was.get("about") or here & set(was["about"])):
        return was
    if q != was:
        case.db.execute("insert or replace into meta values (?, ?)", (OPEN, json.dumps(q)))
        case.db.commit()
    return q


def answer(case, qid: str, text: str | None, asked_text: str | None = None) -> dict:
    """Her answer to question `qid` (empty text: dismissed). Stored under KEY, then turned into what Hunt understands: a
    name, location, dob or employer seed she typed, or a person in her typed circle. {id, status, added: [str]}."""
    kind, _, about = qid.partition(":")
    if kind not in ORDER:
        raise ValueError(f"no question kind {kind!r}")
    text = (text or "").strip()[:500]
    state = asked(case)
    state[qid] = {"kind": kind, "status": "answered" if text else "dismissed", "answer": text or None, "at": now(),
                  "text": asked_text}
    added = []
    if text and not NO.match(text):
        last = (detective._facts(case)["name"].split() or [""])[-1]
        seeds = []
        if kind == "nickname":
            nick = about if YES.match(text) else text
            seeds = [Seed("name", f"{nick.title()} {last}" if len(nick.split()) == 1 else nick)]
        elif kind == "city":
            offered = about.split("|")
            said = [o for o in offered if o.split(",")[0].lower() in text.lower()] or (offered if YES.match(text) and len(offered) == 1 else [])
            seeds = [Seed("location", o) for o in said] or ([] if YES.match(text) else [Seed("location", text)])  # a bare yes to two places adds none
        elif kind == "birthday":
            seeds = [x for x in detect(f"dob:{text}") if re.match(r"\d{4}-\d\d-\d\d$", x.value)]
        elif kind == "employer":
            seeds = [Seed("employer", e.strip()) for e in re.split(r"[;\n]|, (?=[A-Z])", text) if len(e.strip()) >= 2][:5]
        elif kind == "relative":
            have = case.meta("known_people") or ""
            state[qid]["people_before"] = have  # undo() puts her list back as it was
            circle.set_known(case, f"{have}; {text}".strip("; ") if have else text)
            added = [f"person: {p['name']}" for p in circle.known(text)]
        if seeds:
            had = {(x.kind, x.value.lower()) for x in case.seeds()}
            state[qid]["seeds"] = [[x.kind, x.value] for x in seeds if (x.kind, x.value.lower()) not in had]  # only these are undone
            case.add_seeds(seeds, typed=True)
            added = [f"{x.kind}: {x.value}" for x in seeds]
        # photo: her answer is kept; the picture itself comes through the photo upload
    state[qid]["added"] = added
    _save(case, state)
    case.audit("question answered" if text else "question dismissed", {"id": qid, "added": added})
    case.db.commit()
    return {"id": qid, "status": state[qid]["status"], "added": added}


def answered(case) -> list[dict]:
    """Her past answers, newest first, for the screen to show with an undo: [{id, text, answer, added, status}]."""
    return [{"id": k, "text": v.get("text"), "answer": v.get("answer"), "added": v.get("added") or [], "status": v["status"]}
            for k, v in sorted(asked(case).items(), key=lambda kv: kv[1].get("at") or "", reverse=True)]


def undo(case, qid: str) -> dict:
    """Take an answer (or a skip) back: the seeds it added are removed, her list of people is put back as it was, and the
    question may be asked again. Accounts already found through it stay in the case; they are scored without it from
    the next pass. {id, status: "undone", removed: [str]}."""
    state = asked(case)
    if qid not in state:
        raise ValueError(f"no answer to {qid!r}")
    was = state.pop(qid)
    for kind, value in was.get("seeds") or []:
        case.db.execute("delete from seeds where kind = ? and value = ?", (kind, value))
    if "people_before" in was and (case.meta("known_people") or "").endswith(was.get("answer") or "\x00"):
        circle.set_known(case, was["people_before"])  # only when nothing was typed after it: her later edits are hers
    _save(case, state)
    case.audit("question answer undone", {"id": qid, "removed": was.get("added") or []})
    case.db.commit()
    return {"id": qid, "status": "undone", "removed": was.get("added") or []}
