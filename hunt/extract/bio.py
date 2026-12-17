"""A profile's bio or About text, line by line: the investigator reads it first, and one line often holds several leads.

    extract.bio(text, url="", site="") -> [fact]

  account   {platform, handle, followers?}: a cross-link to the same person elsewhere ("TikTok 300k+ @dorian.makes",
            "YT: kestrelshoots", "IG @erin.vh.pb", tiktok.com/@x)
  employer  "vellworks.shop" / "Example Smiles" (fact.handle when written as @x), with job_title from the same line
            ("Web Developer - @vellworks.shop", "Photographer @ Lumen Example Studio", "CEO & founder of @erinvhfitness")
  degree    {degree, field?, year?}: "B.C.S in Film", "BFA Photography '19", "MSN, RN"
  school    {name, level, field?, from?, to?, current?}: Facebook's About ("Studies Nursing at X 2022 - Present", "Went to
            X High School", "Class of 2003"); a high school's town as a place lead (role school) from the town in its
            name, looked up in the offline city list Hunt already ships (reverse_geocoder), never online
  link      a personal site or a link-in-bio page; mention: any @handle left over (a cause, an org, a friend)
  place     "Plano TX", "Lives in …", "From …" (the text readers)
"""

import csv
import re
from functools import lru_cache

from .. import profile
from . import places as placesmod, text as textmod
from .schema import fact

PLATFORMS = {"tiktok": "tiktok", "tik tok": "tiktok", "tt": "tiktok", "ig": "instagram", "insta": "instagram",
             "instagram": "instagram", "yt": "youtube", "youtube": "youtube", "snap": "snapchat", "snapchat": "snapchat",
             "sc": "snapchat", "👻": "snapchat", "twitter": "x", "twitch": "twitch", "fb": "facebook", "facebook": "facebook",
             "threads": "threads", "linkedin": "linkedin", "pinterest": "pinterest", "soundcloud": "soundcloud",
             "spotify": "spotify", "venmo": "venmo", "cashapp": "cashapp", "strava": "strava", "bsky": "bluesky", "bluesky": "bluesky"}
ACCOUNT = re.compile(r"(?i)(?<![\w@])(" + "|".join(sorted(map(re.escape, PLATFORMS), key=len, reverse=True)) + r")(?![\w])"
                     r"\s*(?:[:\-–|]\s*)?(?:([\d.,]+\s?[km]?\+?)\s*(?:followers)?\s*)?(?:[:\-–]\s*)?@?([A-Za-z0-9_][\w.]{1,29})")
HOSTS = {"tiktok.com": "tiktok", "instagram.com": "instagram", "youtube.com": "youtube", "twitch.tv": "twitch", "x.com": "x",
         "twitter.com": "x", "facebook.com": "facebook", "threads.net": "threads", "snapchat.com": "snapchat"}
HOST_URL = re.compile(r"(?i)\b(?:https?://)?(?:www\.)?(" + "|".join(map(re.escape, HOSTS)) + r")/(?:add/|c/|channel/)?@?([\w.]{2,30})")
TITLE = r"[A-Z][\w&.'/+-]*(?:\s+(?:&|and|[A-Z][\w&.'/+-]*|of|de|in|[a-z]+(?=\s+(?:at|@|-|–|of)\s)))*"
JOB = re.compile(rf"^\s*({TITLE}(?:\s+&\s+[a-z]+)?)\s*(?:-|–|—|\||@|\bat\b|\bof\b|\bfor\b)\s*(@?[A-Za-z0-9][\w.&' -]{{1,40}}?)\s*$")
CAUSE = re.compile(r"(?i)^(?:proud\s+)?(volunteer|ambassador|member|supporter|fan|friend|board member|advocate|proud)\b")
NOT_TITLE = re.compile(r"(?i)^(lives|from|went|studied|studies|works|worked|goes|attended|attends|class|born|married|in a|mom|dad|"
                       r"wife|husband|follow|dm|link|email|call|text|booking|bookings|tiktok|ig|yt|snap|insta|instagram|youtube)\b")
DEGREE = re.compile(r"(?<![\w.])(B\.?\s?[A-Z]\.?\s?(?:[A-Z]\.?\s?){0,2}(?=\s|,|$)|BFA|MFA|MBA|MSN|BSN|DNP|PhD|Ph\.D\.|PharmD|MPH|MSW|"
                    r"M\.?Ed\.?|Ed\.?D\.?|DPT|DVM|DDS|RN|LPN|CPA|CNA|EMT|LMT|PA-C)(?:\s+(?:in|of)\s+([A-Z][\w &]{2,30}?)|\s+([A-Z][a-z]+"
                    r"(?: [A-Z][a-z]+)?))?(?:\s+['’](\d{2})\b|\s+((?:19|20)\d\d)\b)?(?=\s|,|\||$|[^\w])")
AMBIGUOUS_DEGREE = {"BA", "BS", "MA", "MS", "MD", "PE", "BC", "BB"}  # state codes and words: only with "in"/"of" a field
SCHOOL_LINE = re.compile(r"^\s*(Studied|Studies|Went to|Goes to|Attended|Attends|Graduated from)(?:\s+([A-Z][\w &]{2,40}?)\s+(?=at\s))?"
                         r"\s*(?:at|from)?\s*([A-Z][\w.'&-]*(?:\s+(?:[A-Z][\w.'&-]*|of|the|and|de|d'[A-Z][\w-]*))*)"
                         r"(?:\s*[,·]?\s*((?:19|20)\d\d)\s*[-–]\s*((?:19|20)\d\d|Present|present|now))?\s*$")
CLASS_OF = re.compile(r"(?i)\bclass of\s*['’]?((?:19|20)?\d\d)\b")
CITY_ST = re.compile(r"\b([A-Z][a-z]+(?: [A-Z][a-z]+)?),?\s+([A-Z]{2})\b(?!\w)")
HIGH = re.compile(r"(?i)\b(high school|senior high|junior high|middle school|\bhs\b|academy|prep(?:aratory)?)\b")
COLLEGE = re.compile(r"(?i)\b(university|college|institute|state|school of|polytechnic|community college|tech\b)")
GENERIC = set("central north south east west northeast northwest southeast southwest memorial washington lincoln jefferson "
              "roosevelt kennedy catholic christian regional valley county union independence liberty heritage mountain "
              "lakeside riverside hillcrest highland city the saint st holy sacred trinity grace faith".split())
LINK = re.compile(r"(?i)(?<![@\w.])((?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,10}(?:/[\w./?=&%-]*)?)")
TLDS = set("com net org io me co dev app site info us biz store shop page link bio ee tv art design studio photo photography "
           "blog online xyz fit fitness coach example".split())
EMOJI = re.compile(r"[\U0001F000-\U0001FAFF☀-➿️‍]+")


@lru_cache(maxsize=1)
def _us_cities() -> dict[str, set[str]]:
    """{lowercase city name: {state codes}} from reverse_geocoder's own city list (offline)."""
    import reverse_geocoder
    path = __import__("pathlib").Path(reverse_geocoder.__file__).with_name("rg_cities1000.csv")
    out: dict[str, set[str]] = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["cc"] == "US" and (code := profile.US.get(r["admin1"].lower())):
                out.setdefault(r["name"].lower(), set()).add(code)
    return out


def school_town(name: str) -> tuple[str, list[str]] | None:
    """The town a school is named for ("Broken Arrow High School" → Broken Arrow, [OK]) when its name starts with a real US
    town; generic names (Central, Lincoln, Memorial ...) never count."""
    words = re.sub(HIGH, "", name).replace("Senior", "").split()
    for n in (3, 2, 1):
        town = " ".join(words[:n])
        if len(words) >= n and town.lower() not in GENERIC and (states := _us_cities().get(town.lower())):
            return town, sorted(states)
    return None


def school_value(name: str, **more) -> dict:
    level = "high school" if HIGH.search(name) else "college" if COLLEGE.search(name) else None
    return {"name": name.strip(" .,"), "level": level, **{k: v for k, v in more.items() if v not in (None, "")}}


def bio(text: str, url: str = "", site: str = "") -> list[dict]:
    out, used = [], set()

    def add(kind, value, line, conf=0.8, **extra):
        out.append(fact(kind, value, line, "bio", "bio", conf) | extra | ({"url": url} if url else {}))
    lines = [ln.strip() for part in str(text or "").splitlines() for ln in re.split(r"\s+[|•·]\s+", part) if ln.strip()]
    for line in lines:
        plain = " ".join(EMOJI.sub(" ", line).split())
        for m in ACCOUNT.finditer(plain):
            plat = PLATFORMS[m[1].lower()]
            if plat == "x" and m[1].lower() != "twitter":
                continue
            add("account", {"platform": plat, "handle": m[3].rstrip("."), **({"followers": m[2].strip()} if m[2] else {})}, line)
            used.add(m[3].rstrip(".").lower())
        for m in HOST_URL.finditer(plain):
            add("account", {"platform": HOSTS[m[1].lower()], "handle": m[2].rstrip(".")}, line)
            used.add(m[2].rstrip(".").lower())
        rest = ACCOUNT.sub(" ", plain)
        for m in DEGREE.finditer(rest):
            deg = re.sub(r"\s", "", m[1])
            if deg.replace(".", "") in AMBIGUOUS_DEGREE and not m[2]:
                continue
            if len(deg.replace(".", "")) < 2 or deg.isupper() and len(deg) > 6:
                continue
            year = m[5] or (f"20{m[4]}" if m[4] else None)
            add("degree", {"degree": deg, **({"field": (m[2] or m[3]).strip()} if (m[2] or m[3]) else {}), **({"year": year} if year else {})}, line)
        if (s := SCHOOL_LINE.match(plain)):
            current = s[1].lower() in ("studies", "goes to", "attends") or (s[5] or "").lower() in ("present", "now")
            v = school_value(s[3], field=s[2], **{"from": s[4], "to": None if current else s[5]}, current=current or None)
            add("school", v, line, 0.85)
            if v["level"] == "high school" and (t := school_town(v["name"])):
                town, states = t
                add("place", {"place": town if len(states) != 1 else f"{town}, {states[0]}", "city": town,
                              "state": states[0] if len(states) == 1 else None, "role": "school", "date": None,
                              **({"states": states} if len(states) > 1 else {})}, line, 0.6)
        elif (j := JOB.match(plain)) and CAUSE.match(j[1]):  # "Volunteer @tulsafoodbank": a cause, not a job
            pass
        elif (j := JOB.match(plain)) and not NOT_TITLE.match(j[1]) and not DEGREE.fullmatch(j[1]):
            org = j[2].strip()
            add("employer", org.lstrip("@"), line, 0.75, **({"handle": org.lstrip("@")} if org.startswith("@") else {}))
            add("job_title", re.sub(r"\s+(?:of|at|for)$", "", j[1].strip()), line, 0.75)
            used.add(org.lstrip("@").lower())
        if (c := CLASS_OF.search(plain)):
            yr = c[1] if len(c[1]) == 4 else f"{'20' if int(c[1]) < 50 else '19'}{c[1]}"
            hs = next((f for f in reversed(out) if f["kind"] == "school" and f["value"]["level"] == "high school"), None)
            if hs:
                hs["value"]["to"] = yr
            else:
                add("school", {"name": None, "level": "high school", "to": yr}, line, 0.6)
        for m in CITY_ST.finditer(plain):
            if m[2].lower() in profile.STATES and m[1].lower() not in profile.US:
                add("place", {"place": f"{m[1]}, {m[2]}", "city": m[1], "state": m[2], "role": "mentioned", "date": None}, line, 0.6)
        for m in LINK.finditer(rest):  # a personal site or a link-in-bio page (a handle like erin.vh.pb isn't one)
            u = m[1].rstrip(".,")
            host = re.sub(r"^(?:https?://)?(?:www\.)?", "", u.lower()).split("/")[0]
            if host in used or any(host == h or host.endswith("." + h) for h in HOSTS) or f"@{host}" in rest.lower():
                continue
            if u.lower().startswith(("http", "www.")) or "/" in u or host.rsplit(".", 1)[-1] in TLDS:
                add("link", u, line, 0.75)
        for f in textmod._read(plain):  # lives in / from / works at / emails / phones / @mentions
            if f["kind"] == "mention" and f["value"].lower() in used:
                continue
            if f["kind"] in ("school",):
                continue
            out.append({**f, "quote": line} | ({"url": url} if url else {}))
    return placesmod.derive(out, "profile")
