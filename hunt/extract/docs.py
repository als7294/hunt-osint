"""Files: saved pages (.mhtml, .webarchive, .html), PDFs (text layer, else OCR of the pages), pictures of documents
(OCR), and the two documents the investigator reads most, read by intake's own parsers: a TLO report and an assignment sheet."""

import email
import email.policy
import io
import plistlib
import re

from .. import intake
from .schema import fact

OCR_PAGES = 5  # a scanned PDF's first pages read by OCR
_engine = None


def load(data: bytes, name: str = "") -> dict:
    """{kind: html|pdf|image|text, html|text, url, pages: [text per page], by}."""
    low = name.lower()
    if data[:5] == b"%PDF-" or low.endswith(".pdf"):
        return pdf(data)
    if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[4:12] in (b"ftypheic", b"ftypmif1") \
            or low.endswith((".jpg", ".jpeg", ".png", ".heic", ".webp", ".tif", ".tiff")):
        lines = ocr(data)
        return {"kind": "image", "text": "\n".join(lines), "pages": ["\n".join(lines)], "by": "ocr"}
    if low.endswith((".mhtml", ".mht")) or data[:200].lower().startswith((b"from:", b"mime-version", b"snapshot-content")) \
            and b"multipart/related" in data[:2000].lower():
        msg = email.message_from_bytes(data, policy=email.policy.default)
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                html = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                return {"kind": "html", "html": html, "url": msg.get("Snapshot-Content-Location") or part.get("Content-Location")}
    if low.endswith(".webarchive") or data[:8] == b"bplist00":
        main = plistlib.loads(data)["WebMainResource"]
        return {"kind": "html", "html": main["WebResourceData"].decode(main.get("WebResourceTextEncodingName") or "utf-8", "replace"),
                "url": main.get("WebResourceURL")}
    text = data.decode("utf-8", "replace")
    if text.lstrip()[:1] in ("{", "["):  # an API's JSON answer (Hunt saves many with a .html name): data, not a document
        try:
            return {"kind": "json", "text": text, "data": __import__("json").loads(text)}
        except ValueError:
            pass
    if re.search(r"(?i)<(?:!doctype html|html|body|head)\b", text[:5000]):
        return {"kind": "html", "html": text}
    return {"kind": "text", "text": text, "pages": [text], "by": "text"}


def pdf(data: bytes) -> dict:
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(data)
    try:
        pages = [doc[i].get_textpage().get_text_range() for i in range(len(doc))]
        if len("".join(pages).strip()) >= 40:
            return {"kind": "pdf", "pages": pages, "text": "\n".join(pages), "by": "pdf", "page_count": len(doc)}
        scanned = []
        for i in range(min(len(doc), OCR_PAGES)):  # no text layer: a scan
            buf = io.BytesIO()
            doc[i].render(scale=2).to_pil().save(buf, "PNG")
            scanned.append("\n".join(ocr(buf.getvalue())))
        return {"kind": "pdf", "pages": scanned, "text": "\n".join(scanned), "by": "ocr", "page_count": len(doc)}
    finally:
        doc.close()


def warm() -> bool:
    """Load the OCR engine now (about 8 s the first time in a process), so the first scan doesn't wait. False without RapidOCR."""
    global _engine
    try:
        from rapidocr import RapidOCR
    except ImportError:
        return False
    _engine = _engine or RapidOCR(params={"Global.log_level": "error"})
    return True


def boxes(image) -> tuple[list[dict], tuple[int, int]]:
    """Every text box RapidOCR reads in a picture: ([{text, score, px: [x0, y0, x1, y1]}], (width, height)). `image` is
    bytes, a path, a PIL image or an RGB array (a video frame). ([], size) without RapidOCR."""
    global _engine
    import numpy as np
    from PIL import Image, ImageOps
    if isinstance(image, (bytes, bytearray)):
        image = Image.open(io.BytesIO(image))
    elif isinstance(image, (str, bytes)) or hasattr(image, "read_bytes"):
        image = Image.open(image)
    if not isinstance(image, np.ndarray):
        image = np.array(ImageOps.exif_transpose(image).convert("RGB"))
    size = (int(image.shape[1]), int(image.shape[0]))
    try:
        from rapidocr import RapidOCR
    except ImportError:
        return [], size
    _engine = _engine or RapidOCR(params={"Global.log_level": "error"})
    r = _engine(image)
    if r is None or r.txts is None:
        return [], size
    return [{"text": t, "score": round(float(sc), 3),
             "px": [int(min(p[0] for p in b)), int(min(p[1] for p in b)), int(max(p[0] for p in b)), int(max(p[1] for p in b))]}
            for b, t, sc in zip(r.boxes, r.txts, r.scores)], size


def ocr(data: bytes) -> list[str]:
    """Text lines of a picture, top to bottom, left to right. RapidOCR (ONNX, CPU, same on Windows and macOS); Apple
    Vision on a Mac where RapidOCR isn't installed. [] when neither is there."""
    try:
        import rapidocr  # noqa: F401
    except ImportError:
        return _vision(data)
    found, _ = boxes(data)
    rows = sorted(((b["px"][1] + b["px"][3]) / 2, b["px"][0], b["px"][3] - b["px"][1], b["text"]) for b in found if b["score"] >= 0.5)
    lines, cur = [], []
    for y, x, h, t in rows:  # boxes whose middles sit within half a line's height are one line
        if cur and abs(y - cur[-1][0]) > max(h, cur[-1][2]) / 2:
            lines.append(" ".join(b[3] for b in sorted(cur, key=lambda b: b[1])))
            cur = []
        cur.append((y, x, h, t))
    if cur:
        lines.append(" ".join(b[3] for b in sorted(cur, key=lambda b: b[1])))
    return [spaced(ln) for ln in lines]


def spaced(line: str) -> str:
    """RapidOCR's English drops some spaces: 'ExampleSt, Tulsa,OK74135' → 'Example St, Tulsa, OK 74135', '10 Ib' → '10 lb'."""
    line = re.sub(r",(?=[A-Za-z0-9])", ", ", line)
    line = re.sub(r"\b([A-Z]{2})(\d{5})\b", r"\1 \2", line)
    line = re.sub(r"([a-z])(St|Ave|Rd|Dr|Ln|Blvd|Ct|Hwy|Apt)\b", r"\1 \2", line)
    return re.sub(r"(\d)\s?Ib\b", r"\1 lb", line)


def _vision(data: bytes) -> list[str]:
    import sys
    import tempfile
    if sys.platform != "darwin":
        return []
    from .. import photo
    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        f.write(data)
        f.flush()
        return photo.read_text(f.name)


def locate(text: str, value) -> str | None:
    """The line of `text` that states `value` (case and spacing ignored; a date in any of the usual ways), or None."""
    v = str(value or "").strip()
    if not v:
        return None
    forms = [v, v.split(",")[0]]
    if m := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", v):
        y, mo, d = m.groups()
        import calendar
        mn = calendar.month_name[int(mo)]
        forms = [f"{mo}/{d}/{y}", f"{int(mo)}/{int(d)}/{y}", f"{mn} {int(d)}, {y}", f"{mn[:3]} {int(d)}, {y}", f"{mo}-{d}-{y}", v]
    fold = lambda s: " ".join(s.lower().split())
    for line in text.splitlines():
        if any(fold(f) in fold(line) for f in forms if len(f) >= 3):
            return line.strip()
    return None


def _f(text: str, kind: str, value, by: str, where: str, quote_of=None) -> dict:
    q = locate(text, quote_of if quote_of is not None else value)
    return fact(kind, value, q, where, by)


def tlo(text: str, where: str) -> list[dict]:
    """A TLO report through intake.parse_tlo: every name, address (with dates), phone, email, relative (with their own
    city), associate, employer, vehicle and the physical description."""
    r, out = intake.parse_tlo(text), []
    if r.get("name"):
        out.append(_f(text, "name", r["name"], "tlo", where))
    if r.get("dob"):
        out.append(_f(text, "birth", r["dob"], "tlo", where))
    for a in r.get("aliases") or []:
        out.append(_f(text, "alias", a, "tlo", where))
    for i, a in enumerate(r.get("addresses") or []):
        out.append(_f(text, "address", {**a, "past": i > 0} if i else a, "tlo", where, a["address"]))
    for p in r.get("phones") or []:
        out.append(_f(text, "phone", p, "tlo", where, _phone_form(p)))
    for e in r.get("emails") or []:
        out.append(_f(text, "email", e, "tlo", where))
    for p in r.get("relatives") or []:
        v = {k: p[k] for k in ("name", "relation", "age", "city", "state") if p.get(k) is not None}
        pq = next((q for a in p.get("addresses") or [] if (q := locate(text, a))), None)  # the line naming their city
        out.append(_f(text, "associate" if p.get("kind") == "associate" else "relative", v, "tlo", where, p["name"])
                   | ({"place_quote": pq} if pq else {}))
    for e in r.get("employers") or []:
        city = ", ".join(x for x in (e.get("city"), e.get("state")) if x)
        pq = locate(text, f"{e.get('city')}, {e.get('state')}") if city else None
        out.append(_f(text, "employer", e["name"], "tlo", where) | ({"city": city} if city else {}) | ({"place_quote": pq} if pq else {}))
    for v in r.get("vehicles") or []:
        out.append(_f(text, "vehicle", v, "tlo", where, v.get("model") or v.get("make")))
    if any((r.get("physical") or {}).values()):
        out.append(fact("physical", {k: v for k, v in r["physical"].items() if v}, locate(text, "Height") or locate(text, "Race"),
                        where, "tlo"))
    return out


def _phone_form(e164: str) -> str:
    d = e164[-10:]
    return f"{d[3:6]}-{d[6:]}"  # "555-0143": in every way a phone is written


def looks_like_sheet(text: str) -> bool:
    """Two or more of a sheet's labels at the start of a line ("Claimant Name:", "Date of Loss:"): a sheet, a referral,
    a police report. Anything else is never read by the sheet's labels (they fire on JSON keys and prose)."""
    return sum(bool(re.search(rf"(?im)^\s*(?:{rx})\b[^\n:]{{0,12}}:", text)) for rx in intake.LABELS.values()) >= 2


def sheet(text: str, where: str) -> list[dict]:
    """An assignment sheet (or a police report, a letter) through intake.parse's labels: who, born, lives, the claim."""
    r, out = intake.parse(text), []
    kinds = {"name": "name", "dob": "birth", "address": "address", "claim_no": "case_number"}
    for f, kind in kinds.items():
        if r.get(f):
            v = {"address": r["address"], "city": r.get("city"), "state": r.get("state")} if f == "address" else r[f]
            out.append(_f(text, kind, v, "sheet", where, r[f]))
    claim = {f: r[f] for f in ("client", "adjuster", "injury_date", "limits", "alleged_injury", "claim_type", "insured") if r.get(f)}
    for f, v in claim.items():
        out.append(_f(text, "claim", {f: v}, "sheet", where, v))
    for p in r.get("phones") or []:
        out.append(_f(text, "phone", p, "sheet", where, _phone_form(p)))
    for e in r.get("emails") or []:
        out.append(_f(text, "email", e, "sheet", where))
    for p in r.get("people") or []:
        out.append(_f(text, "relative", {k: p[k] for k in ("name", "relation") if p.get(k)}, "sheet", where, p.get("name")))
    return out
