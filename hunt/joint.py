"""An account shared by two people.

Display names and handles like "Jim & Rebecca Smith", "Rebecca and Jim Smith", "Jim-Rebecca Smith", "The Smiths",
"Smith Family", "JimRebeccaSmith" or "jim_and_rebecca_smith" name a couple or a household, not one person. parse() reads
them; people() gives each person it names; matches() is a name check that never fails a joint name just because two first
names don't fit one person (a relative "Rebecca Smith" fits "Jim & Rebecca Smith"). A joint account carrying the
subject's surname is a strong lead for possible relatives, most often parents or a couple; it is never the subject.

  python -m hunt.joint     self-check (made-up names)
"""

import csv
import re
from functools import lru_cache
from pathlib import Path

AND = r"(?:&|\+|\band\b|\by\b|\be\b|\bet\b|\bn\b)"
PAIR = re.compile(rf"^\s*(?:the\s+)?([A-Za-zÀ-ÿ'’]+)\s*{AND}\s*([A-Za-zÀ-ÿ'’]+)\s+([A-Za-zÀ-ÿ'’-]+?)(?:'?s)?(?:\s+family)?\s*$", re.I)
HOUSE = re.compile(r"^\s*(?:the\s+)?([A-Za-zÀ-ÿ'’-]+?)(?:'?s)?\s+(?:family|fam|household|crew|clan)\s*$|^\s*the\s+([A-Za-zÀ-ÿ'’-]+?)(?:e?s|'s)\s*$", re.I)
HYPHEN = re.compile(r"^\s*([A-Za-zÀ-ÿ]+)-([A-Za-zÀ-ÿ]+)\s+([A-Za-zÀ-ÿ'’-]+)\s*$")
COMPOUND = {"mary", "anne", "ann", "jean", "marie", "rose", "lee", "jo", "lou", "sue", "kay", "ray", "joy", "beth", "ella",
            "lynn", "ana", "luz", "paul", "louis", "pierre", "claude", "jose", "juan", "maria"}  # Mary-Kate, Jean-Paul: one person
STOP = {"the", "my", "our", "mr", "mrs", "ms", "dr", "rock", "roll", "salt", "pepper", "bed", "breakfast", "arts", "crafts",
        "fish", "chips", "sons", "daughters", "co", "inc", "llc", "real", "estate", "auto", "home", "garden", "my"}
HINTS = re.compile(r"(?i)\b(?:parents?|mom|dad|mum|grand(?:ma|pa|parents?|kids?|children)|nana|papa|kids|children|married|"
                   r"anniversary|husband|wife|proud parents|empty nesters?|retired|\d{2}\s*years?\s+(?:married|together))\b")


@lru_cache(1)
def firsts() -> frozenset[str]:
    """Given names (nicknames' own list: every canonical name and nickname), 3 letters or more."""
    try:
        import nicknames
        path = Path(nicknames.__file__).parent / "names.csv"
        with path.open(newline="", encoding="utf-8") as f:
            return frozenset(w.lower() for row in csv.reader(f) for w in row if len(w) >= 3 and w.isalpha())
    except (ImportError, OSError):
        return frozenset()


def _first(w: str) -> bool:
    return w.lower() in firsts()


def _cap(w: str) -> str:
    return w[:1].upper() + w[1:].lower()


def _split_handle(h: str, surname: str | None = None) -> list[str] | None:
    """'JimRebeccaSmith', 'jim_and_rebecca_smith', 'jimrebeccasmith' → ['jim', 'rebecca', 'smith'] when two first names lead."""
    h = re.sub(r"\d+$", "", h.lstrip("@"))
    parts = [p for p in re.split(r"[._-]+|(?<=[a-z])(?=[A-Z])", h) if p]
    parts = [p.lower() for p in parts if p.lower() not in ("and", "n")]
    if len(parts) >= 3:
        return parts
    if len(parts) == 1:  # all lower case: two first names (an "and" or "n" between them allowed), then the surname
        s = parts[0]
        sur = (surname or "").lower()
        if sur and s.endswith(sur) and len(s) > len(sur) + 5:  # the surname known: the rest is the two first names
            head = s[:-len(sur)]
            for i in range(3, len(head) - 2):
                b = head[i:]
                b = b[3:] if b.startswith("and") and _first(b[3:]) else b
                if _first(head[:i]) and _first(b):
                    return [head[:i], b, sur]
        for i in range(3, len(s) - 5):
            for j in range(len(s) - 3, i + 2, -1):  # the longer second name first: "tomannaquill" is Tom, Anna
                a, mid, last = s[:i], s[i:j], s[j:]
                b = next((x for x in (mid, mid[3:] if mid.startswith("and") else "", mid[1:] if mid.startswith("n") else "")
                          if len(x) >= 3 and _first(x)), None)
                if b and _first(a) and len(last) >= 3:
                    return [a, b, last]
    return None


def parse(name: str, surname: str | None = None) -> dict | None:
    """{firsts: [two first names] or [], last, form} for a name or handle shared by two people (or a household), else None."""
    n = str(name or "").strip()
    if not n:
        return None
    if m := PAIR.match(n):
        a, b, last = m[1], m[2], m[3]
        if not {a.lower(), b.lower()} & STOP and a[:1].isupper() == b[:1].isupper():  # the shape says it: two names, one surname
            return {"firsts": [_cap(a), _cap(b)], "last": _cap(last), "form": "pair"}
    if (m := HYPHEN.match(n)) and m[1].lower() not in COMPOUND and _first(m[1]) and _first(m[2]) and len(m[1]) >= 3 and len(m[2]) >= 3:
        return {"firsts": [_cap(m[1]), _cap(m[2])], "last": _cap(m[3]), "form": "hyphen"}
    if m := HOUSE.match(n):
        last = m[1] or m[2]
        if last and len(last) >= 3 and last.lower() not in STOP:
            return {"firsts": [], "last": _cap(last), "form": "household"}
    if " " not in n and (parts := _split_handle(n, surname)) and len(parts) >= 3 and (_first(parts[0]) or _first(parts[1])):
        return {"firsts": [_cap(parts[0]), _cap(parts[1])], "last": _cap("".join(parts[2:])), "form": "handle"}
    return None


def people(name: str) -> list[str]:
    """Each person a joint name names, in full: 'Jim & Rebecca Smith' → ['Jim Smith', 'Rebecca Smith']; a household: []."""
    j = parse(name)
    return [f"{f} {j['last']}" for f in j["firsts"]] if j else []


def surname_of(name: str) -> str | None:
    j = parse(name)
    return j["last"].lower() if j else None


def matches(name: str, person: str) -> bool:
    """True when a joint name holds `person`: their first name (or a nickname of it) and their surname. A household name
    holds anyone with its surname."""
    j, w = parse(name), str(person or "").split()
    if not j or len(w) < 2 or w[-1].lower() != j["last"].lower():
        return False
    if not j["firsts"]:
        return True
    try:
        from .match import _aliases
        al = lambda x: {x.lower()} | {a.lower() for a in _aliases(x.lower())}  # noqa: E731
    except Exception:  # noqa: BLE001
        al = lambda x: {x.lower()}  # noqa: E731
    return any(al(w[0]) & al(f) for f in j["firsts"])


def relation(text: str = "") -> str:
    """'possible parents' when the account says something of family or age (parents, grandkids, married 30 years,
    retired), else 'possible relatives'."""
    return "possible parents" if HINTS.search(str(text or "")) else "possible relatives"


REASON = "a shared account named for two people with their surname"


def selftest():
    P = lambda n: (lambda j: j and (j["firsts"], j["last"], j["form"]))(parse(n))  # noqa: E731
    assert P("Jim & Rebecca Smith") == (["Jim", "Rebecca"], "Smith", "pair")
    assert P("Rebecca and Jim Smith") == (["Rebecca", "Jim"], "Smith", "pair")
    assert P("Jim + Rebecca Smith") == (["Jim", "Rebecca"], "Smith", "pair")
    assert P("Jim-Rebecca Smith") == (["Jim", "Rebecca"], "Smith", "hyphen")
    assert P("Mary-Kate Smith") is None and P("Jean-Paul Smith") is None  # one person
    assert P("The Smiths") == ([], "Smith", "household") and P("Smith Family") == ([], "Smith", "household")
    assert P("The Smith Family") == ([], "Smith", "household")
    assert P("JimRebeccaSmith") == (["Jim", "Rebecca"], "Smith", "handle")
    assert P("jim_and_rebecca_smith") == (["Jim", "Rebecca"], "Smith", "handle")
    assert P("jimrebeccasmith") == (["Jim", "Rebecca"], "Smith", "handle")
    assert P("tomannaquill") == (["Tom", "Anna"], "Quill", "handle")
    assert parse("tomannaquill", "quill")["firsts"] == ["Tom", "Anna"] and parse("jimandrebeccasmith", "smith")["firsts"] == ["Jim", "Rebecca"]
    assert P("Rebecca Smith") is None and P("Dorian Quill") is None and P("smith.dorian") is None
    assert P("Dorian & Mara Quill") == (["Dorian", "Mara"], "Quill", "pair")  # names outside the list: the shape is enough
    assert P("Smith & Sons") is None and P("Rock & Roll Smith") is None
    assert people("Jim & Rebecca Smith") == ["Jim Smith", "Rebecca Smith"] and people("The Smiths") == []
    assert matches("Jim & Rebecca Smith", "Rebecca Smith") and matches("Jim & Rebecca Smith", "Becky Smith")
    assert matches("The Smiths", "Rebecca Smith") and not matches("Jim & Rebecca Smith", "Rebecca Jones")
    assert not matches("Jim & Rebecca Smith", "Dorian Smith")
    assert relation("Proud parents of three. Married 31 years") == "possible parents" and relation("Lake life") == "possible relatives"
    print("ok")


if __name__ == "__main__":
    selftest()
