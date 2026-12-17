"""Coverage: which source was asked about which thing in the file, and what is still untried.

The first search asks every source about every seed it had then. Seeds that arrive later (a name she says they go by,
a place from her answer, a handle a chosen account names, the file's emails) are not always searched everywhere, and a
source that timed out is never asked again. When the investigator is stuck (nothing in the set) the cheapest next
step is the one nobody has tried: untried() lists every (source, seed) pair never run or whose last run failed, the
strongest identifiers first, and sweep() runs them through the same fan-out as a search (same budget, same pacing).

    matrix(case)   every pair with its last status
    untried(case)  what is left, ranked
    summary(case)  counts for the board and the screen
    await sweep(case, emit)  run what is left; returns pairs run

    uv run python -m hunt.coverage selftest
"""

import json
import sys

from .seed import Seed

ORDER = ("email", "phone", "username", "url", "name")  # an identifier one person holds before a name many share
RETRIES = 2  # failed runs of one pair before it is left alone
SWEEP = 24  # pairs one sweep runs


def matrix(case) -> list[dict]:
    """[{source, kind, seed, status, fails, note}]: status is the pair's last run (found | nothing found | failed |
    skipped) or "never"; a source this case leaves out (another state's records) has status "left out" and its reason."""
    from . import search
    last, fails = {}, {}
    for r in case.rows("select source, seed_kind, seed, status, note from runs order by ts"):
        key = (r["source"], r["seed_kind"], r["seed"].lower())
        last[key] = (r["status"], r["note"])
        fails[key] = fails.get(key, 0) + (r["status"] == "failed")
    states, out = search.subject_states(case), []
    for seed in case.seeds():
        for src in search.SOURCES:
            if seed.kind not in src.KINDS:
                continue
            key = (src.NAME, seed.kind, seed.value.lower())
            why = search._skip(src, case, states)
            status, note = ("left out", why) if why else last.get(key, ("never", ""))
            out.append({"source": src.NAME, "kind": seed.kind, "seed": seed.value, "status": status, "fails": fails.get(key, 0), "note": note or ""})
    return out


def untried(case, most: int | None = None) -> list[dict]:
    """The pairs worth running now: never asked, or failed fewer than RETRIES times, or skipped because its site was
    resting. Identifiers before names, never-asked before failed."""
    left = [m for m in matrix(case) if m["status"] in ("never", "skipped") or (m["status"] == "failed" and m["fails"] < RETRIES)]
    rank = lambda m: (ORDER.index(m["kind"]) if m["kind"] in ORDER else len(ORDER), m["status"] != "never", m["source"])  # noqa: E731
    return sorted(left, key=rank)[:most]


def records_owed(case) -> list[dict]:
    """Per place the case touches (every address and location in the file, learned ones too): how many free records
    sites the map holds there, how many were searched, and the ones still owed. [{state, county, sites, searched, owed_n,
    owed: [first 12 {name, type, url}]}]. The detective's records pass searched one place only (recordsmap.case_place)."""
    from . import recordsmap
    done = {x.get("url") for x in json.loads(case.meta("records_searched") or "[]")}
    out = []
    for st, county in recordsmap.case_places(case):
        free = recordsmap.for_place(st, county)["free"]
        owed = [i for i in free if i.get("url") not in done]
        out.append({"state": st, "county": county, "sites": len(free), "searched": len(free) - len(owed), "owed_n": len(owed),
                    "owed": [{"name": i["name"], "type": i["type"], "url": i["url"]} for i in owed[:12]]})
    return out


def summary(case) -> dict:
    """{pairs, asked, found, failed, never, left_out, untried: [first 8], routes_left: [records routes not run],
    records: records_owed()}."""
    m = matrix(case)
    n = lambda *st: sum(x["status"] in st for x in m)  # noqa: E731
    try:
        from . import detective
        routes = [r[0] for r in detective.routes_left(case)]
    except Exception:  # noqa: BLE001  the routes are the detective's: their absence is no reason to hide the rest
        routes = []
    return {"pairs": len(m), "asked": n("found", "nothing found"), "found": n("found"), "failed": n("failed"), "never": n("never"),
            "left_out": sorted({x["source"] for x in m if x["status"] == "left out"}),
            "untried": [{k: x[k] for k in ("source", "kind", "seed", "status")} for x in untried(case, 8)], "routes_left": routes,
            "records": _quiet(records_owed, case)}


def _quiet(fn, case) -> list:
    try:
        return fn(case)
    except Exception:  # noqa: BLE001  a case with no place, or a map that can't load, has no records owed to show
        return []


async def sweep(case, emit=lambda e: None, most: int = SWEEP) -> int:
    """Run the untried pairs, one fan-out per seed over just the sources still owed. Returns pairs run."""
    from . import search
    todo: dict[tuple, set] = {}
    for m in untried(case, most):
        todo.setdefault((m["kind"], m["seed"]), set()).add(m["source"])
    for (kind, value), names in todo.items():
        emit({"type": "log", "message": f"Catching up: {value} on {len(names)} source{'s' * (len(names) != 1)} not asked yet"})
        await search.fan_out(case, [Seed(kind, value)], emit, only=names)
    return sum(map(len, todo.values()))


def selftest():
    from types import SimpleNamespace as NS
    from . import search
    srcs = [NS(NAME="alpha", KINDS={"username", "email"}), NS(NAME="beta", KINDS={"name"}), NS(NAME="courts_zz", KINDS={"name"})]
    runs = [{"source": "alpha", "seed_kind": "username", "seed": "kv88", "status": "found", "note": ""},
            {"source": "alpha", "seed_kind": "email", "seed": "k@example.com", "status": "failed", "note": "ReadTimeout"},
            {"source": "beta", "seed_kind": "name", "seed": "Kestrel Vane", "status": "failed", "note": "x"},
            {"source": "beta", "seed_kind": "name", "seed": "Kestrel Vane", "status": "failed", "note": "x"}]
    case = NS(rows=lambda *a: runs, seeds=lambda: [Seed("username", "kv88"), Seed("email", "k@example.com"), Seed("name", "Kestrel Vane"),
                                                    Seed("username", "kes_v")])
    keep = search.SOURCES, search.subject_states, search._skip
    search.SOURCES, search.subject_states = srcs, lambda c: set()
    search._skip = lambda src, c, st: "covers ZZ only" if src.NAME == "courts_zz" else None
    try:
        m = {(x["source"], x["seed"]): x["status"] for x in matrix(case)}
        assert m == {("alpha", "kv88"): "found", ("alpha", "k@example.com"): "failed", ("beta", "Kestrel Vane"): "failed",
                     ("courts_zz", "Kestrel Vane"): "left out", ("alpha", "kes_v"): "never"}, m
        left = [(x["source"], x["seed"]) for x in untried(case)]
        assert left == [("alpha", "k@example.com"), ("alpha", "kes_v")], left  # the email first; beta failed twice: left alone
        s = summary(case)
        assert (s["pairs"], s["asked"], s["failed"], s["never"], s["left_out"]) == (5, 1, 2, 1, ["courts_zz"]), s
    finally:
        search.SOURCES, search.subject_states, search._skip = keep
    print("coverage selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        selftest()
