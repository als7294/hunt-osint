"""Text in photos and video frames, as facts: what it says, where it is in the picture, and a guess at what it is.

    extract.image_text(image) -> [fact]   image: bytes, a path, a PIL image or an RGB array (a video frame)

    fact = {kind: "text_in_image", value: {text, role, box, px, score, state?}, quote: the text, where: "ocr box …",
            confidence, by: "ocr"}
    role   plate (a licence plate; `state` when the plate shows its state's name), sign (street, highway, traffic),
           business_name (a storefront, a van, a sign with a business word), shirt (team, school or race wording),
           document (a page of labelled fields), screen (a phone or app screenshot), other
    box    [x0, y0, x1, y1] as fractions of the picture's width and height; px the same in pixels

The role is a guess from the words and their layout, never from what the picture shows: the ai session matches
vehicles by `plate`, the research session places photos by `sign` and `business_name`. RapidOCR on CPU: about 0.2 s for
a 640-pixel frame. Describe, never interpret: the text is what the picture shows, as read.
"""

import re

from . import docs
from .schema import fact

STATES = ("alabama alaska arizona arkansas california colorado connecticut delaware florida georgia hawaii idaho illinois "
          "indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan minnesota mississippi missouri "
          "montana nebraska nevada ohio oklahoma oregon pennsylvania tennessee texas utah vermont virginia washington "
          "wisconsin wyoming").split() + ["new hampshire", "new jersey", "new mexico", "new york", "north carolina",
                                          "north dakota", "rhode island", "south carolina", "south dakota", "west virginia"]
PLATE_WORDS = re.compile(r"(?i)\b(sunshine state|land of lincoln|lone star|empire state|great lakes|garden state|"
                         r"famous potatoes|native america|grand canyon|evergreen state|dealer|tag|plate)\b")
SCREEN = re.compile(r"(?i)^(follow(ing)?|message|reply|share|send|likes?|comments?|repost|\d{1,2}:\d{2}(\s?[ap]m)?|\d{1,3}%|"
                    r"view all \d+ comments|add a comment.*|liked by .*|[\d.,]+[km]? (likes|views|followers)|@[\w.]+|"
                    r"\d+[smhdw]|home|search|reels|inbox|profile)$")
SIGN = re.compile(r"(?i)\b(st|street|ave|avenue|rd|road|blvd|dr|drive|ln|lane|hwy|highway|pkwy|parkway|exit|interstate|"
                  r"i-\d+|us[- ]\d+|sr[- ]\d+|speed limit|stop|yield|one way|do not enter|no parking|north|south|east|west|"
                  r"mile|miles|city limits?|welcome to|population)\b")
BUSINESS = re.compile(r"(?i)\b(llc|inc|co|corp|company|moving|movers|gym|fitness|crossfit|cafe|coffee|bar|grill|pizza|"
                      r"bank|church|market|salon|barber|auto|motors|dental|smiles|hotel|motel|inn|restaurant|bakery|store|"
                      r"shop|pharmacy|clinic|hospital|garage|tire|plumbing|roofing|construction|realty|insurance|diner|"
                      r"tavern|brewing|brewery|deli|grocery|mart|outlet|studio|academy|daycare|storage)\b")
SHIRT = re.compile(r"(?i)\b(university|college|athletics|varsity|team|est\.?\s*\d{4}|high school|marathon|half marathon|"
                   r"5k|10k|finisher|crew|rowing|football|baseball|soccer|softball|basketball|wrestling|cheer|"
                   r"class of \d{4}|alumni|staff|volunteer|security)\b")
DOC_LABEL = re.compile(r"^[A-Za-z][\w .#/'-]{1,30}:\s*\S")


def _plate(text: str) -> bool:
    """'DVL 4821', 'QRT-58K', '7ABC123': 5-8 letters and digits, both kinds, at most one space or dash."""
    t = text.strip().upper()
    core = re.sub(r"[\s·•-]", "", t)
    return (bool(re.fullmatch(r"[A-Z0-9]{5,8}", core)) and bool(re.search(r"\d", core)) and bool(re.search(r"[A-Z]", core))
            and len(re.findall(r"[\s·•-]", t)) <= 1 and not re.fullmatch(r"\d{1,2}:\d{2}.*", t))


def _near(a: list[int], b: list[int], w: int, h: int) -> bool:
    """b is within a plate's reach of a (a state name printed above or below the plate's characters)."""
    ax, ay = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    bx, by = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    ah = max(a[3] - a[1], 1)
    return abs(ax - bx) <= max(a[2] - a[0], ah * 3) and abs(ay - by) <= ah * 2.5


def roles(found: list[dict], size: tuple[int, int]) -> list[dict]:
    """Each box with its role (and a plate's state). The whole picture first: a screenshot or a document page."""
    w, h = size
    texts = [b["text"].strip() for b in found]
    screen = sum(bool(SCREEN.fullmatch(t)) for t in texts) >= 2
    document = not screen and len(found) >= 6 and sum(bool(DOC_LABEL.match(t)) for t in texts) >= 3
    heights = sorted(b["px"][3] - b["px"][1] for b in found)
    tall = heights[int(len(heights) * 0.75)] if heights else 0
    out = []
    for b in found:
        t = b["text"].strip()
        role = "screen" if screen else "document" if document else None
        if not role:
            if _plate(t) and not SIGN.search(t):  # "EXIT 231" has a plate's shape and a sign's word
                role = "plate"
            elif t.lower() in STATES or PLATE_WORDS.search(t):
                role = "plate_state"
            elif SHIRT.search(t):
                role = "shirt"
            elif BUSINESS.search(t):
                role = "business_name"
            elif SIGN.search(t):
                role = "sign"
            elif len(found) <= 6 and (b["px"][3] - b["px"][1]) >= tall and t.isupper() and len(t) >= 4 and re.search(r"[A-Z]{3}", t):
                role = "business_name"  # the biggest capitals in a photo with little text: most often a name on a sign or van
            else:
                role = "other"
        out.append({**b, "role": role})
    for b in out:  # big capitals beside a sign's words are that sign ("WELCOME TO" / "OCALA"), not a business's name
        if b["role"] == "business_name" and not BUSINESS.search(b["text"]) and \
                any(x["role"] == "sign" and _near(x["px"], b["px"], w, h) for x in out if x is not b):
            b["role"] = "sign"
    used = set()
    for b in out:  # a plate's state: its name printed next to the characters (kept on the plate, not as its own box)
        if b["role"] == "plate":
            st = next((x for x in out if x["role"] == "plate_state" and _near(b["px"], x["px"], w, h)), None)
            if st:
                b["state"] = st["text"].strip().title()
                used.add(id(st))
    return [{**b, "role": "sign" if SIGN.search(b["text"]) else "other"} if b["role"] == "plate_state" else b
            for b in out if id(b) not in used]


def _tiles(image) -> list[dict]:
    """A second, finer read: four overlapping quarters, each enlarged 2x, boxes mapped back to the picture. Reads a plate
    90 pixels wide in a 1280-pixel frame that the whole-picture read misses (about 4x the time)."""
    import numpy as np
    from PIL import Image
    im = Image.fromarray(image) if isinstance(image, np.ndarray) else image
    W, H = im.size
    tw, th = W // 2 + W // 8, H // 2 + H // 8
    out = []
    for tx in (0, W - tw):
        for ty in (0, H - th):
            tile = im.crop((tx, ty, tx + tw, ty + th))
            found, _ = docs.boxes(tile.resize((tw * 2, th * 2), Image.LANCZOS))
            out += [{**b, "px": [tx + b["px"][0] // 2, ty + b["px"][1] // 2, tx + b["px"][2] // 2, ty + b["px"][3] // 2]} for b in found]
    return out


def _merge(boxes: list[dict]) -> list[dict]:
    """One box per text where passes or tiles overlap: the surest read."""
    key = lambda t: re.sub(r"[^A-Z0-9]", "", t.upper())
    out = []
    for b in sorted(boxes, key=lambda b: -b["score"]):
        same = lambda o: key(o["text"]) == key(b["text"]) or key(b["text"]) in key(o["text"])
        overlap = lambda o: not (b["px"][2] < o["px"][0] or o["px"][2] < b["px"][0] or b["px"][3] < o["px"][1] or o["px"][3] < b["px"][1])
        if not any(same(o) and overlap(o) for o in out):
            out.append(b)
    return out


def image_text(image, min_score: float = 0.5, fine: bool = False) -> list[dict]:
    """The text in a photo or a video frame as facts (see the module's docstring). [] without RapidOCR.
    `fine` adds a tiled read for small text (a far plate, a plate's state line): ~0.85 s a 1280-pixel frame instead of ~0.2."""
    import io

    import numpy as np
    from PIL import Image, ImageOps
    if isinstance(image, (bytes, bytearray)):
        image = Image.open(io.BytesIO(image))
    elif isinstance(image, str) or hasattr(image, "read_bytes"):
        image = Image.open(image)
    if not isinstance(image, np.ndarray):
        image = ImageOps.exif_transpose(image).convert("RGB")
    found, (w, h) = docs.boxes(np.array(image) if not isinstance(image, np.ndarray) else image)
    if fine:
        found = _merge(found + _tiles(image))
    out = []
    for b in roles([b for b in found if b["score"] >= min_score and b["text"].strip()], (w, h)):
        x0, y0, x1, y1 = b["px"]
        v = {"text": b["text"].strip(), "role": b["role"], "box": [round(x0 / w, 3), round(y0 / h, 3), round(x1 / w, 3), round(y1 / h, 3)],
             "px": b["px"], "score": b["score"], **({"state": b["state"]} if b.get("state") else {})}
        out.append(fact("text_in_image", v, v["text"], f"ocr box {x0},{y0},{x1},{y1}", "ocr", round(min(0.6, b["score"]), 2)))
    return out
