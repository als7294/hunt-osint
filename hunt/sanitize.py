"""Clean a document: personal details replaced by numbered placeholders, so the investigator can hand over her report templates and
past cases .

    clean(data, filename) -> {name, data, mime, counts: {kind: n}, notes}

PDF and text in → cleaned text out (.txt); Word (.docx) in → a cleaned .docx. [NAME 1], [DOB], [ADDRESS 2], [PHONE 1],
[EMAIL 1], [CLAIM NO], [DATE 3], [LINK 1]; social security numbers are removed outright. The same name gets the same
placeholder everywhere, its parts and its "LAST, FIRST" form too, so the document still reads.

Names come from labelled fields (Claimant:, Adjuster:…), titles (Mr. X), and the local model listing the people in the text.
The model is used only when it runs on this computer (HUNT_CHAT_HOST on localhost: llama-swap on the host PC); otherwise
patterns alone, and the result says so. Nothing leaves the machine.
"""

import io
import re
import zipfile
from html import escape, unescape
from urllib.parse import urlsplit

import phonenumbers

from . import intake

LOCAL = ("localhost", "127.0.0.1", "::1")
MAX_TEXT = 12000  # characters per model call
NAME_LABELS = r"claimant(?:'s)?(?: name)?|insured(?: name)?|subject(?: name)?|name|injured (?:worker|employee|party)|" \
              r"employee(?: name)?|adjust[eo]r|examiner|investigator|attention|attn|requested by|prepared (?:by|for)|" \
              r"spouse|wife|husband|mother|father|son|daughter|brother|sister|relative|associate|emergency contact|" \
              r"attorney|counsel|witness|driver|owner|contact"
TITLE = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Dr)\.?[ \t]+([A-Z][a-z'-]+(?:[ \t]+[A-Z][a-z'-]+)?)")
URL = re.compile(r"https?://[^\s<>\"')]+|\b(?:www\.)?(?:facebook|instagram|tiktok|twitter|x|linkedin|youtube|snapchat|threads)"
                 r"\.com/[^\s<>\"')]+", re.I)
PHONE = re.compile(r"(?<![\w-])(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]\d{4}(?![\w-])")
CLAIM = re.compile(r"(?i)\b((?:claim|reference|ref)(?:[ \t]*(?:no\.?|number|#))?[ \t]*[:#]?[ \t]*)((?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{3,})\b")
# Any number after these words is an identifier: driver's licence, ID, policy, file, case, account, registration, VIN, plate
ID_NO = re.compile(r"(?i)\b((?:driver'?s?\s+)?(?:licen[cs]e|lic|dl|id(?=\s*(?:no\.?|number|#|:))|identification|policy|file|case|docket|account|acct|"
                   r"registration|reg|vin|plate|tag|permit|member|customer|employee|badge|passport|booking|inmate)"
                   r"(?:\s*(?:no\.?|number|num|#))?\s*[:#]?\s*)([A-Z0-9][A-Z0-9-]{2,24}(?:[ ]\d{2,}){0,3})(?![A-Za-z0-9])")
CITY_ZIP = re.compile(r"([A-Z][A-Za-z .'-]{1,30}?),?\s+(" + "|".join(intake.STATES) + r")\.?\s+(\d{5})(?:-\d{4})?\b")
ZIP = re.compile(r"(?<![\w-])\d{5}(?:-\d{4})?(?![\w-])")
COUNTY = re.compile(r"\b((?:[A-Z][A-Za-z.'-]+[ -]){1,3})(County|COUNTY|Parish|PARISH|Borough)\b")
FULL_STATES = ("Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|District of Columbia|Florida|Georgia|"
               "Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|"
               "Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|"
               "North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|"
               "Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming")
FULL_STATES = "|".join(sorted(FULL_STATES.split("|"), key=len, reverse=True))  # "West Virginia" before "Virginia"
_PLACE = r"(?:[A-Z][A-Za-z.'-]+[ \t]+){0,2}[A-Z][A-Za-z.'-]+|\[[A-Z ]+\d*\]"
# "a records search in Orange Grove and Pine Hill, Florida": every place in a list ending in a full state name, ordinary
# dictionary words or not, and the state itself
PLACE_LIST = re.compile(rf"((?:{_PLACE})(?:(?:,[ \t]*|[ \t]+)(?:and|&)[ \t]+(?:{_PLACE})|,[ \t]*(?:{_PLACE}))*),?[ \t]+(\[STATE\]|(?:{FULL_STATES})\b)")
NOT_PLACE = {"The", "In", "A", "An", "Of", "And", "On", "At", "To", "From", "For", "By", "With", "Search", "Searches", "Records"}
LABELLED = re.compile(r"(?im)\b(sex|gender|race|ethnicity|party(?: affiliation)?|political party|height|weight|eye colou?r|eyes|"
                      r"hair colou?r|hair|city|county|city/state/zip|city, state,? zip)(\s*[:|]\s*|[ \t]{2,})([^\n|]{1,60}?)"
                      r"(?=[ \t]{2,}|\s*\||[ \t]*$|\s+(?:sex|race|height|weight|eyes|hair|dob|age)\b)")
# Her claim table: she blanks the whole value of the client's side (the company, the insured), not just its odd words
# Her claim table (from her own hand-cleaned report): she blanks every value in it, the client's side, the type of claim and
# the alleged injury (health information) included, stock words like "Unfurnished" too
CLIENT_SIDE = re.compile(r"(?im)\b(company|carrier|insurer|insurance company|employer|tpa|insured|type of claim|claim type|"
                         r"alleged injury|injury|injuries|diagnosis|body parts?)([ \t]*[:|][ \t]*(?:\n[ \t]*(?![A-Z][\w /#]{1,25}:))?)"
                         r"([^\n|:]{2,80}?(?:\n[ \t]*[^\n|:]{1,40}?\b(?:LLC|L\.L\.C|Inc|Corp|Co|Company|Group|LLP|Ltd)\b\.?)?)"
                         r"(?=[ \t]{2,}|\s*\||[ \t]*$|\s+(?-i:[A-Z][\w/#]*(?: [A-Z#][\w/#]*){0,3})[ \t]*:)")  # stop at the next column's label
CLIENT_TAG = {"insured": "NAME", "type of claim": "CLAIM TYPE", "claim type": "CLAIM TYPE", "alleged injury": "INJURY",
              "injury": "INJURY", "injuries": "INJURY", "diagnosis": "INJURY", "body part": "INJURY", "body parts": "INJURY"}
PARTY = re.compile(r"(?i)\b(?:democrat(?:ic)?|republican|libertarian|green party|no party affiliation|non-?partisan|"
                   r"unaffiliated|independent party)\b")
LONG_NUMBER = re.compile(r"(?<![\w\[])\d(?:[ .-]?\d){6,}(?![\w\]])")  # 7 or more digits, however spaced
# The last pass: 7 or more digits however they're split (spaces, dots, dashes, a line break), next to letters or not
SWEEP = re.compile(r"\d(?:[ \t.\-/]?\d|[ \t]*\r?\n[ \t]*\d){6,}")
LEFT = {"a number of 7 or more digits": SWEEP, "an email address": intake.EMAIL}
DOB = re.compile(r"(?i)\b(d\.?o\.?b\.?|date of birth|born)\b(\s*[:\-]?\s*)" + intake.DATE)
ANY_DATE = re.compile(intake.DATE + r"|\b\d{1,2}/\d{4}\b")  # full dates, and an address history's "05/2021"
STREET = re.compile(r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z][A-Za-z0-9'.-]*\s+){0,4}(?:st|street|rd|road|ave|avenue|blvd|boulevard|dr|"
                    r"drive|ln|lane|ct|court|cir|circle|way|pl|place|pkwy|parkway|hwy|highway|ter|terrace|trl|trail|loop|run)\b\.?"
                    r"(?:,?\s*(?:apt|unit|ste|suite|#)\.?\s*[\w-]+)?(?:,?\s*[A-Z][A-Za-z .'-]+,?\s+(?:"
                    + "|".join(intake.STATES) + r")\.?(?:\s+\d{5}(?:-\d{4})?)?)?", re.I)
PO_BOX = re.compile(r"(?i)\bP\.?\s?O\.?\s+Box\s+\d+(?:,?\s*[A-Z][A-Za-z .'-]+,?\s+[A-Z]{2}(?:\s+\d{5})?)?")
NOT_NAMES = {"claimant", "insured", "subject", "adjuster", "report", "date", "loss", "injury", "social", "media", "internet",
             "mining", "search", "investigation", "summary", "synopsis", "none", "unknown", "n/a", "the", "client"}


class Cleaner:
    """One document's placeholders, so a detail keeps its number throughout."""

    def __init__(self, names: list[str] = ()):
        self.seen, self.counts, self.names = {}, {}, []
        for n in names:
            self.add_name(n)

    def tag(self, kind: str, value: str, numbered: bool = True, count: bool = True) -> str:
        key = (kind, re.sub(r"\W+", "", value).lower())
        if key not in self.seen:
            n = sum(k[0] == kind for k in self.seen) + 1
            self.seen[key] = f"[{kind} {n}]" if numbered else f"[{kind}]"
        if count:
            self.counts[kind] = self.counts.get(kind, 0) + 1
        return self.seen[key]

    def add_name(self, name: str):
        name = re.sub(r"\s+", " ", (name or "").strip(" ,.;:"))
        words = [w for w in re.split(r"[\s,]+", name) if w]
        if len(words) < 2 or any(w.lower() in NOT_NAMES for w in words) or len(name) > 60:
            return
        full = intake._person(name)
        if full.lower() not in (n.lower() for n in self.names):
            self.names.append(full)

    def text(self, t: str) -> str:
        t = intake.strip_ssn_inline(t)
        t = URL.sub(lambda m: self.tag("LINK", m[0]), t)
        t = intake.EMAIL.sub(lambda m: self.tag("EMAIL", m[0]), t)
        t = CLAIM.sub(lambda m: m[1] + self.tag("CLAIM NO", m[2], numbered=False), t)  # before phones: FM-2026-004417
        t = ID_NO.sub(lambda m: m[1] + self.tag("ID", m[2]) if re.search(r"\d", m[2]) else m[0], t)
        t = DOB.sub(lambda m: f"{m[1]}{m[2]}{self.tag('DOB', m[3], numbered=False)}", t)
        t = ANY_DATE.sub(lambda m: self.tag("DATE", m[0]), t)  # before phones: "02/2016 - 04/2021" isn't a number
        for m in reversed(list(phonenumbers.PhoneNumberMatcher(t, "US"))):
            t = t[:m.start] + self.tag("PHONE", m.raw_string) + t[m.end:]
        t = PHONE.sub(lambda m: self.tag("PHONE", m[0]), t)  # what the library calls invalid (555-201-3344) still goes
        t = PO_BOX.sub(lambda m: self.tag("ADDRESS", m[0]), t)
        t = STREET.sub(lambda m: self.tag("ADDRESS", m[0]), t)
        t = CITY_ZIP.sub(lambda m: f"{self.tag('CITY', m[1].strip())}, [STATE] {self.tag('ZIP', m[3], numbered=False)}", t)
        t = COUNTY.sub(lambda m: self.tag("COUNTY", m[1].strip()), t)  # "Maricopa County" and MARICOPA: one number
        t, n = re.subn(rf"(?<![\w\[])(?:{FULL_STATES})(?![\w\]])", "[STATE]", t)  # "a <State> license": in running text too
        self.counts["STATE"] = self.counts.get("STATE", 0) + n
        t = PLACE_LIST.sub(self._places, t)  # then the places listed before it
        # the address table's COUNTY column: what sits between an address and its dates
        t = re.sub(r"(\[ADDRESS \d+\][ \t|]+)([A-Z][A-Za-z .'-]{2,30}?)(?=[ \t|]+(?:\d{1,2}/|\[DATE|$))",
                   lambda m: m[1] + self.tag("COUNTY", m[2].strip()), t, flags=re.M)
        t = CLIENT_SIDE.sub(lambda m: m[0] if m[3].lstrip().startswith("[") else
                            m[1] + m[2] + self.tag(CLIENT_TAG.get(m[1].lower(), "COMPANY"), m[3].strip(),
                                                   numbered=CLIENT_TAG.get(m[1].lower()) not in ("CLAIM TYPE", "INJURY")), t)
        # the rest of a company name wrapped onto a line of its own ("Management, LLC"), just below its [COMPANY n]
        t = re.sub(r"(\[COMPANY (\d+)\][^\n]*\n(?:[^\n]*\n)?)[ \t]*([A-Z][^\n:\[]{0,40}?\b(?:LLC|L\.L\.C|Inc|Corp|Co|Company|Group|LLP|Ltd)\b\.?)[ \t]*(?=\n|$)",
                   lambda m: m[1] + f"[COMPANY {m[2]}]", t)
        t = LABELLED.sub(lambda m: m[0] if m[3].lstrip().startswith("[") else m[1] + m[2] + (self.tag("CITY", m[3]) if m[1].lower().startswith("city")
                                                  else self.tag("COUNTY", m[3]) if m[1].lower() == "county"
                                                  else self.tag("REDACTED", m[3], numbered=False)), t)
        t = PARTY.sub(lambda m: self.tag("REDACTED", m[0], numbered=False), t)
        t = ZIP.sub(lambda m: self.tag("ZIP", m[0], numbered=False), t)
        t = LONG_NUMBER.sub(lambda m: self.tag("NUMBER", m[0]) if len(re.sub(r"\D", "", m[0])) >= 7 else m[0], t)
        t = SWEEP.sub(lambda m: self.tag("NUMBER", m[0]) if len(re.sub(r"\D", "", m[0])) >= 7 else m[0], t)
        names = sorted(self.names, key=len, reverse=True)  # "Dorian J. Vell" before "Dorian Vell"
        for n in names:  # every full form of every name first
            t = self._sub(t, self._forms(n), self.tag("NAME", n, count=False))
        owners = {}
        for n in names:
            for part in {n.split()[0], n.split()[-1]}:
                if len(part) > 2 and part.lower() not in NOT_NAMES:
                    owners.setdefault(part.lower(), []).append(n)
        for part, who in sorted(owners.items(), key=lambda kv: -len(kv[0])):  # a part alone: its person's placeholder,
            ph = self.tag("NAME", who[0], count=False) if len(who) == 1 else self.tag("SURNAME", part, count=False)
            t = self._sub(t, [part], ph)  # or, shared by two people (Mara and Dorian Vell), a surname placeholder
        return t

    def _places(self, m: re.Match) -> str:
        def one(p: re.Match) -> str:
            words = p[0].split()
            while words and words[0] in NOT_PLACE:  # "Search in ..." keeps its own words
                words.pop(0)
            if not words or p[0].startswith("["):
                return p[0]
            keep = p[0][:len(p[0]) - len(" ".join(words))]
            return keep + self.tag("PLACE", " ".join(words))
        return re.sub(_PLACE, one, m[1]) + (", " if "," in m[0][len(m[1]):len(m[1]) + 2] else " ") + "[STATE]"

    def _forms(self, full: str) -> list[str]:
        words = full.split()
        first, last = words[0], words[-1]
        return [full, f"{last}, {' '.join(words[:-1])}", f"{last}, {first}", f"{first} {last}", f"{first[0]}. {last}"]

    def _sub(self, t: str, forms: list[str], ph: str) -> str:
        kind = ph.strip("[]").rsplit(" ", 1)[0]
        for f in sorted(set(forms), key=len, reverse=True):
            pat = re.escape(f).replace(r"\.", r"\.?")  # "Dorian J." and "Dorian J"
            t, n = re.subn(rf"(?<![\w\[]){pat}(?![\w])", ph, t, flags=re.I)
            self.counts[kind] = self.counts.get(kind, 0) + n
        return t


def find_names(text: str) -> list[str]:
    """Names from labels ("Claimant: Jane Doe", "Adjuster  John Roe") and titles ("Mr. Doe")."""
    out = []
    for m in re.finditer(rf"(?im)\b(?:{NAME_LABELS})\b\s*(?:[:\-]|\s{{2,}})\s*([A-Z][A-Za-z'.-]+(?:,?[ \t]+[A-Z][A-Za-z'.-]*){{1,3}})", text):
        out.append(m[1])
    out += [m[1] for m in TITLE.finditer(text) if " " in m[1]]
    # "his spouse, Mara Vell", "her brother Tom Doe": a relation word then a name
    out += [m[1] for m in re.finditer(r"(?i:\b(?:spouse|wife|husband|mother|father|son|daughter|brother|sister|cousin|aunt|uncle|"
                                      r"girlfriend|boyfriend|partner|friend|neighbou?r|co-?worker|roommate))\b,?[ \t]+"
                                      r"([A-Z][a-z'-]+(?:[ \t]+[A-Z][a-z'-]+){1,2})", text)]
    return out


async def model_names(text: str) -> tuple[list[str], str | None]:
    """The local model's list of people named in the text; ([], why) when it can't be used here."""
    from . import vlm
    host = urlsplit(vlm.CHAT_HOST).hostname if vlm.CHAT_HOST else None
    if host not in LOCAL:
        return [], "Names were found from the document's labels only. Check the clean copy for any that were missed."
    names = []
    try:
        for i in range(0, min(len(text), MAX_TEXT * 4), MAX_TEXT):
            answer, _ = await vlm.chat({"messages": [{"role": "user", "content":
                                        "List the full name of every real person named in this document (people, not companies "
                                        "or places). Only names that appear in it.\n\n" + text[i:i + MAX_TEXT]}],
                                        "format": {"type": "object", "properties": {"names": {"type": "array", "items": {"type": "string"}}},
                                                   "required": ["names"]},
                                        "options": {"num_predict": 600, "temperature": 0}, "stream": False, "think": False})
            names += [n for n in (answer or {}).get("names", []) if isinstance(n, str) and n.lower() in text.lower()]
    except Exception as e:
        return names, "Names were found from the document's labels only. Check the clean copy for any that were missed."
    return names, None


async def clean(data: bytes, filename: str = "") -> dict:
    """The cleaned copy: {name, data, mime, counts, notes}. ValueError for a file type it can't read."""
    low = filename.lower()
    if data[:5] == b"%PDF-" or low.endswith(".pdf"):
        text, pages = intake.pdf_text(data, sep="\f")
        if pages:
            raise ValueError("this PDF is a scan with no text in it: save it from the original program instead")
        kind = "text"
    elif data[:2] == b"PK" and low.endswith(".docx"):
        kind = "docx"
        paragraphs = _docx_paragraphs(data)
        text = "\n".join(paragraphs)
    elif low.endswith((".txt", ".md", ".csv", ".rtf")) or not low:
        text, kind = data.decode("utf-8", "replace"), "text"
    else:
        raise ValueError("send a PDF, a Word (.docx) file or a text file")
    ssn = len(intake.SSN_INLINE.findall(text))
    text = intake.strip_ssn_inline(text)
    found, why = await model_names(text)
    tlo, people = [], intake.is_tlo(text)
    if people:  # a people report: its subject, aliases, relatives and associates are all names to remove
        r = intake.parse_tlo(text)
        tlo = [n for n in [r.get("name"), *r.get("aliases", []), *(p["name"] for p in r.get("relatives", [])),
                           *(a for p in r.get("relatives", []) for a in p.get("aliases", [])),
                           *(x.get("name") for x in r.get("neighbors", []))] if n]
    c = Cleaner(find_names(text) + found + tlo)
    if ssn:
        c.counts["SSN removed"] = ssn
    notes = [why] if why else []
    stem = re.sub(r"\.[^.]+$", "", filename or "document") + "-clean"
    if kind == "docx":
        out, pictures = _docx_rewrite(data, c)
        check(_docx_text(out), people)
        if pictures:
            c.counts["pictures removed"] = pictures
            notes.append(f"Pictures removed ({pictures}): they can show faces, plates and addresses.")
        return {"name": stem + ".docx", "data": out, "counts": c.counts, "notes": notes,
                "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
    cleaned = c.text(text)
    if people:
        cleaned = mop_caps(cleaned, c.counts)
    check(cleaned, people)
    if low.endswith(".pdf"):
        notes.append("Pictures removed: the clean copy keeps the text only.")
    if kind == "text" and low.endswith(".pdf"):
        try:  # the same layout with only the private words blanked, when the PDF library is here
            import pymupdf  # noqa: F401
            layout_c = Cleaner(c.names)
            out = layout_pdf(data, layout_c, people)
            return {"name": stem + ".pdf", "data": out, "mime": "application/pdf", "counts": layout_c.counts,
                    "notes": notes[:1] + ["Same layout as the original: private details are grey boxes, pictures are grey boxes."]}
        except ImportError:
            pass
    if kind == "text" and low.endswith(".pdf"):  # a PDF in, a PDF back: the cleaned text, page breaks kept
        try:
            return {"name": stem + ".pdf", "data": await _pdf(cleaned), "mime": "application/pdf", "counts": c.counts, "notes": notes}
        except Exception as e:  # no browser to print with: the text instead
            notes.append(f"Couldn't make a PDF here ({type(e).__name__}), so the cleaned copy is a text file.")
    return {"name": stem + ".txt", "data": cleaned.encode(), "mime": "text/plain; charset=utf-8", "counts": c.counts,
            "notes": notes}


def _grey(page, rect, label: str, fill=(0.9, 0.9, 0.9)):
    """A grey box over rect with the placeholder written small enough to fit on one line (no text if it can't fit), so a
    label never wraps into pieces that read like a name."""
    import pymupdf
    size = min(8.0, rect.height * 0.65)
    width = pymupdf.get_text_length(label, fontname="helv", fontsize=1) or 1
    size = min(size, (rect.width - 1) / width)
    page.add_redact_annot(rect, text=label if size >= 3 else None, fontname="helv", fontsize=max(size, 3), fill=fill,
                          text_color=(0.35, 0.35, 0.35), cross_out=False)


def _mop_lines(page, people: bool = True) -> int:
    """Grey boxes over what the final check would still find, read the way it reads: capital spans that may be names along
    the PDF's own text lines (people reports), and numbers of 7 or more digits or emails across line breaks. How many
    boxes were added."""
    import pymupdf
    lines = {}
    for w in page.get_text("words"):
        lines.setdefault((w[5], w[6]), []).append(w)
    text, spans = "", []  # the page as text, each word's (start, end, word)
    for key in sorted(lines):
        if text:
            text += "\n"
        for i, w in enumerate(sorted(lines[key], key=lambda w: w[0])):
            if i:
                text += " "
            spans.append((len(text), len(text) + len(w[4]), w))
            text += w[4]
    hits = []
    if people:
        for line_start, line in zip([0] + [m.end() for m in re.finditer("\n", text)], text.split("\n")):
            hits += [(line_start + m.start(), line_start + m.end()) for m in _caps_spans(line)]
    hits += [m.span() for m in SWEEP.finditer(text) if len(re.sub(r"\D", "", m[0])) >= 7]
    hits += [m.span() for m in intake.EMAIL.finditer(text)]
    added = 0
    for a, b in hits:
        for st, en, w in spans:
            if st < b and en > a:
                _grey(page, pymupdf.Rect(w[:4]), "")
                added += 1
    return added

def layout_pdf(data: bytes, c: Cleaner, people: bool) -> bytes:
    """The same PDF with only the private words blanked where they sit: fonts, spacing, header, tables and page breaks
    kept, so it can serve as a template. Each visual row of words is cleaned like the text copy; every word that changed
    gets a grey box with its placeholder. Pictures become grey boxes; links, attachments, hidden text and metadata go.
    ValueError (no copy) if the result still fails check()."""
    import difflib

    import pymupdf
    doc = pymupdf.open(stream=data, filetype="pdf")
    for page in doc:
        for a in list(page.annots() or []):
            page.delete_annot(a)
        words = page.get_text("words")  # x0, y0, x1, y1, word, block, line, n
        rows = []
        for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):  # one visual row: same middle height
            mid, h = (w[1] + w[3]) / 2, w[3] - w[1]
            if rows and abs(rows[-1]["mid"] - mid) < h * 0.45:
                rows[-1]["w"].append(w)
            else:
                rows.append({"mid": mid, "w": [w]})
        company = []  # [(rect, label, rows left)]: a company name's cell, whose wrapped second line goes too
        for row in rows:
            ws = sorted(row["w"], key=lambda w: w[0])
            for k, (cr, lab, left) in enumerate(company):
                cell = [w for w in ws if cr.x0 - 3 <= w[0] <= cr.x0 + max(cr.width, 60) + 4]
                if cell and re.search(r"\b(?:LLC|L\.L\.C|Inc|Corp|Co|Company|Group|LLP|Ltd)\b\.?$", " ".join(w[4] for w in cell)):
                    r = pymupdf.Rect(cell[0][:4])
                    for w in cell[1:]:
                        r |= pymupdf.Rect(w[:4])
                    _grey(page, r, lab)
                    ws = [w for w in ws if w not in cell]
                    c.counts["COMPANY"] = c.counts.get("COMPANY", 0)
                company[k] = (cr, lab, left - 1)
            company = [x for x in company if x[2] > 0]
            # wide gaps stay wide (table columns), so the labelled-field rules see columns as they do in the text copy
            line = "".join((("   " if w[0] - ws[i - 1][2] > (w[3] - w[1]) * 0.6 else " ") if i else "") + w[4] for i, w in enumerate(ws))
            out = c.text(line)
            if people:
                out = mop_caps(out, c.counts)
            if out == line:
                continue
            a, b = [w[4] for w in ws], out.split()
            for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                if op in ("replace", "delete") and i2 > i1:
                    r = pymupdf.Rect(ws[i1][:4])
                    for w in ws[i1 + 1:i2]:
                        r |= pymupdf.Rect(w[:4])
                    label = " ".join(b[j1:j2]).strip() or "[REMOVED]"
                    _grey(page, r, label)
                    if "[COMPANY" in label:
                        company.append((r, re.search(r"\[COMPANY \d+\]", label)[0], 2))
        keep = dict(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        page.apply_redactions(**keep)
        for _ in range(3):  # read the page back and blank what the check would still find (names joined by "/", split numbers)
            if not _mop_lines(page, people):
                break
            page.apply_redactions(**keep)
        # pictures go last and on their own: one can sit behind a whole box of text, which must stay. A thin outline and a
        # small label mark where each one was.
        boxes = [pymupdf.Rect(i["bbox"]) & page.rect for i in page.get_image_info()]
        for r in boxes:
            page.add_redact_annot(r, fill=False, cross_out=False)
        if boxes:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_NONE)
        for r in boxes:
            if r.width > 4 and r.height > 4:
                page.draw_rect(r, color=(0.65, 0.65, 0.65), width=0.6, dashes="[3] 0")
                page.insert_text((r.x0 + 3, r.y0 + 9), "[PICTURE]", fontsize=6, color=(0.5, 0.5, 0.5))
    doc.scrub(attached_files=True, clean_pages=True, embedded_files=True, hidden_text=True, javascript=True, metadata=True,
              redactions=False, remove_links=True, reset_fields=True, reset_responses=True, thumbnails=True, xml_metadata=True)
    doc.set_toc([])
    for page in doc:  # scrub and delete_link miss some links; a link's address can carry a name or a street, so every
        doc.xref_set_key(page.xref, "Annots", "null")  # annotation goes (the redactions are already applied)
    out = doc.tobytes(garbage=4, deflate=True, clean=True)
    back = pymupdf.open(stream=out, filetype="pdf")
    left = {"links": sum(len(p.get_links()) for p in back), "notes": sum(len(list(p.annots() or [])) for p in back),
            "pictures": sum(len(p.get_images()) for p in back)}
    if any(left.values()):
        raise ValueError(f"Cleaning stopped and no copy was made: {', '.join(f'{n} {k}' for k, n in left.items() if n)} still in "
                         "the layout copy. Send this message to the owner to fix the cleaner.")
    after = "\f".join(p.get_text() for p in back)
    check(after, people)
    low = after.lower()
    if any(re.search(rf"(?<![\w\[]){re.escape(f)}(?!\w)", low) for n in c.names for f in c._forms(n.lower())):
        raise ValueError("Cleaning stopped and no copy was made: a name found in the document was still in the layout copy. "
                         "Send this message to the owner to fix the cleaner.")
    return out


async def _pdf(text: str) -> bytes:
    from . import report
    pages = "".join(f'<pre style="white-space:pre-wrap;font:9.5pt/1.45 Menlo,Consolas,monospace;margin:0;'
                    f'{"break-before:page" if i else ""}">{escape(p, quote=False)}</pre>' for i, p in enumerate(text.split("\f")))
    return await report.to_pdf(f"<!doctype html><meta charset=utf-8><body style=\"margin:0\">{pages}</body>", plain=True)


BY_KIND = {"SURNAME": "NAME", "CLAIM NO": "CLAIM", "SSN removed": "SSN"}


def summary(counts: dict) -> tuple[int, dict]:
    """(how many details were removed, {NAME, DOB, ADDRESS, PHONE, EMAIL, CLAIM, SSN, DATE, LINK: n})."""
    by = {}
    for k, n in counts.items():
        by[BY_KIND.get(k, k)] = by.get(BY_KIND.get(k, k), 0) + n
    by = {k: n for k, n in by.items() if n}
    return sum(by.values()), by


PARA = re.compile(r"<w:p[ >].*?</w:p>", re.S)
RUN_TEXT = re.compile(r"(<w:t(?: [^>]*)?>)(.*?)(</w:t>)", re.S)


# Words a people report (TLO) prints in capitals that carry no one's data: labels, headings, stock phrases. Anything else in a
# line of two or more capital words is taken as a name that survived (TLO prints names in capitals) and stops the job.
CAPS_OK = set("""FOR INSURANCE PURPOSES ONLY NAMES NAME ADDRESSES ADDRESS PHONES PHONE DATE OF BIRTH DOB ITIN ETHNICITY GENDER
HEIGHT WEIGHT AGE CLASSIFICATION COURT OFFENSECODE OFFENSE CODE DISPOSITION COSTS FINES OFFENDER SUBJECT INFORMATION POSSIBLE
RELATIVES RELATIVE ASSOCIATES ASSOCIATE EMAIL EMAILS EMPLOYERS EMPLOYER EMPLOYMENT VEHICLES VEHICLE DRIVER DRIVERS LICENSE
LICENSES PROPERTY PROPERTIES RECORDS RECORD CRIMINAL BANKRUPTCIES BANKRUPTCY LIENS LIEN AND JUDGMENTS JUDGMENT UCC FILINGS
FILING PROFESSIONAL LICENSING VOTER REGISTRATION BUSINESS AFFILIATIONS CORPORATE US NATIONAL SEX REGISTRY FEDERAL COUNTY
STATE STATES CITY ZIP REPORT SUMMARY COMPREHENSIVE PERSON SEARCH RESULTS RESULT OTHER OBSERVED SSN AKA AKAS ALIASES ALIAS
FIRST LAST MIDDLE SEEN DATES DATE TYPE MOBILE LANDLINE VOIP CELL HOME WORK RESIDENTIAL MALE FEMALE WHITE BLACK HISPANIC ASIAN
UNKNOWN NONE NO YES N A NA OR THE IN ON TO BY AT WITH FROM PAGE APT UNIT STE SUITE PO BOX RD ST AVE DR LN CT BLVD HWY
MISDEMEANOR FELONY TRAFFIC INFRACTION GUILTY DISMISSED NOLLE PROSEQUI DEFERRED CONVICTED PENDING CLOSED OPEN CASE NUMBER
DOCKET FILED STATUS CURRENT PAST PREVIOUS DECEASED SPOUSE PARENT CHILD SIBLING DEGREE SECOND THIRD HISTORY INDICATORS
PROFILE SYNOPSIS FINDINGS INSTRUCTIONS OBJECTIVE FINAL SOCIAL MEDIA INVESTIGATION INTERNET MINING BACKGROUND CHECK DRIVING
ENGINE META WEBSITE WEBSITES URL URLS APPENDIX EXHIBIT EXHIBITS INDEX UPDATE CLAIMANT INSURED CLAIM DISCLAIMER CONFIDENTIAL
PRIVILEGED NOTE NOTES NOT ACTIVITY SURVEILLANCE OBSERVATIONS CONCLUSION RECOMMENDATIONS PHOTOS PHOTO VIDEO VIDEOS POSTS
ACCOUNT ACCOUNTS USERNAME USERNAMES TIKTOK INSTAGRAM FACEBOOK TWITTER LINKEDIN YOUTUBE SNAPCHAT GOOGLE PDF LLC INC
""".split())
CAPS_WORD = r"(?<![A-Za-z])[A-Z][A-Z'&.\-]*(?![a-z])"
CAPS_SPAN = re.compile(CAPS_WORD + r"(?:[ \t,]+" + CAPS_WORD + r")*")
PLACEHOLDER = re.compile(r"\[[A-Z ]+\d*\]")


def _caps_spans(line: str) -> list[re.Match]:
    """The capital spans in a line that may be a name: a word not on CAPS_OK, and either two or more capital words in the
    span, or a line with no lowercase at all ("SMITH" alone under RELATIVES). Placeholders are set aside first."""
    masked = PLACEHOLDER.sub(lambda m: "\0" * len(m[0]), line)
    all_caps = not re.search(r"[a-z]", masked) and len(re.findall(CAPS_WORD, masked)) >= 2
    out = []
    for m in CAPS_SPAN.finditer(masked):
        words = [w.strip("'&.-,") for w in re.split(r"[ \t,\-/]+", m[0]) if w.strip("'&.-,")]
        if any(w not in CAPS_OK for w in words) and (len(words) >= 2 or all_caps) and any(len(w) > 1 for w in words):
            out.append(m)
    return out


def caps_left(text: str) -> list[int]:
    """Pages holding a line with a capital span that may be a name, once per line."""
    return [page for page, chunk in enumerate(text.split("\f"), 1) for line in chunk.splitlines() if _caps_spans(line)]


def mop_caps(text: str, counts: dict) -> str:
    """People reports: every capital span that may be a name becomes [CAPS NAME n] (the same text, the same n), keeping
    labels, placeholders and numbers around it."""
    seen = {}

    def fix(line: str) -> str:
        for m in reversed(_caps_spans(line)):
            key = m[0].strip(" ,")
            if key not in seen:
                seen[key] = len(seen) + 1
                counts["names in capitals"] = counts.get("names in capitals", 0) + 1
            line = line[:m.start()] + f"[CAPS NAME {seen[key]}]" + line[m.end():]
        return line
    return "\f".join("\n".join(fix(l) for l in chunk.split("\n")) for chunk in text.split("\f"))


def check(text: str, people_report: bool = False):
    """The last sweep: a number of 7 or more digits or an email still in the cleaned text stops the job (ValueError), saying
    which kind and where in words that carry no data: the page, the heading above it and the label before it, every
    digit masked, so a leak is never handed over and the owner can still find it."""
    found = []
    for kind, rx in LEFT.items():
        for m in rx.finditer(text):
            if kind.startswith("a number") and len(re.sub(r"\D", "", m[0])) < 7:
                continue
            found.append((kind, m.start()))
    if people_report and (caps := caps_left(text)):  # page and count only: the line itself is a name
        where = sorted(set(caps))
        raise ValueError(f"Cleaning stopped and no copy was made: {len(caps)} line{'s' * (len(caps) != 1)} in capitals that may "
                         f"be names would have been left in it (page{'s' * (len(where) != 1)} {', '.join(map(str, where[:10]))}). "
                         "Send this message to the owner to fix the cleaner.")
    if not found:
        return
    mask = lambda x: re.sub(r"\d", "#", intake.EMAIL.sub("<email>", x)).strip()[:50]
    where = []
    for kind, at in found[:5]:
        page = text.count("\f", 0, at) + 1
        line_start = max(text.rfind("\n", 0, at), text.rfind("\f", 0, at)) + 1
        before = mask(text[line_start:at])
        heads = [l.strip() for l in text[:line_start].replace("\f", "\n").splitlines()
                 if l.strip() and l.strip().upper() == l.strip() and sum(ch.isalpha() for ch in l) >= 3]
        where.append(f"{kind} on page {page}" + (f", under \u201c{mask(heads[-1])}\u201d" if heads else "")
                     + (f", after \u201c{before}\u201d" if before else ", at the start of a line"))
    raise ValueError(f"Cleaning stopped and no copy was made: {len(found)} item{'s' * (len(found) != 1)} would have been left "
                     f"in it ({'; '.join(where)}). Send this message to the owner to fix the cleaner.")


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return "\n\n".join(unescape(m[2]) for n in z.namelist() if n.startswith("word/") and n.endswith(".xml")
                         for m in RUN_TEXT.finditer(z.read(n).decode("utf-8", "replace")))


def _blank(name: str) -> bytes:
    """A 1×1 white picture in the same format, so the document still opens where the picture was."""
    from PIL import Image
    fmt = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "gif": "GIF", "bmp": "BMP", "tif": "TIFF", "tiff": "TIFF"}.get(
        name.rsplit(".", 1)[-1].lower(), "PNG")
    buf = io.BytesIO()
    Image.new("RGB", (1, 1), "white").save(buf, fmt)
    return buf.getvalue()


def _docx_paragraphs(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    return [unescape("".join(m[2] for m in RUN_TEXT.finditer(p))) for p in PARA.findall(xml)]


def _docx_rewrite(data: bytes, c: Cleaner) -> bytes:
    """Each paragraph's text cleaned as a whole (a name split across runs is still caught), written back into its first
    text run; the paragraph's style stays. Headers and footers too.
    shortcut: bold or italics inside a changed paragraph collapse to its first run's look; fine for templates, upgrade
    with run-level offsets if she needs exact formatting."""
    src, buf, pictures = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO(), 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for item in src.infolist():
            body = src.read(item.filename)
            if item.filename.startswith("word/media/"):  # every picture blanked: faces, plates, house fronts
                pictures += 1
                body = _blank(item.filename)
            if re.fullmatch(r"word/(?:document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml", item.filename):
                body = PARA.sub(lambda m: _para(m[0], c), body.decode("utf-8")).encode("utf-8")
            elif item.filename.startswith("docProps/"):
                body = re.sub(rb"<(dc:creator|cp:lastModifiedBy|dc:title|dc:subject|cp:keywords|dc:description)>[^<]*</\1>",
                              rb"<\1></\1>", body)  # the author's name lives here too
            out.writestr(item, body)
    return buf.getvalue(), pictures


def _para(xml: str, c: Cleaner) -> str:
    runs = list(RUN_TEXT.finditer(xml))
    if not runs:
        return xml
    before = unescape("".join(m[2] for m in runs))
    after = c.text(before)
    if after == before:
        return xml
    first = True

    def put(m):
        nonlocal first
        if first:
            first = False
            return f'<w:t xml:space="preserve">{escape(after, quote=False)}</w:t>'
        return m[1] + m[3]
    return RUN_TEXT.sub(put, xml)
