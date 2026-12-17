"""Assignment sheet in: a PDF, a photo or scan, or pasted text becomes the new-case form's fields. Nothing is saved
here; the investigator checks the fields and submits the form as usual.

    read(data, filename) / parse(text) -> {name, dob, address, city, state, claim_no, client, adjuster, injury_date,
        limits, people: [{name, relation}], phones, emails, confidence: {field: 0-1}, source, notes}

Text first: a PDF's own text layer (pypdfium2), then labelled-field regexes. What the regexes miss goes to the chat model
(vlm.chat, JSON schema, thinking off) with the sheet's text. A scan or photo (no text layer) goes to the vision model as
a picture, since no OCR is installed that also works on Windows. A field the model filled gets a lower confidence than
one read from a label; a field nobody found is absent from `confidence`.
"""

import base64
import io
import re
from datetime import date, datetime

import phonenumbers

FIELDS = ("name", "dob", "address", "city", "state", "claim_no", "client", "adjuster", "injury_date", "limits",
          "alleged_injury", "claim_type", "insured")  # the last three fill her report header (report.py: Alleged Injury...)
REGEX, PATTERN, MODEL = 0.9, 0.75, 0.6  # confidence: a labelled field, one read from a sentence, one the model supplied
MAX_TEXT = 8000  # characters of sheet sent to the model
MAX_PAGES = 3  # pages of a scan sent to the vision model
STATES = ("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR "
          "PA RI SC SD TN TX UT VT VA WA WV WI WY").split()
_END = r"[ \t]*[:#\-–][ \t]*|[ \t]{2,}|\t|[ \t]*\|[ \t]*"  # "Label: value", "Label   value" (a form), "Label | value"
LABELS = {  # field → the labels sheets use for it (first match wins, so the specific ones come first)
    "name": r"claimant(?:'s)?(?: name)?|injured (?:worker|employee|party)|employee name|"
            r"plaintiff|name of claimant|subject name|claimant/subject",
    # on a carrier's sheet "Insured" is usually the employer or policyholder, not the person: its own field
    "insured": r"named insured|insured(?: name)?|policyholder|employer(?: name)?",
    "alleged_injury": r"nature of injury|alleged injury|injury description|description of injury|type of injury|injury type|"
                      r"body parts?(?: injured)?|injur(?:y|ies)",
    "claim_type": r"type of claim|claim type|line of business|type of loss|loss type",
    "dob": r"d\.?o\.?b\.?|date of birth|birth ?date|born",
    "injury_date": r"date of (?:loss|injury|accident|incident)|d\.?o\.?l\.?|d\.?o\.?i\.?|loss date|injury date|accident date",
    "claim_no": r"claim(?: no\.?| number| #|#)?|clm(?: no\.?| #)?|reference(?: no\.?)?",
    "client": r"client|carrier|insurer|insurance (?:company|carrier)|requested by|referred by",
    "adjuster": r"adjust[eo]r|examiner|claims? (?:rep(?:resentative)?|professional|specialist|handler)|case manager",
    "address": r"(?:home |last known |residential |claimant )?address|residence|lives at",
    "limits": r"restrictions?|work (?:status|restrictions)|limitations?|special instructions|instructions|scope|limits",
}
RELATIONS = r"spouse|wife|husband|partner|girlfriend|boyfriend|son|daughter|mother|father|brother|sister|child|children|" \
            r"emergency contact|relative|roommate|co-?worker|employer|attorney|counsel"
DATE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%m-%d-%y", "%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%b. %d, %Y",
                "%d %B %Y", "%d %b %Y", "%B %d %Y", "%m.%d.%Y")
DATE = r"(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d\d-\d\d|[A-Z][a-z]{2,8}\.? \d{1,2},? \d{4}|\d{1,2} [A-Z][a-z]{2,8} \d{4})"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
CITY_STATE = re.compile(r"([A-Z][A-Za-z .'-]+?),?\s+(" + "|".join(STATES) + r")\.?(?:\s+(\d{5})(?:-\d{4})?)?\b")


def iso(text: str | None) -> str | None:
    """A date as YYYY-MM-DD, or None; two-digit years over the current year's are last century."""
    t = re.sub(r"\s+", " ", (text or "").strip().rstrip(".")).replace(" ,", ",")
    for f in DATE_FORMATS:
        try:
            d = datetime.strptime(t, f).date()
        except ValueError:
            continue
        if "%y" in f and d.year > date.today().year:
            d = d.replace(year=d.year - 100)
        return d.isoformat()
    return None


def _label(field: str, text: str) -> str | None:
    """The value after the field's label, up to the end of its line (or the next label on the same line)."""
    m = re.search(rf"(?im)^[ \t>*•|-]*(?:{LABELS[field]})\b\.?(?:{_END})(.+)$", text) or \
        re.search(rf"(?i)\b(?:{LABELS[field]})\b\.?(?:{_END})([^\n]+)", text)
    if not m:
        return None
    value = re.split(r"\s{3,}|\t|\s\|\s|(?<=\S)\s+(?=(?:" + "|".join(LABELS.values()) + r")\b\.?\s*[:#])", m[1].strip(), 1,
                     flags=re.I)[0].strip(" ;,|")
    return value or None


def parse(text: str) -> dict:
    """Fields from the sheet's text by its labels. {field: value, people, phones, emails, confidence}."""
    text = text.replace("\r\n", "\n").replace(" ", " ")
    out, conf = {}, {}
    for f in ("name", "claim_no", "client", "adjuster", "address", "limits", "insured", "alleged_injury", "claim_type"):
        if v := _label(f, text):
            out[f], conf[f] = v, REGEX
    if "name" not in out and "claimant" not in text.lower() and (v := _label("insured", text)):
        out["name"], conf["name"] = v, MODEL  # no claimant label at all: the insured is the person (a liability sheet)
    for f in ("dob", "injury_date"):
        m = re.search(rf"(?i)\b(?:{LABELS[f]})\b\.?(?:{_END})?\s*{DATE}", text)
        if m and (d := iso(m[1])):
            out[f], conf[f] = d, REGEX
    _sentences(text, out, conf)  # a referral in sentences: what the labels left empty
    if "name" in out:
        out["name"] = _person(out["name"])
    if "claim_no" in out:
        m = re.search(r"[A-Z0-9][A-Z0-9-]{3,}", out["claim_no"], re.I)
        if m and re.search(r"\d", m[0]):
            out["claim_no"] = m[0]
        else:
            del out["claim_no"], conf["claim_no"]
    # the address line, or the next line when the label sits alone; city and state from it or anywhere after it
    if "address" in out or (m := re.search(rf"(?im)^\s*(?:{LABELS['address']})\s*:?\s*$\n\s*(.+)\n\s*(.+)", text)):
        street = out.get("address") or f"{m[1].strip()}, {m[2].strip()}"
        if not CITY_STATE.search(street) and (m2 := re.search(re.escape(street) + r"\s*\n\s*(.+)", text)):
            street = f"{street}, {m2[1].strip()}"
        out["address"], conf["address"] = street, REGEX
        if cs := CITY_STATE.search(street):
            out["city"], out["state"] = cs[1].strip().split(",")[-1].strip(), cs[2]
            conf["city"] = conf["state"] = REGEX
    if "limits" in out:  # restrictions often run over several lines: take the paragraph
        m = re.search(rf"(?ims)^\s*(?:{LABELS['limits']})\b.*?[:\-]\s*(.+?)(?:\n\s*\n|\n[A-Z][\w ]{{2,30}}:|\Z)", text)
        if m and len(m[1]) > len(out["limits"]):
            out["limits"] = re.sub(r"\s+", " ", m[1]).strip()
    out["people"] = _people(text, out.get("name"))
    out["phones"] = list(dict.fromkeys(phonenumbers.format_number(p.number, phonenumbers.PhoneNumberFormat.E164)
                                       for p in phonenumbers.PhoneNumberMatcher(text.replace(out.get("claim_no") or "\0", " "), "US")))
    out["emails"] = list(dict.fromkeys(e.rstrip(".") for e in EMAIL.findall(text)))
    out["confidence"] = conf
    return out


NAME_RX = r"[A-Z][a-z'.-]*\.?(?: [A-Z][A-Za-z'.-]*\.?){1,3}"
EVENT = re.compile(r"(?i)\b(?:slipped|fell|tripped|injur\w*|hurt|accident|incident|collision|struck|lifting|date of loss)\b")


def _sentences(text: str, out: dict, conf: dict) -> None:
    """A referral written in sentences ("The claimant is Marcus T. Hale (DOB 11-03-1992), claim 2026-GL-55102. He slipped
    ... on September 14, 2026 and reports a right knee injury. He lives at 88 Birchwood Ln, Ocala, FL"): only fields the
    labels left empty, each from one plain pattern."""
    def put(f, v):
        if v and not out.get(f):
            out[f], conf[f] = v.strip(" ,."), PATTERN
    if m := re.search(rf"\b(?:claimant|subject|insured|injured (?:worker|employee))(?:'s name)? is\s+({NAME_RX})", text):
        put("name", m[1])
    if m := re.search(r"(?i)\bclaim(?: number| no\.?| #)?\s+([A-Z0-9]*\d[A-Z0-9]*(?:-[A-Z0-9]+)+|\d{5,})\b", text):
        put("claim_no", m[1])
    for sent in re.split(r"(?<=[.!?])\s+", text):
        if EVENT.search(sent) and not re.search(r"(?i)\b(?:dob|born|birth)\b", sent) and (m := re.search(DATE, sent)) and (d := iso(m[1])):
            put("injury_date", d)
            break
    if m := re.search(r"(?i)\b(?:report(?:s|ed)?|claim(?:s|ed)|sustain(?:s|ed)|allege[sd]?|suffer(?:s|ed))\s+(?:an?\s+|the\s+)?"
                      r"([\w ,'-]{2,50}?\binjur(?:y|ies))\b", text):
        put("alleged_injury", m[1])
    if not out.get("address") and (m := re.search(r"(?i)\b(?:lives|resides|residing|living) at\s+(\d[^\n]+?,\s*(?-i:" + "|".join(STATES) + r")\b(?:\s+\d{5})?)", text)):
        put("address", m[1])


SUFFIX = re.compile(r"^(?:jr|sr|ii|iii|iv)\.?$", re.I)


def _person(value: str) -> str:
    """'VELL, DORIAN J.' → 'Dorian J. Vell'; anything after the name (a DOB, an ID) dropped."""
    v = re.split(r"\s*[(\[]|\s+(?:d\.?o\.?b|dob|ssn|id|#)\b", value, 1, flags=re.I)[0].strip(" ,")
    if "," in v and len(v.split(",")) == 2:
        last, first = (p.strip() for p in v.split(","))
        v = f"{first} {last}"
    words = v.split()
    suffix = [w for w in words if SUFFIX.match(w)]  # 'O'NEIL, JAMES PATRICK JR' → '... O'Neil Jr': the suffix goes last
    words = [w for w in words if not SUFFIX.match(w)] + [w.capitalize() if w.lower() in ("jr", "sr", "jr.", "sr.") else w.upper()
                                                       for w in suffix]
    return " ".join(re.sub(r"[A-Za-z]+", lambda m: m[0].capitalize(), w) if w.isupper() and len(w) > 2 and not SUFFIX.match(w)
                    else w for w in words)  # VELL-ORTEGA → Vell-Ortega, O'NEIL → O'Neil


def _people(text: str, subject: str | None) -> list[dict]:
    out = []
    for m in re.finditer(rf"(?im)\b({RELATIONS})\b(?:'s)?(?: name)?\s*[:\-–]\s*([A-Z][A-Za-z.'-]+(?: [A-Z][A-Za-z.'-]+){{0,3}})", text):
        name = m[2].strip()
        if name.lower() != (subject or "").lower() and not re.match(r"(?i)none|n/?a|unknown", name):
            out.append({"name": name, "relation": m[1].lower()})
    for m in re.finditer(rf"\b({NAME_RX})\s*\(({RELATIONS})\)", text, re.I):  # "Linh Tran (sister)"
        out.append({"name": m[1].strip(), "relation": m[2].lower()})
    for m in re.finditer(rf"(?i)\b(?:his|her|their|the claimant's)\s+({RELATIONS}),?\s+((?-i:{NAME_RX}))", text):  # "his mother, Denise Hale"
        out.append({"name": m[2].strip(), "relation": m[1].lower()})
    out = [p for p in out if p["name"].lower() != (subject or "").lower() and not re.match(r"(?i)none|n/?a|unknown", p["name"])]
    return list({p["name"]: p for p in out}.values())


# --- reading a file ------------------------------------------------------------------------------------------

ALIAS = re.compile(r"(?im)(?:\ba\.?k\.?a\.?|\ba/k/a\b|\balso known as\b|\baliases\b|\balias\b|\bformerly known as\b|\bf/k/a\b|"
                   r"\bmaiden name\b|\bn[ée]e\b)(?:\s*\(s\))?\s*[:#-]?\s*(?P<v>[^\n)]+)")


def _initials(line: str, name: str | None) -> bool:
    """'Q R BRASKETT' or 'BRASKETT, Q R': initials and a surname, taken as another name only when the surname is the
    subject's own (one letter carries too little to tell a name from noise)."""
    m = re.fullmatch(r"((?:[A-Z]\.?\s+){1,3})([A-Z][A-Za-z'-]{1,})|([A-Z][A-Za-z'-]{1,}),\s*((?:[A-Z]\.?\s*){1,3})", line.strip())
    surname = (m[2] or m[3]).lower() if m else None
    return bool(surname and surname in {w.lower() for w in (name or "").split()[1:]})


def aliases_in(text: str, name: str | None = None) -> list[str]:
    """Every other name the text gives with AKA, a/k/a, also known as, alias, f/k/a, maiden name or née: 'AKA: DJ Vell;
    Dorian Velloso' → ['DJ Vell', 'Dorian Velloso']. A lone surname (a maiden name, née Delgado) takes the first name
    of `name`. Names only: each piece must be one to four capitalised words."""
    first = (name or "").split()[0] if (name or "").split() else ""
    out = []
    for m in ALIAS.finditer(text or ""):
        v = re.split(r"\s{2,}|\s+(?=[A-Z][a-z]+(?: [a-z]+){0,3}\s*:)|\s+(?:DOB|Address|Phone|Age)\b|(?<=[a-z]{2})\.\s", m["v"].strip(), 1)[0].strip(" .,;")
        parts = re.split(r"\s*(?:;|/|\band\b|\bor\b)\s*", v)
        pieces = []
        for part in parts:  # "VELL, DJ" is one name; "DJ Vell, Dorian Velloso" is two
            bits = [b.strip() for b in part.split(",") if b.strip()]
            pieces += bits if len(bits) > 1 and all(len(b.split()) >= 2 for b in bits) else [part]
        for piece in pieces:
            piece = piece.strip(" .,'\"")
            if not re.fullmatch(r"[A-Z][A-Za-z'.-]*(?:,?\s+[A-Z][A-Za-z'.-]*){0,3}", piece):
                continue
            who = _person(piece)
            if " " not in who and first:  # a maiden surname alone
                who = f"{first} {who}"
            if " " in who and who.lower() != (name or "").lower():
                out.append(who)
    return list(dict.fromkeys(out))


def _aka(r: dict, text: str) -> dict:
    """A read result with the document's other names for the subject added to its aliases and its name seeds. Not
    for a police report (its AKAs stay with each person) or a TLO (its names section is already read)."""
    if r.get("kind") not in ("police", "tlo"):
        r["aliases"] = list(dict.fromkeys((r.get("aliases") or []) + aliases_in(text, r.get("name"))))
    if r.get("aliases"):
        r["seeds"] = list(dict.fromkeys((r.get("seeds") or []) + [f"name:{a}" for a in r["aliases"]]))
    return r


def pdf_text(data: bytes, sep: str = "\n") -> tuple[str, list[bytes]]:
    """(the PDF's text layer, its first pages as PNGs when there's almost no text: a scan)."""
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(data)
    try:
        text = sep.join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
        pages = []
        if len(text.strip()) < 40:
            for i in range(min(len(pdf), MAX_PAGES)):
                buf = io.BytesIO()
                pdf[i].render(scale=2).to_pil().save(buf, "PNG")
                pages.append(buf.getvalue())
        return text, pages
    finally:
        pdf.close()


async def read(data: bytes | None = None, filename: str = "", text: str | None = None) -> dict:
    """The form's fields from a sheet: pasted `text`, or a file (PDF, or a picture of the sheet)."""
    notes, pictures = [], []
    if text is not None:
        source = "pasted text"
    elif data[:5] == b"%PDF-" or filename.lower().endswith(".pdf"):
        text, pictures = pdf_text(data)
        source = "PDF text" if not pictures else "PDF scan"
    else:
        text, pictures, source = "", [data], "picture"
    card = pictures[0] if pictures else None  # a licence photo's portrait comes from the picture itself
    if pictures and len(text.strip()) < 40 and (read := _ocr(pictures)):  # a scan or photo: read its words first, so the
        text, pictures, source = read, [], f"{source}, read by OCR"           # labels and the TLO parser work as on a PDF
        notes.append("The sheet was a scan: its words were read by OCR. Check every field.")
    text = strip_ssn(text)  # never read, stored or shown
    if is_license(text):
        return _aka(await _read_license(text, source, notes, card), text)
    if is_police(text):
        return _aka(await _read_police(text, source, notes), text)
    if is_tlo(text):
        return _aka(await _read_tlo(text, source, notes), text)
    out = parse(text) if text.strip() else {"people": [], "phones": [], "emails": [], "confidence": {}}
    missing = [f for f in FIELDS if not out.get(f)]
    if missing and (text.strip() or pictures):
        try:
            got = await _ask_model(text, pictures, missing if text.strip() else list(FIELDS))
        except Exception as e:  # the model is off or slow: the regex fields still come back
            got = {}
            notes.append(f"The model didn't answer ({type(e).__name__}); only labelled fields were read.")
        for f in FIELDS:
            v = got.get(f)
            if f in ("dob", "injury_date"):
                v = iso(v) or (v if re.fullmatch(r"\d{4}-\d\d-\d\d", str(v or "")) else None)
            if isinstance(v, str) and v.strip() and v.strip().lower() not in ("unknown", "none", "n/a", "null") and not out.get(f):
                out[f], out["confidence"][f] = v.strip(), MODEL
        for k in ("people", "phones", "emails"):
            extra = [x for x in got.get(k) or [] if x and x not in out[k]]
            out[k] = out[k] + (extra if k != "people" else [p for p in extra if isinstance(p, dict) and p.get("name")])
        if pictures:
            notes.append("No text layer: the sheet was read as a picture by the vision model; check every field.")
    return _aka({**{f: out.get(f) for f in FIELDS}, "kind": "sheet", "people": out["people"], "phones": out["phones"],
                 "emails": out["emails"], "confidence": out["confidence"], "source": source, "notes": notes}, text)


async def _read_tlo(text: str, source: str, notes: list | None = None) -> dict:
    """A TLO report: every address, phone, email, alias and relative (with the relative's own city). The model only
    when the relatives section is there but its layout wasn't recognised."""
    r, notes = parse_tlo(text), list(notes or [])
    rel_text = _sections(strip_ssn(text)).get("relatives", "")
    if not r["relatives"] and len(rel_text.strip()) > 40:
        try:
            from . import vlm
            answer, _ = await vlm.chat({"messages": [{"role": "user", "content": RELATIVES_PROMPT + rel_text[:MAX_TEXT]}],
                                        "format": RELATIVES_SCHEMA, "options": {"num_predict": 900, "temperature": 0},
                                        "stream": False, "model": vlm.MODEL, "think": False})
            r["relatives"] = [{"name": p.get("name"), "relation": (p.get("relation") or "relative").lower(), "age": p.get("age"),
                               "city": p.get("city") or None, "state": p.get("state") or None, "kind": "relative",
                               "phones": [], "emails": [], "addresses": []}
                              for p in (answer or {}).get("relatives", []) if p.get("name")]
            notes.append("Relatives were read by the model: check their cities.")
        except Exception as e:
            notes.append(f"The relatives section couldn't be read ({type(e).__name__}).")
    extra = tlo_extras(r)
    return {**{f: r.get(f) for f in FIELDS}, "kind": "tlo", "people": extra["people"], "phones": r["phones"],
            "emails": r["emails"], "aliases": r["aliases"], "addresses": r["addresses"], "relatives": r["relatives"],
            "employers": r["employers"], "vehicles": r["vehicles"], "seeds": extra["seeds"],
            "name_parts": r["name_parts"], "middle_names": r["middle_names"], "birthday": r["birthday"],
            "cities": r["cities"], "physical": r["physical"],
            "known_people": extra["known_people"], "confidence": r["confidence"], "source": f"{source} (TLO report)",
            "notes": notes}


RELATIVES_SCHEMA = {"type": "object", "properties": {"relatives": {"type": "array", "items": {"type": "object", "properties": {
    "name": {"type": "string"}, "relation": {"type": "string"}, "age": {"type": "integer"}, "city": {"type": "string"},
    "state": {"type": "string"}}, "required": ["name"]}}}, "required": ["relatives"]}
RELATIVES_PROMPT = ("This is the relatives section of a people-search report. List every person in it with their relation to "
                    "the subject if given, their age, and the city and state of their most recent address. Do not guess.\n\n")
SCHEMA = {"type": "object", "properties": {
    **{f: {"type": "string"} for f in FIELDS},
    "people": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "relation": {"type": "string"}},
                                          "required": ["name", "relation"]}},
    "phones": {"type": "array", "items": {"type": "string"}}, "emails": {"type": "array", "items": {"type": "string"}}},
    "required": list(FIELDS)}
PROMPT = ("This is an insurance investigator's assignment sheet. Fill in only these fields from it: {fields}. Dates as "
          "YYYY-MM-DD. name is the claimant (the person to investigate), client the insurer or company that sent it, "
          "limits the restrictions or instructions stated. Use \"\" for anything the sheet doesn't say. Do not guess.")


async def _ask_model(text: str, pictures: list[bytes], fields: list[str]) -> dict:
    """The chat model (text) or the vision model (pictures), answering in SCHEMA. {} when it gives nothing usable."""
    from . import vlm
    prompt = PROMPT.format(fields=", ".join(fields + ["people", "phones", "emails"]))
    if text.strip():
        answer, _ = await vlm.chat({"messages": [{"role": "user", "content": f"{prompt}\n\nSheet:\n{text[:MAX_TEXT]}"}],
                                    "format": SCHEMA, "options": {"num_predict": 600, "temperature": 0}, "stream": False,
                                    "model": vlm.MODEL, "think": False})
        return answer or {}
    pics = [base64.b64encode(_small(p)).decode() for p in pictures[:MAX_PAGES]]
    if vlm.CHAT_HOST:  # an OpenAI-style server (llama-swap): pictures as image_url parts
        content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}}
                                                       for b in pics]
        answer, _ = await vlm.chat({"messages": [{"role": "user", "content": content}], "format": SCHEMA,
                                    "options": {"num_predict": 600}})
        return answer or {}
    return await vlm._chat({"model": vlm.MODEL, "stream": False, "think": False, "format": SCHEMA,
                            "options": {"temperature": 0, "num_predict": 600, "num_ctx": vlm.CONTEXT},
                            "messages": [{"role": "user", "content": prompt, "images": pics}]}) or {}


def _ocr(pictures: list[bytes]) -> str:
    """The words on a scanned sheet or a photo of one (hunt/extract's OCR: RapidOCR on CPU, the same on the host PC and
    the Mac). '' when that reader isn't in this copy of Hunt or reads nothing; the vision model then reads the pictures."""
    try:
        from .extract.docs import ocr
    except ImportError:
        return ""
    try:
        text = "\n".join("\n".join(ocr(p)) for p in pictures[:MAX_PAGES])
    except Exception:  # noqa: BLE001  a picture OCR can't open: the vision model still gets it
        return ""
    return text if len(text.strip()) >= 40 else ""


def _small(data: bytes) -> bytes:
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    im.thumbnail((1600, 1600))
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=88)
    return buf.getvalue()


# --- a TLO people report (TLOxp comprehensive layout) --------------------------------------------------------
# the investigator starts every case from one . Section titles as TLOxp prints them; a report saved to PDF
# keeps them as lines of their own. Built against a made-up report in that layout (test_tlo.py): no real one is in the repo.

TLO_MARK = re.compile(r"(?i)\bTLO(?:xp)?\b|comprehensive report|possible relatives|names? associated with (?:the )?subject")
SECTIONS = {  # key → the headings TLOxp uses for it
    "names": r"names? associated with (?:the )?subject|other names|aliases|aka(?:'s|s)?|also known as|subject names?",
    "subject": r"subject(?: information| summary)?|report summary|person(?:al)? information",
    "addresses": r"address(?:es)?(?: summary| details| history)?|(?:possible )?addresses associated(?: with subject)?",
    "phones": r"phones?(?: numbers?)?(?: summary| associated(?: with subject)?)?|possible phones",
    "emails": r"e-?mails?(?: addresses)?(?: associated(?: with subject)?)?",
    "relatives": r"(?:possible )?relatives(?: summary)?|relatives and associates",
    "associates": r"(?:possible )?associates|other associates|neighbors",
    "employers": r"(?:possible |past )?employ(?:ers|ment)(?: history)?",
    "businesses": r"business(?:es)?(?: affiliations?| associated(?: with subject)?)?|corporate affiliations?|"
                  r"(?:possible )?business associations?",
    "physical": r"physical description|physical characteristics|driver'?s? licen[cs]e(?: information)?",
    "vehicles": r"vehicles?(?: registrations?)?|motor vehicles?",
    "other": r"licenses?|professional licenses?|criminal(?: records)?|bankruptc(?:y|ies)|liens|judgments|properties|"
             r"property|social security|ssn(?: summary)?|death records?|watercraft|aircraft|"
             r"utilities|voter|hunting|firearms?|corporate|ucc|evictions?|foreclosures?",
}
HEADING = re.compile(r"(?im)^[ \t]*(?:\d+\.?[ \t]+)?(" + "|".join(f"(?P<{k}>{v})" for k, v in SECTIONS.items()) + r")[ \t]*(?:\(\d+\))?[ \t]*:?[ \t]*$")
# The social security number is no use to Hunt: removed before anything reads the text, so it's never stored or shown
SSN = re.compile(r"(?im)^.*\b(?:ssn|social security)\b.*$|\b\d{3}[- ]\d{2}[- ](?:\d{4}|x{4})\b|\b\d{3}-\d{2}-x{4}\b", re.I)
STREET = re.compile(r"^\s*(?:\d+[A-Z]?\s+[\w .'#-]+?|P\.?O\.? Box \d+)\s*(?:,\s*(?:apt|unit|ste|#)\.?\s*[\w-]+)?\s*$|"
                    r"^\s*\d+[A-Z]?\s+[\w .'#-]+?(?:,|\s{2,})", re.I)
SPAN = re.compile(r"(\d{1,2}/(?:\d{1,2}/)?\d{2,4}|\d{4}-\d\d(?:-\d\d)?)\s*(?:-|–|to)\s*(\d{1,2}/(?:\d{1,2}/)?\d{2,4}|\d{4}-\d\d(?:-\d\d)?|present|current)", re.I)
AGE_RE = re.compile(r"(?i)\bage[: ]+(\d{1,3})\b|\((\d{1,3})\)")
REL_WORD = re.compile(r"(?i)\b(spouse|wife|husband|ex-?wife|ex-?husband|mother|father|son|daughter|brother|sister|"
                      r"grand(?:mother|father|son|daughter)|aunt|uncle|niece|nephew|cousin|in-?law|mother-in-law|"
                      r"father-in-law|sister-in-law|brother-in-law|step\w+|partner|parent|sibling|child|relative|associate|"
                      r"roommate|neighbor)\b")


def strip_ssn(text: str) -> str:
    return SSN.sub("", text)


SSN_INLINE = re.compile(r"(?i)\b(?:ssn|s\.s\.n\.|social security(?: number| no\.?| #)?)\s*[:#]?\s*(?:\d{3}[- ]?\d{2}[- ]?(?:\d{4}|x{4})|"
                        r"x{3}-x{2}-\d{4})?|\b\d{3}-\d{2}-(?:\d{4}|x{4})\b|\bx{3}-x{2}-\d{4}\b")


def strip_ssn_inline(text: str) -> str:
    """The number and its label only, so the rest of a sentence or paragraph stays."""
    return SSN_INLINE.sub("", text)


def is_tlo(text: str) -> bool:
    """A people-search report: TLO's own marks, or its sections (relatives, addresses, phones...) even when unbranded."""
    heads = {k for m in HEADING.finditer(text or "") for k, v in m.groupdict().items() if v}
    return len(TLO_MARK.findall(text or "")) >= 2 or bool(re.search(r"(?i)possible relatives", text or "")) or \
        ("relatives" in heads and len(heads & {"addresses", "phones", "emails", "names", "employers"}) >= 1)


def _sections(text: str) -> dict[str, str]:
    """Section key → its text (sections that repeat are joined). Text before the first heading counts as 'subject'."""
    out, key, start = {}, "subject", 0
    for m in HEADING.finditer(text):
        out[key] = out.get(key, "") + "\n" + text[start:m.start()]
        key, start = next(k for k, v in m.groupdict().items() if v), m.end()
    out[key] = out.get(key, "") + "\n" + text[start:]
    return out


def _addresses(block: str) -> list[dict]:
    """Every address in a block, newest-first as the report lists them: {address, city, state, zip, from, to}."""
    lines = [l.strip() for l in block.splitlines()]
    out = []
    for i, line in enumerate(lines):
        cs = CITY_STATE.search(line)
        if not cs or not cs[3]:  # a full address line ends in a ZIP
            continue
        street = re.sub(r"(?i)^\d+\s+of\s+\d+\s+", "", line[:cs.start()].strip(" ,"))  # "1 of 2  805 SW 9TH ST"
        if not re.match(r"^(?:\d|P\.?O\.?)", street, re.I) and i and re.match(r"^(?:\d|P\.?O\.?)", lines[i - 1], re.I):
            street = lines[i - 1].strip(" ,")  # "123 Main St" on its own line, then "Orlando, FL 32801"
        if not re.match(r"^(?:\d|P\.?O\.?)", street, re.I):
            continue
        near = " ".join(lines[i:i + 3])
        span = SPAN.search(near)
        county = re.search(r"(?i)\(([A-Z][A-Za-z .'-]+?)\s+county\)", line)
        city = cs[1].strip().title() if cs[1].isupper() else cs[1].strip()
        street = street.title() if street.isupper() else street
        out.append({"address": f"{street}, {city}, {cs[2]} {cs[3]}", "city": city, "state": cs[2],
                    "zip": cs[3], "from": span[1] if span else None, "to": span[2] if span else None,
                    "county": county[1].strip().title() if county else None})
    return list({a["address"].lower(): a for a in out}.values())


def _phones(block: str) -> list[str]:
    block = re.sub(r"\b\d{1,2}/(?:\d{1,2}/)?\d{2,4}\b", " ", SPAN.sub(" ", block))  # "02/2016 - 04/2021" isn't a phone
    return list(dict.fromkeys(phonenumbers.format_number(p.number, phonenumbers.PhoneNumberFormat.E164)
                              for p in phonenumbers.PhoneNumberMatcher(block, "US")))


def _emails(block: str) -> list[str]:
    return list(dict.fromkeys(e.lower().rstrip(".") for e in EMAIL.findall(block)))


NAME_LINE = re.compile(r"^\s*(?:\d+[.)]\s*)?(?:name:\s*)?([A-Z][A-Za-z'.-]+(?:,)?(?:\s+(?!(?i:age|dob|born)\b)[A-Z][A-Za-z'.-]*){1,4})"
                       r"(?:\s*(?:[-–,(]|(?i:age|dob|born)\b).*)?\s*$")


ONE_LINE = re.compile(r"^\s*(?:\d+[.)]\s*)?(?P<name>[A-Z][A-Za-z'.-]+,?(?:\s+[A-Z][A-Za-z'.-]*){1,4}?)\s*"
                      r"(?:\((?P<rel>[A-Za-z -]+)\))?\s*(?:[-–]\s*|\s)\s*(?:age:?\s*)?(?P<age>\d{1,3})\b\s*(?:[-–]\s*|\s)\s*"
                      r"(?P<city>[A-Z][A-Za-z .'-]+?),\s*(?P<st>[A-Z]{2})\b", re.I)


def _people_block(block: str, kind: str) -> list[dict]:
    """Relatives or associates: each starts at a name line; its relation, age, phones, emails and newest city follow.
    A person on one line (name, relation, age, city) is read whole."""
    entries, cur, whole = [], None, []
    for line in block.splitlines():
        s = line.strip()
        if not s:
            continue
        if (m := ONE_LINE.match(s)) and not re.match(r"^\d+\s+\d", s):
            rel = REL_WORD.search(m["rel"] or "")
            city = m["city"].strip()
            whole.append({"name": _person(m["name"].strip(" ,")), "relation": rel[1].lower() if rel else kind, "age": int(m["age"]),
                          "city": city.title() if city.isupper() else city, "state": m["st"].upper(), "kind": kind,
                          "phones": _phones(s), "emails": _emails(s), "addresses": []})
            cur = None
            continue
        m = NAME_LINE.match(s)
        starts = m and not CITY_STATE.search(s) and not re.match(r"^(?:\d+\s+\w)", s) and not EMAIL.search(s) \
            and not re.match(r"(?i)^(?:age|dob|relationship|relation|phones?|emails?|address(?:es)?|deceased|born)\b", s) \
            and not list(phonenumbers.PhoneNumberMatcher(s, "US"))
        if starts:
            cur = {"lines": [s]}
            entries.append(cur)
        elif cur:
            cur["lines"].append(s)
    out = []
    for e in entries:
        text = "\n".join(e["lines"])
        head = e["lines"][0]
        name = _person(NAME_LINE.match(head)[1].strip(" ,"))
        rel = REL_WORD.search(re.sub(r"(?i)\b(?:possible )?(?:relatives?|associates?)\b", "", text) if kind == "relative" else text)
        age = AGE_RE.search(text)
        addrs = _addresses(text)
        city = addrs[0] if addrs else None
        if not city and (cs := CITY_STATE.search(text)):
            city = {"city": cs[1].strip(), "state": cs[2]}
        out.append({"name": name, "relation": rel[1].lower() if rel else kind, "age": int(age[1] or age[2]) if age else None,
                    "city": city["city"] if city else None, "state": city["state"] if city else None, "kind": kind,
                    "phones": _phones(text), "emails": _emails(text), "addresses": [a["address"] for a in addrs]})
    return [p for p in whole + out if len(p["name"].split()) >= 2]


# --- TLOxp "Comprehensive Report": headings "Possible Employers (5 Found)", one block per person after the subject's ---
XP_HEAD = re.compile(r"(?m)^[ \t]*([A-Z][A-Za-z' ]+?(?: - (?:Summary|Details))?) \((\d+|None) Found\)[ \t]*$")
XP_NOISE = re.compile(r"(?m)^[ \t]*(?:Page \d+ of \d+\b.*|FOR INSURANCE PURPOSES ONLY\b.*)$")
XP_ADDR = re.compile(r"^(?P<street>.+?),\s*(?P<city>[^,]+?),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})(?:-\d{4})?"
                     r"(?:\s*\((?P<county>[^)]*?)\s+COUNTY\))?(?:\s*\(\s*(?P<from>[\d/]+)(?:\s+to\s+(?P<to>[\d/]+))?\))?\s*$", re.I)
XP_PHONE = re.compile(r"^\(?(\d{3})\)?[ .-]?(\d{3})-(\d{4})\b(?:\s*\([A-Z]{2}\))?(?:\s*\((Mobile|LandLine|VoIP|Pager|Wireless|Unknown)\))?"
                      r"(?:\s*\((\d+)%\))?", re.I)
XP_PERSON = re.compile(r"(?m)^.*Person Record\b.*$")
XP_SUMMARY = re.compile(r"^(>*)\s*(.+?)\s+(\d{4})\s+Age:\s*(\d+)(?:\s+Died at\s*\((\d+)\))?", re.I)
DEGREE = {1: "relative", 2: "relative (second degree)", 3: "relative (third degree)"}


def _xp_address(line: str) -> dict | None:
    m = XP_ADDR.match(line.strip())
    if not m or not re.match(r"^(?:\d|P\.?O\.?)", m["street"], re.I):
        return None
    t = lambda v: v.strip().title() if v and v.isupper() else (v.strip() if v else None)
    return {"address": f"{t(m['street'])}, {t(m['city'])}, {m['state'].upper()} {m['zip']}", "city": t(m["city"]),
            "state": m["state"].upper(), "zip": m["zip"], "county": t(m["county"]), "from": m["from"], "to": m["to"]}


def _xp_phone(line: str) -> dict | None:
    m = XP_PHONE.match(line.strip())
    return {"phone": f"+1{m[1]}{m[2]}{m[3]}", "type": (m[4] or "").lower() or None,
            "confidence": int(m[5]) if m[5] else None} if m else None


def _xp_between(block: str, start: str, stops: str) -> list[str]:
    """The lines after the label `start` up to the next label matching `stops`."""
    m = re.search(rf"(?im)^[ \t]*{start}[ \t]*:?[ \t]*$", block)
    if not m:
        return []
    out = []
    for line in block[m.end():].splitlines():
        if re.match(rf"(?i)^[ \t]*(?:{stops})", line):
            break
        if line.strip():
            out.append(line.strip())
    return out


def _xp_sections(text: str) -> tuple[str, dict[str, str]]:
    """(the subject block, heading → its text). Repeated page headers and footers are removed first."""
    text = XP_NOISE.sub("", text)
    heads = list(XP_HEAD.finditer(text))
    sec = {m[1].strip(): text[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)] for i, m in enumerate(heads)}
    subject = text[:heads[0].start()] if heads else text
    if (i := subject.rfind("Subject Information")) >= 0:
        subject = subject[i:]
    return subject, sec


def _xp_people(summary: str, details: str, kind: str) -> list[dict]:
    """Each person in a Summary list (its > depth, birth year and age) paired, in order, with its Details record: their
    other names, phones, emails and addresses, newest first (so 'city' is where they live now)."""
    rows = [m for line in summary.splitlines() if (m := XP_SUMMARY.match(line.strip()))]
    records = XP_PERSON.split(details)[1:]
    out = []
    for i, m in enumerate(rows):
        rec = records[i] if i < len(records) else ""
        names = [n.lstrip("> ").strip() for n in _xp_between(rec, "Names", r"SSN|\w+ or ITIN|Dates? of Birth|Other Phones|Email|Addresses")
                 if re.fullmatch(r">?\s*[A-Z][A-Za-z'.-]*(?:[ ,]+[A-Z][A-Za-z'.-]*)+", n.strip()) and not re.search(r"(?i)\bissued\b", n)]
        phones = [p["phone"] for line in _xp_between(rec, "Other Phones", r"Email|Addresses|Names|Dates? of") if (p := _xp_phone(line))]
        emails = [e.lower() for line in _xp_between(rec, r"Email Address(?:es)?", r"Addresses|Other Phones|Names") for e in EMAIL.findall(line)]
        addrs = [a for line in _xp_between(rec, "Addresses", r"Names:") if (a := _xp_address(line))]
        name = _person(m[2].strip())
        out.append({"name": name, "relation": DEGREE.get(len(m[1]) or 1, "relative") if kind == "relative" else kind, "degree": len(m[1]) or None,
                    "age": int(m[4]), "born": int(m[3]), "deceased": bool(m[5]), "kind": kind,
                    "city": addrs[0]["city"] if addrs else None, "state": addrs[0]["state"] if addrs else None,
                    "aliases": [a for a in dict.fromkeys(_person(n) for n in names if n) if a.lower() != name.lower()],
                    "phones": list(dict.fromkeys(phones)), "emails": list(dict.fromkeys(emails)),
                    "addresses": [a["address"] for a in addrs]})
    return out


def _xp_records(block: str) -> list[dict]:
    """Possible criminal records, one per 'Criminal data' notice: where it came from, then each event (arrest, offense,
    court) with every labelled field it lists (case number, classification, offense code, court, disposition, fines,
    costs...), as listed. Nothing is concluded from them."""
    out = []
    label = re.compile(r"(?m)^[ \t]*([A-Za-z][A-Za-z ']{1,30}?)\s*:\s*(.+?)\s*$")
    key = lambda k: re.sub(r"\W+", "_", k.strip().lower())
    for p in re.split(r"(?im)^.*criminal data.*$", block)[1:]:
        get = lambda lab: (m[1].strip() if (m := re.search(rf"(?im)^[ \t]*{lab}\s*:\s*(.+)$", p)) else None)
        county = re.search(r"\(([^)]*?)\s+COUNTY\)", p)
        heads = list(re.finditer(r"(?im)^[ \t]*(\w[\w ]*?) Details\s*-\s*([\d/]+)(?:\s*-\s*(.+?))?\s*$", p))
        events = []
        for i, m in enumerate(heads):
            chunk = p[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(p)]
            fields = {key(k): v for k, v in label.findall(chunk) if key(k) not in ("source_state", "source_name")}
            events.append({"kind": m[1].strip(), "date": m[2], "type": (m[3] or "").strip() or None, **fields})
        out.append({"source": get("Source Name"), "state": get("Source State"), "county": county[1].title() if county else None,
                    "events": events, "charges": [v for e in events for k, v in e.items() if k in ("charges", "offensecode", "offense_code")]})
    return [r for r in out if r["source"] or r["events"]]


def parse_tlo_xp(text: str) -> dict:
    """A TLOxp Comprehensive Report, section by section: the subject's names, phones (type and confidence), emails and
    address history; employers; possible criminal records; driver's licences; voter registrations; relatives with their
    degree, associates (likely and possible) and neighbours, each with their own city. The SSN is dropped before reading.
    'found' keeps the report's own count per section, so a missed entry shows."""
    text = strip_ssn(text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " "))
    subject, sec = _xp_sections(text)
    find = lambda *keys: next((v for k, v in sec.items() if all(x.lower() in k.lower() for x in keys)), "")
    out = {"confidence": {}, "layout": "TLOxp"}
    if m := re.search(r"(?im)^[ \t]*Name:\s*([^(\n]+)", subject):
        out["name"], out["confidence"]["name"] = _person(m[1].strip()), REGEX
    if m := re.search(rf"(?i)\b(?:date of birth|dob)\b\s*:?\s*{DATE}", subject):
        out["dob"], out["confidence"]["dob"] = iso(m[1]), REGEX
    aliases = [_person(n) for line in _xp_between(subject, "Other Names Associated with Subject", r"Other \w+ Associated|Possible Phones|Email")
               if (re.match(r"^[A-Z][A-Za-z'.-]", line) or _initials(line.split("(")[0], out.get("name")))
               and (n := line.split("(")[0].strip())]
    out["aliases"] = [a for a in dict.fromkeys(aliases) if a.lower() != (out.get("name") or "").lower()]
    seen = {}
    for line in subject.splitlines():
        if (p := _xp_phone(line)) and p["confidence"] is not None:
            seen.setdefault(p["phone"], p)
    out["phone_details"] = sorted(seen.values(), key=lambda p: (p["type"] != "mobile", -(p["confidence"] or 0)))  # her "highest-confidence mobile"
    out["phones"] = [p["phone"] for p in out["phone_details"]]
    out["emails"] = list(dict.fromkeys(e.lower() for line in subject.splitlines() if re.search(r"\(\d+%\)", line)
                                       for e in EMAIL.findall(line)))
    out["addresses"] = [a for line in find("Address Summary").splitlines() if (a := _xp_address(line))]
    if out["addresses"]:
        a = out["addresses"][0]
        out.update(address=a["address"], city=a["city"], state=a["state"])
        out["confidence"].update(address=REGEX, city=REGEX, state=REGEX)
    emp = []
    for line in find("Employers").splitlines():
        if m := re.match(r"(?i)^[ \t]*Business Name:\s*(.+?)\s*\(([\d/]+)(?:\s+to\s+([\d/]+))?\)", line):
            emp.append({"name": m[1].strip(), "city": None, "state": None, "from": m[2], "to": m[3], "title": None,
                        "kind": "business" if "business record" in line.lower() else "employer", "phone": None, "address": None})
        elif emp and (m := re.match(r"(?i)^[ \t]*Phone:\s*(.+)", line)) and (ph := _xp_phone(m[1])):
            emp[-1]["phone"] = emp[-1]["phone"] or ph["phone"]
        elif emp and (m := re.match(r"(?i)^[ \t]*Address:\s*(.+)", line)) and (ad := _xp_address(m[1])) and not emp[-1]["address"]:
            emp[-1].update(address=ad["address"], city=ad["city"], state=ad["state"])
    out["employers"] = emp
    out["criminal"] = _xp_records(find("Criminal"))
    lic = []
    for part in re.split(r"(?im)^(?=.*\w+#:)", find("License"))[1:]:
        get = lambda lab: (m[1].strip() if (m := re.search(rf"(?im)^[ \t]*{lab}\s*:\s*(\S+)", part)) else None)
        lic.append({"state": (get("DL State") or "").upper() or None, "number": get(r"\w+#"), "reported": get("Reported Date"),
                    "type": get("ID Type")})
    out["licenses"] = lic
    voter = []
    for part in re.split(r"(?im)^[ \t]*Name:", find("Voter"))[1:]:
        get = lambda lab: (m[1].strip() if (m := re.search(rf"(?im)^[ \t]*{lab}\s*:\s*(.+)$", part)) else None)
        ad = _xp_address(get("Address") or "")
        voter.append({"address": ad["address"] if ad else None, "registered": get("Date of Registration"), "party": get("Party")})
    out["voter"] = voter
    out["relatives"] = _xp_people(find("Relatives", "Summary"), find("Relatives", "Details"), "relative") + \
        _xp_people(find("Likely Associates", "Summary"), find("Likely Associates", "Details"), "likely associate") + \
        _xp_people(find("Possible Associates", "Summary"), find("Possible Associates", "Details"), "associate")
    out["neighbors"] = []  # each neighbour: an address line, then its phone line "(555) 555-0100 (FL)- LAST, FIRST"
    nb = [x.strip() for x in find("Neighbor").split("\nIndex")[0].splitlines() if x.strip()]
    for i, line in enumerate(nb[:-1]):
        if (ad := _xp_address(line)) and (ph := _xp_phone(nb[i + 1])):
            who = re.search(r"\)\s*-\s*(.+)$", nb[i + 1])
            out["neighbors"].append({"name": _person(who[1].strip()) if who else None, "address": ad["address"], "phone": ph["phone"]})
    out["vehicles"] = _vehicles(find("Vehicle"))
    out["physical"] = _physical(subject + "\n" + find("License"))
    out["name_parts"] = name_parts(out.get("name"), out["aliases"])
    out["middle_names"] = list(dict.fromkeys(
        m for m in [out["name_parts"]["middle"]] + [name_parts(a)["middle"] for a in out["aliases"]] if m))
    out["birthday"] = out.get("dob", "")[5:] if out.get("dob") else None
    out["cities"] = list({(a["city"], a["state"]): {"city": a["city"], "state": a["state"]} for a in out["addresses"]}.values())
    out["found"] = {m[1].strip(): (0 if m[2] == "None" else int(m[2])) for m in XP_HEAD.finditer(XP_NOISE.sub("", text))}
    return out


def parse_tlo(text: str) -> dict:
    """Everything a TLO report gives that Hunt can start from: aliases, every address, phone and email of the subject,
    relatives and associates each with their own city, employers, vehicles. The SSN is dropped before reading."""
    if len(XP_HEAD.findall((text or "").replace("\r\n", "\n").replace("\r", "\n"))) >= 3:  # TLOxp's own layout
        return parse_tlo_xp(text)
    text = strip_ssn(text.replace("\r\n", "\n").replace(" ", " "))
    sec = _sections(text)
    subject = sec.get("subject", "")
    m = re.search(r"(?im)^\s*(?:subject |full )?name\s*:\s*(.+)$", subject)
    name = (m[1].strip() if m else None) or _label("name", subject) or next((l.strip() for l in subject.splitlines()
                                             if NAME_LINE.match(l.strip()) and not TLO_MARK.search(l)
                                             and not re.search(r"(?i)report|date|page|reference|search", l)), None)
    out = {"name": _person(name) if name else None, "confidence": {}}
    if out["name"]:
        out["confidence"]["name"] = REGEX
    if m := re.search(rf"(?i)\b(?:{LABELS['dob']})\b\.?(?:{_END})?\s*{DATE}", text):
        out["dob"], out["confidence"]["dob"] = iso(m[1]), REGEX
    aliases = [_person(l.strip(" -•*")) for l in sec.get("names", "").splitlines()
               if l.strip() and (NAME_LINE.match(l.strip(" -•*")) or _initials(l.strip(" -•*"), out["name"]))
               and not re.search(r"(?i)\bdob\b|\d{2}/", l)]
    out["aliases"] = [a for a in dict.fromkeys(aliases) if a and a.lower() != (out["name"] or "").lower()]
    subject_part = "\n".join(sec.get(k, "") for k in ("subject", "names", "addresses", "phones", "emails"))
    out["addresses"] = _addresses(sec.get("addresses", "") or subject)
    if out["addresses"]:
        a = out["addresses"][0]
        out.update(address=a["address"], city=a["city"], state=a["state"])
        out["confidence"].update(address=REGEX, city=REGEX, state=REGEX)
    out["phones"], out["emails"] = _phones(subject_part), _emails(subject_part)
    out["relatives"] = _people_block(sec.get("relatives", ""), "relative") + _people_block(sec.get("associates", ""), "associate")
    out["employers"] = _employers(sec.get("employers", ""), "employer") + _employers(sec.get("businesses", ""), "business")
    out["vehicles"] = _vehicles(sec.get("vehicles", ""))
    out["physical"] = _physical(text)
    out["name_parts"] = name_parts(out["name"], [l.strip(" -•*") for l in sec.get("names", "").splitlines() if l.strip()])
    out["middle_names"] = list(dict.fromkeys(
        m for m in [out["name_parts"]["middle"]] + [name_parts(a)["middle"] for a in out["aliases"]] if m))
    out["birthday"] = out.get("dob", "")[5:] if out.get("dob") else None  # MM-DD: what she matches birthday posts against
    out["cities"] = list({(a["city"], a["state"]): {"city": a["city"], "state": a["state"]} for a in out["addresses"]}.values())
    return out


def name_parts(full: str | None, forms: list[str] = ()) -> dict:
    """{full, first, middle, last, second_surname}. A 'LAST [LAST2], FIRST MIDDLE' form of the same person (TLO lists one)
    settles which words are surnames; otherwise: first, last word last, the rest middle (four words: the fourth is a
    second surname, as in Hispanic names)."""
    words = (full or "").split()
    out = {"full": full, "first": words[0] if words else None, "middle": None, "last": None, "second_surname": None}
    if len(words) < 2:
        return out
    for f in forms:
        if "," not in f:
            continue
        sur, given = (_person(x.strip()).split() for x in f.split(",", 1))
        if given and given[0].lower() == words[0].lower() and sur and sur[0].lower() in (w.lower() for w in words):
            out["last"] = sur[0]
            out["second_surname"] = sur[1] if len(sur) > 1 else None
            mid = [w for w in words[1:] if w.lower() not in (x.lower() for x in sur)]
            out["middle"] = " ".join(mid) or (" ".join(given[1:]) or None)
            return out
    if len(words) >= 4:
        out.update(middle=" ".join(words[1:-2]), last=words[-2], second_surname=words[-1])
    else:
        out.update(middle=" ".join(words[1:-1]) or None, last=words[-1])
    return out


def _employers(block: str, kind: str) -> list[dict]:
    """[{name, city, state, from, to, kind}]: each entry starts at a line that isn't an address, a date or a label."""
    out = []
    for line in block.splitlines():
        s_ = line.strip(" -•*\t")
        if not s_:
            continue
        cs, span = CITY_STATE.search(s_), SPAN.search(s_)
        label = re.match(r"(?i)^(?:dates?|phone|address|title|position|role|status)\b\s*:?\s*(.*)", s_)
        if out and (cs or span or label or re.match(r"^\d", s_)):
            e = out[-1]
            if cs and not e["city"]:
                e["city"], e["state"] = (cs[1].strip().title() if cs[1].isupper() else cs[1].strip()), cs[2]
            if span and not e["from"]:
                e["from"], e["to"] = span[1], span[2]
            if label and re.match(r"(?i)title|position|role", s_):
                e["title"] = label[1] or None
            continue
        if not (cs or span or label):
            out.append({"name": s_, "city": None, "state": None, "from": None, "to": None, "title": None, "kind": kind})
    return out


COLOURS = r"white|black|silver|gr[ae]y|red|blue|green|gold|tan|beige|brown|maroon|orange|yellow|purple|burgundy|charcoal"


def _vehicles(block: str) -> list[dict]:
    """[{year, make, model, colour, plate_state, plate}] from one-line entries ('2019 FORD TRANSIT 250 - WHITE - AZ PLATE
    X') or labelled ones (Year: / Make: / Model: / Color: / Plate: / State:)."""
    out, cur = [], None
    for line in block.splitlines():
        s_ = line.strip(" -•*\t")
        if not s_:
            continue
        if m := re.match(r"^((?:19|20)\d\d)\s+([A-Za-z-]+)\s+(.+?)(?:\s+-\s+(.*))?$", s_):
            rest = m[4] or ""
            colour = re.search(rf"(?i)\b({COLOURS})\b", rest)
            plate = re.search(rf"(?i)\b({'|'.join(STATES)})\b\s*(?:plate|tag|lic(?:ense)?)?\s*(?:#|no\.?|:)?\s*([A-Z0-9]{{2,8}})?\b", rest)
            cur = {"year": int(m[1]), "make": m[2].title(), "model": m[3].strip().title(), "colour": colour[1].lower() if colour else None,
                   "plate_state": plate[1].upper() if plate else None, "plate": plate[2] if plate and plate[2] and plate[2].upper() != "PLATE" else None}
            out.append(cur)
            continue
        if lab := re.findall(r"(?i)\b(year|make|model|colou?r|plate(?: number)?|tag|state|vin)\s*:\s*([^:]+?)(?=\s+\w+\s*:|$)", s_):
            if cur is None or any(k.lower() == "year" for k, _ in lab):
                cur = {"year": None, "make": None, "model": None, "colour": None, "plate_state": None, "plate": None}
                out.append(cur)
            for k, v in lab:
                k, v = k.lower(), v.strip()
                key = {"color": "colour", "plate number": "plate", "tag": "plate", "state": "plate_state"}.get(k, k)
                if key in cur:
                    cur[key] = int(v) if key == "year" and v.isdigit() else v.lower() if key == "colour" else \
                        v.upper() if key in ("plate", "plate_state") else v.title()
    return out


def _physical(text: str) -> dict:
    """{race, sex, height, weight, eyes, hair} where the report gives them (license data); missing ones are None."""
    text = text.replace("\u2019", "'").replace("\u201d", '"')  # a PDF's text layer curls 5'11"
    get = lambda lab: (m[1].strip(" ,;") if (m := re.search(rf"(?im)\b(?:{lab})\s*:\s*([^\n:]+?)(?=\s{{2,}}|\s+\w+\s*:|$)", text)) else None)
    return {"race": get("race|ethnicity"), "sex": get("sex|gender"), "height": get("height|hgt"), "weight": get("weight|wgt"),
            "eyes": get("eyes?|eye colou?r"), "hair": get("hair|hair colou?r")}


def tlo_extras(r: dict) -> dict:
    """What the case is started with: seeds for POST /api/cases ('kind:value'), 'People they know' text in the circle's
    'Name (relation, age, City ST)' form, and people as the form lists them."""
    seeds = [f"email:{e}" for e in r.get("emails", [])] + [f"phone:{p}" for p in r.get("phones", [])] + \
        [f"name:{a}" for a in r.get("aliases", [])] + [f"address:{a['address']}" for a in r.get("addresses", [])] + \
        [f"employer:{e['name']}" for e in r.get("employers", [])[:3]]
    known = "\n".join(f"{p['name']} ({', '.join(str(x) for x in (p.get('relation'), p.get('age'), ' '.join(filter(None, (p.get('city'), p.get('state'))))) if x)})"
                      for p in r.get("relatives", []))
    return {"seeds": list(dict.fromkeys(seeds)), "known_people": known,
            "people": [{"name": p["name"], "relation": p["relation"], "age": p["age"], "city": p["city"], "state": p["state"]}
                       for p in r.get("relatives", [])]}


# --- the subject file: what the TLO report said, kept on the case ---------------------------------------------
# Read by search (names, cities, employers), footage (vehicles) and the circle (relatives). Field names are fixed:
SUBJECT_FILE = ("name_parts", "middle_names", "aliases", "dob", "birthday", "addresses", "cities", "employers", "vehicles",
                "physical", "relatives", "phones", "emails", "phone_details", "criminal", "licenses", "voter", "neighbors",
                "involved", "incident")  # the last two: a police or crash report's people (with roles) and when and where


HEADER = ("alleged_injury", "claim_type", "insured")


def save_subject_file(case, r: dict) -> dict:
    """Store what intake read (a TLO report, or a sheet) on the case, meta 'subject_file'. No SSN can be in it: read()
    strips it first, and this keeps only SUBJECT_FILE fields. Audited."""
    import json
    from .seed import now
    r = dict(r)
    if r.get("kind") == "police":  # a crash report's vehicles: only the claimant's go to the footage scan's look-for
        r["vehicles"] = _theirs(case, r.get("vehicles") or [])
        r["aliases"] = [a for p in r.get("involved") or [] if _is_subject(case, p.get("name")) for a in p.get("aliases") or []]
    new = {k: r.get(k) for k in SUBJECT_FILE if r.get(k) not in (None, [], {})}
    keep = subject_file(case)  # a second document adds to the first (a licence after the TLO), it never wipes it
    keep.pop("saved", None)
    for k, v in new.items():
        keep[k] = keep[k] + [x for x in v if x not in keep[k]] if isinstance(v, list) and isinstance(keep.get(k), list) else \
            {**keep[k], **{a: b for a, b in v.items() if b}} if isinstance(v, dict) and isinstance(keep.get(k), dict) else v
    keep.update(source=r.get("source") if not keep.get("source") or keep.get("source") == r.get("source") else
                f"{keep['source']}; {r.get('source')}", saved=now())
    case.db.execute("insert or replace into meta values ('subject_file', ?)", (json.dumps(keep, ensure_ascii=False),))
    if keep.get("aliases"):  # every other name on record is a name the search looks for
        from .seed import Seed
        have = {s_.value.lower() for s_ in case.seeds() if s_.kind == "name"}
        if add := [Seed("name", a) for a in keep["aliases"] if a.lower() not in have]:
            case.add_seeds(add)
    for k in HEADER:  # her report header's Alleged Injury, Type of Claim and Insured (report.py reads these meta keys)
        if isinstance(r.get(k), str) and r[k].strip() and not case.meta(k):
            case.db.execute("insert or replace into meta values (?, ?)", (k, r[k].strip()[:300]))
    typed = (case.meta("known_people") or "").strip() or json.loads(case.meta("people") or "[]")  # what the form already sent
    if keep.get("relatives") and not typed:  # a TLO dropped on a case later: its relatives become "People they know"
        case.db.execute("insert or replace into meta values ('known_people', ?)", (tlo_extras({"relatives": keep["relatives"]})["known_people"],))
    if r.get("portrait"):  # the licence's photo: a reference photo for face matching (face.py), from her own file
        _reference(case, r["portrait"])
    case.audit("subject file", {"source": r.get("source"), "fields": sorted(k for k in new if k in SUBJECT_FILE)})
    try:  # the ids session re-checks the possible ID against her documents (lock-in reads meta subject_file)
        from .recordsmap import lockin
        (getattr(lockin, "refresh", None) or lockin.lock_in)(case)
    except Exception:  # noqa: BLE001  the records map not here or nothing to check: the file is saved either way
        pass
    return keep


def _is_subject(case, name: str | None) -> bool:
    """A name on a police report is the case's subject: two or more words of the case's name."""
    mine = next((s.value for s in case.seeds() if s.kind == "name"), "") or case.details().get("label") or ""
    words = {w for w in re.findall(r"[a-z']+", mine.lower()) if len(w) > 1}
    return len(words & set(re.findall(r"[a-z']+", (name or "").lower()))) >= 2


def _theirs(case, vehicles: list[dict]) -> list[dict]:
    """The vehicles a crash report puts with the claimant (driver or owner named as the case's subject)."""
    name = next((s.value for s in case.seeds() if s.kind == "name"), "") or case.details().get("label") or ""
    words = {w for w in re.findall(r"[a-z']+", name.lower()) if len(w) > 1}
    return [{k: v[k] for k in ("year", "make", "model", "colour", "plate", "plate_state") if v.get(k)} for v in vehicles
            if v.get("driver") and len(words & set(re.findall(r"[a-z']+", v["driver"].lower()))) >= 2]


def _reference(case, b64: str) -> None:
    import tempfile
    from pathlib import Path
    try:
        from . import face
        data = base64.b64decode(b64.split(",", 1)[-1], validate=True)
    except Exception:  # noqa: BLE001  no face module, or not base64: the rest of the file is still saved
        return
    with tempfile.TemporaryDirectory(dir=case.dir) as tmp:
        path = Path(tmp) / "licence-photo.jpg"
        path.write_bytes(data)
        face.add_reference(case, path)


def strip_fields(r: dict) -> dict:
    """An intake result sent back by the browser, with any SSN-looking text removed from every string in it."""
    clean = lambda v: SSN.sub("", v).strip() if isinstance(v, str) else [clean(x) for x in v] if isinstance(v, list) else \
        {k: clean(x) for k, x in v.items() if "ssn" not in str(k).lower()} if isinstance(v, dict) else v
    return clean(r) if isinstance(r, dict) else {}


def subject_file(case) -> dict:
    """The case's subject file (save_subject_file), {} when there is none."""
    import json
    try:
        return json.loads(case.meta("subject_file") or "{}")
    except ValueError:
        return {}


# --- a driver licence or state ID from her case file -----
# Read from the photo or scan she drops, never looked up anywhere. US cards print AAMVA's numbered fields (1 family name,
# 2 given names, 3 DOB, 4a issued, 4b expires, 4d number, 8 address, 15 sex, 16 height, 17 weight, 18 eyes, 19 hair);
# some states print letters instead (LN, FN, DL, EXP). Built against made-up cards (test_intake_cards.py).

STATE_NAMES = {"ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA", "COLORADO": "CO",
               "CONNECTICUT": "CT", "DELAWARE": "DE", "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID",
               "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME",
               "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS", "MISSOURI": "MO",
               "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV", "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM",
               "NEW YORK": "NY", "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR",
               "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN",
               "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA", "WEST VIRGINIA": "WV",
               "WISCONSIN": "WI", "WYOMING": "WY"}
CARD_MARK = re.compile(r"(?i)\b(?:driver'?s?\s+licen[cs]e|identification\s+card|id\s+card|real\s*id|commercial\s+driver|\bDLN\b|\bIDN\b)")


def is_license(text: str) -> bool:
    """A licence or state ID card: its title, and at least two of its numbered or lettered fields."""
    fields = len(re.findall(r"(?im)^\s*(?:4[abd]|[1-3]|8|1[5-9])\s+[A-Z]|\b(?:DOB|EXP|ISS|LN|FN|DLN|HGT|EYES)\b", text or ""))
    return bool(CARD_MARK.search(text or "")) and fields >= 2 and len(text or "") < 2500


def parse_license(text: str) -> dict:
    """{name, dob, address, city, state, license_number, license_state, issued, expires, sex, height, weight, eyes, hair}."""
    t = text.replace("\r", "")
    get = lambda rx: (m[1].strip(" ,.:") if (m := re.search(rx, t, re.I | re.M)) else None)  # noqa: E731
    out = {}
    last = get(r"^\s*(?:1|LN)\s+([A-Z][A-Z' -]+?)\s*$")
    given = get(r"^\s*(?:2|FN)\s+([A-Z][A-Z' .-]+?)\s*$")
    if last and given:
        out["name"] = _person(f"{last}, {given}")
    out["dob"] = iso(get(rf"(?:\b3\s+)?\bDOB\b[:\s]*{DATE}") or get(rf"^\s*3\s+{DATE}"))
    out["expires"] = iso(get(rf"(?:\b4b\s+)?\bEXP\w*\b[:\s]*{DATE}") or get(rf"^\s*4b\s+{DATE}"))
    out["issued"] = iso(get(rf"(?:\b4a\s+)?\bISS\w*\b[:\s]*{DATE}") or get(rf"^\s*4a\s+{DATE}"))
    out["license_number"] = get(r"(?:\b4d\s+)?\b(?:DLN|IDN|DL|LIC\w*\s*(?:NO|#)?|ID\s*(?:NO|#))[:#\s]+([A-Z0-9][A-Z0-9-]{4,})")
    if (m := re.search(r"(?im)^\s*(?:8\s+)?(\d+[A-Z]?\s+[^\n]+?)\s*\n\s*([A-Z][A-Za-z .'-]+?),?\s+(" + "|".join(STATES) + r")\.?\s+(\d{5})", t)):
        out["address"] = f"{_title(m[1])}, {_title(m[2])}, {m[3]} {m[4]}"
        out["city"], out["state"] = _title(m[2]), m[3]
    out["sex"] = get(r"\b(?:15\s+)?SEX[:\s]+([MFX])\b")
    out["height"] = get(r"\b(?:16\s+)?HGT[:\s]+(\d['-]+\s*-?\s*\d{1,2}\"?)")
    out["weight"] = get(r"\b(?:17\s+)?WGT[:\s]+(\d{2,3})\s*(?:lbs?)?")
    out["eyes"] = get(r"\b(?:18\s+)?EYES[:\s]+([A-Z]{3})\b")
    out["hair"] = get(r"\b(?:19\s+)?HAIR[:\s]+([A-Z]{3})\b")
    out["license_state"] = next((ab for nm, ab in STATE_NAMES.items() if re.search(rf"\b{nm}\b", t.upper())), out.get("state"))
    return {k: v for k, v in out.items() if v}


def _title(s: str) -> str:
    return " ".join(w if len(w) <= 2 and w.isupper() and w in ("NE", "NW", "SE", "SW", "N", "S", "E", "W") else w.capitalize()
                    for w in s.split()) if s.isupper() else s


def portrait(card: bytes | None) -> str | None:
    """The licence's portrait as base64 JPEG for the case's reference photos: the largest face, cropped with head and
    shoulders, when the face models are installed; else the whole card (the face check finds the face in it). None
    without a picture (a typed card)."""
    if not card:
        return None
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(card)).convert("RGB")
    except Exception:  # noqa: BLE001  not a picture
        return None
    try:
        from . import face
        im = face.crop(im) or im  # the ai session's crop: the one clear face with head and shoulders; None for two alike
    except Exception:  # noqa: BLE001  face models not set up here: the whole card
        pass
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode()


async def _read_license(text: str, source: str, notes: list, card: bytes | None) -> dict:
    r = parse_license(text)
    conf = {k: REGEX for k in ("name", "dob", "address", "city", "state") if r.get(k)}
    lic = {"kind": "driver licence or ID", "number": r.get("license_number"), "state": r.get("license_state"),
           "issued": r.get("issued"), "expires": r.get("expires")}
    phys = {k: r.get(k) for k in ("sex", "height", "weight", "eyes", "hair")}
    pic = portrait(card)
    if pic:
        notes.append("The card's photo will be added to the case as a reference photo for face matching.")
    return {**{f: r.get(f) for f in FIELDS}, "kind": "license", "people": [], "phones": [], "emails": [],
            "licenses": [lic], "physical": phys, "license": {**lic, **phys}, "portrait": pic,
            "addresses": [{"address": r["address"], "city": r.get("city"), "state": r.get("state")}] if r.get("address") else [],
            "birthday": r["dob"][5:] if r.get("dob") else None, "confidence": conf, "source": f"{source} (driver licence or ID)",
            "notes": notes}


# --- a police or crash report: who was involved and in what role, the vehicles, when and where --------------------------

POLICE_MARK = re.compile(r"(?i)\b(?:crash report|accident report|incident report|police (?:department|report)|offense report|"
                         r"traffic crash|collision report|case report|sheriff'?s office)\b")
ROLES = r"driver|passenger|witness|owner|pedestrian|victim|suspect|complainant|reporting party|occupant"
PERSON = r"([A-Z][A-Za-z'-]+,[ \t]*[A-Z][A-Za-z'.-]*(?: [A-Z][A-Za-z'.-]*)*|[A-Z][A-Za-z'.-]+(?: [A-Z][A-Za-z'.-]*){1,3})"  # one line, single spaces


def is_police(text: str) -> bool:
    return bool(POLICE_MARK.search(text or "")) and len(re.findall(rf"(?i)\b(?:{ROLES})\b", text or "")) >= 2


def parse_police(text: str) -> dict:
    """{incident_date, incident_time, incident_place, people: [{name, role, dob, address, phone}], vehicles: [{year, make,
    model, colour, plate, plate_state, driver}]}. Each person's details are read from their own line (or the lines up to
    the next role), so one person's phone never lands on another."""
    t = re.sub(r"(?i)\ba/k/a\b", "AKA", text.replace("\r", ""))  # one spelling, so a name stops before it
    get = lambda rx: (m[1].strip(" ,.;") if (m := re.search(rx, t, re.I | re.M)) else None)  # noqa: E731
    out = {"incident_date": iso(get(rf"(?:crash|incident|accident|collision|offense)?\s*date(?:/time)?(?:\s*of\s*(?:crash|occurrence|incident|loss))?(?:\s*occurred)?\s*[:#]\s*{DATE}")),
           "incident_time": get(r"(?:(?<=\d)|\b)(?:time(?:\s*of\s*(?:crash|incident|occurrence))?(?:\s*occurred)?|date/time occurred\s*:\s*\S+)\s*[:\s]\s*(\d{1,2}:\d\d(?:\s*[AP]M)?)"),  # OCR glues "2026Time"
           "incident_place": get(r"^\s*(?:crash |incident )?location(?: of (?:occurrence|crash|incident))?\s*[:#]\s*(.+)$")}
    # people: a role word, then a name; the rest of that block is theirs
    starts = list(re.finditer(rf"(?im)^\s*(?:role\s*:\s*)?({ROLES})\b(?:\s*\d)?\s*(?:name)?\s*[:#-]?\s*(?:name\s*:\s*)?{PERSON}", t))
    people = []
    for i, m in enumerate(starts):
        block = t[m.start(): starts[i + 1].start() if i + 1 < len(starts) else len(t)]
        block = re.split(r"(?im)^\s*(?:vehicles?\b|witnesses\b|officer\b|narrative\b)", block)[0]
        name = re.split(r"\s{2,}|\s+(?:DOB|Address|Phone|Age|AKA|A/K/A|Alias)\b", m[2].strip(), 1, flags=re.I)[0].strip(" ,")
        name = re.sub(r"(?<=[A-Za-z])(?:DOB|ADDRESS|PHONE|AGE)$", "", name)  # OCR glues the next label on: "JAMESDOB"
        if re.fullmatch(r"(?i)unknown|unk|none|n/?a", name):
            continue
        phone = next((phonenumbers.format_number(p.number, phonenumbers.PhoneNumberFormat.E164)
                      for p in phonenumbers.PhoneNumberMatcher(block, "US")), None)
        addr = re.search(r"(\d+[A-Z]?\s+[A-Za-z0-9 .'#-]+?,\s*[A-Za-z .'-]+?,\s*(?:" + "|".join(STATES) + r")\s+\d{5})", block)
        dob = re.search(rf"(?i)\bDOB\b[:\s]*{DATE}", block)
        people.append({"name": _person(name), "role": m[1].lower(), "dob": iso(dob[1]) if dob else None,
                       "address": addr[1].strip() if addr else None, "phone": phone, "aliases": aliases_in(block, _person(name))})
    out["people"] = people
    # vehicles: "2019 FORD TRANSIT … WHITE … Tag #: QXV 4417 State: FL" or "2017 HONDA CIVIC, BLUE, AZ plate CKZ1234"
    vehicles = []
    for m in re.finditer(r"(?im)^.*?\b((?:19|20)\d\d)[ \t]+([A-Z][A-Za-z-]+)[ \t]+([A-Z0-9][A-Za-z0-9-]+(?: (?!(?:colou?r|tag|plate|vin|state|lic\w*|owner|driver)\b)[A-Z0-9][A-Za-z0-9-]*)?)\b(.*)$", t):
        rest = m[4] + "\n" + t[m.end(): m.end() + 200].split("\n\n")[0]
        if re.match(r"(?i)\s*(?:at|on)\b", m[4]) or re.search(r"(?i)\b(?:DOB|crash date|occurred)\b", m[0]):
            continue
        colour = re.search(rf"(?i)\b({COLOURS})\b", rest)
        plate = re.search(r"(?i)(?:tag|plate|lic(?:ense)?\s*plate)\s*(?:#|no\.?)?\s*:?\s*([A-Z0-9]{2,4}\s?[A-Z0-9]{2,4})\b", rest) or \
            re.search(rf"(?i)\b(?:{'|'.join(STATES)})\s+plate\s+([A-Z0-9]{{4,8}})\b", rest)
        pst = re.search(rf"(?i)\bstate\s*:\s*({'|'.join(STATES)})\b|\b({'|'.join(STATES)})\s+plate\b", rest)
        who = re.search(rf"(?im)(?:driver|owner)\s*[:,]?\s*{PERSON}", rest)
        vehicles.append({"year": int(m[1]), "make": m[2].title(), "model": m[3].strip().title(),
                         "colour": colour[1].lower() if colour else None,
                         "plate": re.sub(r"\s+", "", plate[1]).upper() if plate else None,
                         "plate_state": (pst[1] or pst[2]).upper() if pst else None,
                         "driver": _person(re.split(r"\s{2,}|\s+(?:DOB|Address|Phone)\b", who[1].strip(), 1, flags=re.I)[0].strip(" ,"))
                         if who else None})
    out["vehicles"] = list({(v["year"], v["make"], v["model"]): v for v in vehicles}.values())
    return out


async def _read_police(text: str, source: str, notes: list) -> dict:
    r = parse_police(text)
    known = "\n".join(f"{p['name']} ({p['role']})" for p in r["people"] if p["role"] in ("passenger", "owner", "occupant"))
    notes.append("A police or crash report: the people in it are listed with their roles. Which one is the claimant is yours to say.")
    return {**{f: None for f in FIELDS}, "injury_date": r["incident_date"], "kind": "police",
            "people": [{"name": p["name"], "relation": p["role"]} for p in r["people"]],
            "involved": r["people"], "vehicles": r["vehicles"], "incident": {k: r[k] for k in ("incident_date", "incident_time", "incident_place")},
            "phones": [p["phone"] for p in r["people"] if p.get("phone")], "emails": [], "known_people": known,
            "confidence": {"injury_date": REGEX} if r["incident_date"] else {}, "source": f"{source} (police or crash report)",
            "notes": notes}
