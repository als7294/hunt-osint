"""Is this finding the subject? Explainable, Fellegi-Sunter-style scoring.

Each comparison adds log2(m/u) bits when it agrees and log2((1-m)/(1-u)) when
it conflicts (m = chance it agrees if it IS the subject, u = chance it agrees by
coincidence), so every verdict reads back as a list of reasons.
"""

import hashlib
import math
import re
from datetime import date
from urllib.parse import urlparse

from nicknames import NickNamer
from rapidfuzz import fuzz

from . import geo, learning
from .seed import _handle

# ponytail: m/u values are hand-set, not learned. Swap to Splink (EM-trained weights)
# once analysts' confirm/reject decisions give us labelled data.
PRIOR = 0.1  # chance a raw hit is the subject before weighing any evidence
ICD203 = [(0.05, "almost no chance"), (0.20, "very unlikely"), (0.45, "unlikely"),
          (0.55, "roughly even chance"), (0.80, "likely"), (0.95, "very likely"), (1.01, "almost certain")]
LINK_KEYS = ("website", "links", "links_found", "url", "homepage", "blog")
PHONEISH = re.compile(r"\+?\d[\d\s().-]{8,16}\d")
PHONE_KEYS = re.compile(r"phone|contact|\btel|mobile|cell|whatsapp", re.I)
GRAVATAR = re.compile(r"gravatar\.com/avatar/([0-9a-f]{64}|[0-9a-f]{32})")
URLISH = re.compile(r"(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s'\",\]]*)?", re.I)
NN = NickNamer()
# Common US first names the nickname table leaves out (it lists names with nicknames): a one-word display name that is one
# of these, and not the subject's, is someone else ("Jason" on dev.to/vellmedia, for Dorian Vell)
FIRST_RANK = """james john robert michael william david richard joseph thomas charles christopher daniel matthew anthony mark
donald steven paul andrew joshua kenneth kevin brian george timothy ronald edward jason jeffrey ryan jacob gary nicholas eric
jonathan stephen larry justin scott brandon benjamin samuel gregory alexander homebox patrick raymond jack dennis jerry tyler
aaron jose adam nathan henry douglas zachary peter kyle noah ethan jeremy walter christian keith roger terry austin sean
gerald carl harold dylan arthur lawrence jordan jesse bryan billy bruce gabriel joe logan albert willie alan eugene russell
vincent philip bobby johnny bradley mary patricia jennifer linda elizabeth barbara susan jessica sarah karen lisa nancy betty
sandra margaret ashley kimberly emily donna michelle carol amanda melissa deborah stephanie dorothy rebecca sharon laura
cynthia amy kathleen angela shirley brenda emma anna pamela nicole samantha katherine christine helen debra rachel carolyn
janet maria catherine heather diane olivia julie joyce victoria ruth virginia lauren kelly christina joan evelyn judith andrea
hannah megan cheryl jacqueline martha madison teresa gloria sara janice ann kathryn abigail sophia frances jean alice judy
isabella julia grace amber denise danielle marilyn beverly charlotte natalie theresa diana brittany doris kayla alexis lori
marie""".split()  # most common first, men then women (SSA)
FIRST_NAMES = set(FIRST_RANK)
SURNAME_RANK = """smith johnson williams brown jones garcia miller davis rodriguez martinez hernandez lopez gonzalez wilson anderson
thomas taylor moore jackson martin lee perez thompson white harris sanchez clark ramirez lewis robinson walker young allen king
wright scott torres nguyen hill flores green adams nelson baker hall rivera campbell mitchell carter roberts gomez phillips evans
turner diaz parker cruz edwards collins reyes stewart morris morales murphy cook rogers gutierrez ortiz morgan cooper peterson
bailey reed kelly howard ramos kim cox ward richardson watson brooks chavez wood james bennett gray mendoza ruiz hughes price
alvarez castillo sanders patel myers long ross foster jimenez""".split()  # most common first (Census 2010)


def namesakes(name: str) -> int:
    """About how many people in the US share this first and last name, from their ranks in the lists above (0 when either
    is off them). shortcut: power-law fits to rank (Smith 0.88%, the 100th surname 0.08%; James 1.6%, the 100th first
    name of each sex 0.1% of everyone), within a factor of ~2; upgrade to the full Census/SSA tables if a case needs it."""
    w = re.findall(r"[a-z]+", name.lower())
    if len(w) >= 2 and w[0] not in FIRST_NAMES:  # a nickname counts as its full name: every Jim Gray is a James Gray too
        w[0] = min((n for n in NN.canonicals_of(w[0]) if n in FIRST_NAMES), key=FIRST_RANK.index, default=w[0])
    if len(w) < 2 or w[0] not in FIRST_NAMES or w[-1] not in SURNAME_RANK:
        return 0
    r = FIRST_RANK.index(w[0])
    first = 0.016 * ((r if r < FIRST_RANK.index("mary") else r - FIRST_RANK.index("mary")) + 1) ** -0.6
    return round(331_000_000 * first * 0.0088 * (SURNAME_RANK.index(w[-1]) + 1) ** -0.52)


def bits(m: float, u: float, agree: bool = True) -> float:
    return math.log2(m / u) if agree else math.log2((1 - m) / (1 - u))


def verdict(p: float) -> str:
    return next(label for ceiling, label in ICD203 if p < ceiling)


# geo.compare tier → (weight, phrase). People move, so a different region costs less
# than a shared area earns; "same country" barely helps in a big country.
PLACE_TIERS = {
    "same area": (bits(0.7, 0.02), "is in the same area as"),
    "same region": (bits(0.8, 0.1), "is in the same region as"),
    "same country": (bits(0.9, 0.5), "is in the same country as"),
    "different region": (bits(0.7, 0.1, agree=False), "is in a different region from"),
    "different country": (bits(0.9, 0.5, agree=False), "is in a different country from"),
}
CORROBORATES = 2.0  # bits a non-handle reason needs to count as a second identifier
ALONE = math.log2(0.35 / 0.65)  # where one identifier alone stops: 35%, below "could be them" (40%): a namesake with
# nothing else that fits stays out of the likely set (the scorecard's facebook.com/vellmedia at 50%)
# Clues other parts of Hunt attach to a finding (attrs["clues"]: {type, weight, url, quote}): the default weight of each
# type in bits when the clue carries none, and how its reason opens. Nothing counts without a url.
# The one table of clue weights (investigator audit, 2026-12-05: circle.py kept a second one, circle 4.9, ai_link 3.6;
# ai_link 3.6 is kept as in use; circle stays 3.6 so a relative tie stays above it; circle.strength scales from here)
CLUE_BITS = {"relative": bits(0.6, 0.02), "circle": bits(0.6, 0.05), "search_engine": bits(0.6, 0.25),
             "ai_link": bits(0.6, 0.05), "identifier": bits(0.9, 0.001), "web": bits(0.6, 0.1), "link": bits(0.6, 0.001),
             "place": bits(0.7, 0.1), "employer": bits(0.6, 0.01), "photo": bits(0.9, 0.001),
             "site_search": bits(0.6, 0.25), "named_by": 0.0, "variant": 0.0,
             "breach": bits(0.4, 0.2), "second_account": 3.0}  # a breach lookup: 1 bit, under CORROBORATES, so it is a lead and never a second identifier
LISTED = {"search_engine", "site_search"}  # a search listing it: alone, every namesake has that
CLUE_WHAT = {"relative": "a relative of the subject is tied to it", "circle": "people around the subject follow or tag it",
             "search_engine": "a search engine returns it for the subject's name", "ai_link": "a model reading both pages linked it",
             "place": "the profile shows the subject's place",
             "identifier": "it carries an identifier from the file", "web": "a web search ties it to the subject",
             "link": "it names an account she confirmed", "employer": "it names the subject's employer",
             "photo": "the same picture as the subject's", "site_search": "the site's own people search lists it",
             "named_by": "another account names it", "variant": "a handle form tried from the name",
             "breach": "a breach lookup lists it beside the subject's identifier",
             "second_account": "it fits a second account of theirs in a chosen account's own lists"}
COMMON = 0.2  # a handle a stranger holds this often on a site is common: a place beside it isn't a second identifier


BIO_KEYS = ("bio", "description", "about", "headline")
POSTS_PLACE = "_posts_place"  # search.py puts post_place() here, for accounts whose posts were collected
POSTS_AGREE = 2  # posts that must state a place before it counts: one could be a trip


class Said(str):
    """A place a profile states outside its location field. .said opens its reason: "bio says 'Florida'",
    "3 posts say 'Tampa, FL'"."""
    said = "bio says"

    def __new__(cls, place: str, said: str = "bio says"):
        s = super().__new__(cls, place)
        s.said = said
        return s


FILED = {"typed", "People they know", "the subject file", "TLO subject file"}  # what the investigator gave: her case file


def relation_said(p: dict) -> str:
    """A person's relation as Hunt may say it (lead, 2026-12-05): from her file "named as spouse in the case file",
    else Hunt's own guess "possible spouse"; never the relation as Hunt's finding."""
    rel = p.get("relation") or "relative"
    if p.get("source") in FILED:
        return f"named as {rel} in the case file"
    if p.get("source") == "her confirmation":  # Hunt's find that she confirmed: still Hunt's guess of the relation
        return f"possible {rel}, confirmed by the investigator"
    return rel if rel.startswith("possible") else f"possible {rel}"


def place_text(attrs: dict) -> str:
    """The profile's location as one geocodable string ('Washington, United States').

    Placeholder fields are dropped first ('N/A' + country 'US' → 'US'); geo.locate only
    sees whole strings, so it can't strip a joke part from a real one. With no location,
    the place its bio clearly states (geo.bio_place), else the one its posts state
    (attrs[POSTS_PLACE]), as a Said.
    """
    if attrs.get("address"):  # a record's street address, with its town and state when it leaves them out
        out = str(attrs["address"]).strip()  # (NPI and FMCSA keep "City, ST" in location; others in city and state)
        for k in ("location", "city", "state"):
            if (v := str(attrs.get(k) or "").strip()) and v.lower() not in out.lower():
                out += f", {v}"
        return out
    parts = [str(attrs[k]).strip() for k in ("location", "city", "state", "country") if attrs.get(k)]
    if out := ", ".join(p for p in parts if " ".join(p.lower().split()) not in geo.NOT_PLACES | {""}):
        return out
    bio = next((Said(p, "bio says they're from" if isinstance(p, geo.From) else "bio says")
                for k in BIO_KEYS if (p := geo.bio_place(str(attrs.get(k) or "")))), "")
    # Facebook's Intro "From Tampa, Florida" (hometown): where they grew up, which counts only when it is near hers
    home = Said(str(attrs["hometown"]).strip(), "Facebook says they're from") if attrs.get("hometown") else ""
    return bio or attrs.get(POSTS_PLACE) or home


def post_place(posts: list[dict]) -> str:
    """The place an account's posts state (a caption's clear place by geo.bio_place, or a Facebook
    check-in's), when at least POSTS_AGREE posts state it and no other place is stated as often, as a Said
    ("3 posts say"); '' otherwise. Captions never leave the machine; only that place is geocoded."""
    said = {}
    for p in posts:
        place = geo.bio_place(str((p.get("extra") or {}).get("place") or "")) or geo.bio_place(p.get("text") or "")
        if place and not isinstance(place, geo.From):  # 'Greetings from Tampa' is a trip, not a home
            q = (geo._queries(place) or [place.lower()])[0]
            same = (hit := geo._local(q)) and hit[0]["display_name"]  # '#florida', 'FL' and 'Sunshine State' are one place
            said.setdefault(same or q, []).append(place)
    ranked = sorted(said.values(), key=len, reverse=True)
    if not ranked or len(ranked[0]) < POSTS_AGREE or len(ranked) > 1 and len(ranked[1]) == len(ranked[0]):
        return ""
    return Said(ranked[0][0], f"{len(ranked[0])} posts say")


def username_u(handle: str, taken: tuple[int, int] | None = None) -> tuple[float, str]:
    """(chance an unrelated person holds this handle on a given site, how we know).

    `taken` = (sites where the handle is taken, sites that answered yes/no). That share
    includes the subject's own accounts and sites that claim every handle exists, so it
    errs towards calling a handle common, which is the safe direction.
    """
    if taken and taken[1] >= 50:
        return min(max(taken[0] / taken[1], 0.005), 0.9), f"taken on {taken[0]} of {taken[1]} sites checked"
    n = len(handle)
    u = 0.5 if n <= 4 else 0.2 if n <= 6 else 0.05 if n <= 9 else 0.01
    return (u / 3 if n > 4 and re.search(r"[\d_.-]", handle) else u), "judged by length"


AUTO_VANITY = re.compile(r"[a-z]+(?:\.[a-z]+)+\.\d+", re.I)  # Facebook's own vanity for a common name: dorian.l.vell.5


def landed(handle: str, url: str | None, final: str | None) -> str | None:
    """The handle the page ended up on, when a redirect took `url` somewhere that isn't `handle` exactly (Facebook sends
    dorianvell5 to dorian.l.vell.5); None when there was no redirect, it kept the handle, or it ended on an id page."""
    if not final or not url or norm_url(final) == norm_url(url):
        return None
    seg = urlparse(final).path.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
    if not seg or seg.isdigit() or seg.endswith(".php") or seg.lower() == handle.lstrip("@").lower():
        return None
    return seg


def lookalike(handle: str, url: str | None) -> str | None:
    """The URL's own handle when it is close to `handle` but not it (dorianvell_ for dorianvell, dorianvell5 for
    dorianvell); None when it is the same handle (case aside) or the URL ends in something else (an id, "posts")."""
    import difflib
    seg = urlparse(url or "").path.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
    h = handle.lstrip("@").lower()
    if not seg or seg.lower() == h or seg.isdigit():
        return None
    return seg if difflib.SequenceMatcher(None, seg.lower(), h).ratio() >= 0.6 else None


def of_name(s: str, words: set[str]) -> bool:
    """Is s nothing but their name run together ("dorianvell", "asmith", "velldorian", "dorianv")? Each piece a name word
    or one of its initials. Such a handle or email front is generic: thousands share it
    dorianvell@gmail.com set two strangers' Substack accounts, @dorianvell and @asmith)."""
    parts = set(words) | {w[0] for w in words if w}
    ok = [True] + [False] * len(s)
    for i in range(len(s)):
        if ok[i]:
            for p in parts:
                if s.startswith(p, i):
                    ok[i + len(p)] = True
    return bool(s) and ok[len(s)] and any(w in s for w in words if len(w) > 1)


def from_chosen(url: str, chosen) -> bool:
    """Is this address one of her chosen accounts, or a page under one (a post of it)?"""
    u = norm_url(url or "")
    return bool(u) and any(u == c or u.startswith(c.rstrip("/") + "/") for c in chosen or ())


def self_link(link: str, own_handle: str) -> bool:
    """A link to the account's own page elsewhere on its own site or under its own handle: substack.com/@dorianvell →
    dorianvell.substack.com, loforo.com/u/blog → blog.loforo.com, github dorianvelltv → dorianvell.tv. It says nothing
    about whose the account is."""
    host = urlparse(norm_url(link)).netloc.lower().removeprefix("www.")
    return len(own_handle) >= 4 and (own_handle in _alnum(host.rsplit(".", 1)[0]) or _alnum(host) == own_handle)


def name_similarity(a: str, b: str) -> float:
    a, b = _clean(a), _clean(b)
    first, _, rest = a.partition(" ")
    variants = {a} | {f"{v} {rest}".strip() for v in _aliases(first)}
    return max(fuzz.token_sort_ratio(v, b) for v in variants)


def compare_names(profile: str, known: str, handle: str = "") -> tuple[float, str] | None:
    """Weight and reason for one profile name against one known name; None = no signal."""
    from . import joint  # an account two people share ("Jim & Rebecca Smith", "The Smiths"): never a conflict (steer)
    if j := joint.parse(profile):
        if not joint.matches(profile, known):
            return None  # two first names, or a household, never rule a person out
        return (bits(0.6, 0.05), f"name '{profile}' is an account shared by two people, one named as '{known}'") if j["firsts"] \
            else (bits(0.5, 0.1), f"name '{profile}' is a household name carrying '{j['last']}'")
    sim, shared = name_similarity(profile, known), _contained(profile, known)
    p, k = _clean(profile).split(), _clean(known).split()
    # Two full names with one surname but different first names are different people ("Kevin Smith" is not "the owner
    # Smith"), however alike the strings look; a nickname or a middle name of the first name is the same one.
    if len(p) >= 2 and len(k) >= 2 and _aliases(p[-1]) & _aliases(k[-1]) and not any(_aliases(t) & _aliases(k[0]) for t in p[:-1]):
        return bits(0.9, 0.01, agree=False), f"name '{profile}' conflicts with '{known}' (a different first name)"
    # Two full first names that only share a nickname ("Joe" for Joshua and for Joseph) are two people; spellings of
    # one name ("Steven"/"Stephen", "Mathew"/"Matthew") stay alike (eval/cases: a Joshua scored as the subject Joseph)
    if len(p) >= 2 and len(k) >= 2 and p[0] != k[0] and _aliases(p[-1]) & _aliases(k[-1]) and not _related(p[0], k[0]) \
            and fuzz.ratio(p[0], k[0]) < 75 and not any(_related(t, k[0]) for t in p[1:-1]):
        return bits(0.9, 0.01, agree=False), f"name '{profile}' conflicts with '{known}' (a different first name)"
    # Two full names sharing no first or last name, nickname aside ("Sam Ortiz" for Dorian Vell): someone else, however the
    # letters line up (they scored 52, over the 50 below, so nothing was said)
    if len(p) >= 2 and len(k) >= 2 and not _aliases(p[-1]) & _aliases(k[-1]) and not any(_aliases(t) & (_aliases(k[0]) | _aliases(k[-1])) for t in p) \
            and not _contained(profile, known) and sim < 75:
        return bits(0.9, 0.01, agree=False), f"name '{profile}' conflicts with '{known}'"
    if sim >= 90:  # a nickname form (Jim for James) counts a little less than the very name (lead, 2026-12-05)
        if p and k and p[0] != k[0] and not (len(p[0]) == 1 or len(k[0]) == 1) and _related(p[0], k[0]):
            return bits(0.9, 0.015), f"name '{profile}' matches '{known}' (a form of {k[0].title()})"
        return bits(0.9, 0.01), f"name '{profile}' matches '{known}'"
    if sim >= 75 or len(shared) >= 2:
        return bits(0.6, 0.05), f"name '{profile}' is similar to '{known}'"
    if len(shared) == 1:
        # "Nasa Nguyen" shares only "nasa" with "NASA"; if that word is the handle, it's an echo. So is a one-word
        # display name cut from the handle ("Vell" on vellmedia, for a Smith): the handle again, not a second identifier.
        if handle and (_alnum(shared[0]) == _alnum(handle) or len(p) == 1 and len(p[0]) >= 3 and p[0] in _alnum(handle)):
            return None
        # a lone first name ("the owner", "the owner's", a business page's) is anyone's: only the surname makes it part of theirs
        if len(k) >= 2 and not _aliases(shared[0]) & _aliases(k[-1]):
            return None
        return bits(0.5, 0.1), f"name '{profile}' is part of '{known}'"
    # A form of the surname beside other words ("Vell Media" for Dorian Vell) is part of their name, not a rival one.
    if len(k) >= 2 and (form := next((t for t in p[:-1] if _aliases(t) & _aliases(k[-1])), None)):
        form = next((w for w in re.findall(r"[^\W_]+", profile) if w.lower() == form), form)  # as written
        return bits(0.5, 0.1), f"name '{profile}' carries '{form}', a form of '{known}'"
    # A one-word display name that is someone's first name ("Jason" for Dorian Vell): another person
    if len(p) == 1 and len(k) >= 2 and len(p[0]) >= 3 and (p[0] in FIRST_NAMES or NN.nicknames_of(p[0]) or NN.canonicals_of(p[0])) \
            and not _aliases(p[0]) & (_aliases(k[0]) | _aliases(k[-1])) and p[0] not in _alnum(handle):
        return bits(0.9, 0.1, agree=False), f"the page's name is {profile.strip()}, not {known.split()[0]}"
    # A one-word display name ("VellMedia", "gamerdude99") is a handle or a brand, not a rival real name.
    if sim < 50 and (" " in profile.strip() or len(_clean(known).split()) < 2):
        return bits(0.9, 0.01, agree=False), f"name '{profile}' conflicts with '{known}'"
    return None


def score(seed, url: str, attrs: dict, subject: list,
          taken: dict[str, tuple[int, int]] | None = None,
          places: dict[str, "geo.Place | None"] | None = None,
          extra: list[tuple[float, str, str]] | None = None,
          confirmed: set[str] | None = None, facts: dict | None = None,
          derived: dict[str, str] | None = None, crowd: int = 0, skip=None) -> tuple[float, str, list[str], list[str]]:
    """(probability, ICD 203 verdict, reasons, tags) that this finding belongs to the subject.
    `skip(tag, why)` drops a reason she marked "Not right" (search.clues_off) before anything is added up.

    `taken` maps lowercase handle → (sites taken, sites checked), from the case's runs.
    `places` maps place strings (subject's and profile's) → geocoded Place, from geo.locate.
    `extra` is (bits, tag, reason) evidence found across candidates, e.g. a shared profile photo.
    `confirmed` holds norm_url()s the investigator marked as the subject: known profiles from then on.
    The subject's dob, age and employer seeds (and `facts`, the case's details: subject_dob) are scored
    against what a record says: date of birth, age, employer.
    `crowd` is how many accounts or records the source that found this one lists under the name searched (search.build
    counts them): a name-search hit starts at 1 in `crowd`, not at PRIOR, once that is the smaller.
    Each reason has a tag (username, name, crowd, place, email, phone, link, photo, face, dob, employer, confirmed), in order.
    Weights are scaled by what learning.py has learned from the investigator's decisions, if anything.
    """
    # A seed taken from this very account (a lead from its display name, links or bio) is never evidence for it:
    # the account would be corroborating itself (jsmith shows "CoolCoder", CoolCoder becomes a seed, jsmith looks sure).
    here = norm_url(url) if url else None
    taken_here = {v for v, src in (derived or {}).items() if here and norm_url(src.removeprefix("lead:").removeprefix("link:")) == here}
    from_here = sorted({s.value for s in subject if s.value.lower() in taken_here})  # as the investigator saw them
    subject = [s for s in subject if s.value.lower() not in taken_here]
    of = lambda *kinds: [s.value for s in subject if s.kind in kinds]
    names, known_places, emails, handles = of("name"), of("address", "location"), of("email"), of("username")
    from .pivot import role_email  # here: pivot imports match
    emails = [e for e in emails if not role_email(e)]  # blog@, info@: a page's mailbox, never theirs, even from her file
    # a handle taken as a lead (only linked to, or from a same-name record) is no username "the subject uses"
    handles = [h for h in handles if not str((derived or {}).get(h.lower(), "")).startswith("lead:")]
    confirmed = confirmed or set()
    known_urls = [norm_url(u) for u in of("url")] + sorted(confirmed)
    reasons = []  # (bits, tag, why)
    add = lambda tag, weight, why: reasons.append((weight, tag, why))
    # A seed the detective took from a record that fits her file by place alone (detective.LEAD + the record's URL): most
    # such records are namesakes', so what it finds is a lead to confirm, never hers on its strength
    lead = lambda v: str((derived or {}).get(str(v).lower(), "")).startswith("lead:")
    LEAD_WHY = "found from {} on a same-name record in her county; a lead, not hers until confirmed"
    if seed.kind == "username" and str((derived or {}).get(seed.value.lower(), "")).startswith("lead:link:"):
        LEAD_WHY = "found from {}, which a chosen account only links to; a lead to confirm"

    if seed.kind == "username" and lead(seed.value):
        common = True
        add("username", bits(0.9, 0.3), LEAD_WHY.format(f"the username '{seed.value}'"))
    elif seed.kind == "username":  # stays reasons[0]: the corroboration cap below relies on it
        u, basis = username_u(seed.value, (taken or {}).get(seed.value.lower()))
        common = u >= COMMON
        how = "common" if common else "fairly distinctive" if u >= 0.05 else "rare"
        if str(attrs.get("guessed_from") or "").startswith("the front of an email"):  # the investigator's most common tie, generic here
            common = True
            add("username", bits(0.9, max(u, 0.3)), f"Username matches {attrs['guessed_from']}; a generic one, which more "
                                                    f"than one person may use")
        elif attrs.get("guessed_from"):  # Hunt made this handle up from the name: a lead, never a known handle
            common = True
            add("username", bits(0.9, max(u, 0.3)), f"username '{seed.value}' was guessed from the name "
                                                    f"'{attrs['guessed_from']}', so it barely counts")
        elif str((derived or {}).get(seed.value.lower(), "")).startswith("mailto:"):
            email = derived[seed.value.lower()].removeprefix("mailto:")
            where = "found for them" if email.lower() in derived else "in the file"  # taken from a page of theirs, or hers
            if role_email(email):  # a handle from blog@ or info@ (a case from before the rule) counts for nothing
                add("username", 0.0, f"username '{seed.value}' is only the front of the shared mailbox {email}")
            else:
                add("username", bits(0.9, u), f"Username matches the front of an email {where} ({email}); it is {how} ({basis})")
        elif attrs.get("check_reliable") is False:  # the site answers a search with similar names (maigret's own flag)
            add("username", bits(0.9, max(u, 0.5)), f"username '{seed.value}' was found by a site that answers with similar "
                                                    f"names, so the account may be someone else's and it barely counts")
        elif (moved := landed(seed.value, url, attrs.get("url"))):  # the handle's page redirected to another one
            common = True
            auto = " (an address Facebook makes up for a common name)" if AUTO_VANITY.fullmatch(moved) else ""
            add("username", 0.0, f"the address for '{seed.value}' leads to '{moved}'{auto}, so the handle doesn't count")
        elif (look := lookalike(seed.value, url)):  # only an exact handle is evidence; a near-miss is someone else's
            common = True
            add("username", 0.0, f"the account's handle '{look}' only resembles '{seed.value}', so it doesn't count")
        else:
            add("username", bits(0.9, u), f"username '{seed.value}' is {how} ({basis})")
    if url and norm_url(url) in confirmed:
        add("confirmed", bits(0.99, 0.0001), "the investigator confirmed this account is the subject's")
    elif url and norm_url(url) in known_urls:
        add("link", bits(0.99, 0.0001), "is a profile the investigator supplied")
    if seed.kind == "email" and attrs.get("kind") == "registration":
        # the email has an account here, somewhere on the site: a fact about the email, not a profile to review
        add("email", bits(0.6, 0.3), f"an account on this site is registered to {seed.value} (the hit names the site, not a profile)")
    elif seed.kind == "email" and lead(seed.value):
        add("email", bits(0.9, 0.3), LEAD_WHY.format(f"the email {seed.value}"))
    elif seed.kind == "email":
        add("email", bits(0.99, 0.001), f"registered to the subject's email {seed.value}")
    # Found another way (a name search, an email) under a handle the subject is known to use. Not a second
    # identifier for a username hit: it's the same handle again.
    if seed.kind != "username" and url and (h := _handle(url)) and h.lower() in {x.lower() for x in handles}:
        u, basis = username_u(h)
        add("username", bits(0.9, u), f"username '{h}' is one the subject uses ({basis})")

    profile_names = [str(attrs[k]) for k in ("fullname", "name") if attrs.get(k)]
    # A display name that just repeats the handle is the site's default, not independent evidence.
    echoes = [n for n in profile_names if seed.kind == "username" and _alnum(n) == _alnum(seed.value)]
    profile_names = [n for n in profile_names if n not in echoes]
    if names and echoes and not profile_names:
        add("name", 0.0, f"display name '{echoes[0]}' only repeats the username, so it isn't counted")
    # A handle-like display name (one word: "VellMedia" on github.com/example-user) that is another handle the subject
    # uses is evidence for, weighed like that handle, and never a rival real name. A real name that only collapses to
    # a handle ("Dorian Vell" for dorianvell) isn't: every namesake shows it. The account's own handle is an echo.
    own, theirs = _alnum(seed.value if seed.kind == "username" else (_handle(url) if url else "") or ""), \
        {_alnum(h): h for h in handles}
    if used := next((n for n in profile_names if not re.search(r"\s", n.strip()) and _alnum(n) in theirs
                     and _alnum(n) != own), None):
        u, basis = username_u(theirs[_alnum(used)], (taken or {}).get(theirs[_alnum(used)].lower()))
        add("username", bits(0.9, u), f"display name '{used}' is a username the subject uses ({basis})")
        profile_names = [n for n in profile_names if n != used]
    # Best pair wins: one alias matching outweighs another known name not matching.
    handle = seed.value if seed.kind == "username" else ""
    if pairs := [c for p in profile_names for s in names if (c := compare_names(p, s, handle))]:
        w, why = max(pairs)
        void = seed.kind == "username" and reasons and reasons[0][0] == 0.0 and reasons[0][1] == "username"  # handle didn't count
        if (seed.kind == "name" or attrs.get("guessed_from") or void) and w > 0:  # found by searching this name (or a handle made
            # from it, or a handle that didn't count): every namesake agrees, so it barely counts
            w, why = bits(0.99, 0.9), why + " (the name searched for; other people share this name)"
        add("name", w, why)
    # A name search that returns a crowd: at most about one of them is the subject, so each starts at 1 in the crowd, not
    # at PRIOR (1 in 10). Fifty court records for "Dorian Vell" in one county are not each an even chance.
    # ponytail: counts the source's records, not its people (one person can have several); it errs towards "a namesake",
    # and a date of birth, an address or a tie to a locked record still lifts the right one. Upgrade: people_index's groups.
    if seed.kind == "name" and crowd * PRIOR > 1:
        add("crowd", math.log2((1 / (crowd - 1)) / (PRIOR / (1 - PRIOR))),
            f"one of about {crowd} people with the name searched, so before anything else agrees it is 1 chance in {crowd}")

    flat = str(attrs).lower()
    for e in emails:
        # Gravatar names a picture by the hash of its owner's email (MD5, or SHA-256 since 2024): a field, or the
        # address of the profile picture itself on the many sites that take their pictures from Gravatar
        hashes = {hashlib.md5(e.strip().lower().encode()).hexdigest(), hashlib.sha256(e.strip().lower().encode()).hexdigest()}
        weak = (bits(0.9, 0.3), LEAD_WHY.format(f"the email {e}")) if lead(e) else None
        if attrs.get("gravatar_email_md5_hash") in hashes or hashes & set(GRAVATAR.findall(flat)):
            add("email", *(weak or (bits(0.99, 0.0001), f"Gravatar hash matches {e}")))
        elif e in flat:
            add("email", *(weak or (bits(0.99, 0.0001), f"profile lists {e}")))

    listed = phones(attrs)
    if said := next((ph for ph in of("phone") if len(re.sub(r"\D", "", ph)) >= 10 and re.sub(r"\D", "", ph)[-10:] in listed), None):
        add("phone", *((bits(0.9, 0.3), LEAD_WHY.format(f"the phone number {said}")) if lead(said) else
                       (bits(0.99, 0.0001), f"profile lists the phone number {said}")))

    profile_place = place_text(attrs)
    if known_places and profile_place:
        places = places or {}
        here = places.get(profile_place)
        pairs = [(geo.compare(here, there), k) for k in known_places if here and (there := places.get(k))]
        if pairs:  # closest of the subject's known places wins
            (tier, km), k = max(pairs, key=lambda p: PLACE_TIERS[p[0][0]][0])
            weight, phrase = PLACE_TIERS[tier]
            if tier in ("same region", "same area") and (u := geo.share(here)):  # u: the state's share of the people
                weight = bits(0.8, u) if tier == "same region" else max(weight, bits(0.7, u))  # an area is no commoner
            dist = f"{km:,.0f} km; " if _local(here) and _local(places[k]) else ""  # meaningless for a country or state
            # Where they grew up ('Tampa native'): the same area or region supports, anything else says nothing
            if not getattr(profile_place, "said", "").endswith("from") or tier in ("same area", "same region"):
                add("place", weight, f"{getattr(profile_place, 'said', 'location')} '{profile_place}' {phrase} '{k}' "
                                     f"({dist}read as {_short(here)})")
        else:
            missing = profile_place if not here else " / ".join(known_places)
            add("place", 0.0, f"couldn't place '{missing}', so location isn't counted")

    # The bio names a handle the subject uses, on another platform ("Tiktok 300k+ @ vellmedia"): a second identifier
    bio = " ".join(str(attrs.get(k) or "") for k in BIO_KEYS)
    if bio and handles:
        from .pivot import CROSS  # here: pivot imports match
        mine = {h.lower(): h for h in handles}
        this = (seed.value if seed.kind == "username" else _handle(url or "") or "").lower()
        if named := next((h for _, h in CROSS.findall(bio) if h.lower() in mine and h.lower() != this), None):
            u, basis = username_u(mine[named.lower()], (taken or {}).get(named.lower()))
            add("username", bits(0.9, u), f"bio names '{named}', a username the subject uses ({basis})")
    own = urlparse(norm_url(url)).netloc if url else ""
    me = _alnum(seed.value if seed.kind == "username" else _handle(url or "") or "")
    links = [l for l in URLISH.findall(" ".join(str(attrs.get(k, "")) for k in LINK_KEYS))
             if urlparse(norm_url(l)).netloc != own and not self_link(l, me)]
    known = next((l for l in links if norm_url(l) in known_urls), None)
    # a handle that is only their name run together (dorianvell, asmith) is anyone's: a link carrying it proves nothing
    words = {w for n in names for w in _clean(n).split()}
    mine_h = [h for h in handles if not of_name(_alnum(h), words)]
    shared = next((l for l in links for h in mine_h if re.search(rf"\b{re.escape(h.lower())}\b", l.lower())), None)
    if known:
        add("link", bits(0.9, 0.001), f"links to the subject's known profile {known}")
    elif shared:
        add("link", bits(0.5, 0.05), f"links to {shared}, which carries the subject's username")

    dobs = of("dob") + [d for d in [(facts or {}).get("subject_dob")] if d]
    ages = [int(a) for a in of("age") if str(a).strip().isdigit()]
    # an employer learned from an account counts only when she chose that account (a namesake's own employer, learned
    # from it or misread as hers, would otherwise confirm the namesake: the owner's timed run, github dorianvelltv)
    src = lambda v: str((derived or {}).get(v.lower(), "")).removeprefix("lead:").removeprefix("link:")
    jobs = [e for e in of("employer") if not src(e) or from_chosen(src(e), confirmed)]
    reasons += [(w, tag, why) for tag, w, why in _facts(attrs, dobs, ages, jobs)]
    if not attrs.get("guessed_from") and (year := _year_in_handle(seed.value if seed.kind == "username" else _handle(url or "") or "",
                                                                  dobs, ages)):
        add("dob", bits(0.5, 0.02), f"username carries '{year}', the subject's birth year")
    # Ties from one other page count once, at the strongest: a relative's profile that follows this account and tags
    # it is one person vouching, not two. The account's own page is exempt: its name and its place are separate facts.
    found, best, own = clues(attrs), {}, norm_url(url) if url else None
    for i, c in enumerate(found):
        key = norm_url(c["url"])
        if c["weight"] > 0 and key != own and (key not in best or c["weight"] > found[best[key]]["weight"]):
            best[key] = i  # the strongest clue from each other page
    for i, c in enumerate(found):
        w, key, also = c["weight"], norm_url(c["url"]), ""
        if w > 0 and key != own and best[key] != i:
            w, also = 0.0, " (same page as a stronger tie, counted once)"
        add(c["type"], w, (c["say"] or (f"{CLUE_WHAT.get(c['type'], c['type'].replace('_', ' '))}: '{c['quote']}'" if c["quote"]
            else CLUE_WHAT.get(c["type"], c["type"].replace("_", " ")))) + also)
    if attrs.get("read") in ("blocked", "failed") and not any(attrs.get(k) for k in ("fullname", "name", "bio", "image")):
        # an unread page says nothing: scored as unread, not as a blank profile (a later good read overrides the marker)
        add("unread", 0.0, f"couldn't read the page ({attrs['read']}); it is tried again on the next pass")
    reasons += extra or []
    if skip:
        reasons = [r for r in reasons if not skip(r[1], r[2])]
    if from_here:
        reasons.append((0.0, "username", f"{', '.join(repr(v) for v in from_here)} came from this account, so "
                                         f"{'it isn' if len(from_here) == 1 else 'they aren'}'t counted"))
    scales = learning.match_scales()  # {} until enough decisions: every weight as hand-set
    reasons = [(max(-learning.FACE_AGAINST, min(learning.FACE_FOR, w)) if tag == "face" else w * scales.get(tag, 1.0),
                tag, why) for w, tag, why in reasons]

    # Tradecraft: one identifier is never enough. If nothing but the handle agrees strongly,
    # the evidence for can't lift the profile above "roughly even chance" (the handle's
    # weight absorbs the cut); evidence against still counts in full. A face match never counts
    # as the second identifier: it is one capped reason, never a verdict. Nor does a place beside a
    # common handle, or beside the name searched for: thousands of strangers share both.
    prior = math.log2(PRIOR / (1 - PRIOR))
    over = prior + sum(w for w, *_ in reasons if w > 0) - ALONE  # how far the evidence for goes past where one identifier stops
    weak = seed.kind == "name" or (seed.kind == "username" and common)
    lone = {"place"} if weak else set()  # a face match is a strong clue of its own (no match is neutral: never added)
    first = 1 if seed.kind == "username" else 0  # a handle hit's handle is its first identifier
    if (seed.kind == "username" or weak and any(t == "place" and w > 0 for w, t, _ in reasons)) and over > 0 \
            and not any(w >= CORROBORATES for w, t, _ in reasons[first:] if t not in lone):
        if seed.kind == "username":
            w, tag, why = reasons[0]
            reasons[0] = (max(w - over, 0.0), tag, why + "; capped, no second identifier agrees")
            over -= w
        for i, (fw, t, fwhy) in enumerate(reasons):  # what the handle couldn't absorb comes off a face or place
            if t in lone and fw > 0 and over > 0:
                cut = min(fw, over)
                reasons[i] = (fw - cut, t, fwhy + ("; capped, a face alone isn't a second identifier" if t == "face" else
                                                   "; capped, a place beside a common name or handle isn't a second identifier"))
                over -= cut
    logit = prior + sum(w for w, *_ in reasons)
    p = 1 / (1 + 2 ** -logit)
    ranked = sorted(reasons, key=lambda r: -abs(r[0]))
    return p, verdict(p), [f"{w:+.1f} {why}" for w, _, why in ranked], [tag for _, tag, _ in ranked]


STATED_AGE = re.compile(r"\b(\d{2})\s?(?:y/?o\b|yrs?\.? old|years old|a[ñn]os\b)|\b(?:age|edad:?|tengo)\s?(\d{2})\b"
                        r"|\b(?:born|nac[ií](?:do|da)?) (?:in |en (?:el )?)?((?:19|20)\d\d)\b", re.I)  # English and Spanish
DOB_KEYS = ("dob", "date_of_birth", "birth_date", "birthdate", "birthday", "born", "birth_year", "year_of_birth")
AGE_KEYS = ("age",)
EMPLOYER_KEYS = ("employer", "company", "organization", "organisation", "work")


def clues(attrs: dict) -> list[dict]:
    """The finding's clues ({type, weight, url, quote}), weight filled from CLUE_BITS; one without a url never counts."""
    out = []
    for c in attrs.get("clues") or []:
        if isinstance(c, dict) and c.get("url") and c.get("type"):
            w = c.get("weight")
            out.append({"type": str(c["type"]), "url": str(c["url"]), "quote": str(c.get("quote") or "")[:200],
                        "weight": float(w) if isinstance(w, (int, float)) else CLUE_BITS.get(c["type"], 1.0),
                        "say": str(c.get("say") or "")})  # a clue's own describe-only sentence (hunt/detective.py)
    return out


def _year_in_handle(handle: str, dobs: list[str], ages: list[int]) -> str | None:
    """The subject's birth year (4 digits, or 2 at the end) written in a handle: 'jdoe1994', 'jane_doe94'."""
    years = {int(d[:4]) for d in dobs if d[:4].isdigit()} | {date.today().year - a for a in ages}
    for y in years:
        if str(y) in handle or re.search(rf"[a-z_.]{y % 100:02d}$", handle.lower()):
            return str(y) if str(y) in handle else f"{y % 100:02d}"
    return None


def phones(attrs: dict) -> set[str]:
    """The phone numbers a profile shows (last 10 digits): any number under a phone-like key, or a valid number
    written in its bio. Never an ID, count, URL or image key, whose long digit runs look like phone numbers."""
    shown = " ".join(str(v) for k, v in attrs.items() if PHONE_KEYS.search(str(k)) and not re.search(r"_?id$|url|image", str(k)))
    out = {d[-10:] for n in PHONEISH.findall(shown) if len(d := re.sub(r"\D", "", n)) >= 10}
    import phonenumbers
    bio = " ".join(str(attrs.get(k) or "") for k in BIO_KEYS)
    return out | {str(m.number.national_number)[-10:] for m in phonenumbers.PhoneNumberMatcher(bio, "US")
                  if len(str(m.number.national_number)) >= 10}


def _facts(attrs: dict, dobs: list[str], ages: list[int], employers: list[str]) -> list[tuple[str, float, str]]:
    """(tag, bits, why) for a record's date of birth, age and employer against the subject's dob, age and
    employer seeds. Ages and birth years agree within a year. A different employer isn't counted:
    people change jobs."""
    # ponytail: the first known date of birth and age only; several conflicting ones would need a best-of.
    out, dob, age = [], dobs[0] if dobs else "", ages[0] if ages else None
    known_year = int(dob[:4]) if dob else None
    years = (known_year - 1, known_year + 1) if known_year else \
        (date.today().year - age - 1, date.today().year - age) if age is not None else None  # birth years
    known = f"birth year {known_year}" if known_year else f"age {age}"
    said = next((str(attrs[k]) for k in DOB_KEYS if attrs.get(k)), "")
    full = re.search(r"(\d{4})-(\d\d)-(\d\d)", said) or re.search(r"(\d\d?)/(\d\d?)/(\d{4})", said)
    year = int(full.group(1) if len(full.group(1)) == 4 else full.group(3)) if full else \
        int(m.group(0)) if (m := re.search(r"\b(19|20)\d\d\b", said)) else None
    if year is None and (theirs := next((str(attrs[k]) for k in AGE_KEYS if attrs.get(k)), "")).strip().isdigit():
        year, said = date.today().year - int(theirs), f"age {theirs.strip()}"
    bio = " ".join(str(attrs.get(k) or "") for k in ("bio", "description", "about"))
    if year is None and (m := STATED_AGE.search(bio)):  # a bio's "29 y/o", "age 29", "born 1994"
        year = int(m[3]) if m[3] else date.today().year - int(m[1] or m[2])
        said = f"the bio's '{m[0].strip()}'"
    if years and year:
        iso = full and (full.group(0) if "-" in full.group(0) else f"{full.group(3)}-{int(full.group(1)):02d}-{int(full.group(2)):02d}")
        if dob and iso and iso == dob:
            out.append(("dob", bits(0.95, 0.0001), f"date of birth {iso} matches the subject's"))
        elif dob and iso:
            out.append(("dob", bits(0.95, 0.0001, agree=False), f"date of birth {iso} conflicts with the subject's {dob}"))
        elif years[0] <= year <= years[1]:
            out.append(("dob", bits(0.9, 0.05), f"{said or year} fits the subject's {known}"))
        elif year < years[0] - 1 or year > years[1] + 1:
            out.append(("dob", bits(0.9, 0.05, agree=False), f"{said or year} doesn't fit the subject's {known}"))
    # A birthday with no year ("July 26") against the file's date of birth: the investigator's dead giveaway,
    # weighed as insite.birthday_ties weighs a bio birthday (same day +3.5, strong; another day -1.5)
    # (not when a birthday clue is already on the account, from insite, the detective, a post or a chosen account:
    # one fact, counted once)
    bday = next((str(attrs[k]) for k in ("birthday", "birth_date", "birthdate", "born") if attrs.get(k)), "") or _bio_birthday(bio)
    if dob and bday and not re.search(r"\b(19|20)\d\d\b", bday) and not any(
            isinstance(c, dict) and str(c.get("type") or "").endswith("birthday") for c in attrs.get("clues") or []) \
            and (md := _month_day(bday)) and (born := _month_day(dob)):
        nice = f"{date(2000, *born):%B} {born[1]}"
        # another month rules it out; another day of the same month counts a little against
        out.append(("birthday", 3.5, f"the profile gives a birthday of {bday}, the same month and day as the file's date of birth")
                   if md == born else ("birthday", -3.5 if md[0] != born[0] else -1.5,
                                       f"the profile gives a birthday of {bday}; the file's date of birth is {nice}"))
    theirs = next((str(attrs[k]) for k in EMPLOYER_KEYS if attrs.get(k)), "")
    # past employers a LinkedIn page lists, strings or {company|name}
    past = [str(x.get("company") or x.get("name") or "") if isinstance(x, dict) else str(x)
            for k in ("employers", "experience", "past_employers") if isinstance(attrs.get(k), list) for x in attrs[k]]
    past = [p for p in past if p and _clean(p) != _clean(theirs)]
    same = lambda a, b: len(_clean(a)) >= 3 and fuzz.token_set_ratio(_clean(a), _clean(b)) >= 90
    if theirs and (hit := next((e for e in employers if same(e, theirs)), None)):
        out.append(("employer", bits(0.6, 0.01), f"employer '{theirs}' matches the subject's '{hit}'"))
    elif (pair := next(((p, e) for p in past for e in employers if same(e, p)), None)):
        out.append(("employer", bits(0.6, 0.01), f"lists the past employer '{pair[0]}', the subject's '{pair[1]}'"))
    elif hit := next((e for e in employers if len(_clean(e)) >= 4 and re.search(rf"\b{re.escape(_clean(e))}\b", _clean(bio))), None):
        out.append(("employer", bits(0.6, 0.02), f"bio names the subject's employer '{hit}'"))
    return out


MESES = {m: i for i, m in enumerate(("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
                                      "octubre", "noviembre", "diciembre"), 1)}
CUMPLE = re.compile(r"cumplea[ñn]os:?\s+(\d{1,2})\s+de\s+([a-záéíóú]+)", re.I)  # "Cumpleaños 9 de abril"


def _bio_birthday(bio: str) -> str:
    """A birthday a bio gives ("🎂 July 26", "bday 7/26", "Cumpleaños 9 de abril" as "April 9"); '' when none."""
    if (m := CUMPLE.search(bio or "")) and (month := MESES.get(m[2].lower().replace("setiembre", "septiembre"))):
        return f"{date(2000, month, 1):%B} {int(m[1])}"
    from .insite import bio_birthday  # here: insite imports match
    return bio_birthday(bio or "") or ""


def _month_day(s: str) -> tuple[int, int] | None:
    from .insite import month_day  # here: insite imports match
    return month_day(s)


def _clean(name: str) -> str:
    return " ".join(t for t in re.sub(r"[^\w\s]", " ", name.lower()).split() if len(t) > 1)


# Forms people really go by that the open nickname table leaves out
NICK_EXTRA = {"aubrey": {"abby", "bree", "brie"}, "abigail": {"abbie", "gail"}, "elizabeth": {"lizzy", "ellie", "eliza"},
              "jacqueline": {"jackie"}, "alexandra": {"lexi", "sasha"}, "alejandro": {"alex", "ale"}, "francisco": {"paco", "pancho"},
              "jose": {"pepe", "chepe"}, "guadalupe": {"lupe", "lupita"}, "jesus": {"chuy"}, "ignacio": {"nacho"}, "enrique": {"kike"}}
_EXTRA_BACK = {n: {full for full, ns in NICK_EXTRA.items() if n in ns} for ns in NICK_EXTRA.values() for n in ns}


def _forms(token: str) -> set[str]:
    """A first name's nicknames and full names, the open table's and NICK_EXTRA's."""
    return NN.canonicals_of(token) | NN.nicknames_of(token) | NICK_EXTRA.get(token, set()) | _EXTRA_BACK.get(token, set())


def _aliases(token: str) -> set[str]:
    return {token} | _forms(token)


def _related(a: str, b: str) -> bool:
    """One first name is the other, or a nickname of it ("Bill" and "William"); not merely sharing one ("Joe")."""
    return a == b or a in _forms(b) or b in _forms(a)


def _contained(a: str, b: str) -> list[str]:
    """The shorter name's words if all of them (or nicknames) appear in the longer name, else []."""
    short, long = sorted((_clean(a).split(), _clean(b).split()), key=len)
    pool = set().union(*map(_aliases, long))
    return short if short and len(short) < len(long) and all(_aliases(t) & pool for t in short) else []


def _alnum(text: str) -> str:
    return re.sub(r"[\W_]", "", text.lower())


def _short(place: "geo.Place") -> str:
    """'Phoenix, Maricopa County'; an ambiguous place keeps every reading ('… or …')."""
    return " or ".join(", ".join(alt.split(", ")[:2]) for alt in place.label.split(" or "))


def _local(place: "geo.Place") -> bool:
    return place.rank >= geo.CITY or place.size_km <= geo.LOCAL_KM


def norm_url(url: str) -> str:
    url = url.lower().strip().rstrip("/")
    url = re.sub(r"^https?://", "", url)
    return "https://" + re.sub(r"^www\.", "", url)
