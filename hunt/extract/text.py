"""Facts from plain text (a page's main text, a PDF's text layer, an OCR read): general rules, never one site's markup.

Labelled lists ("Relatives", "Previous Addresses" ...), obituary "survived by" sentences, and the patterns any page uses
for an email, a phone, an age, a birth or death date, a street address and a city/state. Every fact quotes its words.
"""

import re

import phonenumbers

from .. import intake, profile
from .schema import fact

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
DATE = rf"(?:{MONTH} \d{{1,2}},? \d{{4}}|\d{{1,2}} {MONTH} \d{{4}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}|\d{{4}}-\d\d-\d\d|{MONTH},? \d{{4}})"
AGE = re.compile(r"\b(?:age|aged)\s*:?\s*(\d{1,3})\b|^[^,\n]{3,60},\s*(\d{2,3}),\s+(?:of|from)\b|\b(\d{2,3})\s*(?:years? old|y/?o)\b",
                 re.I | re.M)
BORN = re.compile(rf"\b(?i:born)\b(?:\s+(?:in|at)\s+[A-Z][\w .'-]{{1,30}}?(?:,\s*[A-Z][A-Za-z]+)?,?)?\s*:?\s*(?:on\s+)?({DATE}|(?:19|20)\d\d)")
# "born May 12, 1947", "Born in Buffalo, NY on Oct. 2, 1934", "Born: 1988"
DIED = re.compile(rf"\b(?:passed away|died|passed on|went home to be with the lord|entered into rest)\b[^.\n]{{0,60}}?\b(?:on\s+)?"
                  rf"(?:\w+day,?\s+)?({DATE})", re.I)
LIVES = re.compile(r"\b(?i:lives in|living in|resides in|currently lives in|based in)\s*:?\s*([A-Z][\w .'-]+?,\s*[A-Z][A-Za-z]+)\b")
STREET = re.compile(r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?[A-Za-z0-9][\w .'-]{1,40}?\s(?:st|street|ave|avenue|rd|road|dr|drive|ln|lane|"
                    r"blvd|boulevard|ct|court|way|pl|place|pkwy|parkway|hwy|highway|cir|circle|trl|trail|run|ter|terrace)\.?"
                    r"(?:\s+(?:apt|unit|ste|suite|#)\s*[\w-]+)?,?\s+[A-Za-z][\w .'-]+,\s*[A-Za-z]{2}\s+\d{5}\b", re.I)
HOME_IN = re.compile(r"\b(?:his|her|their) home in ([A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,2}(?:,\s*[A-Z][A-Za-z]+)?)")
AGE_BORN = re.compile(rf"\b(?i:age)\s*\d{{1,3}}\s*\(({MONTH},? \d{{4}}|(?:19|20)\d\d)\)")  # "Age 38 (May 1988)"
OBIT_DATES = re.compile(rf"^\s*({DATE})\s*[-–]\s*({DATE})\s*$", re.M)  # an obituary's "May 12, 1947 - March 3, 2026"
BORN_IN = re.compile(r"\b(?i:born)\b[^.\n]{0,40}?\bin\s+([A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,2},\s*[A-Z][A-Za-z]+(?: [A-Z][a-z]+)?)")
_CITY = r"([A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,2}(?:,\s*[A-Z][A-Za-z]+\.?(?: [A-Z][a-z]+)?)?)"
PLACE_ROLES = [  # the words a page uses for each role of a place (places.py); a year right after dates it
    (re.compile(rf"\b(?i:grew up in|raised in|hometown(?: is|:)?|originally from)\s+{_CITY}"), "from"),
    (re.compile(rf"\b(?i:moved to|relocated to|now lives? in|now living in|settled in)\s+{_CITY}(?:\s+in\s+((?:19|20)\d\d))?"), "lives"),
    (re.compile(rf"\b(?:an?\s+)?([A-Z][\w.'-]+(?: [A-Z][\w.'-]+){{0,2}})\s+(?i:resident)\b"), "lives"),
    (re.compile(rf"\b(?i:formerly of|previously lived in|used to live in|lived in)\s+{_CITY}"), "lived"),
]
JOB_AT = re.compile(rf"\b(?i:i'm|i am|is|was|works as|worked as)\s+an?\s+[a-z][\w -]{{2,40}}?\s+at\s+([A-Z][\w&.'-]*(?:\s+[A-Z&][\w&.'-]*){{0,5}})\s+in\s+{_CITY}")
IN_CITY = re.compile(r"\s+in\s+([A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,2},\s*[A-Z][A-Za-z]+(?: [A-Z][a-z]+)?)")
OF_PLACE = re.compile(r"^[^,\n]{3,60},\s*(?:age\s+)?\d{2,3},\s+of\s+([A-Z][\w.'-]+(?: [A-Z][\w.'-]+){0,3}(?:,\s*[A-Z][A-Za-z]+(?: [A-Z][a-z]+)?)?)",
                      re.M)  # "Harold Penwick, 78, of Ocala, Florida": where the person lives (obituaries, news)
WORKS = re.compile(r"\b(?i:works?|worked) (?:as (?:an? )?[\w -]{2,30}? )?(?i:at|for)\s+([A-Z][\w&.'-]*(?:\s+[A-Z&][\w&.'-]*){0,5})")
SINCE = re.compile(r"\b(?i:been|working|worked|employed)\s+(?i:with|at|by)\s+([A-Z][\w&.'-]*(?:\s+[A-Z&][\w&.'-]*){0,5})\s+(?i:since|for)\s+(?:\d{4}|\d+ years)")
SCHOOL = re.compile(r"\b(?i:went to|studied at|attended|graduated from|studies at)\s+([A-Z][\w&.'-]*(?:\s+(?:[A-Z&][\w&.'-]*|of)){0,6})")
FROM = re.compile(r"(?:^|[.!]\s+)From\s+([A-Z][\w .'-]+?,\s*[A-Z][A-Za-z]+(?: [A-Z][a-z]+)?)\b")  # "From Joplin, Missouri." (a profile's hometown)
RELATIONS = ("wife husband spouse partner son daughter sons daughters children child mother father parents brother "
             "brothers sister sisters grandson granddaughter grandchildren stepson stepdaughter fiance fiancee "
             "nephew niece aunt uncle cousin").split()
SECTIONS = {  # a labelled list's heading → the kind of each item under it
    "relative": r"(?:possible )?relatives?|family(?: members)?|relatives? & associates|possible family",
    "associate": r"(?:possible )?associates?|known associates|neighbou?rs",
    "address_past": r"(?:previous|past|prior|former|other) addresse?s?|address history|lived at|past addresses",
    "address": r"(?:current |home )?address(?:es)?|lives at",
    "phone": r"phones?(?: numbers?)?|(?:possible )?phone numbers?|contact numbers?",
    "email": r"emails?(?: addresses)?|(?:possible )?email addresses",
    "employer": r"experience|employment|(?:possible )?employers?|work history|jobs?",
    "school": r"education|schools?",
    "alias": r"(?:also known as|aka|aliases|other names|names? used)",
}
PAIRS = {  # "Label: value" (a definition list, a record card) → the kind; list kinds split on commas
    "age": r"age", "home": r"location|lives in|current (?:city|location)|city|resides in|residence",
    "birth": r"born|date of birth|d\.?o\.?b\.?|birth ?date", "death": r"died|date of death|passed",
    "phone": r"phones?|phone numbers?|cell|mobile|telephone", "email": r"e-?mails?(?: address(?:es)?)?",
    "relative": r"related to|relatives?|family|possible relatives", "associate": r"associates?|associated with",
    "place": r"has lived in|previous cities|past locations|lived in|used to live in|previous locations", "alias": r"also known as|aka|aliases|other names",
    "employer": r"employer|works at|company|occupation", "school": r"education|school",
}
BARE = re.compile(r"^\s*([A-Za-z][\w ./'-]{1,30}?)\s*$")  # a label alone on its line ("Age", "Related to"), value below


def _label(line: str) -> str | None:
    """The kind a bare label line names ('Related to' → relative), or None."""
    m = BARE.match(line)
    return next((k for k, rx in PAIRS.items() if re.fullmatch(rx, m[1].strip().lower())), None) if m else None


PAIR = re.compile(r"^\s*(?:[-*•]\s*)?([A-Za-z][\w ./'-]{1,30}?)\s*:\s*(.*)$")
HEADING = re.compile(r"^\s*(?:#{1,6}\s*|\*\*)?([A-Za-z][\w &/'-]{1,40}?)(?:\*\*)?\s*:?\s*$")
ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.+)$")
NAME = r"[A-Z][a-zA-Z'.-]+(?:\s+(?:[A-Z][a-zA-Z'.-]*|de|del|la|van|von)){1,4}"


def iso(text: str | None) -> str | None:
    """A date as ISO with its year: 'March 3, 2026' → 2026-03-03, 'May 1988' → 1988-05, '1947' → 1947. None without a year."""
    t = " ".join(str(text or "").replace(",", " ").split())
    if full := intake.iso(t) or intake.iso(str(text or "")):
        return full
    if m := re.fullmatch(rf"({MONTH})\s+(\d{{4}})", t, re.I):
        return f"{m[2]}-{MONTHS[m[1][:3].lower()]:02d}"
    if m := re.fullmatch(r"(\d{1,2})/((?:19|20)\d\d)", t):  # "05/2021" (an address history's from/to)
        return f"{m[2]}-{int(m[1]):02d}" if 1 <= int(m[1]) <= 12 else None
    if m := re.fullmatch(r"(?:19|20)\d\d", t):
        return m[0]
    return None


def _line(text: str, i: int, j: int) -> str:
    """The line around text[i:j]: the words a quote shows."""
    a, b = text.rfind("\n", 0, i) + 1, text.find("\n", j)
    return text[a:b if b >= 0 else len(text)].strip()


YEARS = re.compile(r"(?i)(?:[a-z]{3,9}\.?\s+)?((?:19|20)\d\d)\s*(?:-|–|to|through|until)\s*(?:(?:[a-z]{3,9}\.?\s+)?((?:19|20)\d\d)|(present|current|now|today))\b")
SINCE_YEAR = re.compile(r"(?i)\bsince\s+(?:[a-z]{3,9}\.?\s+)?((?:19|20)\d\d)\b")


def years(item: str) -> dict:
    """An address line's years: "(Jun 2012 - Feb 2019)", "2015 - current", "Since 2021", "2016 to 2021" → {from, to};
    to None means it's still their address."""
    if m := YEARS.search(item):
        return {"from": m[1], "to": m[2] if m[2] else None}
    if m := SINCE_YEAR.search(item):
        return {"from": m[1], "to": None}
    return {}


def _names(item: str) -> list[tuple[str, int | None]]:
    """A comma list of names, an age after a name kept with it ("Denise R Baylis, 71, Shawn Baylis, 40")."""
    out = []
    for part in [x.strip() for x in re.split(r"[,;]", item) if x.strip()]:
        if re.fullmatch(r"(?:age\s*)?\d{1,3}", part, re.I) and out:
            out[-1] = (out[-1][0], int(re.sub(r"\D", "", part)))
        elif re.fullmatch(NAME, part):
            out.append((part, None))
        else:
            return []  # not a plain list of names
    return out


def sections(text: str) -> tuple[list[dict], list[tuple[int, int]]]:
    """Facts from labelled lists (a heading, then its items), and the spans they used (so the patterns below don't read
    a relative's age as the subject's)."""
    out, spans, lines = [], [], text.split("\n")
    offsets, pos = [], 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln) + 1
    kind = label = None
    skip = -1
    for n, ln in enumerate(lines):
        if n <= skip or not ln.strip():
            continue
        it, h = ITEM.match(ln), HEADING.match(ln)
        known = next((k for k, rx in SECTIONS.items() if re.fullmatch(rx, h[1].strip().lower())), None) if h and not it else None
        if known or h and not it and (ln.lstrip().startswith("#") or not kind):  # a heading: a list starts (or ends)
            label, kind = h[1].strip(), known
            continue
        if not kind:
            continue
        if not it:  # a plain line under the heading (a link, a <div>): an item, until a "Label:" line or prose
            if PAIR.match(ln) or _label(ln) or len(ln) > 120:
                kind = None
                continue
            it = re.match(r"\s*(.+)", ln)
        item, end = it[1].strip(), n
        if kind in ("address", "address_past") and not address(item) and n + 1 < len(lines) \
                and address(joined := f"{item}, {lines[n + 1].strip()}"):  # "212 S Sample Ave" / "Broken Arrow, OK 74012"
            item, end = joined, n + 1
            skip = end
        spans.append((offsets[n], offsets[end] + len(lines[end])))
        where = f"section {label}"
        if kind in ("relative", "associate") and len(names := _names(item)) > 1:  # "Gerald Marsh, Owen Marsh, Pauline Tate"
            for nm, age in names:
                out.append(fact(kind, {"name": nm, **({"relation": "associate"} if kind == "associate" else {}),
                                       **({"age": age} if age else {})}, item, where, "section"))
        elif kind in ("relative", "associate"):
            m = re.match(rf"({NAME})(?:\s*[,(-]\s*(?:(?i:age)\s*)?(\d{{1,3}})\)?)?(?:.*?\b(?:of|in|lives in)\s+([A-Z][\w .'-]+(?:,\s*[A-Z]{{2}})?))?",
                         item)
            if m:
                v = {"name": m[1].strip(), "relation": "associate" if kind == "associate" else None,
                     "age": int(m[2]) if m[2] else None, "city": (m[3] or "").strip() or None}
                out.append(fact(kind, {k: x for k, x in v.items() if x is not None}, item, where, "section"))
        elif kind in ("address", "address_past"):
            if a := address(item, past=kind == "address_past"):
                y = years(item)
                if y and y["to"] is None:  # "2015 - current" under "Address History": still theirs
                    a.pop("past", None)
                out.append(fact("address", {**a, **y}, item, where, "section"))
        elif kind == "phone":
            for p in phonenumbers.PhoneNumberMatcher(item, "US"):
                if "/" in p.raw_string:
                    continue
                out.append(fact("phone", phonenumbers.format_number(p.number, phonenumbers.PhoneNumberFormat.E164), item, where,
                                "section"))
        elif kind == "email":
            for e in intake.EMAIL.findall(item):
                out.append(fact("email", e.lower().rstrip("."), item, where, "section"))
        elif kind == "employer":
            parts = [p.strip() for p in re.split(r"\s+[-–|·]\s+|\s+at\s+", item) if p.strip()]
            org = parts[1] if len(parts) > 1 and not re.match(r"\d{4}", parts[1]) else parts[0]
            city = next((p for p in parts if re.fullmatch(r"[A-Z][\w .'-]+,\s*[A-Z][A-Za-z]+(?: [A-Z][a-z]+)?", p)), None)
            out.append(fact("employer", org, item, where, "section") | ({"city": city} if city else {}))
            if len(parts) > 1 and org != parts[0]:
                out.append(fact("job_title", parts[0], item, where, "section", 0.7))
        elif kind == "school":
            parts = re.split(r"\s+[-–|·]\s+", item)
            city = next((p for p in parts[1:] if re.fullmatch(r"[A-Z][\w .'-]+,\s*[A-Z][A-Za-z]+(?: [A-Z][a-z]+)?", p)), None)
            out.append(fact("school", parts[0], item, where, "section") | ({"city": city} if city else {}))
        elif kind == "alias":
            out.append(fact("alias", item, item, where, "section"))
    return out, spans


UI_WORDS = re.compile(r"(?i)\b(view|details|more|show|see|report|profile|search|open|full|background|check|unlock|get)\b")


def _more_names(lines: list[str], i: int) -> bool:
    """The line is one more name under a bare label: a name, not a button ("View Details"), and not the next card's
    name (a card's name is followed by its own label: "Dorian M Vell" / "Age")."""
    ln = lines[i].strip(" -*•")
    nxt = lines[i + 1] if i + 1 < len(lines) else ""
    card = _label(nxt) in ("age", "home", "birth", "death", "phone") or (PAIR.match(nxt) and not _label(nxt))
    heading = _label(ln) or any(re.fullmatch(rx, ln.lower()) for rx in SECTIONS.values())  # "Email Addresses"
    return bool(re.fullmatch(NAME, ln)) and not UI_WORDS.search(ln) and not card and not heading


def pairs(text: str) -> tuple[list[dict], list[tuple[int, int]]]:
    """'Age: 64', '- Location:\\nColumbus, OH', 'Related to: A, B, C'."""
    out, spans, lines, pos, offsets = [], [], text.split("\n"), 0, []
    for ln in lines:
        offsets.append(pos)
        pos += len(ln) + 1
    for n, ln in enumerate(lines):
        m = PAIR.match(ln) or (BARE.match(ln) if _label(ln) and n + 1 < len(lines) and lines[n + 1].strip()
                                                 and not _label(lines[n + 1]) else None)
        if not m:
            continue
        kind = next((k for k, rx in PAIRS.items() if re.fullmatch(rx, m[1].strip().lower())), None)
        value, end = (m[2] if m.re is PAIR else "").strip(), n
        if kind and not value and n + 1 < len(lines) and not PAIR.match(lines[n + 1]):
            value, end = lines[n + 1].strip(" -*•"), n + 1
            while kind in ("relative", "associate") and end + 1 < len(lines) and _more_names(lines, end + 1):
                end += 1  # "Related To" / "Curtis Whitlock" / "Amber Whitlock Reyes": one name a line
                value += ", " + lines[end].strip(" -*•")
        if not kind or not value:
            continue
        quote, where = f"{m[1].strip()}: {value}", f"pair {m[1].strip()}"
        spans.append((offsets[n], offsets[end] + len(lines[end])))
        items = [v.strip() for v in re.split(r",\s*(?=[A-Z][a-z])|;\s*", value) if v.strip()] \
            if kind in ("relative", "associate", "alias", "place") else [value]
        for v in items:
            if kind == "age" and (a := re.match(r"(\d{1,3})\b", v)) and 13 <= int(a[1]) <= 115:
                out.append(fact("age", int(a[1]), quote, where, "section"))
            elif kind in ("birth", "death") and (d := iso(re.sub(r"\s*\(.*", "", v))):
                out.append(fact(kind, d, quote, where, "section"))
            elif kind == "phone":
                out += [fact("phone", phonenumbers.format_number(p.number, phonenumbers.PhoneNumberFormat.E164), quote, where, "section")
                        for p in phonenumbers.PhoneNumberMatcher(v, "US") if "/" not in p.raw_string]
            elif kind == "email":
                out += [fact("email", e.lower().rstrip("."), quote, where, "section") for e in intake.EMAIL.findall(v)]
            elif kind in ("relative", "associate") and re.fullmatch(NAME, re.sub(r"\s*\(.*", "", v)):
                out.append(fact(kind, {"name": re.sub(r"\s*\(.*", "", v), **({"relation": "associate"} if kind == "associate" else {})},
                                quote, where, "section"))
            elif kind in ("home", "place", "alias", "employer", "school") and len(v) <= 80:
                out.append(fact(kind, v, quote, where, "section") | ({"role": "lived"} if kind == "place" else {}))
    return out, spans


def address(s: str, past: bool = False) -> dict | None:
    m = STREET.search(s) or re.search(r"\b(?:po box|p\.o\. box)\s+\d+,?\s+[A-Za-z][\w .'-]+,\s*[A-Za-z]{2}\s+\d{5}\b", s, re.I)
    if not m:
        return None
    a = m[0].strip()
    cs = re.search(r",\s*([A-Za-z][\w .'-]+),\s*([A-Za-z]{2})\s+(\d{5})$", a)
    out = {"address": a, "city": cs[1].strip() if cs else None, "state": cs[2].upper() if cs else None, "zip": cs[3] if cs else None}
    return {**out, "past": True} if past else out


def survived_by(text: str) -> list[dict]:
    """An obituary's family (family.survivors): 'survived by his wife, Jane Doe; his sons, Dale Doe (Lisa) of Tampa …'."""
    from .family import survivors
    return survivors(text)


def facts(text: str, skip: list[tuple[int, int]] = ()) -> list[dict]:
    """The patterns, on everything a labelled list didn't already use."""
    out = []
    blank = list(text)
    for a, b in skip:
        blank[a:b] = " " * (b - a)
    t = "".join(blank)
    for e in intake.EMAIL.finditer(t):
        out.append(fact("email", e[0].lower().rstrip("."), _line(text, *e.span()), f"text @{e.start()}", "text"))
    for p in phonenumbers.PhoneNumberMatcher(t, "US"):
        if "/" in p.raw_string:  # "07/2019 - 11/2026" is a date range, not a phone
            continue
        out.append(fact("phone", phonenumbers.format_number(p.number, phonenumbers.PhoneNumberFormat.E164),
                        _line(text, p.start, p.end), f"text @{p.start}", "text"))
    for m in AGE.finditer(t):
        age = int(m[1] or m[2] or m[3])
        if 13 <= age <= 115:
            out.append(fact("age", age, _line(text, *m.span()), f"text @{m.start()}", "text"))
    for m in BORN.finditer(t):
        if d := iso(m[1]):
            out.append(fact("birth", d, _line(text, *m.span()), f"text @{m.start()}", "text"))
    for m in DIED.finditer(t):
        if d := iso(m[1]):
            out.append(fact("death", d, _line(text, *m.span()), f"text @{m.start()}", "text"))
    for m in OF_PLACE.finditer(t):
        town = re.split(r"(?<!\bSt)(?<!\bFt)(?<!\bMt)\.\s", m[1])[0]  # "of Lake Wales. Betty was born…": the town ends at the sentence
        out.append(fact("home", town.strip(" ,."), _line(text, *m.span()), f"text @{m.start()}", "text", 0.7))
    for m in HOME_IN.finditer(t):
        out.append(fact("home", m[1].strip(" ,."), _line(text, *m.span()), f"text @{m.start()}", "text", 0.7))
    for m in AGE_BORN.finditer(t):
        if d := iso(m[1]):
            out.append(fact("birth", d, _line(text, *m.span()), f"text @{m.start()}", "text"))
    for m in LIVES.finditer(t):
        out.append(fact("home", m[1].strip(), _line(text, *m.span()), f"text @{m.start()}", "text"))
    for m in STREET.finditer(t):
        out.append(fact("address", address(m[0]), _line(text, *m.span()), f"text @{m.start()}", "text"))
    for m in profile.CITY_STATE.finditer(t):
        city, st = m[1], m[2]
        city = re.sub(r"^(?:From|In|Of|Lives in|Near|At)\s+", "", city)
        if city.lower() not in profile.US and (st.lower() in profile.STATES or st.lower() in profile.US) and len(city) < 30:
            out.append(fact("place", f"{city}, {st}", _line(text, *m.span()), f"text @{m.start()}", "text", 0.6))
    for m in WORKS.finditer(t):
        out.append(fact("employer", re.split(r"(?<=\.)\s", m[1])[0].strip(" ,"), _line(text, *m.span()), f"text @{m.start()}", "text", 0.65)
                   | _in_city(t, m.end()))
    for m in SINCE.finditer(t):  # "has been with Example Moving Co. since 2019" (staff and about pages)
        out.append(fact("employer", m[1].strip(" ,"), _line(text, *m.span()), f"text @{m.start()}", "text", 0.7))
    for m in SCHOOL.finditer(t):
        out.append(fact("school", m[1].strip(" .,"), _line(text, *m.span()), f"text @{m.start()}", "text", 0.7) | _in_city(t, m.end()))
    for m in FROM.finditer(t):
        out.append(fact("place", m[1].strip(), _line(text, *m.span()), f"text @{m.start()}", "text", 0.65) | {"role": "from"})
    for rx, role in PLACE_ROLES:
        for m in rx.finditer(t):
            out.append(fact("place", m[1].strip(" ,."), _line(text, *m.span()), f"text @{m.start()}", "text", 0.7)
                       | {"role": role, **({"date": m[2]} if m.lastindex and m.lastindex >= 2 and m[2] else {})})
    for m in JOB_AT.finditer(t):
        out.append(fact("employer", m[1].strip(" ,."), _line(text, *m.span()), f"text @{m.start()}", "text", 0.7) | {"city": m[2].strip(" ,.")})
    for m in BORN_IN.finditer(t):
        out.append(fact("place", m[1].strip(), _line(text, *m.span()), f"text @{m.start()}", "text", 0.7) | {"role": "born"})
    for m in GOES_BY.finditer(t):
        out.append(fact("alias", re.split(r"\.\s", m[1])[0].strip(" .,"), _line(text, *m.span()), f"text @{m.start()}", "text", 0.75))
    for m in QUOTED_NICK.finditer(t):
        out.append(fact("alias", m[2], _line(text, *m.span()), f"text @{m.start()}", "text", 0.8))
    for m in profile.MENTION.finditer(t):
        if "@" + m[1] not in " ".join(intake.EMAIL.findall(t)):
            out.append(fact("mention", m[1], _line(text, *m.span()), f"text @{m.start()}", "text", 0.7))
    return out + survived_by(t) + birthdays(t)


GOES_BY = re.compile(r"\b(?i:goes by|go by|a\.?k\.?a\.?|also known as|better known as|known to (?:all|friends) as|nicknamed)\s+"
                     r"[\"“'‘]?([A-Z][\w'.-]+(?: [A-Z][\w'.-]+){0,2})")
QUOTED_NICK = re.compile(r"\b([A-Z][a-z'.-]+) [\"“]([A-Z][a-z'.-]+)[\"”] ([A-Z][a-z'-]+)")  # Harold "Hal" Penwick


def birthdays(text: str) -> list[dict]:
    """A birthday's month and day without a year ('bday 5/14', 'Birthday: May 14', 'cumpleaños 14 de mayo'), read with
    the detective's own rule (detective.birthdays) so the two never disagree."""
    from .. import detective
    seen, out = set(), []
    for mo, da, near in detective.birthdays(text):
        if (mo, da) not in seen:
            seen.add((mo, da))
            out.append(fact("birthday", {"month": mo, "day": da}, near, "text birthday", "text", 0.75))
    return out


def _in_city(t: str, end: int) -> dict:
    """'works at X in Tulsa, OK' / 'went to X in Erie, PA': the place's city, for places.derive() (role work / school)."""
    m = IN_CITY.match(t, end)
    return {"city": m[1].strip()} if m else {}


def listings(text: str) -> list[tuple[str, int, int]]:
    """A results page's people: (name, start, end) for each block that starts with a name line and has 'Age' right below.
    One block or none: a page about one person."""
    lines, offs, pos = text.split("\n"), [], 0
    for ln in lines:
        offs.append(pos)
        pos += len(ln) + 1
    starts = []
    for n, ln in enumerate(lines):
        nm = ln.strip().lstrip("#* ").strip()
        nxt = [x for x in lines[n + 1:n + 4] if x.strip()]
        if re.fullmatch(NAME, nm) and nxt and re.match(r"(?i)\s*age\b", nxt[0]):
            starts.append((nm, offs[n]))
    return [(nm, a, starts[i + 1][1] if i + 1 < len(starts) else len(text)) for i, (nm, a) in enumerate(starts)]


def read(text: str) -> list[dict]:
    """Every fact the text states. On a results page (2+ listings) each listing's facts carry `person`: its index."""
    blocks = listings(text)
    if len(blocks) >= 2:
        out = _read(text[:blocks[0][1]])
        for i, (nm, a, b) in enumerate(blocks):
            out += [{**f, "person": i} for f in [fact("name", nm, nm, f"listing {i}", "section")] + _read(text[a:b])]
        return out
    return _read(text)


def _read(text: str) -> list[dict]:
    found, spans = sections(text)
    more, spans2 = pairs(text)
    return found + more + facts(text, spans + spans2)
