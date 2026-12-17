"""Hindsight: how Hunt had rated each account at the moment the investigator decided on it, on this machine only.

One row per decided account: her call (him / not him / unsure), Hunt's probability, tier (set / maybe / no) and the
account's rank among the candidates then. Keyed by learning._key (a salted hash of case and url) so a changed call
replaces the row; no names, urls, handles or photos. Same learning.db, same switch (`hunt learning --off`, `--reset`).

  status()   is Hunt getting better: how often her "him" accounts were in the set / ranked first, and calibration
  cutoffs()  where the set's probability cut would have to sit to keep 95% of her "not him" accounts out (reports only)

    uv run python -m hunt.hindsight selftest
"""

import statistics
import sys

from . import learning
from .seed import now

TABLE = "create table if not exists hindsight (key text primary key, ts text, decision text, probability real, tier text, rank int)"
BUCKETS = [(0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.0)]


def record(case, candidate: dict, decision: str, rank: int | None = None):
    """Remember how Hunt rated `candidate` (search.build()'s dict) when she marked it; rank is 1-based."""
    if not learning.enabled():
        return
    with learning._db() as db:
        db.execute(TABLE)
        db.execute("insert or replace into hindsight values (?, ?, ?, ?, ?, ?)",
                   (learning._key(case.name, candidate["url"]), now(), decision,
                    float(candidate.get("probability") or 0), candidate.get("tier", "no"), rank))


def _rows() -> list[tuple]:
    """(decision, probability, tier, rank)"""
    if not learning.DB.exists():
        return []
    with learning._db() as db:
        db.execute(TABLE)
        return db.execute("select decision, probability, tier, rank from hindsight").fetchall()


def _share(xs) -> float | None:
    xs = list(xs)
    return round(sum(xs) / len(xs), 2) if xs else None


def status() -> dict:
    rows = _rows()
    him = [r for r in rows if r[0] == "him"]
    nothim = [r for r in rows if r[0] == "not him"]
    ranked = [r[3] for r in him if r[3] is not None]
    calib = []
    for lo, hi in BUCKETS:  # the last bucket includes 1.0
        got = [r for r in him + nothim if lo <= r[1] < hi or (hi == 1.0 and r[1] == 1.0)]
        calib.append({"bucket": f"{lo:.1f}-{hi:.1f}", "decided": len(got), "him": _share(r[0] == "him" for r in got)})
    return {"counts": {"him": len(him), "not him": len(nothim), "unsure": sum(r[0] == "unsure" for r in rows)},
            "him": {"in_set": _share(r[2] == "set" for r in him), "ranked": len(ranked),
                    "first": _share(k == 1 for k in ranked), "top3": _share(k <= 3 for k in ranked),
                    "median_probability": round(statistics.median(r[1] for r in him), 3) if him else None},
            "not_him": {"in_set": _share(r[2] == "set" for r in nothim)},
            "calibration": calib}


def cutoffs(min_each: int = 30, keep_out: float = 0.95) -> dict | None:
    """The lowest probability cut that keeps >= keep_out of her "not him" accounts below it (so the most "him" above)."""
    rows = _rows()
    him = [p for d, p, _, _ in rows if d == "him"]
    nothim = [p for d, p, _, _ in rows if d == "not him"]
    if min(len(him), len(nothim)) < min_each:
        return None
    for cut in sorted({round(p, 3) for p in him + nothim} | {1.01}):  # 1.01: nothing in the set
        wrong = sum(p >= cut for p in nothim) / len(nothim)
        if wrong <= 1 - keep_out:
            now_ = status()
            return {"cut": min(cut, 1.0), "him_kept": round(sum(p >= cut for p in him) / len(him), 2),
                    "not_him_in": round(wrong, 2), "him": len(him), "not him": len(nothim),
                    "now": {"him_in_set": now_["him"]["in_set"], "not_him_in_set": now_["not_him"]["in_set"]}}


def reset():
    if learning.DB.exists():
        with learning._db() as db:
            db.execute(TABLE)
            db.execute("delete from hindsight")


def selftest():
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace
    old = learning.DB
    with tempfile.TemporaryDirectory() as d:
        learning.DB = Path(d) / "learning.db"
        try:
            case = SimpleNamespace(name="a made-up case")
            acct = lambda i, p, t: {"url": f"https://www.instagram.com/madeup{i}", "probability": p, "tier": t}  # noqa: E731
            assert status()["counts"] == {"him": 0, "not him": 0, "unsure": 0} and cutoffs() is None
            record(case, acct(1, 0.9, "set"), "him", 1)
            record(case, acct(2, 0.7, "set"), "him", 2)
            record(case, acct(3, 0.5, "maybe"), "him", 4)
            record(case, acct(4, 0.3, "maybe"), "him")  # rank unknown
            record(case, acct(5, 0.85, "set"), "not him", 2)
            record(case, acct(6, 0.1, "no"), "not him", 9)
            record(case, acct(7, 0.15, "no"), "unsure", 7)
            s = status()
            assert s["counts"] == {"him": 4, "not him": 2, "unsure": 1}
            assert s["him"] == {"in_set": 0.5, "ranked": 3, "first": 0.33, "top3": 0.67, "median_probability": 0.6}
            assert s["not_him"] == {"in_set": 0.5}
            assert [(b["decided"], b["him"]) for b in s["calibration"]] == [(1, 0.0), (1, 1.0), (1, 1.0), (1, 1.0), (2, 0.5)]
            record(case, acct(5, 0.85, "set"), "him", 2)  # she changed her mind: the row is replaced, not added
            assert status()["counts"] == {"him": 5, "not him": 1, "unsure": 1}
            record(case, acct(5, 0.85, "set"), "not him", 2)
            for i in range(30):  # enough for a cut: "not him" all below 0.4 except one at 0.85
                record(case, acct(100 + i, 0.4 + i / 100, "maybe"), "him")
                record(case, acct(200 + i, i / 100, "no"), "not him")
            c = cutoffs()
            assert c["cut"] == 0.3 and c["not_him_in"] <= 0.05 and c["him_kept"] == 1.0, c
            assert cutoffs(min_each=40) is None
            with learning._db() as db:  # nothing that identifies anyone is stored
                assert not any("instagram" in str(v) or "made" in str(v) for row in db.execute("select * from hindsight") for v in row)
            n = sum(status()["counts"].values())
            learning.set_enabled(False)
            record(case, acct(999, 0.5, "maybe"), "him")
            assert sum(status()["counts"].values()) == n  # off: nothing recorded
            learning.set_enabled(True)
            reset()
            assert status()["counts"] == {"him": 0, "not him": 0, "unsure": 0}
        finally:
            learning.DB = old
    print("hindsight selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        selftest()
