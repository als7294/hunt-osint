"""Contact facts from any page, document or picture text, each with its quote, and whether the page's own owner states it.

    extract.contacts(text, url="", mine=None, where="text") -> [fact]
    extract.deobfuscate(text) -> text    "name [at] gmail dot com", "j o r d a n @ p i x e l f o x . c o" → plain

Kinds (value as other readers give them, so nothing downstream changes):
  email    "name@host.tld" (lowercased)
  phone    "+14075550188" (E.164); the fact's `region` is the number's place ("Florida", "United Kingdom")
  account  {platform, handle}: "IG: @x", "find me on TikTok @x", "yt: Name", a profile link
  domain   "name.tld": a personal or business site, or an email's own domain (never gmail and the like)
Every fact has `mine`: True when the page's own owner states it (a profile's bio, a personal site, a link-in-bio page,
a CV); False when it's someone else's (a commenter, the platform's footer, a business, an agency, a reporter, a
people-search broker); None when it can't be told. parse() sets it from the page (see owner() and others()).
"""

import re
from html.parser import HTMLParser

import phonenumbers

from .. import intake, ids
from .schema import fact

TLD = r"(?:com|net|org|edu|gov|io|me|co|dev|app|us|uk|ca|info|biz|blog|studio|design|site|online|shop|store|tech|ai|xyz|example)"
_AT = r"\s*(?:\[\s*at\s*\]|\(\s*at\s*\)|\{\s*at\s*\}|<\s*at\s*>|\s+at\s+)\s*"
_DOT = r"\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\}|<\s*dot\s*>|\s+dot\s+)\s*"
WORDY = re.compile(rf"(?i)\b([a-z0-9_+-]+(?:(?:{_DOT}|\.)[a-z0-9_+-]+)*){_AT}([a-z0-9-]+(?:(?:{_DOT}|\.)[a-z0-9-]+)*(?:{_DOT}|\.){TLD})\b")
SPACED = re.compile(r"(?<![\w])((?:[\w.+-] ){2,}[\w.+-])(?![\w])")  # "j o r d a n"
LOOSE = re.compile(rf"(?i)([\w.+-]+)\s+@\s+([\w-]+(?:\s*\.\s*[\w-]+)*\s*\.\s*{TLD})\b")  # "jordan @ pixelfox . co"
FREE = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com", "aol.com", "proton.me", "protonmail.com",
        "live.com", "msn.com", "me.com", "mail.com", "gmx.com", "ymail.com", "mail.example", "devmail.example", "zoho.com"}
PLATFORMS = {"instagram": "instagram", "insta": "instagram", "ig": "instagram", "tiktok": "tiktok", "tik tok": "tiktok",
             "youtube": "youtube", "yt": "youtube", "snapchat": "snapchat", "snap": "snapchat", "sc": "snapchat",
             "twitter/x": "x", "twitter": "x", "x": "x", "facebook": "facebook", "fb": "facebook", "threads": "threads",
             "twitch": "twitch", "linkedin": "linkedin", "pinterest": "pinterest", "soundcloud": "soundcloud", "venmo": "venmo",
             "cashapp": "cashapp", "cash app": "cashapp", "telegram": "telegram", "discord": "discord", "bluesky": "bluesky",
             "bsky": "bluesky", "github": "github", "reddit": "reddit", "onlyfans": "onlyfans", "kik": "kik", "whatsapp": "whatsapp"}
_PL = "|".join(sorted(map(re.escape, PLATFORMS), key=len, reverse=True))
# a platform's name, then ":" or "-" (or a space and "@"), then the handle: "IG: @x", "yt: Name", "TikTok @x". Never
# "on Instagram and TikTok" (no separator), never "x" without its colon.
NAMED = re.compile(rf"(?i)(?<![\w@/.])({_PL})(?![\w/])(?:\s*[:–-]\s*@?|\s+@)([A-Za-z0-9_][\w.]{{1,29}}[\w])")
COUNT = re.compile(r"(?i)^[\d.,]+[km]?$")  # "TikTok - 52.1K": a count, not a handle
HOSTS = {"instagram.com": "instagram", "tiktok.com": "tiktok", "youtube.com": "youtube", "twitch.tv": "twitch", "x.com": "x",
         "twitter.com": "x", "facebook.com": "facebook", "threads.net": "threads", "snapchat.com": "snapchat",
         "linkedin.com": "linkedin", "github.com": "github", "pinterest.com": "pinterest", "soundcloud.com": "soundcloud",
         "reddit.com": "reddit", "bsky.app": "bluesky", "venmo.com": "venmo", "cash.app": "cashapp"}
PROFILE_URL = re.compile(r"(?i)\b(?:https?://)?(?:www\.|m\.)?(" + "|".join(map(re.escape, HOSTS)) +
                         r")/(?:in/|add/|c/|user/|u/|profile/)?@?([\w.-]{2,40})(?=[/?#\s\"'<]|$)")
NOT_HANDLE = {"p", "reel", "reels", "watch", "share", "sharer", "intent", "home", "explore", "login", "signup", "about",
              "privacy", "legal", "help", "hashtag", "tags", "search", "channel", "pages", "groups", "events", "status", "video"}
SITE = re.compile(rf"(?i)(?<![@\w.])(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+{TLD})(?=[/\s,;)\]|]|$|\.(?:\s|$))")
SITE_HOSTS = set(HOSTS) | {"linktr.ee", "beacons.ai", "beacons.example", "linkhub.example", "carrd.co", "bio.link", "lnk.bio",
                           "google.com", "apple.com", "spotify.com", "amazon.com", "paypal.me", "wix.com", "squarespace.com",
                           "wordpress.com", "medium.com", "substack.com", "etsy.com", "gofundme.com"} | FREE
AGENT = re.compile(r"(?i)\b(management|mgmt|agent|agency|represented by|brand deals|partnerships|press|pr inquiries|"
                   r"powered by|made with|site by|help|support|tip line|tips|contact reporter|front desk|office)\b")


def deobfuscate(text: str) -> str:
    """Emails written to dodge scrapers, back to plain ones; everything else unchanged."""
    t = SPACED.sub(lambda m: m[1].replace(" ", ""), text)
    t = LOOSE.sub(lambda m: m[1] + "@" + re.sub(r"\s+", "", m[2]), t)

    def plain(m):
        local, host = re.sub(_DOT, ".", m[1], flags=re.I), re.sub(_DOT, ".", m[2], flags=re.I)
        return f"{local}@{host}".replace(" ", "")
    return WORDY.sub(plain, t)


def _line(text: str, a: int, b: int) -> str:
    s, e = text.rfind("\n", 0, a) + 1, text.find("\n", b)
    return " ".join(text[s: e if e >= 0 else len(text)].split())[:300]


def _domain(host: str) -> str:
    return re.sub(r"^(?:www|m)\.", "", host.lower().rstrip("."))


def contacts(text: str, url: str = "", mine: bool | None = None, where: str = "text") -> list[dict]:
    out, text = [], str(text or "")
    lines = text.splitlines() or [text]
    for ln in lines:  # line by line, so every fact quotes the line as written, not as plainly re-spelled
        plain = deobfuscate(ln)
        own = None if mine is None else bool(mine) and not AGENT.search(ln)

        def add(kind, value, conf=0.85, **extra):
            out.append(fact(kind, value, " ".join(ln.split())[:300], where, "text", conf) | {"mine": own, **extra}
                       | ({"url": url} if url else {}))
        for e in intake.EMAIL.findall(plain):
            e = e.lower().rstrip(".")
            add("email", e, 0.85 if e in ln.lower() else 0.75, **({"written": "disguised"} if e not in ln.lower() else {}))
            d = e.split("@")[1]
            if d not in FREE and d not in SITE_HOSTS:
                add("domain", d, 0.7)
        for p in phonenumbers.PhoneNumberMatcher(plain, "US"):
            if "/" in p.raw_string or len(re.sub(r"\D", "", p.raw_string)) < 10:
                continue
            from phonenumbers import geocoder  # its place data takes ~2 s to load: only once a phone is found
            region = geocoder.description_for_number(p.number, "en") or geocoder.country_name_for_number(p.number, "en") or None
            add("phone", phonenumbers.format_number(p.number, phonenumbers.PhoneNumberFormat.E164), region=region)
        for m in PROFILE_URL.finditer(ln):
            if m[2].lower() not in NOT_HANDLE:
                add("account", {"platform": HOSTS[m[1].lower()], "handle": m[2]})
        for m in NAMED.finditer(plain):
            if not COUNT.match(m[2]) and ("@" in plain[max(0, m.start(2) - 1): m.start(2)] or m[2].lower() not in ("and", "or", "the", "me", "us")):
                if not re.match(r"[\w.+-]*@", plain[m.start(2):]):  # "contact: name@gmail.com" is an email, not a handle
                    add("account", {"platform": PLATFORMS[m[1].lower()], "handle": m[2].rstrip(".")})
        for m in SITE.finditer(plain if own else ""):  # a site named or linked on someone's own page; elsewhere it's anyone's link
            d = _domain(m[1])
            if d not in SITE_HOSTS and not any(d.endswith("." + h) for h in SITE_HOSTS) and \
                    not re.search(rf"@{re.escape(m[1])}", plain, re.I) and not re.fullmatch(r"(?i)[a-z]\.[a-z]+", d):
                add("domain", d, 0.7)
    return out


class _Others(HTMLParser):
    """The text inside a page's comments, replies, footer and credits: whatever is written there isn't the owner's."""
    MARK = re.compile(r"(?i)comment|reply|replies|footer|disqus|powered|credit|copyright|sidebar|advert|\bads?\b")

    def __init__(self):
        super().__init__()
        self.depth, self.stack, self.parts = 0, [], []

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "img", "meta", "link", "input", "hr"):
            return
        hit = tag == "footer" or any(k in ("class", "id") and v and self.MARK.search(v) for k, v in attrs)
        self.stack.append(hit)
        self.depth += hit

    def handle_endtag(self, tag):
        if tag in ("br", "img", "meta", "link", "input", "hr"):
            return
        if self.stack:
            self.depth -= self.stack.pop()

    def handle_data(self, data):
        if self.depth > 0 and data.strip():
            self.parts.append(data.strip())


def others(html: str) -> str:
    p = _Others()
    try:
        p.feed(html)
    except Exception:  # noqa: BLE001  a broken page: no region is set apart, the page type still decides
        pass
    return "\n".join(p.parts)


BUSINESS = re.compile(r"(?i)\b(llc|inc|corp|co\.|company|dental|dentistry|roofing|clinic|hospital|law firm|attorneys?|"
                      r"realty|insurance|restaurant|salon|plumbing|construction|services|solutions|agency|church|school|"
                      r"university|county|city of|department|news|newsroom|gazette|times|tribune|herald|moving|movers|"
                      r"our team|meet the (?:team|crew|staff)|staff|careers|employees)(?!\w)")
ORG_TYPES = re.compile(r"Organization|LocalBusiness|Corporation|Dentist|Store|Restaurant|NewsMediaOrganization|GovernmentOrganization")


PERSON_NAME = re.compile(r"^@[\w.]+$|^[A-Z][a-z'’-]+(?: [A-Z]\.?)?(?: [A-Z][a-z'’-]+){1,2}$")
FIRST_PERSON = re.compile(r"(?i)\b(i'm|i am|about me|my name|hi,? i|reach me|contact me|email me|my work|my studio|my site)\b")


def personal(title: str, heading: str, body: str) -> bool:
    """A page that reads as one person's own: a name or @handle as its title or heading, or the owner speaking."""
    parts = [p.strip() for p in re.split(r"\s+[|—–:·-]\s+", f"{title or ''}") if p.strip()] + [str(heading or "").strip()]
    return any(PERSON_NAME.match(p) for p in parts) or bool(FIRST_PERSON.search(str(body or "")[:2000]))


def owner(ptype: str, title: str, ld_types: set, heading: str = "", body: str = "") -> bool | None:
    """Whether contacts on this page are its owner's own: a profile, a post's caption, a personal site, a link-in-bio
    page, a CV. A business's page, a news story, a record or a people-search page states other people's."""
    if ptype in ("article", "record", "person", "obituary", "data"):
        return False
    if any(ORG_TYPES.search(t) for t in ld_types) or (ptype == "page" and BUSINESS.search(title or "")):
        return False
    if ptype == "page":  # a forum, a shop, a random page: whose contacts these are can't be told
        return True if personal(title, heading, body) else None
    return True if ptype in ("profile", "post", "document") else None
