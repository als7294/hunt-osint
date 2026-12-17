"""Skills the investigator writes from its own experience
skills like hermes … it should learn as it investigates").

A skill is a short, general playbook: when it applies (case features: a common name, a date of birth in the file,
relatives typed, which platform the confirmed account is on…), the step (a kind of clue and the move that digs it),
and its record (used N times, helped M: found a possible account that entered the set, or a tie that ruled one out).
It is written or updated the moment a step pays or doesn't, so a crash or a cancelled case keeps what it learned.
Skills never hold a subject's name, handle, url or any case data: only kinds, features and counts.

Stored as one small JSON per skill in $HUNT_HOME/skills/. pick() loads the few that fit the case best (fit × record)
for the board; rate() is the record as a multiplier for the dig loop's worth(). A skill used RETIRE_AFTER times that
never helped moves to skills/retired/ and is no longer picked. They inform the investigator's judgment; none is a rule.

  python -m hunt.skills selftest
"""

import json
import os
import re
import time
from pathlib import Path

RETIRE_AFTER = 8  # uses with no help before a skill is set aside
TOP = 3  # skills on the board

STEP = {  # (fact kind, tool) → the step in plain words, general
    ("handle", "search"): "search a handle the confirmed account names on every site",
    ("email", "search"): "search an email the confirmed account shows",
    ("phone", "search"): "search a phone number the confirmed account shows",
    ("link", "read"): "read the personal page the confirmed account links to and dig the handles it names",
    ("employer", "employer"): "search the name with the employer the confirmed account names",
    ("school", "employer"): "search the name with the school the confirmed account names",
    ("tagged", "search"): "search a person the confirmed account tags or mentions often",
    ("relative", "search"): "search a relative the confirmed account names, with their city",
    ("relative", "followers"): "read a confirmed relative's followers or friends for the subject",
    ("city", "place"): "add the place the confirmed account lists when the file has none",
    ("nickname", "search"): "search the name the confirmed account goes by",
    ("venue", "employer"): "search the name with a place the confirmed account goes to",
    ("strategy", "close_people"): "with no relatives known, find family among the people who comment on and tag their posts",
    ("strategy", "variants"): "when the leads run dry, search forms of the name as usernames",
    ("strategy", "web_words"): "when the leads run dry, web-search the name with words from the confirmed bios",
    ("strategy", "hometown"): "when the leads run dry, search the name with the hometown",
    ("strategy", "family"): "when the leads run dry, read relatives' followers and likes for the subject",
    ("strategy", "faces"): "when the leads run dry, compare the closest possible accounts' photos",
    ("strategy", "sweep"): "when the leads run dry, ask every source not asked yet",
    ("strategy", "records"): "when the leads run dry, search public records in every place in the file",
}


def home() -> Path:
    p = Path(os.environ.get("HUNT_HOME", Path.home() / "Hunt")) / "skills"
    p.mkdir(parents=True, exist_ok=True)
    return p


def skill_id(kind: str, tool: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "-", f"{kind}-{tool}".lower())


def features(case) -> set[str]:
    """General facts about the case, no case data: name common or not, what the file has, which platforms are marked."""
    from . import search
    seeds, d = case.seeds(), case.details()
    name = next((s.value for s in seeds if s.kind == "name"), "")
    places = [s.value for s in seeds if s.kind in ("location", "address")]
    out = {"common_name" if name and search.common_pair(name, places) else "uncommon_name"}
    if d.get("subject_dob") or any(s.kind == "dob" for s in seeds):
        out.add("has_dob")
    if any(s.kind == "email" for s in seeds):
        out.add("has_email")
    if places:
        out.add("has_place")
    from . import circle
    if circle.typed(case).strip():
        out.add("has_relatives")
    for u, dec in case.decisions().items():
        if u and dec["decision"] == "him":
            out.add(f"confirmed_{search.platform_of(u)}")
    return out


def _load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def all_skills(retired: bool = False) -> list[dict]:
    root = home() / "retired" if retired else home()
    return [s for p in sorted(root.glob("*.json")) if (s := _load(p))]


def _on() -> bool:
    """`hunt learning --off` turns skills off too: nothing written, every rate 1, none on the board."""
    try:
        from . import learning
        return learning.enabled()
    except Exception:  # noqa: BLE001  no learning store here (a test home): on
        return True


def reset() -> int:
    """`hunt learning --reset`: every skill forgotten, retired ones too. Returns how many."""
    n = 0
    for p in list(home().glob("*.json")) + list((home() / "retired").glob("*.json")):
        p.unlink()
        n += 1
    return n


def record(kind: str, tool: str, feats: set[str], helped: bool, found: str = "") -> dict | None:
    """One use of a step: written now. `found` is general ("a possible TikTok account entered the set"), never a name."""
    if (kind, tool) not in STEP or not _on():
        return None
    sid = skill_id(kind, tool)
    path = home() / f"{sid}.json"
    s = _load(path) or {"id": sid, "name": STEP[(kind, tool)].capitalize(), "kind": kind, "tool": tool,
                        "step": STEP[(kind, tool)], "when": {}, "used": 0, "helped": 0, "found": [], "made": time.strftime("%Y-%m-%d")}
    s["used"] += 1
    if helped:
        s["helped"] += 1
        for f in feats:  # the case features it helped under: its "when"
            s["when"][f] = s["when"].get(f, 0) + 1
        if found and found not in s["found"]:
            s["found"] = (s["found"] + [found])[-5:]
    s["updated"] = time.strftime("%Y-%m-%d")
    path.write_text(json.dumps(s, indent=1))
    if s["used"] >= RETIRE_AFTER and not s["helped"]:  # never helped: set aside, not deleted
        (home() / "retired").mkdir(exist_ok=True)
        path.replace(home() / "retired" / path.name)
    return s


def rate(kind: str, tool: str) -> float:
    """Its record as a multiplier around 1: 2 × (helped+1)/(used+2). Unused: 1."""
    if not _on():
        return 1.0
    s = _load(home() / f"{skill_id(kind, tool)}.json")
    if not s:
        return 0.3 if (home() / "retired" / f"{skill_id(kind, tool)}.json").exists() else 1.0
    return 2 * (s["helped"] + 1) / (s["used"] + 2)


def fit(s: dict, feats: set[str]) -> float:
    """How well the case looks like the ones where it helped: the share of its helped uses each feature was present in."""
    if not s["when"] or not s["helped"]:
        return 0.5
    return sum(n for f, n in s["when"].items() if f in feats) / (s["helped"] * max(1, len(s["when"]))) + 0.5


def pick(feats: set[str], top: int = TOP) -> list[dict]:
    """The few skills that fit this case best, by fit × record, for the board: {name, step, record}."""
    if not _on():
        return []
    ranked = sorted(all_skills(), key=lambda s: -fit(s, feats) * 2 * (s["helped"] + 1) / (s["used"] + 2))
    return [{"name": s["name"], "step": s["step"], "record": f"helped {s['helped']} of {s['used']}"}
            for s in ranked[:top] if s["used"]]


def selftest():
    import tempfile
    os.environ["HUNT_HOME"] = tempfile.mkdtemp()
    f = {"uncommon_name", "has_dob", "confirmed_instagram"}
    assert rate("employer", "employer") == 1.0
    record("employer", "employer", f, True, "a possible LinkedIn account entered the set")
    record("employer", "employer", f, False)
    assert rate("employer", "employer") == 2 * 2 / 4
    for _ in range(RETIRE_AFTER):
        record("school", "employer", f, False)
    assert not (home() / "school-employer.json").exists() and rate("school", "employer") == 0.3  # retired
    got = pick(f)
    assert got and got[0]["record"] == "helped 1 of 2", got
    assert record("weird", "thing", f, True) is None
    text = " ".join(p.read_text() for p in home().rglob("*.json"))
    assert "Dorian" not in text and "http" not in text  # nothing of a case
    assert reset() >= 2 and not all_skills() and rate("employer", "employer") == 1.0
    print("ok")


if __name__ == "__main__":
    selftest()
