"""Her call on a fact their own posts state (work, school, vehicles, hometown, area): That's right / Not right.

The "What we know" tab and the report print these as sentences ("A video posted March 3, 2026 says: “…” (url)."). Her
call is kept in case meta `fact_decisions`: {id: {decision: "right" | "not right", kind, text, value, at}}. A fact she
called right drops "possible" on her screen and in the export; one she called not right is left out of both and kept
here for her undo. `value` is the plain fact when Hunt knows it (the place for hometown and area, the employer's name
for work), for the investigator's lock-in (steer). Run the self-check: python -m hunt.factcalls
"""

import hashlib
import json
import re

from .seed import now

KEY = "fact_decisions"
KINDS = ("area", "hometown", "work", "school", "vehicles")


def fact_id(kind: str, text: str) -> str:
    """Stable for one stated fact: its kind, the quoted words and the link, so a reworded sentence keeps her call."""
    quote, link = re.search(r"“([^”]+)”", text), re.search(r"\((https?://[^\s)]+)\)\.?\s*$", text)
    basis = (quote.group(1) if quote else re.sub(r"\s*\(https?://[^\s)]+\)\.?\s*$", "", text)) + "|" + (link.group(1) if link else "")
    return f"{kind}:{hashlib.sha1(basis.encode()).hexdigest()[:12]}"


def decisions(case) -> dict:
    try:
        return json.loads(case.meta(KEY) or "{}")
    except ValueError:
        return {}


def decide(case, kind: str, text: str, decision: str | None, value: str | None = None) -> dict:
    """Store her call on one line (None: undecided again). {id, decision}."""
    if kind not in KINDS or decision not in ("right", "not right", None):
        raise ValueError("kind is one of " + ", ".join(KINDS) + "; decision is right, not right or null")
    fid, ds = fact_id(kind, text), decisions(case)
    if decision is None:
        ds.pop(fid, None)
    else:
        ds[fid] = {"decision": decision, "kind": kind, "text": text, "value": value, "at": now()}
    case.db.execute("insert or replace into meta values (?, ?)", (KEY, json.dumps(ds, ensure_ascii=False)))
    case.audit("fact call", {"id": fid, "kind": kind, "decision": decision})
    case.db.commit()
    return {"id": fid, "decision": decision}


def confirmed(text: str) -> str:
    """The sentence once she has called it right: no "possible"."""
    return re.sub(r"\bA possible (\w)", lambda m: "The " + m.group(1), text, count=1)


def apply(case, kind: str, lines: list[str]) -> list[str]:
    """The lines to print: not-right ones left out, right ones without "possible"."""
    ds, out = decisions(case), []
    for t in lines or []:
        d = (ds.get(fact_id(kind, t)) or {}).get("decision")
        if d != "not right":
            out.append(confirmed(t) if d == "right" else t)
    return out


if __name__ == "__main__":
    a = "A video posted March 3, 2026 says: “I grew up in Wichita.” (https://x.example/v/1)."
    b = "A possible hometown, Wichita, Kansas, is indicated by: " + a
    assert fact_id("hometown", a) == fact_id("hometown", b) != fact_id("work", a)  # reworded: same fact; another kind: another
    assert confirmed(b).startswith("The hometown, Wichita, Kansas") and confirmed(a) == a
    print("ok")
