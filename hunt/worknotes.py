"""The investigator's working notes for one run
that it saves the key info on while it works").

cases/<slug>/work/notes.json: what it learned (each fact with its url and quote), what it tried and what each gave, a
short "what's working in this case", open questions, the ID lock, the skills it used. Written as it goes; every pass
re-reads it (the board carries its short form), so nothing found earlier is lost when a model's context is trimmed.
A working file, not evidence: finish() deletes it when the run ends unless HUNT_KEEP_NOTES=1 or the case's debug
setting (meta keep_notes) keeps it. It never goes in exports (the bundle takes evidence/, not work/).
"""

import json
import os
import time

LIMITS = {"learned": 40, "tried": 40, "working": 6, "open": 8}


def path(case):
    return case.dir / "work" / "notes.json"


def load(case) -> dict:
    try:
        return json.loads(path(case).read_text())
    except (OSError, ValueError):
        return {"started": time.strftime("%Y-%m-%dT%H:%M:%S"), "learned": [], "tried": [], "working": [], "open": [], "id": None}


def save(case, notes: dict):
    for k, n in LIMITS.items():
        notes[k] = (notes.get(k) or [])[-n:]
    path(case).parent.mkdir(exist_ok=True)
    tmp = path(case).with_suffix(".tmp")
    tmp.write_text(json.dumps(notes, ensure_ascii=False, indent=1))
    tmp.replace(path(case))  # whole or not at all: a crash mid-write keeps the last good notes


def tried(case, kind: str, value: str, gave: str, paid: bool):
    """One move and what it gave; the tally per kind is the in-case "what's working"."""
    n = load(case)
    n["tried"].append({"kind": kind, "value": value, "gave": gave, "paid": paid})
    tally = {}
    for t in n["tried"]:
        k = tally.setdefault(t["kind"], [0, 0])
        k[0] += 1
        k[1] += bool(t["paid"])
    n["working"] = [f"{k}: {p} of {u} paid" for k, (u, p) in sorted(tally.items(), key=lambda x: -x[1][1])]
    save(case, n)


def paid_rate(case, kind: str) -> float:
    """In this case so far: 2 × (paid+1)/(tried+2), 1 when untried, as the skills' rate is across cases."""
    ts = [t for t in load(case)["tried"] if t["kind"] == kind]
    return 2 * (sum(t["paid"] for t in ts) + 1) / (len(ts) + 2)


def digest(case, tokens: int = 600) -> str | None:
    """The facts part of the notes, compact: the extract session's digest() over every fact about her confirmed
    accounts (extract.facts_for) plus what the dig learned. None until hunt/extract is here; the board then keeps
    its short `learned` list."""
    try:
        from . import extract
        if not hasattr(extract, "digest"):
            return None
    except ImportError:
        return None
    n = load(case)
    facts = [{"kind": f["kind"], "value": f["value"], "quote": f["quote"], "url": f["url"], "about": "subject"} for f in n["learned"]]
    for url, d in case.decisions().items():
        if url and d["decision"] == "him" and hasattr(extract, "facts_for"):
            facts += extract.facts_for(url) or []
    n["facts_digest"] = extract.digest(facts, tokens=tokens)
    save(case, n)
    return n["facts_digest"]


def finish(case):
    """End of a run: the notes go, unless kept for debugging."""
    if os.environ.get("HUNT_KEEP_NOTES") == "1" or case.meta("keep_notes") == "on":
        return
    try:
        path(case).unlink()
    except OSError:
        pass
