"""Training examples for a tuned investigator model: what the model was shown, what it chose, and what that gave.

One JSON line per model decision (a plan or a dig round) in $HUNT_HOME/train/decisions.jsonl. It holds case text, so it
lives beside the cases and never leaves that machine: nothing here is committed, uploaded or put in a message.
A fine-tune takes the lines whose outcome paid as examples of good reasoning, and the ones that paid nothing as what to
steer away from (scripts for that come when there are enough lines: a few hundred that paid).

    keep(kind, model, shown, answer, outcome, case)   append one line; never raises
    forget(case)                                drop a deleted case's lines
    count()                                     {lines, paid}
    python -m hunt.trainlog selftest
"""

import json
import os
import time
from pathlib import Path


def path() -> Path:
    return Path(os.environ.get("HUNT_HOME") or Path.home() / ".hunt") / "train" / "decisions.jsonl"


def keep(kind: str, model, shown: dict, answer: dict, outcome: dict, case: str = "") -> None:
    try:
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": int(time.time()), "case": case, "kind": kind, "model": model, "shown": shown, "answer": answer,
                                "outcome": outcome}, ensure_ascii=False, default=str) + "\n")
    except Exception as e:  # noqa: BLE001  a full disk or a locked file never stops a search
        from .hid import hid
        hid("trainlog.keep", e)


def forget(case: str) -> int:
    """A deleted case's lines go with it. Returns how many were removed; never raises."""
    try:
        p = path()
        lines = p.read_text(encoding="utf-8").splitlines()
        keep_ = [line for line in lines if line.strip() and json.loads(line).get("case") != case]
        if len(keep_) != len(lines):
            p.write_text("".join(line + "\n" for line in keep_), encoding="utf-8")
        return len(lines) - len(keep_)
    except (OSError, ValueError):
        return 0


def count() -> dict:
    try:
        rows = [json.loads(line) for line in path().read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        rows = []
    paid = sum(bool(r["outcome"].get("paid") or r["outcome"].get("entered_set")) for r in rows)
    return {"lines": len(rows), "paid": paid}


if __name__ == "__main__":
    import tempfile
    os.environ["HUNT_HOME"] = tempfile.mkdtemp()
    keep("dig", "m", {"menu": []}, {"picks": []}, {"paid": True}, "a")
    keep("plan", "m", {"board": {}}, {"moves": []}, {"entered_set": 0}, "b")
    assert count() == {"lines": 2, "paid": 1}, count()
    assert forget("a") == 1 and forget("a") == 0 and count() == {"lines": 1, "paid": 0}
    print("ok")
