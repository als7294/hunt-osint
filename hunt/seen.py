"""Have we seen this person before? A case's identifiers, looked up in the other cases on this computer.

Identifiers: the seeds (username, email, phone, profile URL, address, name), the URLs and handles of
accounts marked as the subject's, and the SHA-256 of the subject's photos and videos: media from an account
marked as theirs, or files the investigator added herself. Media from anyone else (a friend's captured post,
a namesake's account) is never compared: it would link two cases through a third party (compliance-audit.md
Q3). Nor are names of people around the subject (photo labels, "my brother Dan"). Page sources
and screenshots aren't compared: a site serves the same "not found" page to everyone. A match on
anything but a name is strong; a name alone is weak (namesakes).

Read-only and local: nothing leaves the machine, nothing is merged, and the other case is only named
(label, kind, opened) with what matched.

Every case, whatever its kind, is looked up and can match. screening=True (asked for, never forced by a case's
kind) skips the lookup.
"""

from .case import Case, all_cases
from .match import norm_url
from .seed import detect

KINDS = {"username", "email", "phone", "url", "address", "name"}
WEAK = {"name"}
NOT_CHECKED = "Not checked: you asked for the screening version, which leaves other cases out."
DEMO = "Not checked: this is the fictional demo case, which is never compared with real cases."


def identifiers(case) -> set[tuple[str, str]]:
    """(kind, normalised value) for everything that identifies this case's subject."""
    out = {_norm(s.kind, s.value) for s in case.seeds() if s.kind in KINDS}
    for url, d in case.decisions().items():
        if url and d["decision"] == "him":
            out |= {_norm(s.kind, s.value) for s in detect(url)}  # the URL and its handle
    tables = {r["name"] for r in case.rows("select name from sqlite_master where type = 'table'")}
    out |= {("file", r["sha256"]) for r in case.rows("select sha256 from photos where sha256 is not null")}
    if "media" in tables:
        theirs = {norm_url(u) for u, d in case.decisions().items() if u and d["decision"] == "him"}
        out |= {("file", r["sha256"]) for r in case.rows("select m.sha256, p.account_url, p.origin from media m "
                                                         "join posts p on p.id = m.post_id where m.sha256 is not null")
                if r["origin"] == "added" or (r["account_url"] and norm_url(r["account_url"]) in theirs)}
    return out


def from_seeds(raw: list[str]) -> set[tuple[str, str]]:
    """The same, for what's typed into a new case before it exists."""
    return {_norm(s.kind, s.value) for r in raw for s in detect(r) if s.kind in KINDS}


def lookup(ids: set, exclude: str | None = None, screening: bool = False) -> dict:
    """The other cases sharing any of `ids`, strongest first.
    {checked, why, matches: [{case, label, kind, created, strong, on: [{kind, value}]}]}"""
    if screening:
        return {"checked": False, "why": NOT_CHECKED, "matches": []}
    matches = []
    for slug in all_cases():
        if slug == exclude:
            continue
        other = Case.open(slug)
        if other.meta("demo"):  # the fictional demo (hunt/demo.py) is never a match
            continue
        d = other.details()
        if shared := ids & identifiers(other):
            on = sorted(shared, key=lambda x: (x[0] in WEAK, x))
            matches.append({"case": slug, "label": d["label"], "kind": d["kind"], "created": d["created"],
                            "strong": any(k not in WEAK for k, _ in shared),
                            "on": [{"kind": k, "value": v} for k, v in on]})
    matches.sort(key=lambda m: (not m["strong"], -len(m["on"]), m["case"]))
    return {"checked": True, "why": None, "matches": matches}


def for_case(case, screening: bool = False) -> dict:
    """lookup() for an existing case."""
    if case.meta("demo"):
        return {"checked": False, "why": DEMO, "matches": []}
    return lookup(identifiers(case), case.name, screening)


def _norm(kind: str, value: str) -> tuple[str, str]:
    value = " ".join(value.split())
    if kind == "url":
        return kind, norm_url(value)
    return kind, value if kind == "phone" else value.lower().lstrip("@") if kind == "username" else value.lower()
