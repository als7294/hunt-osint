"""Vehicles and routines from an account's posts, as facts for "build a profile": what the posts say, never what it means.

    extract.vehicles(posts) -> [fact]   kind "vehicle"
    extract.routines(posts) -> [fact]   kind "routine"

posts   [{url, posted_at, text, location?, slide_text?, transcript?, image_text?: [text_in_image values or facts]}]
        text, slide text and a transcript are all read as words the post says; location is the post's check-in

vehicle {type, make, model, year, colour, event, mine, plate, state, words}: one per vehicle a post names ("my new R6",
        "the Tacoma", "'19 Civic", "the Harley"), with what the post says happened to it (bought, sold, for sale, crashed,
        repaired) and the post's date; a plate read in the post's photos (image_text role plate) with its state.
routine {what, days, time, end, place, count, first, last, said}: something the posts say is regular ("every Sunday at
        10", "gym at 6", "night shift 7p-7a", "Tuesday league night"), or a place checked in at three times or more
        across two months or more (said False, what "visits"). A time is kept as said: "at 7" is 7:00, never a guess at
        morning or evening; 24-hour only when the post says am or pm.
Each fact: quote (the post's words), url, date (the post's date; a repeated place: the last visit), about "subject".
"""

import re
from collections import defaultdict

from .schema import fact

_M = "motorcycle"
MODELS = {  # model (as people write it) → (make, type); trims and engine sizes after it are kept in `words`
    "Yamaha": (_M, "r1 r3 r6 r7 yzf-r6 yzf-r1 mt-07 mt-09 mt-10 fz-07 fz-09 bolt v star vstar"),
    "Honda": ("car", "civic accord fit insight"), "Honda ": ("suv", "cr-v crv pilot hr-v passport"), "Honda  ": ("truck", "ridgeline"),
    "Honda   ": (_M, "cbr600rr cbr1000rr cbr500r cbr grom rebel shadow africa twin goldwing gold wing"),
    "Toyota": ("car", "camry corolla prius avalon supra"), "Toyota ": ("truck", "tacoma tundra"),
    "Toyota  ": ("suv", "rav4 4runner highlander sequoia land cruiser"), "Toyota   ": ("van", "sienna"),
    "Ford": ("truck", "f-150 f150 f-250 f250 f-350 ranger maverick"), "Ford ": ("car", "mustang focus fusion fiesta taurus"),
    "Ford  ": ("suv", "explorer escape bronco expedition edge"),
    "Chevrolet": ("truck", "silverado colorado"), "Chevrolet ": ("suv", "tahoe suburban equinox traverse blazer trailblazer"),
    "Chevrolet  ": ("car", "camaro corvette malibu impala cruze"), "GMC": ("truck", "sierra canyon"), "GMC ": ("suv", "yukon acadia"),
    "Ram": ("truck", "ram 1500 ram 2500"), "Dodge": ("car", "charger challenger dart"), "Dodge ": ("suv", "durango"),
    "Jeep": ("suv", "wrangler grand cherokee cherokee compass renegade"), "Jeep ": ("truck", "gladiator"),
    "Nissan": ("car", "altima sentra maxima versa 350z 370z gt-r"), "Nissan ": ("suv", "rogue pathfinder murano kicks armada"),
    "Nissan  ": ("truck", "frontier titan"), "Hyundai": ("car", "elantra sonata accent"), "Hyundai ": ("suv", "tucson santa fe palisade"),
    "Kia": ("car", "soul optima forte k5 stinger"), "Kia ": ("suv", "sorento sportage telluride"),
    "Subaru": ("car", "wrx impreza legacy brz"), "Subaru ": ("suv", "outback forester crosstrek ascent"),
    "Tesla": ("car", "model 3 model s cybertruck"), "Tesla ": ("suv", "model y model x"),
    "Volkswagen": ("car", "jetta golf gti passat beetle"), "Volkswagen ": ("suv", "tiguan atlas"),
    "Mazda": ("car", "miata mazda3 mazda6 mx-5"), "Mazda ": ("suv", "cx-5 cx-30 cx-9"),
    "Harley-Davidson": (_M, "road king street glide road glide sportster fat boy softail iron 883 low rider fat bob street bob heritage"),
    "Kawasaki": (_M, "ninja z900 z650 vulcan klr versys"), "Suzuki": (_M, "gsx-r gsxr gixxer hayabusa sv650 v-strom boulevard"),
    "Ducati": (_M, "panigale monster scrambler multistrada diavel"), "KTM": (_M, "duke rc390 690"),
    "Triumph": (_M, "bonneville street triple speed triple tiger"), "Indian": (_M, "scout chief chieftain"),
}
MODEL = {}
for make, (typ, names) in MODELS.items():
    words = names.split()
    i = 0
    while i < len(words):  # "road king", "model 3", "land cruiser": two-word models listed as two words
        two = " ".join(words[i:i + 2])
        if two in ("road king", "street glide", "road glide", "fat boy", "iron 883", "low rider", "fat bob", "street bob", "land cruiser",
                   "grand cherokee", "santa fe", "model 3", "model s", "model y", "model x", "gold wing", "africa twin",
                   "v star", "street triple", "speed triple", "ram 1500", "ram 2500"):
            MODEL[two], i = (make.strip(), typ), i + 2
        else:
            MODEL[words[i]], i = (make.strip(), typ), i + 1
MAKES = {"harley": ("Harley-Davidson", _M), "harley-davidson": ("Harley-Davidson", _M), "yamaha": ("Yamaha", _M),
         "kawasaki": ("Kawasaki", _M), "ducati": ("Ducati", _M), "suzuki": ("Suzuki", None), "honda": ("Honda", None),
         "toyota": ("Toyota", None), "ford": ("Ford", None), "chevy": ("Chevrolet", None), "chevrolet": ("Chevrolet", None),
         "jeep": ("Jeep", "suv"), "nissan": ("Nissan", None), "dodge": ("Dodge", None), "gmc": ("GMC", None),
         "subaru": ("Subaru", None), "tesla": ("Tesla", None), "bmw": ("BMW", None), "mercedes": ("Mercedes-Benz", None),
         "audi": ("Audi", None), "lexus": ("Lexus", None), "hyundai": ("Hyundai", None), "kia": ("Kia", None),
         "mazda": ("Mazda", None), "volkswagen": ("Volkswagen", None), "vw": ("Volkswagen", None), "ktm": ("KTM", _M),
         "triumph": ("Triumph", _M), "indian": ("Indian", _M)}
GENERIC = {"bike": _M, "motorcycle": _M, "motorbike": _M, "truck": "truck", "pickup": "truck", "car": "car", "suv": "suv",
           "jeep": "suv", "van": "van", "minivan": "van"}
_MOD = "|".join(sorted((re.escape(m) for m in MODEL), key=len, reverse=True))
_MAK = "|".join(sorted((re.escape(m) for m in MAKES), key=len, reverse=True))
YEAR = r"(?:(?:19|20)\d\d|['’]\d\d)"
COLOURS = ("black white silver grey gray red blue green yellow orange purple brown gold tan beige maroon burgundy navy teal "
           "matte pink bronze").split()
_COL = "|".join(COLOURS)
MENTION = re.compile(rf"(?i)(?<![\w-])(?:({_COL})\s+)?(?:({YEAR})\s+)?(?:({_MAK})\s+)?({_MOD})(?:\s+(\d{{3,4}}))?(?![\w-])"
                     rf"|(?<![\w-])(?:(?:my|the|our|his|her|new|old)\s+(?:new\s+|old\s+)?)(?:({_COL})\s+)?(?:({YEAR})\s+)?({_MAK})(?![\w-])"
                     rf"(?!\s+(?:{_MOD})(?![\w-]))")  # "the Honda Pilot": the make and model read together, not "the Honda" alone
BIKE = re.compile(rf"(?i)\b(?:my|the|our|new|old)\s+(?:new\s+|old\s+)?(?:({_COL})\s+)?({'|'.join(GENERIC)})\b")
EVENTS = [  # what the post says happened, nearest word before the vehicle (else after it, in the same sentence)
    ("for sale", r"selling|for sale|up for sale|anyone want to buy|dm (?:me )?if interested"),
    ("sold", r"sold|traded in|traded|said goodbye to|let go of"),
    ("bought", r"bought|picked up|just got|got (?:my|a|me a)|purchased|brought home|new to me|took delivery of|first motorcycle|first car"),
    ("crashed", r"crashed|wrecked|totaled|totalled|laid (?:it|the bike|her|him) down|rear[- ]ended|t-?boned|accident|hit by|got hit"),
    ("repaired", r"back from the shop|fixed|repaired|rebuilt|new (?:tires|brakes|engine|transmission)"),
]
EVENT = re.compile("(?i)\\b(" + "|".join(f"(?P<e{i}>{rx})" for i, (_, rx) in enumerate(EVENTS)) + ")\\b")
MINE = re.compile(r"(?i)\b(my|i|i'm|i've|me|mine|our|we)\b")
# Model names that are never everyday words: alone they name a vehicle. Every other model ("Fit", "Focus", "Golf",
# "Edge", "Ranger", "Tahoe", "Charger") needs its make, its year or an engine size beside it, or "my/the/new …" in a
# post that talks about a vehicle (CONTEXT).
SAFE = set("""civic? camry corolla prius tacoma silverado wrangler altima sentra elantra sorento sportage jetta passat tiguan miata
camaro corvette cruze crosstrek impreza wrx brz rav4 4runner road king street glide road glide sportster softail hayabusa gixxer
gsxr gsx-r panigale multistrada diavel versys grom cbr goldwing""".replace("?", "").split()) | {"road king", "street glide", "road glide"}
CONTEXT = re.compile(r"(?i)\b(car|truck|bike|motorcycle|ride|riding|rode|drive|driving|drove|engine|miles|mpg|tires?|wheels|rims|"
                     r"oil change|dealership|dealer|mods?|exhaust|turbo|horsepower|hp|\d{3,4}\s?cc|garage|mechanic|shop|lifted|"
                     r"paint job|wrap|detail(?:ed|ing)?|road trip|parked|towed|title|financed|paid off)\b|[🏍🚗🚙🛻🏎]")
VEHICLE_EVENT = re.compile(r"(?i)\b(sold|selling|for sale|traded|bought|picked up|purchased|crashed|wrecked|totaled|rear[- ]ended|"
                           r"back from the shop|repaired|new to me|first (?:car|truck|motorcycle|bike))\b")


def _norm(p: dict) -> dict:
    """A post as posts.list_posts gives it (its post_extra under "extra": slide_text, facts, transcripts, a place tag) or
    already flat: one shape for both readers."""
    x = p.get("extra") or {}
    return {**p, "slide_text": p.get("slide_text") or x.get("slide_text"),
            "transcript": p.get("transcript") or " ".join(str(t) for t in (x.get("transcripts") or {}).values())
            or "\n".join(str(line[1]) for lines in (x.get("transcript_times") or {}).values() for line in lines) or None,
            "location": p.get("location") or x.get("location") or x.get("place"),
            "image_text": p.get("image_text") or [f for f in x.get("facts") or [] if f.get("kind") == "text_in_image"]}


def _words(p: dict) -> str:
    parts = [p.get("text"), p.get("slide_text") if isinstance(p.get("slide_text"), str) else " ".join(p.get("slide_text") or []),
             p.get("transcript") if isinstance(p.get("transcript"), str) else None]
    return " \n".join(str(x) for x in parts if x)


def _year(y: str | None) -> str | None:
    if not y:
        return None
    y = y.strip("'’")
    return y if len(y) == 4 else f"{'20' if int(y) <= 40 else '19'}{y}"


def vehicles(posts: list[dict]) -> list[dict]:
    out = []
    posts = [_norm(p) for p in posts]
    for p in posts:
        text, url, date = _words(p), p.get("url") or "", (p.get("posted_at") or "")[:10] or None
        found = []  # [start, end, value]
        for m in MENTION.finditer(text):
            if m[4]:
                make, typ = MODEL[m[4].lower()]
                if m[3] and MAKES[m[3].lower()][0] != make:
                    continue  # "Honda R6": not a model of that make
                owned = re.search(r"(?i)\b(?:my|the|our|his|her|new|old|a|an)\s+(?:new\s+|old\s+)?$", text[max(0, m.start() - 12):m.start()])
                if not (m[3] or m[2] or m[5] or m[4].lower() in SAFE or re.search(r"[\d-]", m[4]) and not m[4].lower().startswith("model ")
                        or owned and (CONTEXT.search(text) or VEHICLE_EVENT.search(text))):
                    continue  # "Fit check", "Golf with dad", "Edge of the world": a word, not a vehicle
                model = m[4].upper() if len(m[4]) <= 3 else m[4].title() if m[4].isalpha() or " " in m[4] else m[4].upper()
                model = {"F150": "F-150", "Crv": "CR-V", "Cr-V": "CR-V", "Gsxr": "GSX-R", "Gixxer": "GSX-R"}.get(model, model)
                v = {"type": typ, "make": make, "model": model + (f" {m[5]}" if m[5] else ""), "year": _year(m[2]), "colour": (m[1] or "").lower() or None}
            else:
                if m[8].lower() in ("indian", "triumph", "mercedes", "ford", "dodge") and not (CONTEXT.search(text) or VEHICLE_EVENT.search(text)):
                    continue  # "my Indian food", "our triumph": a word, unless the post talks about a vehicle
                make, typ = MAKES[m[8].lower()]
                v = {"type": typ, "make": make, "model": None, "year": _year(m[7]), "colour": (m[6] or "").lower() or None}
            found.append([m.start(), m.end(), v])
        for m in BIKE.finditer(text):  # "laid the bike down": the post's vehicle, when it names one
            if not any(a <= m.start(2) < b for a, b, _ in found):
                found.append([m.start(), m.end(), {"type": GENERIC[m[2].lower()], "make": None, "model": None, "year": None,
                                                   "colour": (m[1] or "").lower() or None, "_generic": True}])
        found.sort(key=lambda x: x[0])
        merged = []
        for x in [x for x in found if not x[2].get("_generic")]:  # "Got the Harley back … Road King's purring": one vehicle
            same = next((y for y in merged if x[2]["make"] and y[2]["make"] == x[2]["make"]
                         and (not x[2]["model"] or not y[2]["model"] or y[2]["model"] == x[2]["model"])), None)
            if same:
                for k, val in x[2].items():
                    if val and not same[2].get(k):
                        same[2][k] = val
                same.append((x[0], x[1]))
            else:
                merged.append(x)
        for g in [x for x in found if x[2].get("_generic")]:  # "laid the bike down … R6 not so much": the post's named bike
            fits = [y for y in merged if y[2]["type"] in (g[2]["type"], None)]
            if fits:
                y = min(fits, key=lambda y: abs(y[0] - g[0]))
                y.append((g[0], g[1]))
                y[0] = min(y[0], g[0])
                y[2]["colour"] = y[2]["colour"] or g[2]["colour"]
        merged.sort(key=lambda x: x[0])
        claimed = set()
        for x in merged:  # a colour after the vehicle, in its own clause ("my new R6 today, blue and black")
            if not x[2]["colour"]:
                nxt = min([y[0] for y in merged if y[0] > x[0]] + [len(text)])
                tail = text[x[1]: min(nxt, x[1] + 60)]
                tail = re.split(r"[.!?\n]", tail)[0]
                if (c := re.search(rf"(?i)\b({_COL})\b", tail)) and c.start() + x[1] not in claimed:
                    x[2]["colour"] = c[1].lower()
                    claimed.add(c.start() + x[1])
        events = [(m.start(), next(EVENTS[i][0] for i in range(len(EVENTS)) if m[f"e{i}"])) for m in EVENT.finditer(text)]
        for n, x in enumerate(merged):
            spans = [(x[0], x[1])] + [s for s in x[3:]]
            prev_end = merged[n - 1][1] if n else 0
            before = [e for e in events if prev_end <= e[0] < x[0]]
            after = [e for e in events if e[0] >= x[1] and (n + 1 == len(merged) or e[0] < merged[n + 1][0])
                     and not re.search(r"[.!?\n]", text[x[1]:e[0]])]
            in_post = [e for e in events if len(merged) == 1]  # one vehicle in the post: the post's event is its event
            ev = (before[-1] if before else after[0] if after else in_post[0] if in_post else (None, None))[1]
            v = {k: val for k, val in x[2].items() if not k.startswith("_")}
            if not v.get("make") and not v.get("model"):
                continue
            v |= {"event": ev, "mine": bool(MINE.search(text)), "date": date,
                  "words": " ".join(text[a:b] for a, b in spans if b > a)[:80]}
            out.append(fact("vehicle", v, text[:300], f"post {url}", "text", 0.75 if v["model"] else 0.6) | {"url": url, "date": date, "about": "subject"})
        trade = re.search(rf"(?i)traded(?: in)?\s+(?:my|the|our)?\s*.+?\s+for\s+", text)
        if trade:  # "traded in the Altima for a white Wrangler": the second one is the one they got
            got = [f for f in out[-len(merged):] if f["url"] == url and text.find(f["value"]["words"].split()[-1]) > trade.end() - 1]
            for f in got:
                f["value"]["event"] = "bought"
        for it in p.get("image_text") or []:  # a plate read in the post's own photos
            v = it.get("value", it)
            if v.get("role") == "plate":
                out.append(fact("vehicle", {"type": None, "make": None, "model": None, "year": None, "colour": None, "event": None,
                                            "mine": None, "plate": v["text"], "state": v.get("state"), "date": date,
                                            "words": v["text"]}, v["text"], f"photo in post {url}", "ocr", 0.6)
                           | {"url": url, "date": date, "about": "unknown"})
    return out


DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_DAY = r"(?:mon|tues|tue|wednes|wed|thurs|thu|fri|satur|sat|sun)(?:day)?s?"
ACTS = {  # what people say they do regularly → the routine's `what`
    "gym": r"gym|workout|work out|lifting|lift|crossfit|weights|leg day|5am crew|6am crew", "church": r"church|mass|service|bible study|worship",
    "yoga": r"yoga|pilates|barre", "run": r"run|running|jog|5k club|run club", "ride": r"ride|riding|rides",
    "league": r"league(?: night)?", "basketball": r"basketball|hoops", "soccer": r"soccer|futbol", "golf": r"golf|tee time",
    "softball": r"softball|baseball", "bowling": r"bowling", "practice": r"practice", "class": r"class|classes",
    "farmers market": r"farmers'? market", "brunch": r"brunch", "date night": r"date night", "game night": r"game night",
    "work shift": r"night shift|day shift|swing shift|graveyard|doubles?|shifts?|on call|\d\s*on\s*\d\s*off|clock(?:ed)? in",
    "swim": r"swim|swimming|laps", "fishing": r"fishing", "volunteer": r"volunteer(?:ing)?", "choir": r"choir",
}
_ACT = re.compile(r"(?i)\b(" + "|".join(f"(?P<a{i}>{rx})" for i, rx in enumerate(ACTS.values())) + r")\b")
_DAYS = "|".join(DAYS)
REGULAR = re.compile(rf"(?i)\b(every (?:single )?(?:day|morning|night|evening|week|weekend|weekday|{_DAYS})|each (?:day|week|morning|{_DAYS})|"
                     rf"weekly|daily|never miss(?:es)?|religiously|same (?:time|table|spot|place) as always|(?:{_DAYS})s|"
                     rf"(?:{_DAYS}) (?:mornings|nights|evenings|afternoons)|\d\s*on\s*\d\s*off)\b")
TIME = re.compile(r"(?i)(?:\bat\s+|@\s*|\b)(\d{1,2})(?::(\d\d))?\s*(am|pm|a\.m\.|p\.m\.|a|p)?(?:\s*(?:-|–|to)\s*(\d{1,2})(?::(\d\d))?\s*(am|pm|a|p)?)?\b")
VENUE = re.compile(r"\bat\s+((?:the\s+)?[A-Z][\w'&.-]*(?:\s+[A-Z][\w'&.-]*){0,4})")
VENUE_WORDS = {"gym": r"fitness|gym|crossfit|athletic club|ymca", "church": r"church|fellowship|chapel|cathedral|parish|ministries",
               "bowling": r"lanes|bowl", "yoga": r"yoga|lotus|pilates"}


def _clock(h, m, ap) -> str:
    h, m, ap = int(h), int(m or 0), (ap or "").lower().replace(".", "")
    if ap.startswith("p") and h < 12:
        h += 12
    elif ap.startswith("a") and h == 12:
        h = 0
    return f"{h}:{m:02d}"


def routines(posts: list[dict]) -> list[dict]:
    out = []
    posts = [_norm(p) for p in posts]
    for p in posts:
        text, url, date = _words(p), p.get("url") or "", (p.get("posted_at") or "")[:10] or None
        for sent in re.split(r"(?<=[.!?])\s+|\n", text):
            acts = [(m.start(), next(k for i, k in enumerate(ACTS) if m[f"a{i}"])) for m in _ACT.finditer(sent)]
            days = [d for d in DAYS if re.search(rf"(?i)\b{d}s?\b", sent)]
            regular = REGULAR.search(sent)
            near_day = any(re.search(rf"(?i)\b{d}s?\b(?:\W+\w+){{0,2}}?\W+(?:{ACTS[a]})\b|\b(?:{ACTS[a]})\b(?:\W+\w+){{0,2}}?\W+{d}s?\b", sent)
                           for d in days for _, a in acts)  # "Sunday ride", "Tuesday league night", "yoga on Mondays"
            hours = any(a == "work shift" for _, a in acts) and any(m[4] for m in TIME.finditer(sent))  # "doubles, 6am to 6pm"
            if not acts or not (regular or near_day or hours):
                continue  # one gym post is not a routine: the post must say it's regular, or tie a day to it
            what = acts[0][1]
            t = next((m for m in TIME.finditer(sent) if (m[3] or re.match(r"(?i)\s*(?:at|@)", sent[m.start():m.start() + 4])
                                                          or m[4] or re.match(r"\d{1,2}\s*(?:am|pm|a|p)\b", m[0].strip(), re.I))
                      and not re.match(r"\d\s*on\s*\d", sent[m.start():].lstrip("at @")) and int(m[1]) <= 24), None)
            # "5am crew": the time is said with am/pm or after "at"; "4 on 3 off" is a rota, not a time
            if what == "work shift" and not (t or re.search(r"\d\s*on\s*\d\s*off", sent)):
                continue  # "Shift happens": a shift is a routine when the post gives its hours or its rota
            place = next((v[1].rstrip(".,!?;:") for v in VENUE.finditer(sent) if not re.match(r"\d", v[1]) and v[1].split()[0].lower() not in ("the",)), None)
            if not place and p.get("location") and regular:
                place = p["location"]
            v = {"what": what, "days": days, "time": _clock(t[1], t[2], t[3]) if t else None,
                 "end": _clock(t[4], t[5], t[6]) if t and t[4] else None, "place": place, "count": 1, "first": date, "last": date,
                 "said": True, "words": sent.strip()[:120]}
            out.append(fact("routine", v, sent.strip()[:300], f"post {url}", "text", 0.7 if regular else 0.5)
                       | {"url": url, "date": date, "about": "subject"})
    seen = defaultdict(list)  # check-ins at one place across months
    for p in posts:
        if p.get("location") and p.get("posted_at"):
            seen[p["location"]].append(p)
    for place, ps in seen.items():
        months = {str(p["posted_at"])[:7] for p in ps}
        if len(ps) >= 3 and len(months) >= 2:
            ps = sorted(ps, key=lambda p: p["posted_at"])
            import datetime as _dt
            wd = sorted({DAYS[_dt.date.fromisoformat(p["posted_at"][:10]).weekday()].title() for p in ps})
            v = {"what": "visits", "days": wd if len(wd) == 1 else [], "time": None, "end": None, "place": place, "count": len(ps),
                 "first": ps[0]["posted_at"][:10], "last": ps[-1]["posted_at"][:10], "said": False,
                 "words": f"checked in at {place} in {len(ps)} posts"}
            out.append(fact("routine", v, f"{len(ps)} posts tagged {place}, {v['first']} to {v['last']}", "check-ins", "text", 0.7)
                       | {"url": ps[-1].get("url") or "", "date": v["last"], "about": "subject", "urls": [p.get("url") for p in ps]})
    for f in out:  # names said with a capital: "Sunday" kept as the post wrote it
        f["value"]["days"] = [d.title() for d in f["value"]["days"]]
    return out
