"""An obituary's family, as facts for family finding: each person named, their relation to the one who died, their
spouse or partner (the name in parentheses, "and wife Sherri"), their town, and whether they died first; the funeral
home with the service date; the town of the one who died (places.py marks it a hometown lead).

    survivors(text) -> [relative fact]    value {name, relation, spouse?, city?, state?, deceased?}
    obituary(text)  -> [fact]              survivors + funeral_home {name, date?} + home (the deceased's town)

"Survived by his son the owner of Orlando; daughters Denise Holt (Ray) of Gainesville and Carla Penwick of Ocala;
his sister Ruth Ames of Athens, Georgia. Preceded in death by his parents, Walter and June Penwick." Each relation is
the person's relation to the deceased, as the obituary says it. Counts ("five grandchildren") name no one: no fact.
"""

import re

from .. import profile
from . import text as textmod
from .schema import fact

TRIGGER = re.compile(r"(?i)\b(survived by|survivors include|leaves behind|leaves to (?:mourn|cherish)|left to cherish (?:his|her|their) "
                     r"memory (?:are|include)|preceded in death by|predeceased by|(?:she|he|they) leaves(?= (?:her|his|their|a|an|\d|two|three|four|five) ))\b[:,]?")
DEAD = re.compile(r"(?i)preceded|predeceased")
REL = {"wife": "wife", "husband": "husband", "spouse": "spouse", "partner": "partner", "son": "son", "sons": "son",
       "daughter": "daughter", "daughters": "daughter", "children": "child", "child": "child", "mother": "mother",
       "father": "father", "parents": "parent", "brother": "brother", "brothers": "brother", "sister": "sister",
       "sisters": "sister", "grandson": "grandson", "grandsons": "grandson", "granddaughter": "granddaughter",
       "granddaughters": "granddaughter", "grandchildren": "grandchild", "grandchild": "grandchild", "stepson": "stepson",
       "stepdaughter": "stepdaughter", "fiance": "fiance", "fiancee": "fiancee", "nephew": "nephew", "niece": "niece",
       "aunt": "aunt", "uncle": "uncle", "cousin": "cousin", "stepmother": "stepmother", "stepfather": "stepfather",
       "half-brother": "brother", "half-sister": "sister", "son-in-law": "son-in-law", "daughter-in-law": "daughter-in-law"}
_REL = "|".join(sorted(map(re.escape, REL), key=len, reverse=True))
LEAD = (r"(?:and\s+)?(?:by\s+)?(?:(?:his|her|their|a|an|one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+)?"
        r"(?:(?:beloved|loving|devoted|dear|dearest|cherished|precious|adoring|caring)\s+)*")
HEAD = re.compile(rf"(?i)^\s*{LEAD}({_REL})(?:\s+and\s+(son|daughter)-in-law)?\b(?:\s+of\s+\d+\s+years)?\s*,?\s*(.*)$", re.S)
OTHER = re.compile(rf"(?i)^\s*{LEAD}[a-z]")  # "and her dear friend Opal Simms": someone who isn't family, the list moves on
BREAK = re.compile(rf"(?i);|,?\s+and\s+(?!(?:son|daughter)-in-law)(?={LEAD}(?:{_REL})\b)|,\s+(?=(?:his|her|their)\s+)")
WORD = r"[A-Z][a-z'’]*[A-Z]?[a-z'’]+(?:-[A-Z][a-z'’]+)?"  # Penwick, McLane, O'Brien, DeLand, Grant-Moss
PNAME = rf"{WORD}(?:\s+(?:{WORD}|\"[A-Z][a-z]+\"|[A-Z]\.?(?=\s+[A-Z]))){{0,3}}"
_STATES = sorted([s.title() for s in profile.US] + ["Puerto Rico"] + [s.upper() for s in profile.STATES if len(s) == 2],
                 key=len, reverse=True)
CITY = rf"((?:(?:St|Ft|Mt|Port|Lake)\.?\s+)?{WORD}(?:\s+{WORD}){{0,2}})(?:,\s*({'|'.join(map(re.escape, _STATES))}))?"
SPOUSE = re.compile(rf"({WORD})\s+and\s+(?:his\s+|her\s+)?(?:wife|husband|partner)\s+({WORD})")  # "Kevin Tidwell and wife Sherri"
PERSON = re.compile(rf"({PNAME})(?:\s*\(([^)]{{2,40}})\))?(?:\s+and\s+(?:his\s+|her\s+)?(?:wife|husband|partner)\s+({WORD}))?"
                    rf"(?:,?\s+(both|all)?\s*(?:of)\s+{CITY})?")
INVERSE = re.compile(r"\b(?:[Ww]as\s+)?(?:the\s+)?(?:(?:beloved|loving|devoted|proud)\s+)?(mother|father|grandmother|grandfather|son|daughter)\s+"
                     r"of\s+(the\s+late\s+)?(?=[A-Z])(.+?)(?:;|\.\s|\.$|$)")
INVERSE_REL = {"mother": "child", "father": "child", "grandmother": "grandchild", "grandfather": "grandchild", "son": "parent", "daughter": "parent"}
FUNERAL = re.compile(r"((?:[A-Z][\w'’&.-]*\s+){1,5}(?:Funeral\s+(?:Home|Chapel|Service|Services|Directors)|Mortuary|Memorial\s+Chapel|"
                     r"Chapel|Cremation\s+(?:Services|Center)|Funeral\s+&\s+Cremation(?:\s+Services)?))\b")
SERVICE = re.compile(r"(?i)\b(service|services|visitation|funeral|mass|celebration of life|graveside|memorial|receive friends|homegoing|"
                     r"viewing|burial|interment|wake|rosary)\b")
DECEASED_OF = re.compile(rf"(?:^|(?<=[.!]\s)|(?<=\d{{4}}\s))\s*(?:In loving memory of\s+)?[A-Z][\w\"'’.-]*(?:\s+[A-Z\"][\w\"'’.-]*){{1,4}},?(?:\s*(?:age\s+)?\d{{1,3}},)?\s+of\s+{CITY}"
                         rf"(?=[.,]|\s+(?:passed|died|went|age|was|on))", re.M)
RESIDENT = re.compile(rf"\b(?:lifelong|longtime|long-time)?\s*resident of\s+{CITY}")


def _people(seg: str, relation: str, inlaw: str | None, dead: bool, quote: str) -> list[dict]:
    found = [m for m in PERSON.finditer(seg) if m[1].split()[0].lower() not in ("and", "both", "all")]
    out = []
    for i, m in enumerate(found):
        name, spouse = m[1].strip(), (m[2] or m[3] or "").strip() or None
        nxt = found[i + 1] if i + 1 < len(found) else None
        if len(name.split()) == 1 and nxt and re.fullmatch(r"\s+and\s+", seg[m.end():nxt.start()]) and len(nxt[1].split()) > 1:
            if inlaw:  # "daughter and son-in-law, Linda and Mike Carver": Linda Carver, her spouse Mike
                out.append({"name": f"{name} {nxt[1].split()[-1]}", "spouse": nxt[1].split()[0], "_city": nxt})
                break
            name = f"{name} {nxt[1].split()[-1]}"  # "parents, Walter and June Penwick"
        out.append({"name": name, "spouse": spouse, "_city": m})
    groups = [p for p in out if p["_city"][5]]  # "both of Kissimmee": everyone in the segment
    shared = groups[-1]["_city"] if groups and groups[-1]["_city"][4] else None
    facts = []
    for p in out:
        m = p.pop("_city")
        city, state = (m[5], m[6]) if m[5] and not m[4] else (shared[5], shared[6]) if shared else (None, None)
        v = {"name": p["name"], "relation": relation, "spouse": p["spouse"], "city": city, "state": state, "deceased": dead or None}
        facts.append(fact("relative", {k: x for k, x in v.items() if x is not None}, quote, "obituary: family", "text", 0.8))
    return facts


def survivors(text: str) -> list[dict]:
    out = []
    for t in TRIGGER.finditer(text):
        dead = bool(DEAD.search(t[1]))
        end = re.search(r"\.(?=\s+[A-Z])(?<![A-Z]\.)(?<!\b(?:Jr|Sr|St|Dr|Mr|Ms|Ft|Mt)\.)|\.\s*$|\n", text[t.end():])
        clause = text[t.end(): t.end() + (end.start() if end else len(text))]
        relation = inlaw = None
        for seg in BREAK.split(SPOUSE.sub(r"\1 (\2)", clause)):
            if not seg or not seg.strip(" ,"):
                continue
            if h := HEAD.match(seg):
                relation, inlaw, seg = REL[h[1].lower()], h[2], h[3]
            elif OTHER.match(seg) and not re.match(r"\s*(?:and\s+)?[A-Z]", seg):
                relation = None
            if relation:
                out += _people(seg, relation, inlaw, dead, f"{t[1]} {clause.strip()}"[:300])
    for m in INVERSE.finditer(text):  # "the beloved mother of Diane Pruitt (Carl) of DeLand and Russell Duval"
        out += _people(m[3], INVERSE_REL[m[1].lower()], None, bool(m[2]), m[0].strip()[:300])  # "daughter of the late …": died first
    return out


def obituary(text: str) -> list[dict]:
    out = survivors(text)
    deaths = {d for m in textmod.DIED.finditer(text) if (d := textmod.iso(m[1]))}
    for m in FUNERAL.finditer(text):
        name = re.sub(r"^(?:(?:Arrangements|Services|Visitation|Service|Funeral|Mass|The|A|At|By|Under|Entrusted|To)\s+)+", "", m[1].strip())
        name = re.sub(r"^(?:[A-Z][a-z]+day,?\s+)?", "", name)
        date = None
        for s in SERVICE.finditer(text):
            for d in re.finditer(rf"{textmod.MONTH}\.?\s+\d{{1,2}},?\s+(?:19|20)\d\d", text[s.start(): s.start() + 120]):
                if (iso := textmod.iso(d[0])) and iso not in deaths:
                    date = date or iso
        out.append(fact("funeral_home", {"name": name, **({"date": date} if date else {})},
                        textmod._line(text, *m.span()), "obituary: arrangements", "text", 0.8) | {"about": "unknown"})
        break
    for rx in (DECEASED_OF, RESIDENT):
        if m := rx.search(text):
            out.append(fact("home", f"{m[1]}, {m[2]}" if m[2] else m[1], textmod._line(text, *m.span()), "obituary: of", "text", 0.75))
            break
    return out
