"""Seeds (what the investigator knows) and findings (what sources return)."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlparse

import phonenumbers

KINDS = ("username", "email", "phone", "name", "url", "address", "location", "dob", "age", "employer")
DOB_WORDS = re.compile(r"^(?:dob|d\.o\.b\.?|born|birthday|birth ?date|b\.)\s*:?\s*", re.I)
DOB_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%d.%m.%Y", "%d %B %Y", "%d %b %Y",
               "%B %d %Y", "%b %d %Y", "%B %d, %Y", "%b %d, %Y")  # US month-first for slashed dates
AGE = re.compile(r"^(?:age|aged)\s*:?\s*(\d{1,3})$|^(\d{1,3})\s*(?:years? old|y/?o)$", re.I)
EMAIL = re.compile(r"[^@\s:]+@[^@\s]+\.[^@\s]+")
NAME = re.compile(r"[^\W\d_]+(?:[ .'-]+[^\W\d_]+)+")
PHONE = re.compile(r"\+?[\d\s().-]{7,}")
# URL path segments that are never the handle: /in/jane, /user/jane, /@jane/about
GENERIC = {"in", "u", "user", "users", "profile", "profiles", "people", "member", "members",
           "channel", "c", "about", "photos", "posts", "status",
           # a site's own pages, as email-registration checks report them ("medal.tv/login"): never a handle
           "login", "signin", "sign-in", "signup", "sign-up", "register", "account", "accounts", "home", "join"}


@dataclass(frozen=True)
class Seed:
    kind: str
    value: str


@dataclass
class Finding:
    source: str
    seed: Seed
    site: str
    url: str
    attrs: dict = field(default_factory=dict)
    body: str | None = None  # raw response as fetched; hashed into the evidence locker
    fetched_at: str = field(default_factory=lambda: now())


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def detect(raw: str, region: str = "US") -> list[Seed]:
    """Classify one piece of input. `kind:value` forces a kind, e.g. `location:Tucson, AZ`."""
    raw = raw.strip()
    kind, sep, rest = raw.partition(":")
    if sep and kind in KINDS:
        return [Seed(kind, (_dob(rest) if kind == "dob" else rest.strip()) or rest.strip())]
    if dob := _dob(raw):
        return [Seed("dob", dob)]
    if m := AGE.fullmatch(raw):
        return [Seed("age", m[1] or m[2])]
    if EMAIL.fullmatch(raw):
        return [Seed("email", raw.lower())]
    if raw.startswith(("http://", "https://")):
        handle = _handle(raw)
        return [Seed("url", raw)] + ([Seed("username", handle)] if handle else [])
    if PHONE.fullmatch(raw):
        try:
            n = phonenumbers.parse(raw, region)
            if phonenumbers.is_valid_number(n):
                return [Seed("phone", phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164))]
        except phonenumbers.NumberParseException:
            pass
    if NAME.fullmatch(raw):
        return [Seed("name", raw)]
    if " " in raw:
        return [Seed("address", raw)]
    return [Seed("username", raw.lstrip("@"))]


def _dob(raw: str) -> str | None:
    """A date of birth in any common form -> YYYY-MM-DD, else None."""
    text = DOB_WORDS.sub("", raw.strip()).strip()
    for f in DOB_FORMATS:
        try:
            d = datetime.strptime(text, f)
        except ValueError:
            continue
        if 1900 <= d.year <= datetime.now().year:
            return d.date().isoformat()
    return None


def _handle(url: str) -> str | None:
    for part in urlparse(url).path.split("/"):
        part = part.lstrip("@")
        if part and part.lower() not in GENERIC:
            # a file or page name is no handle ("avatar.jpg", "profile.php"); a dotted handle is ("dorian.vell"): only a
            # dot was checked before, which dropped every dotted Instagram and TikTok handle (rank, 2026-12-05)
            return None if re.search(r"\.(?:jpe?g|png|gif|webp|svg|html?|php|aspx?|jsp|cgi|js|css|xml|json|pdf|txt)$", part, re.I) \
                or re.fullmatch(r"[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|io|co|me)", part, re.I) else part
    return None


FIELDS = ("name", "names", "aliases", "dob", "age", "address", "city", "state", "email", "phone", "username", "employer", "profile_url")


def from_fields(f: dict) -> list[Seed]:
    """Seeds from the structured search form: {name, names (maiden, married, aka), aliases, dob, age, address, city, state, email,
    phone, username, employer, profile_url}. Free text (q) is read apart (api2/ask.clues). Unknown keys are ignored."""
    out = []
    one = lambda v: str(v).strip() if isinstance(v, (str, int)) and str(v).strip() else ""
    many = lambda v: [one(x) for x in (v if isinstance(v, list) else [v]) if one(x)]
    for n in many(f.get("name")) + many(f.get("names")) + many(f.get("aliases")):  # an alias is searched like the name
        out.append(Seed("name", " ".join(n.split())))
    if d := one(f.get("dob")):
        out.append(Seed("dob", _dob(d) or d))
    if a := one(f.get("age")):
        out.append(Seed("age", a))
    if a := one(f.get("address")):
        out.append(Seed("address", a))
    if place := ", ".join(x for x in (one(f.get("city")), one(f.get("state"))) if x):
        out.append(Seed("location", place))
    for k in ("email", "phone", "username", "employer"):
        for v in many(f.get(k)):
            out += [s for s in detect(f"{k}:{v}")]
    if u := one(f.get("profile_url")):
        out += detect(u if u.startswith(("http://", "https://")) else "https://" + u)
    return list(dict.fromkeys(out))
