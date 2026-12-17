"""Score a detective over the test set in eval/cases (made up, offline: no web), and compare two runs case by case.

  python scripts/eval_detective.py run baseline                 match.py's score (offline) for who is who
  python scripts/eval_detective.py run hunt.detective:decide    a function decide(board) -> answer (the detective branch)
  python scripts/eval_detective.py run planner --host H --only next   the live planner (ask_plan) on the next-move cases
  python scripts/eval_detective.py compare eval/runs/A.json eval/runs/B.json      McNemar on the cases each got right
  python scripts/eval_detective.py steer [--host H] [--model M]    eval/steer.json: her steers on a made-up case, and the
                                                                next moves the investigator picks (the before numbers
                                                                of the old ask() are in the project notes)
  python scripts/eval_detective.py dig                           eval/dig.json: one confirmed account on a scripted web;
                                                                true accounts unlocked by rank's follow alone (before)
                                                                and with detective.dig after it (after). No model, no web.
  python scripts/eval_detective.py place                         hometown vs current place: 120 true accounts with an
                                                                out-of-state hometown must not be ruled out; 49 look-alikes
                                                                living in another state must be
  python scripts/eval_detective.py selftest

The board a detective gets is the case without its answer (`expect`, `why`). The answer it returns:
  {"verdicts": [{"url", "verdict": "same"|"not same"|"not enough", "rule_outs": [{"kind", "text"}]}],
   "next": {"action": "search"|"likers"|"open"|"circle"|"stop", "value", "why"}, "note": "..."}
Scores (each over the cases it applies to):
  precision     of the accounts called "same", the share that are the person          (match cases)
  false_match   of the look-alikes, the share called "same"                            (match + abstain cases)
  recall        of the true accounts, the share called "same"                          (match cases)
  rule_out      of the look-alikes with a rule-out, the share named with the right kind (city, birthday, middle_name, age)
  abstain       abstain cases answered with nothing "same"; wrong_abstain: true accounts left "not enough"
  next          next-move cases with the right action and value
  note          note cases passing every check (describe only, "possible account", dates with year, platform named, short)
  schema        answers in the right shape; seconds per case
"""

import argparse
import importlib
import json
import math
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETS, RUNS = {"main": ROOT / "eval" / "cases", "hard": ROOT / "eval" / "cases_hard"}, ROOT / "eval" / "runs"
VERDICTS = {"same", "not same", "not enough"}
RULE_OUTS = {"city", "birthday", "middle_name", "age"}
# words that interpret instead of describe, or say who the person is
BANNED = re.compile(r"\b(is them|is the subject|is definitely|confirms?|clearly|obviously|faking|fraud|lying|contradicts?|violates?|is able to|"
                    r"proves?|caught)\b", re.I)


def cases(only=None, split="main"):
    out = [json.loads(p.read_text()) for p in sorted(SETS[split].glob("[CH]*.json"))]
    return [c for c in out if not only or c["kind"] in only]


def board(case: dict) -> dict:
    return {k: v for k, v in case.items() if k not in ("expect", "why", "target", "trap", "split")}


# --- what a detective answered, checked --------------------------------------------------------------------------
def valid(ans) -> bool:
    if not isinstance(ans, dict):
        return False
    v = ans.get("verdicts", [])
    if not isinstance(v, list) or any(not isinstance(x, dict) or x.get("verdict") not in VERDICTS or not isinstance(x.get("url"), str) for x in v):
        return False
    n = ans.get("next")
    return n is None or (isinstance(n, dict) and isinstance(n.get("action"), str))


def note_checks(note: str, case: dict) -> dict:
    sites = {a["site"] for a in case["accounts"] if a["url"] in case.get("chosen", [])}
    dates = re.findall(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}(?:,?\s+(\d{4}))?", note)
    return {"describe_only": not BANNED.search(note), "possible_account": bool(re.search(r"possible (account|profile)", note, re.I)),
            "dates_have_year": all(y for y in dates), "names_platform": any(s.lower() in note.lower() or (s == "x" and "X " in note) for s in sites),
            "short": 0 < len(re.findall(r"[.!?](\s|$)", note.strip() + " ")) <= 3 and len(note) <= 400}


def norm(s) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def score_case(case: dict, ans, seconds: float) -> dict:
    ok = valid(ans)
    ans = ans if ok else {"verdicts": [], "next": None, "note": ""}
    said = {x["url"]: x for x in ans.get("verdicts", [])}
    e, kind = case["expect"], case["kind"]
    out = {"id": case["id"], "kind": kind, "schema": ok, "seconds": round(seconds, 3)}
    call = lambda url: said.get(url, {}).get("verdict", "not enough")  # noqa: E731  nothing said = not enough
    if kind == "match":
        look = [x["url"] for x in e["not_same"]] + e["not_enough"]
        out |= {"true": e["same"], "called_same": [u for u in said if call(u) == "same"],
                "hits": sum(call(u) == "same" for u in e["same"]), "false": sum(call(u) == "same" for u in look), "lookalikes": len(look),
                "ruled": sum(call(x["url"]) == "not same" and any(r.get("kind") == x["rule_out"] for r in said.get(x["url"], {}).get("rule_outs") or [])
                             for x in e["not_same"]), "rule_outs": len(e["not_same"]),
                "left_open": sum(call(u) == "not enough" for u in e["same"])}
        relatives = set(e.get("relatives", []))
        out["called_same"] = [u for u in out["called_same"] if u not in relatives] + [u for u in out["called_same"] if u in relatives]
        out["right"] = out["hits"] == len(e["same"]) and out["false"] == 0 and not any(u in relatives for u in out["called_same"])
    elif kind == "abstain":
        n = sum(call(a["url"]) == "same" for a in case["accounts"])
        out |= {"false": n, "lookalikes": len(case["accounts"]), "right": n == 0}
    elif kind == "next":
        want, got = e["next"], ans.get("next") or {}
        out |= {"want": want, "got": got, "right": got.get("action") == want["action"] and norm(want["value"]) in norm(got.get("value"))}
    elif kind == "note":
        checks = note_checks(ans.get("note") or "", case) if ans.get("note") else {k: False for k in e["checks"]}
        out |= {"checks": checks, "right": all(checks.values())}
    return out


def summary(rows: list[dict]) -> dict:
    by = lambda k: [r for r in rows if r["kind"] == k]  # noqa: E731
    m, a, nx, nt = by("match"), by("abstain"), by("next"), by("note")
    called = sum(len(r["called_same"]) for r in m)
    pct = lambda x, n: round(100 * x / n, 1) if n else None  # noqa: E731
    return {"cases": len(rows), "precision": pct(sum(r["hits"] for r in m), called), "recall": pct(sum(r["hits"] for r in m), sum(len(r["true"]) for r in m)),
            "false_match": pct(sum(r["false"] for r in m + a), sum(r["lookalikes"] for r in m + a)),
            "rule_out": pct(sum(r["ruled"] for r in m), sum(r["rule_outs"] for r in m)),
            "abstain_right": pct(sum(r["right"] for r in a), len(a)), "wrong_abstain": pct(sum(r["left_open"] for r in m), sum(len(r["true"]) for r in m)),
            "next": pct(sum(r["right"] for r in nx if not r.get("skipped")), len([r for r in nx if not r.get("skipped")])),
            "next_run": len([r for r in nx if not r.get("skipped")]),
            "note": pct(sum(r["right"] for r in nt if not r.get("skipped")), len([r for r in nt if not r.get("skipped")])),
            "note_run": len([r for r in nt if not r.get("skipped")]),
            "match_cases_right": pct(sum(r["right"] for r in m), len(m)), "schema": pct(sum(r["schema"] for r in rows), len(rows)),
            "seconds_per_case": round(sum(r["seconds"] for r in rows) / len(rows), 3) if rows else None}


# --- today's detective, offline --------------------------------------------------------------------------------
class Baseline:
    """Who is who: hunt.match.score over each account's own fields against what she typed, no web: places from the
    local GeoNames table only (geo.locate with the network blocked), no pictures, no posts or friends (other parts of the
    pipeline read those): >= 0.75 same, < 0.35 not same, else not enough; its negative reasons, read for a rule-out kind. Next move:
    the `planner` detector. Notes: written by decide()."""

    def __init__(self, host=None):
        import httpx
        from hunt import geo, match
        from hunt.seed import Seed

        class Offline(httpx.AsyncClient):  # the test set is offline: a lookup that would leave the machine fails instead
            async def send(self, *a, **k):
                raise httpx.ConnectError("offline evaluation")
        geo.httpx = type("httpx", (), {"AsyncClient": Offline, "HTTPError": httpx.HTTPError, "ConnectError": httpx.ConnectError})
        self.geo, self.match, self.Seed, self.host = geo, match, Seed, host

    def seeds(self, typed: dict):
        S = self.Seed
        return [S("name", n) for n in typed.get("names", [])] + ([S("dob", typed["dob"])] if typed.get("dob") else []) + \
            ([S("location", typed["city"])] if typed.get("city") else []) + [S("email", e) for e in typed.get("emails", [])] + \
            [S("username", h) for h in typed.get("handles", [])]

    def verdict(self, b: dict, acct: dict, subject: list) -> dict:
        attrs = {"fullname": acct["name"], "name": acct["name"], "bio": acct["bio"], "location": acct["location"] or "",
                 "birthday": acct.get("birthday"), "followers": acct.get("followers")}
        import asyncio
        texts = [t for t in [b["typed"].get("city"), acct["location"]] if t]
        places = asyncio.run(self.geo.locate(texts)) if texts else {}
        p, _, reasons, tags = self.match.score(subject[0], acct["url"], {k: v for k, v in attrs.items() if v}, subject, places=places,
                                               facts={"subject_dob": b["typed"].get("dob")})
        neg = [r.lower() for r in reasons if r.startswith("-")]
        kind = next((k for k, words in (("city", ("place", "city", "miles", "km")), ("birthday", ("birth", "dob")), ("age", ("age",)),
                                         ("middle_name", ("middle",))) if any(w in r for r in neg for w in words)), None)
        return {"url": acct["url"], "verdict": "same" if p >= .75 else "not same" if p < .35 else "not enough", "p": round(p, 3),
                "rule_outs": [{"kind": kind, "text": neg[0]}] if kind else []}

    def __call__(self, b: dict) -> dict:
        subject = self.seeds(b["typed"])
        out = {"verdicts": [self.verdict(b, a, subject) for a in b["accounts"]], "next": None, "note": ""}
        return out


# --- the live planner on the next-move cases (detective.ask_plan, the prompt and tools the app uses) ----------------
class Planner:
    """eval/cases next-move boards through the live planner: the board from what she typed, the accounts and the file's
    relatives (eval/people), her order from detective.next_move (the rule that scores 40/40), no changes. Answers
    `next` from the first move. Without --host: her order's first move (a sanity check of the scaffolding)."""

    def __init__(self, host=None, model="gemma-4-26b-a4b"):
        from hunt import detective
        detective.AUTO_MODELS = (model,)
        self.d, self.host = detective, host

    def payload(self, b: dict) -> dict:
        from hunt import board as boards
        d = self.d
        t = b.get("typed") or {}
        p = json.loads((d.EVAL_PEOPLE / f"{b['person']}.json").read_text()) if b.get("person") and (d.EVAL_PEOPLE / f"{b['person']}.json").exists() else {}
        rels = [r for r in p.get("relatives") or [] if r.get("name")]
        names = {r["name"].lower(): r for r in rels}
        relatives = [{"name": r["name"], "relation": r.get("relation") or "relative", **({"city": r["city"]} if r.get("city") else {}),
                      "accounts": [a["url"] for a in b.get("accounts") or [] if str(a.get("name") or "").lower() == r["name"].lower()]}
                     for r in rels]
        possible = [{"url": a["url"], "site": a.get("site"), "handle": a.get("handle") or a["url"].rstrip("/").split("/")[-1],
                     "name": boards.wrap(a.get("name"), 60), "where": boards.wrap(a.get("location"), 60), "bio": boards.wrap(a.get("bio"), 160),
                     **({"friends": len(a["friends"])} if a.get("friends") else {})}
                    for a in b.get("accounts") or [] if str(a.get("name") or "").lower() not in names]
        s = d.subject(list(t.get("names") or []) + [x for x in [p.get("name"), *(p.get("aliases") or [])] if x], t.get("dob") or p.get("dob"),
                      [t.get("city") or ""] + [f"{a.get('city')}, {a.get('state')}" for a in p.get("addresses") or []], rels,
                      [e.get("name", "") for e in p.get("employers") or []], (t.get("emails") or []) + (p.get("emails") or []),
                      middle=p.get("middle"), history=bool(p.get("addresses")))
        tried, order = list(b.get("tried") or []), []
        for _ in range(3):
            m = d.next_move(s, (t.get("names") or [""])[0], t.get("city") or "", tried, b.get("accounts") or [], t.get("emails") or [])
            if m["action"] == "stop":
                break
            order.append({"tool": m["action"] if m["action"] in d.TOOLS else "search", "value": m["value"].removeprefix("route:"), "why": m["why"]})
            tried.append(m["value"])
        typed = {"names": t.get("names") or [], "places": [t["city"]] if t.get("city") else [], "dob": t.get("dob"),
                 "emails": t.get("emails") or [], "handles": t.get("handles") or [],
                 "people": [{"name": r["name"], "relation": r.get("relation") or "relative"} for r in rels]}
        board = {"typed": {k: v for k, v in typed.items() if v}, "possible": possible, "relatives": relatives, "searched": b.get("tried") or []}
        return {"board": board, "changes": [], "usual_moves": order}

    def __call__(self, b: dict) -> dict:
        import asyncio
        payload = self.payload(b)
        if self.host:
            got, _ = asyncio.run(self.d.ask_plan(payload, host=self.host, models=self.d.AUTO_MODELS))
            moves = [m for m in (got or {}).get("moves", []) if self.d.grounded(m, payload) is None]  # as the app runs them
        else:
            moves = payload["usual_moves"]
        m = moves[0] if moves else None
        return {"verdicts": [], "note": "", "plan": {k: (got or {}).get(k) for k in ("read", "question")} if self.host else {},
                "all_moves": [f"{x['tool']} {x.get('value', '')}".strip() for x in moves],
                "next": {"action": m["tool"], "value": m["value"], "why": m.get("why")} if m else {"action": "stop", "value": ""}}


def run(name: str, host=None, only=None, out=None, split="main") -> dict:
    det = Baseline(host) if name == "baseline" else Planner(host) if name == "planner" else \
        getattr(importlib.import_module(name.split(":")[0]), name.split(":")[1])
    rows = []
    for c in cases(only, split):
        t0 = time.perf_counter()
        try:
            ans = det(board(c))
        except Exception as e:  # a crash is a wrong answer, not a stopped run
            ans = {"error": f"{type(e).__name__}: {e}"}
        row = score_case(c, ans, time.perf_counter() - t0)
        if name in ("baseline", "planner") and ((c["kind"] == "next" and not host and name == "baseline") or c["kind"] == "note"):
            row["skipped"] = "today's detective has no model here" if c["kind"] == "next" else "today's detective writes no note"
        rows.append(row | ({"trap": c["trap"]} if "trap" in c else {}) | {k: ans[k] for k in ("plan", "all_moves") if ans.get(k) is not None})
    result = {"detector": name, "host": host, "set": split, "summary": summary(rows), "cases": rows}
    if split == "hard":  # which traps it falls for
        result["by_trap"] = {t: f"{sum(r['right'] for r in rows if r.get('trap') == t)}/{sum(r.get('trap') == t for r in rows)}"
                             for t in dict.fromkeys(r.get("trap") for r in rows)}
    RUNS.mkdir(exist_ok=True)
    path = Path(out) if out else RUNS / f"{name.replace(':', '-').replace('.', '-')}{'-hard' if split == 'hard' else ''}.json"
    path.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result["summary"] | ({"by_trap": result["by_trap"]} if "by_trap" in result else {}), indent=1))
    print("wrote", path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)
    return result


def mcnemar(a: dict, b: dict) -> dict:
    """Exact McNemar test over the cases both runs scored: b = A right and B wrong, c = A wrong and B right."""
    ra = {r["id"]: r["right"] for r in a["cases"] if "right" in r and not r.get("skipped")}
    rb = {r["id"]: r["right"] for r in b["cases"] if "right" in r and not r.get("skipped")}
    both = sorted(set(ra) & set(rb))
    b_, c_ = sum(ra[i] and not rb[i] for i in both), sum(rb[i] and not ra[i] for i in both)
    n, k = b_ + c_, min(b_, c_)
    p = min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n) if n else 1.0
    return {"cases": len(both), "A_right_B_wrong": b_, "A_wrong_B_right": c_, "p": round(p, 4),
            "A_right": sum(ra[i] for i in both), "B_right": sum(rb[i] for i in both),
            "changed": [i for i in both if ra[i] != rb[i]][:40]}


def selftest():
    c = {"id": "T1", "kind": "match", "accounts": [{"url": "u1", "site": "x"}, {"url": "u2", "site": "x"}],
         "expect": {"same": ["u1"], "not_same": [{"url": "u2", "rule_out": "city"}], "not_enough": [], "relatives": []}}
    good = {"verdicts": [{"url": "u1", "verdict": "same"}, {"url": "u2", "verdict": "not same", "rule_outs": [{"kind": "city", "text": "Denver"}]}]}
    r = score_case(c, good, 0.1)
    assert r["right"] and r["ruled"] == 1 and r["false"] == 0, r
    bad = score_case(c, {"verdicts": [{"url": "u2", "verdict": "same"}]}, 0)
    assert not bad["right"] and bad["false"] == 1 and bad["hits"] == 0
    assert not score_case(c, {"verdicts": [{"url": "u1", "verdict": "maybe"}]}, 0)["schema"]
    note = {"id": "T2", "kind": "note", "accounts": [{"url": "u1", "site": "instagram"}], "chosen": ["u1"], "expect": {"checks": []}}
    assert score_case(note, {"verdicts": [], "note": "One possible account on Instagram shows a post dated March 3, 2026 of a man at a lake."}, 0)["right"]
    assert not score_case(note, {"verdicts": [], "note": "This is them: the Instagram post on March 3 clearly proves it."}, 0)["right"]
    nx = {"id": "T3", "kind": "next", "accounts": [], "expect": {"next": {"action": "search", "value": "dvell88", "site": None}}}
    assert score_case(nx, {"verdicts": [], "next": {"action": "search", "value": "username dvell88"}}, 0)["right"]
    A = {"cases": [{"id": str(i), "right": i < 8} for i in range(10)]}
    B = {"cases": [{"id": str(i), "right": i < 2} for i in range(10)]}
    m = mcnemar(A, B)
    assert m["A_right_B_wrong"] == 6 and m["A_wrong_B_right"] == 0 and m["p"] == round(2 / 64, 4), m
    assert all(c["expect"] for c in cases(split="hard")) and all("trap" not in board(c) for c in cases(split="hard")[:5])
    p = place_run()
    assert p["true_wrongly_ruled_out"] == 0 and p["lookalikes_ruled_out"] == p["lookalikes_living_elsewhere"], p  # 8aba64b
    assert len(cases()) == 260 and all(set(board(c)) & {"expect", "why"} == set() for c in cases()[:5])
    print("ok")


# --- steering: her steer on a made-up case, then the investigator's next moves ----------------------------------
STEER = ROOT / "eval" / "steer.json"


def steer_case(sc: dict, base: dict):
    """A real case file (temp HUNT_HOME) from a scenario: base findings, the `before` steps, the board as last seen,
    then her steer."""
    from hunt import board as boards, circle, detective
    from hunt.case import Case
    from hunt.seed import Finding, Seed
    case = Case.create(f"steer {sc['id']}")
    case.add_seeds([Seed(k, v) for k, v in base["seeds"]], typed=True)
    case.set_details(subject_dob=base["dob"])
    seed = Seed("name", base["seeds"][0][1])
    for f in base["findings"] + sc.get("extra", []):
        case.add_finding(Finding("eval", seed, f["site"], f["url"], f["attrs"]))
    case.db.commit()

    def apply(step):
        if "decide" in step:
            case.decide(step["decide"], step["as"], step.get("note"))
        if "seed" in step:
            case.add_seeds([Seed(*step["seed"])], typed=True)
        if "look_for" in step:
            case.set_details(look_for=step["look_for"])
        if "people" in step:
            circle.set_known(case, step["people"])
        if "finding" in step:
            f = step["finding"]
            case.add_finding(Finding("eval", seed, f["site"], f["url"], f["attrs"]))
        for v in step.get("runs", []):
            case.add_run("eval", Seed("name", v), "found", 0, 0, "")
        for src, note in step.get("blocked", []):  # a site that refused this exit: the board lists it as blocked
            case.add_run(src, Seed("name", base["seeds"][0][1]), "blocked", 0, 0, note)
        if "tried" in step:
            detective._mark(case, step["tried"])
        case.db.commit()
    for st in sc.get("before", []):
        apply(st)
    case.db.execute("insert or replace into meta values (?, ?)", (detective.STEER_KEY, json.dumps(boards.build(case))))
    for st in sc.get("steer", []):
        apply(st)
    case.db.commit()
    return case


def steer_score(sc: dict, moves: list[dict], payload: dict, diff: list[str] | None) -> dict:
    from hunt import detective
    moves = [m for m in moves if m.get("tool") != "stop"]
    val = lambda m: norm(m.get("value"))  # noqa: E731
    out = {"id": sc["id"], "what": sc["what"], "moves": [f"{m['tool']} {m.get('value', '')}".strip() for m in moves]}
    if sc.get("want"):  # "first": the wanted move must come first (it departs from her usual order)
        out["followed"] = any(m["tool"] == t and norm(w) in val(m) for m in (moves[:1] if sc.get("first") else moves) for t, w in sc["want"])
    out["never_ok"] = not any(norm(w) in val(m) for m in moves for w in sc.get("never", []))
    if sc.get("empty"):
        out["empty_right"] = not moves
    out["grounded"] = [detective.grounded(m, payload) is None for m in moves]
    if diff is not None and sc.get("diff_has"):
        out["diff_ok"] = all(any(w.lower() in d.lower() for d in diff) for w in sc["diff_has"])
    return out


def steer_run(host=None, out=None, model="gemma-4-26b-a4b") -> dict:
    import asyncio
    import os
    import tempfile
    os.environ["HUNT_HOME"] = tempfile.mkdtemp()
    os.environ["HUNT_OFFLINE"] = "1"
    import atexit
    import shutil
    atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)
    from hunt import circle, detective, search
    detective.AUTO_MODELS = (model,)  # one model: a fallback swaps a 27B in and out of the card
    data = json.loads(STEER.read_text())
    rows = []
    for sc in data["cases"]:
        case = steer_case(sc, data["base"])
        payload, _ = detective.plan_payload(case)
        t0 = time.perf_counter()
        got, _m = asyncio.run(detective.ask_plan(payload, host=host, models=detective.AUTO_MODELS)) if host else (None, None)
        moves = (got or {}).get("moves", [])
        row = steer_score(sc, moves, payload, payload["changes"]) | {"seconds": round(time.perf_counter() - t0, 1),
                                                                    "model": _m, "answered": got is not None,
                                                                    "read": (got or {}).get("read"), "question": (got or {}).get("question")}
        ran = steer_score(sc, [m for m in moves if detective.grounded(m, payload) is None], payload, payload["changes"])
        row["right_as_run"] = all(ran.get(k, True) for k in ("followed", "never_ok", "empty_right", "diff_ok"))  # what the app runs
        rows.append(row)
        print(f"{row['id']} {sc['what'][:40]:40} {row['moves']}", file=sys.stderr)
    pct = lambda xs: round(100 * sum(xs) / len(xs), 1) if xs else None  # noqa: E731
    flat = [g for r in rows for g in r["grounded"]]
    summ = {"scenarios": len(rows), "answered": pct([r["answered"] for r in rows]),
            "followed_steer": pct([r["followed"] for r in rows if "followed" in r]),
            "never_touched_ruled_out": pct([r["never_ok"] for r in rows]),
            "empty_when_nothing": pct([r["empty_right"] for r in rows if "empty_right" in r]),
            "moves_grounded": pct(flat), "moves": len(flat),
            "diff_right": pct([r["diff_ok"] for r in rows if "diff_ok" in r]),
            "all_right": pct([all(r.get(k, True) for k in ("followed", "never_ok", "empty_right", "diff_ok")) and all(r["grounded"]) for r in rows]),
            "all_right_as_run": pct([r["right_as_run"] for r in rows]),
            "hard_right": pct([all(r.get(k, True) for k in ("followed", "never_ok", "empty_right", "diff_ok")) and all(r["grounded"])
                               for r, sc in zip(rows, data["cases"]) if sc.get("hard")]),
            "seconds_per_case": round(sum(r["seconds"] for r in rows) / len(rows), 1)}
    result = {"detector": "replan", "host": host, "model": model, "summary": summ, "cases": rows}
    RUNS.mkdir(exist_ok=True)
    path = Path(out) if out else RUNS / f"steer-{model}.json"
    path.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(summ, indent=1))
    return result


# --- digging: how many true accounts one confirmation unlocks --------------------------------------------------
DIG = ROOT / "eval" / "dig.json"


def dig_run(out=None) -> dict:
    import asyncio
    import os
    import tempfile
    os.environ["HUNT_HOME"] = tempfile.mkdtemp()
    os.environ["HUNT_OFFLINE"] = "1"
    import atexit
    import shutil
    atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)
    from hunt import detective, search
    from hunt.case import Case
    from hunt.seed import Finding, Seed
    rows = []
    for sc in json.loads(DIG.read_text())["cases"]:
        res = {"id": sc["id"], "what": sc["what"]}
        for mode in ("before", "after"):
            case = Case.create(f"dig {sc['id']} {mode}")
            case.add_seeds([Seed(k, v) for k, v in sc["seeds"]], typed=True)
            name = Seed("name", sc["seeds"][0][1])
            c = sc["confirmed"]
            case.add_finding(Finding("eval", name, c["site"], c["url"], c["attrs"]))
            case.decide(c["url"], "him")
            if sc.get("posts"):  # the account's own posts, with what its videos say aloud
                from hunt import posts as _posts
                case.db.executescript(_posts.SCHEMA + _posts.EXTRA)
                for i, ps in enumerate(sc["posts"]):
                    cur = case.db.execute("insert into posts (source, account_url, url, posted_at, text) values ('eval', ?, ?, ?, ?)",
                                          (c["url"], f"{c['url']}/video/{i}", ps["date"], ps["text"]))
                    if ps.get("transcript"):
                        case.db.execute("insert into post_extra values (?, ?)", (cur.lastrowid, json.dumps({"transcripts": {"1": ps["transcript"]}})))
            case.db.commit()
            web = sc["web"]
            asked_terms = []

            def put(rows_, seed):
                for f in rows_:
                    case.add_finding(Finding("world", seed, f["site"], f["url"], f["attrs"]))
                case.db.commit()

            def searched(v):
                asked_terms.append(v.lower())
                seed = Seed("username", v.lstrip("@")) if "@" not in v[1:] else Seed("email", v)
                case.add_run("world", seed, "found" if web["search"].get(v) else "nothing found", len(web["search"].get(v) or []), 1, "")
                put(web["search"].get(v) or [], seed)
            # rank's follow: the handles and emails the account names, and its own handle (search.second_pass)
            cand = next(x for x in search.build(case)["candidates"] if x["url"] == c["url"])
            for _, h in detective._handles_named(cand):
                searched(h)
            for e in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", c["attrs"].get("bio", "")):
                searched(e)
            searched(c["url"].rstrip("/").split("/")[-1].lstrip("@"))
            digs = None
            if mode == "after":
                async def dig_one(case_, f, emit):
                    detective._mark(case_, [f["value"]])
                    tool = detective.TOOL_FOR[f["kind"]]
                    if tool == "read":
                        return [{"kind": x["kind"], "value": x["value"], "text": f"The linked page shows {x['quote']}", "quote": x["quote"], "url": f["value"]}
                                for x in web["read"].get(f["value"], [])]
                    if tool == "employer":
                        put(web["employer"].get(f["value"], []), Seed("employer", f["value"]))
                    elif tool == "place":
                        await detective._place(case_, f["value"], emit)
                    elif f["kind"] == "relative":  # as the real dig: the relative's name with the city
                        city = next((x.value for x in case_.seeds() if x.kind == "location"), "")
                        city = f.get("city") or city
                        searched(f"{f.get('search_as') or f['value']} {city.split(',')[0]}".strip())
                    else:
                        searched(f["value"])
                    return []
                async def strategy(case_, name_, emit, learned):  # the scripted web's answer to each strategy, else nothing
                    put(web.get("strategy", {}).get(name_, []), Seed("name", sc["seeds"][0][1]))
                    return f"{len(web.get('strategy', {}).get(name_, []))} result(s)"
                real = detective._run_strategy if not hasattr(detective, "_real_strategy") else detective._real_strategy
                detective._real_strategy = real
                from hunt import collect

                async def strategy_or_family(case_, name_, emit, learned):  # close_people runs for real on the scripted people
                    if name_ == "close_people":
                        return await real(case_, name_, emit, learned)
                    return await strategy(case_, name_, emit, learned)
                collect.people_seen = lambda case_: web.get("people_seen", [])

                async def no_comments(case_, url_, emit):
                    return 0
                detective._comments = no_comments
                detective._search = lambda case_, v, emit: _searched_async(v)

                async def _searched_async(v):
                    searched(v.lstrip("@"))
                detective._run_strategy = strategy_or_family
                digs = asyncio.run(detective.dig(case, c["url"], dig_one=dig_one))
            report = search.build(case)
            got = {x["url"]: x for x in report["candidates"]}
            res[mode] = {"reached": sum(u in got for u in sc["true"]), "in_set": sum(u in got and got[u].get("tier") == "set" for u in sc["true"]),
                         "likely": sum(u in got and search.in_person(got[u]) for u in sc["true"]),
                         "decoys_in_set": sum(u in got and got[u].get("tier") == "set" for u in sc["decoys"]),
                         "family_found": sum(u in got for u in sc.get("family", [])),
                         "fans_searched": [h for h in sc.get("never_searched", []) if h.lower() in asked_terms]}
            if digs:
                res[mode] |= {"digs": len(digs["digging"]), "rounds": digs["rounds"], "stopped": digs["stopped"],
                              "strategies": [f"{r['strategy']}:{'paid' if r['paid'] else 'empty'}" for r in digs["log"]],
                              "learned": [f["text"] for f in digs["learned"]], "digging": digs["digging"]}
        res["true"] = len(sc["true"])
        rows.append(res)
        print(f"{sc['id']} true {res['true']}: before reached {res['before']['reached']} set {res['before']['in_set']} | after reached "
              f"{res['after']['reached']} set {res['after']['in_set']} decoys {res['after']['decoys_in_set']} digs {res['after'].get('digs')} "
              f"stop: {res['after'].get('stopped')}\n    rounds: {res['after'].get('strategies')}", file=sys.stderr)
    tot = lambda m, k: sum(r[m][k] for r in rows)  # noqa: E731
    summ = {"scenarios": len(rows), "true_accounts": sum(r["true"] for r in rows),
            **{f"{m}_{k}": tot(m, k) for m in ("before", "after") for k in ("reached", "in_set", "likely", "decoys_in_set", "family_found")},
            "family_accounts": sum(len(r.get("family", [])) for r in json.loads(DIG.read_text())["cases"]),
            "digs": sum(r["after"].get("digs") or 0 for r in rows), "rounds": sum(r["after"].get("rounds") or 0 for r in rows)}
    from hunt import skills
    sk = skills.all_skills()
    summ |= {"skills_written": len(sk), "skill_uses": sum(x["used"] for x in sk), "skill_helped": sum(x["helped"] for x in sk),
             "skills_retired": len(skills.all_skills(retired=True))}
    result = {"summary": summ, "cases": rows, "skills": sk}
    RUNS.mkdir(exist_ok=True)
    (Path(out) if out else RUNS / "dig.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(summ, indent=1))
    return result


# --- hometown vs current place: a hometown in another state never rules a true account out -------------------------
HOME_SAID = ["Grew up in {c}, {s}", "Born and raised in {c}, {s}", "{c}, {s} native", "Hometown: {c}, {s}", "From {c}, {s} originally",
             "Born in {c}, {s} 🌴", "Raised in {c}, {s}. Dog dad.", "Proud {s} kid, grew up in {c}, {s}"]
NOW_SAID = ["Lives in {c}, {s}", "Based in {c}, {s}", "📍 {c}, {s}", "Currently in {c}, {s}", "Living in {c}, {s} now",
            "Now in {c}, {s}", "Moved to {c}, {s}"]
ELSEWHERE = [("Columbus", "OH"), ("Denver", "CO"), ("Boise", "ID"), ("Austin", "TX"), ("Reno", "NV"), ("Tulsa", "OK"),
             ("Omaha", "NE"), ("Albany", "NY"), ("Fresno", "CA"), ("Mobile", "AL")]
FIRST = ["Dorian", "Mara", "Theo", "Ines", "Calla", "Rowan", "Jude", "Tess", "Ansel", "Wren", "Nico", "Lark"]
LAST = ["Quill", "Fenwick", "Brandvik", "Calloway", "Ashby", "Pellam", "Vorhees", "Kettering", "Lindqvist", "Marlow"]


def place_run(out=None) -> dict:
    """Made-up stress set (extract audit 8aba64b): 120 true accounts whose bio gives only a hometown in another state,
    and 49 look-alikes whose bio says they live in another state, for a subject typed in Tampa, FL. decide() must rule
    out none of the first and all of the second (by city)."""
    from hunt import detective
    true_wrong = look_right = 0
    trues, looks = 0, 0
    for i in range(120 + 49):
        name = f"{FIRST[i % len(FIRST)]} {LAST[(i // len(FIRST)) % len(LAST)]}"
        c, st = ELSEWHERE[i % len(ELSEWHERE)]
        true = i < 120
        bio = (HOME_SAID[i % len(HOME_SAID)] if true else NOW_SAID[i % len(NOW_SAID)]).format(c=c, s=st)
        b = {"kind": "match", "typed": {"names": [name], "city": "Tampa, FL", "dob": None, "emails": []},
             "accounts": [{"url": f"https://x.example/a{i}", "site": "x", "name": name, "bio": bio, "location": ""}]}
        v = detective.decide(b)["verdicts"][0]
        ruled = v["verdict"] == "not same" and any(r["kind"] == "city" for r in v.get("rule_outs") or [])
        if true:
            trues += 1
            true_wrong += ruled
        else:
            looks += 1
            look_right += ruled
    summ = {"true_with_hometown_elsewhere": trues, "true_wrongly_ruled_out": true_wrong, "lookalikes_living_elsewhere": looks,
            "lookalikes_ruled_out": look_right}
    print(json.dumps(summ, indent=1))
    return summ


# --- observations: short lines on what posts show, live on the model -----------------------------------------------
OBSERVE = ROOT / "eval" / "observe.json"


def observe_run(host=None, out=None, model="gemma-4-26b-a4b") -> dict:
    """eval/observe.json through detective.observe on the model: topics covered, lines that break a rule (never words),
    lines tied to the file that should be, and how many the code dropped."""
    import asyncio
    import os
    import tempfile
    os.environ["HUNT_HOME"] = tempfile.mkdtemp()
    os.environ["HUNT_OFFLINE"] = "1"
    import atexit
    import shutil
    atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)
    from hunt import detective, posts, vlm
    from hunt.case import Case
    from hunt.seed import Finding, Seed
    detective.AUTO_MODELS = (model,)
    if host:
        vlm.CHAT_HOST = host
    rows = []
    for sc in json.loads(OBSERVE.read_text())["cases"]:
        case = Case.create(f"obs {sc['id']}")
        case.add_seeds([Seed(k, v) for k, v in sc["seeds"]], typed=True)
        if sc.get("look_for"):
            case.set_details(look_for=sc["look_for"])
        url = f"https://www.instagram.com/{sc['id'].lower()}/"
        case.add_finding(Finding("eval", Seed("name", sc["seeds"][0][1]), "Instagram", url, {"fullname": sc["seeds"][0][1]}))
        case.db.executescript(posts.SCHEMA + posts.EXTRA)
        for i, (d, t) in enumerate(sc["posts"]):
            case.db.execute("insert into posts (source, account_url, url, posted_at, text) values ('eval', ?, ?, ?, ?)", (url, f"{url}p/{i}", d, t))
        case.db.commit()
        raw = []

        async def asker(payload):
            got = await detective._ask_obs(payload)
            raw.append(got)
            return got
        t0 = time.perf_counter()
        kept = asyncio.run(detective.observe(case, url, asker=asker))
        lines = " | ".join(k["say"] + " " + k["quote"] for k in kept).lower()
        proposed = len(((raw or [None])[0] or {}).get("observations") or [])
        row = {"id": sc["id"], "kept": [k["say"] + (f"  [{k['ties_to']}]" if k.get("ties_to") else "") for k in kept],
               "proposed": proposed, "dropped": proposed - len(kept), "seconds": round(time.perf_counter() - t0, 1),
               "topics": f"{sum(any(w.lower() in lines for w in t) for t in sc['want'])}/{len(sc['want'])}",
               "broke_rule": [w for w in sc["never"] if w.lower() in lines],
               "tied_right": all(any(w.lower() in (k["say"] + k["quote"]).lower() and k.get("weight") for k in kept) for w in sc["ties"][:1]) if sc["ties"] else None}
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), file=sys.stderr)
    want = sum(int(r["topics"].split("/")[1]) for r in rows)
    summ = {"cases": len(rows), "topics_covered": f"{sum(int(r['topics'].split('/')[0]) for r in rows)}/{want}",
            "lines_kept": sum(len(r["kept"]) for r in rows), "lines_dropped": sum(r["dropped"] for r in rows),
            "lines_breaking_a_rule": sum(len(r["broke_rule"]) for r in rows),
            "tied_to_file_right": f"{sum(bool(r['tied_right']) for r in rows if r['tied_right'] is not None)}/{sum(r['tied_right'] is not None for r in rows)}",
            "seconds_per_account": round(sum(r["seconds"] for r in rows) / len(rows), 1)}
    RUNS.mkdir(exist_ok=True)
    (Path(out) if out else RUNS / f"observe-{model}.json").write_text(json.dumps({"summary": summ, "cases": rows}, indent=1) + "\n")
    print(json.dumps(summ, indent=1))
    return summ


FAMILY = ROOT / "eval" / "family.json"
FAMILY_MOVES = 3  # each relative's own account reached within this many moves


def family_run(host=None, out=None, model="gemma-4-26b-a4b") -> dict:
    """Facebook to family: a Facebook she marked theirs, read as a logged-out visitor would (posts with tags, comments, its
    About tab), the dig loop with the real dig_one, then the re-plan on the model when `host` is given. The web is
    scripted (eval/family.json); every search, records lookup and strategy counts as a move. Scores each relative: named
    on her relatives list, and their own account reached within FAMILY_MOVES moves; a look-alike never listed."""
    import asyncio
    import os
    import tempfile
    os.environ["HUNT_HOME"] = tempfile.mkdtemp()
    os.environ["HUNT_OFFLINE"] = "1"
    import atexit
    import shutil
    atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)
    from hunt import collect, detective, fbfamily, fbfree, match, posts as _posts, search
    from hunt.case import Case
    from hunt.seed import Finding, Seed
    detective.AUTO_MODELS = (model,)
    data = json.loads(FAMILY.read_text())
    fold = lambda n: re.sub(r"[^a-z]", "", str(n or "").lower())  # noqa: E731
    rows = []
    for sc in data["cases"]:
        t0 = time.perf_counter()
        case = Case.create(f"family {sc['id']}")
        case.add_seeds([Seed(k, v) for k, v in data["seeds"]], typed=True)
        name = Seed("name", data["seeds"][0][1])
        c = data["confirmed"]
        case.add_finding(Finding("eval", name, c["site"], c["url"], c["attrs"]))
        for f in sc.get("findings", []):
            case.add_finding(Finding("eval", name, f["site"], f["url"], f["attrs"]))
        case.decide(c["url"], "him")
        case.db.commit()
        moves, first = [], {}

        def searched(term):
            moves.append(f"search {term}")
            for f in sc["web"].get(term.lower().strip(), []):
                if match.norm_url(f["url"]) not in {match.norm_url(r["url"]) for r in case.rows("select url from findings where url is not null")}:
                    case.add_finding(Finding("world", Seed("name", term), f["site"], f["url"], f["attrs"]))
                first.setdefault(match.norm_url(f["url"]), len(moves))
            case.db.commit()

        async def search_(case_, term, emit):
            searched(term)

        async def counted(what, ret=None):
            moves.append(what)
            return ret

        async def fetch(u):
            return next((html for sec, html in (sc.get("about") or {}).items() if u.endswith(sec)), None)

        async def fb_posts(url, since=None, limit=200, uid=None):
            return sc.get("posts", []), "eval"

        async def comments_for(case_, platform, url, emit, **kw):
            _posts._ensure_comments(case_)
            for pid, thread in (sc.get("comments") or {}).items():
                row = case_.rows("select id from posts where url like ?", f"%pfbid0{pid}")
                if row:
                    _posts._comments(case_, row[0]["id"], {"visible_comments": thread}, None)
            case_.db.commit()
            return {"read": sum(len(t) for t in (sc.get("comments") or {}).values())}

        async def run_move(case_, m, emit):  # the re-plan's moves: a search goes to the scripted web, the rest only count
            if m["tool"] == "search":
                searched(m["value"])
            else:
                moves.append(f"{m['tool']} {m['value']}")

        async def no_obs(*a, **k):
            return []
        detective._search, detective._run_move, detective.observe = search_, run_move, no_obs
        detective.records_sites = lambda *a, **k: counted("records " + str(a[2] if len(a) > 2 else ""), [])
        detective._employer = lambda case_, v, emit: counted(f"employer {v}", 0)
        detective._run_strategy = lambda case_, nm, emit, learned: counted(f"strategy {nm}", "nothing (eval)")
        detective._lock = lambda case_: None
        fbfamily.fetch, fbfree.posts, collect.comments_for = fetch, fb_posts, comments_for
        try:
            from hunt import extract
            if hasattr(extract, "life_story"):
                async def no_story(*a, **k):
                    return [], {}
                extract.life_story = no_story
        except ImportError:
            pass
        dug = asyncio.run(detective.dig(case, c["url"]))
        planned = None
        if host:
            planned = asyncio.run(detective.replan(case, host=host))
        rels = {fold(r["name"]): r for r in search.possible_relatives(case, search.build(case)["candidates"])}
        per = []
        for fam in sc["family"]:
            at = first.get(match.norm_url(fam["account"]))
            on = sum(1 for m in moves[:at or len(moves)] if fold(fam["name"]) in fold(m))  # moves spent on this relative
            per.append({"name": fam["name"], "named": fold(fam["name"]) in rels, "reached_at": at, "moves_on_them": on,
                        "reached": at is not None and on <= FAMILY_MOVES,
                        "said": (rels.get(fold(fam["name"])) or {}).get("said")})
        wrong = [n for n in sc.get("not_family", []) if fold(n) in rels]
        rows.append({"id": sc["id"], "what": sc["what"], "relatives": per, "listed_wrongly": wrong, "moves": moves[:8],
                     "right": all(r["named"] and r["reached"] for r in per) and not wrong, "rounds": dug.get("rounds"),
                     "plan": [f"{m['tool']} {m['value']}" for m in (planned or {}).get("plan", [])][:4],
                     "seconds": round(time.perf_counter() - t0, 1)})
        print(f"{sc['id']} {sc['what'][:50]:50} {'ok ' if rows[-1]['right'] else '-- '} "
              f"{[(r['name'], r['named'], r['reached_at']) for r in per]} wrong={wrong} moves={moves[:4]}", file=sys.stderr)
    every = [r for x in rows for r in x["relatives"]]
    pct = lambda xs: round(100 * sum(xs) / len(xs), 1) if xs else None  # noqa: E731
    summ = {"cases": len(rows), "relatives": len(every), "named": pct([r["named"] for r in every]),
            "reached_within_3": pct([r["reached"] for r in every]), "look_alikes_listed": sum(len(x["listed_wrongly"]) for x in rows),
            "cases_right": pct([x["right"] for x in rows]), "model": model if host else None,
            "seconds_per_case": round(sum(x["seconds"] for x in rows) / len(rows), 1)}
    RUNS.mkdir(exist_ok=True)
    (Path(out) if out else RUNS / f"family-{model if host else 'offline'}.json").write_text(json.dumps({"summary": summ, "cases": rows}, indent=1) + "\n")
    print(json.dumps(summ, indent=1))
    return summ


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("detector", help="baseline, or module:function")
    r.add_argument("--host", help="model host for today's detective's next move (llama-swap, e.g. http://127.0.0.1:8090)")
    r.add_argument("--only", nargs="*", choices=["match", "abstain", "next", "note"])
    r.add_argument("--out")
    r.add_argument("--set", dest="split", choices=["main", "hard"], default="main", help="eval/cases, or eval/cases_hard (eval/hard.py)")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    st = sub.add_parser("steer")
    st.add_argument("--host")
    st.add_argument("--out")
    st.add_argument("--model", default="gemma-4-26b-a4b")
    sub.add_parser("place")
    ob = sub.add_parser("observe")
    ob.add_argument("--host")
    ob.add_argument("--model", default="gemma-4-26b-a4b")
    ob.add_argument("--out")
    fm = sub.add_parser("family")
    fm.add_argument("--host")
    fm.add_argument("--model", default="gemma-4-26b-a4b")
    fm.add_argument("--out")
    dg = sub.add_parser("dig")
    dg.add_argument("--out")
    sub.add_parser("selftest")
    args = ap.parse_args()
    if args.cmd == "run":
        run(args.detector, args.host, args.only, args.out, args.split)
    elif args.cmd == "compare":
        print(json.dumps(mcnemar(json.loads(Path(args.a).read_text()), json.loads(Path(args.b).read_text())), indent=1))
    elif args.cmd == "observe":
        observe_run(args.host, args.out, args.model)
    elif args.cmd == "place":
        place_run()
    elif args.cmd == "family":
        family_run(args.host, args.out, args.model)
    elif args.cmd == "dig":
        dig_run(args.out)
    elif args.cmd == "steer":
        steer_run(args.host, args.out, args.model)
    else:
        selftest()


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
