"""The case report, laid out like an insurance or online-activity investigation report and written
from the case's own records: no language model.

Layout : header block; synopsis; assignment and scope; search
methodology; online presence table; identity confirmation; findings by platform, each with a
numbered exhibit; conclusion and recommendations; limitations (what we couldn't see);
disclaimers; certification; then Appendix A, the exhibits, and Appendix B, the search and case
log. Exhibit file names are the ones the evidence bundle uses (hunt/bundle.py).

Every sentence is a fixed template filled from the records and carries citations: A-<finding id>
(an account), E-<hit id> (a kept post or media item), M-<run rowid> (a source run), M-a<audit
rowid> (a case-log entry). say() refuses a sentence without one; exports print them as
"Ex. 3", "Acct. 2" or "Log 7". Machine readings never read stronger than "likely"; the subject is
"a person matching the details supplied" until the investigator confirms an account, and "they"
throughout; weights are never shown.
"""

import sys
import base64
import html
import io
import json
import mimetypes
import os
import re
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import bundle, case as casemod, graph, keep as keepmod, leads as leadsmod, notes as notesmod, search
from .case import EVIDENCE_NAME, Case
from .match import ICD203, norm_url
from .seed import now
from .sources.courts import STATES as STATE_NAMES

MARKED = {"him": "The investigator selected the {site} account as one possible account{when}.",  # stored values stay him/not him
          "not him": "The investigator ruled out the possible {site} account{when}.",
          "unsure": "The investigator was unsure about the possible {site} account{when}."}
SECTIONS = [("summary", "Synopsis"), ("scope", "What was asked"), ("identifiers", "Subject identifiers"),
            ("presence", "Online presence"), ("records", "Public records"), ("identity", "Why each possible account was considered"),
            ("people", "People around the subject"), ("found", "Findings by platform"),
            ("faces", "Pictures where a face is clearly visible"), ("mentions", "Mentions on the web"),
            ("timeline", "Timeline"), ("noted", "Also noted"), ("surveillance", "Suggested surveillance"),
            ("conclusion", "Conclusion and recommendations"), ("couldnt_see", "Limits: what could not be seen"),
            ("method", "Search methodology"), ("disclaimers", "Disclaimers")]
# The main platforms the presence table always lists, "no account found" included (search may send its own list)
MAIN = ("Facebook", "Instagram", "TikTok", "X", "YouTube", "LinkedIn", "Snapchat", "Reddit", "Threads", "Bluesky",
        "Pinterest", "Strava")
# Opinion words a report of facts shouldn't carry, with what to write instead. Flagged in rep["wording"], never blocked.
OPINION = {r"fraud\w*": "describe what the item shows, not what it means", r"clearly|obviously|undoubtedly|definitely|"
           r"certainly": "leave the word out", r"prove[sdn]?|proof": "write \"shows\"", r"l(?:ie|ied|ying)|faking|fake[sd]?|"
           r"malinger\w*|exaggerat\w*": "describe the activity and let the reader judge",
           r"\d{1,3}(?:\.\d+)?\s?%|0\.\d+": "no scores or weights in the report"}
OPINION_RE = re.compile(r"(?<![\w.])(" + "|".join(OPINION) + r")(?![\w.]*\d|\w)", re.I)  # not inside a version like 0.1.0
CLUE_WORDS = {"photo": "profile photo matches the file photo", "face": "an automated face comparison with the file photo", "city": "same city",
              "place": "same place", "employer": "same employer", "relative": "a relative named", "relatives": "relatives named",
              "crosspost": "the same post appears on another possible account", "cross-post": "the same post appears on another "
              "possible account", "username": "the same username", "email": "registered to the supplied email",
              "phone": "the supplied phone number", "dob": "the date of birth", "name": "the name only",
              "link": "a link between the accounts", "ai_link": "a link between the accounts", "identifier": "a supplied identifier",
              "circle": "a person around the subject tags or names this account", "web": "a web page names this account"}
WHO = {"unknown": None, "subject": "a face that may match their reference pictures", "him": "a face that may match their reference pictures",
       "other": "another person", "children": "a child"}
DAYPARTS = ((5, "morning (5–11)"), (11, "midday (11–14)"), (14, "afternoon (14–18)"), (18, "evening (18–23)"), (23, "night (23–5)"))
# Her two reports : the regular Social Media report, and the Internet Mining Search, which also
# takes in everything else the claimant is on or mentioned in: groups that post them, news, race results, business listings.
NO_VISIBLE = "No visible content is available, which may be due to privacy settings."  # the investigator: never "private" in an export; what was seen, and the likely reason
PRIVATE_SAID = re.compile(r"(?i)\b(?:it|the (?:possible )?account|this account|the profile) is private\b|\bis private\b")


def unprivate(text: str) -> str:
    """Any 'is private' another module wrote ('… (the possible account is private)') said as the investigator says it."""
    return PRIVATE_SAID.sub("shows no visible content, which may be due to privacy settings", str(text or ""))


CHOSEN = re.compile(r"\b([Tt])he chosen (?=(?:[\w().'&-]+ ){0,4}(?:accounts?|records?|profiles?)\b)")
TALLY = re.compile(r" \(taken on \d+ of \d+ sites checked\)")  # a count only a program makes


def alleged(x):
    """Every string of a finished report, said as the investigator says it: an account another module called 'the chosen …' is
    'the possible …' (her own choice is still one possible account), nothing is 'private', and no site tally."""
    if isinstance(x, str):
        return TALLY.sub("", CHOSEN.sub(r"\1he possible ", unprivate(x)))
    if isinstance(x, list):
        return [alleged(v) for v in x]
    return {k: v if k in ("url", "id", "zip_name", "file", "sha256") else alleged(v) for k, v in x.items()} if isinstance(x, dict) else x


KINDS_OF_REPORT = {"social": "Social Media Investigation", "mining": "Internet Mining Search",
                   "profile": "Profile report"}  # profile: its own layout, her social report after it when Fetch ran
MENTIONS = {"news", "activity", "athlinks", "ultrasignup", "usapl", "crossfit", "utr", "knot", "businesses", "registries",
            "opencorporates", "reviews", "web", "google"}  # sources whose hits are web mentions, not records or accounts
STORY = re.compile(r"/stories/(?!highlights/)", re.I)  # a story; a highlight (/stories/highlights/…) is kept
FACE = {"face", "clear_face", "portrait"}  # scan categories for a picture that shows a face clearly
# Words an export must never use (AGENTS.md "What Hunt may say"): no interpretation, nothing definitive about identity.
FORBIDDEN = re.compile(r"\bburner\w*|\bthe (?:subject|claimant) posted\b|\b(?:is|are|was|were) able to\b|\bcontradict\w*|\binconsisten\w*|\bviolat\w*|\bfaking\b|\bfake[sd]?\b|"
                       r"\bfraud\w*|\bmalinger\w*|\bexaggerat\w*|\blying\b|\bproves?\b|\bproof\b|\bconfirmed\b|\bverified\b|"
                       r"\bthe (?:claimant|subject)'s (?:account|profile)s?\b|\btheir account\b|\bclearly (?:shows?|is|was)\b|"
                       r"\bconsistent with\b|\bexceed\w* (?:the |her |his |their )?restrictions?\b|\bguilt\w*|\bcapable of\b|"
                       r"\bwhile (?:claiming|injured|on (?:disability|leave|workers'? comp\w*))\b|\bsuspicious\w*|"
                       # what a video is "about" is the client's call: say what is seen and heard
                       r"\b(?:(?:speak|talk)\w* about|discuss\w*(?: about)?) (?:the |their |his |her |an? )?(?:injur\w*|claim|accident|case|lawsuit)\b|"
                       r"\bthe (?:claimant|subject) (?:speaking|talking|saying|discussing)\b", re.I)
GROUP = re.compile(r"/groups?/|/communities/|/r/[^/]+/comments/", re.I)  # a post in a group or forum
TITLES = {"insurance": "Social Media and Online Activity Investigation", "background": "Online Presence Background Report",
          "diligence": "Online Due Diligence Report", "journalism": "Online Research Report"}
VERDICTS = [label for _, label in ICD203]
CEILING = "likely"  # the strongest wording a machine reading gets in a report
# Protected traits, dropped in screening mode (employment screening must not weigh them).
# Not a bare "race": in posts that's nearly always a running race.
PROTECTED = re.compile(r"\b(age|aged|born|birth\w*|gender|sex|pronouns?|racial|ethnic\w*|religio\w*|"
                       r"nationalit\w*|citizen\w*|marital|married|pregnan\w*|disab\w*|health|medical|injur\w*|"
                       r"union|politic\w*|orientation|veteran|genetic|colou?r|ancestry|creed|gay|lesbian|bisexual|"
                       r"transgender|trans|queer|church|mosque|synagogue|temple|wheelchair|cancer|chemo\w*|surger\w*|"
                       r"hospital\w*|diagnos\w*|therap\w*|rehab\w*|arrest\w*|convict\w*|felon\w*|jail\w*|prison\w*|"
                       r"criminal|probation|parole)\b", re.I)
# Family and other relationship words (graph.RELATIONS): screening drops any sentence about the subject that has one
# Words of three letters or fewer only in lower case, so "Pittsburgh, PA" and "MA" stay.
RELATION = re.compile(r"\b(?:(?i:" + "|".join(re.escape(w) for w in sorted(graph.RELATIONS, key=len, reverse=True)
                                                if len(w) > 3) + r")|" + "|".join(re.escape(w) for w in graph.RELATIONS
                                                                                 if len(w) <= 3) + r")(?![\w-])")
READ_AUTOMATICALLY = re.compile(r"bsky|bluesky|mastodon|youtube|tiktok", re.I)  # what posts.collect and hunt.public read
# Sources whose findings are records about a person, not accounts they run (hunt/sources: public records)
RECORDS = {"fec": "FEC itemized political contributions", "edgar": "SEC EDGAR filings",
           "npi": "the NPI healthcare provider registry", "courtlistener": "federal court dockets in CourtListener's RECAP archive",
           "licences": "state occupational and professional licences", "businesses": "state business registries",
           "fmcsa": "the FMCSA motor-carrier census", "courts": "state, county and city court records published as open data",
           **{f"courts_{st}": f"{name}'s public court portals" for st, name in (("pa", "Pennsylvania"), ("fl", "Florida"), ("ct", "Connecticut"),
                                                                            ("ok", "Oklahoma"), ("tx", "Texas"), ("mi", "Michigan"), ("ga", "Georgia"),
                                                                            ("oh", "Ohio"), ("az", "Arizona"), ("wi", "Wisconsin"))},
           "activity": "published powerlifting results (OpenPowerlifting)", "voter": "the states' voter files (Florida, North Carolina, Ohio)",
           "census1950": "the 1950 US Census name index (NARA)", "directories": "historic city directories (Internet Archive)",
           "vitals": "state death indexes (Utah)",
           "news": "newspaper stories (Chronicling America, Internet Archive, GDELT) naming them with a place, relative or employer",
           "parcels": "assessors' property records", "ucc": "state UCC filings", "discipline": "professional discipline records",
           "registries": "state business registries' public pages", "boards": "state licensing boards' lookups",
           "opencorporates": "company officer records (OpenCorporates)", "athlinks": "published race results (Athlinks)",
           "ultrasignup": "ultramarathon and trail race results (UltraSignup)", "usapl": "USA Powerlifting meet results",
           "crossfit": "CrossFit Games results", "utr": "tennis and pickleball ratings (UTR Sports)",
           "knot": "wedding registries and websites (The Knot)"}
# Screening (employment) mode leaves these sources out entirely: what they reveal is protected in several states
SCREENED = {"fec": "political affiliation", "npi": "health", "voter": "political activity"}  # voter: legal.md V4, D23
# …and court dockets whose subject is health or politics
SENSITIVE_CASE = re.compile(r"medical|malpractice|health|disab|social security|medicare|medicaid|erisa|mental|"
                            r"pregnan|drug|politic|election|voting|campaign", re.I)
KEPT = ("kept", "in report")  # her "Keep" is the only step: a kept item is printed
MAX_EMBED = 8 << 20  # images larger than this stay out of the HTML export
WEEKDAYS = ("Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays")
CERTIFY = ("I personally conducted or supervised the work described in this report, using only publicly available "
           "sources. After diligent inquiry, I believe the facts stated in it are true and correct.")
# Claims and diligence work is not a consumer report; employment screening may be one (FCRA), so say so.
NOT_CONSUMER = ("This report is not a consumer report and must not be used to decide credit, insurance underwriting, "
                "employment or housing.")
FCRA = ("If this report is used to make an employment decision, it may be a consumer report under the Fair Credit "
        "Reporting Act, with disclosure, consent and adverse-action duties; use the screening version.")

# --- the investigator's report settings (one per machine, under HUNT_HOME) ----------------------------

SETTINGS = ("firm", "investigator", "licence", "contact", "timezone", "confidentiality", "pixelate_children",
            "phone", "fax", "website", "office", "disclaimer", "closing", "layout",  # her report details: footer, closing, disclaimer
            "records_always", "faces_always", "archives_always", "variants_always", "emails_always", "deep_always")
# The on/off settings, with their defaults; the rest are text. All but the first are how a NEW case starts (app.py's
# create_case copies them into the case, see case_defaults); a case that exists keeps its own switches.
FLAGS = {"pixelate_children": False, "records_always": True, "faces_always": True, "archives_always": True, "variants_always": True,
         "emails_always": True, "deep_always": False}
# setting → the case meta it writes when it differs from what a case does on its own (search.py reads these)
STARTS = {"records_always": ("records", "off"), "faces_always": ("face_basis", "off"), "archives_always": ("archives", "off"),
          "variants_always": ("variants", "off"), "emails_always": ("emails", "off"), "deep_always": ("deep", "on")}
CONFIDENTIAL = "Confidential: prepared for the client named above, for the purpose stated. Not for distribution."
LOGO_MAX = 2 << 20


def _settings_file() -> Path:
    return casemod.HOME / "report-settings.json"


def logo_path() -> Path | None:
    return next((p for ext in ("png", "jpg") if (p := casemod.HOME / f"report-logo.{ext}").is_file()), None)


def settings() -> dict:
    """{firm, investigator, licence, contact, timezone, confidentiality, pixelate_children: bool, logo: bool}, with
    defaults. pixelate_children: an exhibit where a child may be visible goes into the report blurred (the original
    is never altered)."""
    f = _settings_file()
    saved = json.loads(f.read_text()) if f.exists() else {}
    out = {k: saved.get(k, FLAGS[k]) is not False if k in FLAGS else saved.get(k) or "" for k in SETTINGS}
    out["timezone"] = out["timezone"] or _local_zone()
    out["confidentiality"] = out["confidentiality"] or CONFIDENTIAL
    return {**out, "logo": logo_path() is not None}


def case_defaults() -> dict:
    """What a new case starts with, from her settings: {meta key: value} to write into the case. Only what differs from a
    case's own behaviour is written (a step is on unless 'off'; digging longer is off unless 'on')."""
    s = settings()
    return {key: value for flag, (key, value) in STARTS.items() if s[flag] == (value == "on")}


def save_settings(**changes) -> dict:
    """Update some settings ('' clears one). ValueError on an unknown field, a bad value or a bad time zone."""
    if unknown := set(changes) - set(SETTINGS):
        raise ValueError(f"unknown settings: {', '.join(sorted(unknown))}")
    for k, v in changes.items():
        if k in FLAGS:
            if not isinstance(v, bool):
                raise ValueError(f"{k} must be true or false")
        elif not isinstance(v, str) or len(v) > 500:
            raise ValueError(f"{k} must be text of at most 500 characters")
        if k == "timezone" and v:
            try:
                ZoneInfo(v)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("timezone must be a zone name like America/New_York")
    f = _settings_file()
    saved = json.loads(f.read_text()) if f.exists() else {}
    saved.update({k: v.strip() if isinstance(v, str) else v for k, v in changes.items()})
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(saved, indent=1, ensure_ascii=False))
    return settings()


def save_logo(data: bytes | None):
    """A PNG or JPEG logo for the report header, or None to remove it. ValueError for anything else."""
    from PIL import Image
    for old in casemod.HOME.glob("report-logo.*"):
        old.unlink()
    if data is None:
        return
    if len(data) > LOGO_MAX:
        raise ValueError("the logo must be under 2 MB")
    try:
        with Image.open(io.BytesIO(data)) as im:
            kind = {"PNG": "png", "JPEG": "jpg"}.get(im.format)
            im.verify()
    except Exception:
        kind = None
    if not kind:
        raise ValueError("the logo must be a PNG or JPEG image")
    casemod.HOME.mkdir(parents=True, exist_ok=True)
    (casemod.HOME / f"report-logo.{kind}").write_bytes(data)


WINDOWS_ZONES = {"Eastern Standard Time": "America/New_York", "Central Standard Time": "America/Chicago",
                 "Mountain Standard Time": "America/Denver", "US Mountain Standard Time": "America/Phoenix",
                 "Pacific Standard Time": "America/Los_Angeles", "Alaskan Standard Time": "America/Anchorage",
                 "Hawaiian Standard Time": "Pacific/Honolulu"}  # shortcut: US zones only; the host PC is Eastern


def _local_zone() -> str:
    """This computer's time zone name: macOS and Linux keep it as a link to the zone file; elsewhere (Windows) the
    name Python gives, if it's a zone name ZoneInfo knows, else UTC."""
    real = os.path.realpath("/etc/localtime")
    if "zoneinfo/" in real:
        return real.split("zoneinfo/", 1)[1]
    name = str(datetime.now().astimezone().tzinfo)
    name = WINDOWS_ZONES.get(name.replace("Daylight", "Standard"), name)  # Windows says "Eastern Standard Time"
    try:
        ZoneInfo(name)
        return name
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"


# --- helpers ----------------------------------------------------------------------------------------

def cap(verdict: str) -> str:
    return verdict if VERDICTS.index(verdict) <= VERDICTS.index(CEILING) else CEILING


def _plain(reason: str) -> str:
    return reason.split(" ", 1)[1] if reason[:1] in "+-" else reason


def _many(n: int, word: str) -> str:
    return f"{n} {word}{'s' * (n != 1)}"


def _end(text: str) -> str:
    """The investigator's own words as a sentence: a full stop unless it already ends in one."""
    text = text.strip()
    return text if text[-1:] in ".!?" else text + "."


def _when(ts: str | None, tz: str, with_time: bool = True) -> str:
    """'April 12, 2026 at 2:03 PM EDT' in the investigator's zone (without the time: the day in that zone, never
    UTC's); a bare date stays a date."""
    if not ts:
        return "undated"
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return str(ts)
    if len(str(ts)) <= 10:  # a date on its own is written out with its year (her rule)
        return _long(f"{t:%Y-%m-%d}")
    t = (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(ZoneInfo(tz))
    day = f"{t:%B} {t.day}, {t.year}"
    return f"{day} at {t.hour % 12 or 12}:{t:%M %p} {t.tzname()}" if with_time else day


def _utc(ts: str | None) -> str:
    """The same instant as ISO 8601 UTC, for exhibit metadata."""
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return ""
    return (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_ZONE = {"tz": None}  # shortcut: compose() sets the investigator's zone for _long; pass tz through if reports ever run in parallel


def _long(ts: str | None, tz: str | None = None) -> str:
    """'May 10, 2026': the full date with the year, as a client reads it months later; a time is placed in the
    investigator's own zone first, so 01:00 UTC on the 4th reads as the 3rd in Florida."""
    tz = tz or _ZONE["tz"]
    try:
        if tz and len(str(ts)) > 10:
            t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            d_ = (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(ZoneInfo(tz)).date()
        else:
            d_ = date.fromisoformat(str(ts)[:10])
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return "an unknown date"
    return f"{d_:%B} {d_.day}, {d_.year}"


def _iso_long(v) -> str:
    """A date she typed, written out when it is a date (anything else is left as she typed it)."""
    return _long(str(v)[:10]) if re.match(r"\d{4}-\d\d-\d\d", str(v or "")) else str(v or "")


def local_day(ts: str | None) -> str:
    """'2026-12-05': the day a capture was made, in the investigator's zone (a file named for UTC's day read a day ahead
    of its own exhibit line in the evening)."""
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return f"{(t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(ZoneInfo(_ZONE['tz'] or settings()['timezone'])):%Y-%m-%d}"
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return str(ts or "")[:10]


def media_kind(h: dict) -> str | None:
    """'video' or 'image' for a hit: scan's media kind when it sends one, else a hit with a start time is from a video."""
    return h.get("media_kind") or ("video" if h.get("t0") is not None else "image" if h.get("file") else None)


def _kinds(post: dict) -> list[str]:
    """The kind of each media item in a post (image, video), whether media holds dicts or (kind, url) pairs."""
    return [m.get("kind") if isinstance(m, dict) else m[0] for m in post.get("media") or [] if m]


def _tagging(post: dict, people: list[dict]) -> dict | None:
    """A post someone else made (collect's post_extra by_others) and the accounts it tags or names: {by: the poster's
    handle, tags: the possible accounts' handles among them, others: the rest, target: the first possible account's
    url, where her report files it}. None for the account's own posts."""
    ex = post.get("extra") or {}
    if not ex.get("by_others"):
        return None
    named = [str(t).lstrip("@") for t in (ex.get("tagged") or []) + (ex.get("mentions") or []) if t]
    host = lambda u: (u or "").split("/")[2] if (u or "").count("/") >= 2 else ""
    # one handle on two sites: the account on the post's own site, not whichever sorted last
    mine = {_handle(c).lstrip("@").lower(): c for c in sorted(people, key=lambda c: host(c["url"]) == host(post.get("url")))}
    tags = [t for t in dict.fromkeys(named) if t.lower() in mine]
    tagged_ = {str(t).lstrip("@").lower() for t in ex.get("tagged") or []}
    return {"by": ex.get("posted_by") or ex.get("handle") or _post_handle(post), "tags": tags,
            "tagged": not tags or any(t.lower() in tagged_ for t in tags),  # ai's shape: tagged (photo tags), mentions (@ in the caption)
            "others": [t for t in dict.fromkeys(named) if t.lower() not in mine],
            "target": mine[tags[0].lower()]["url"] if tags else None}


def _post_handle(post: dict) -> str | None:
    """The handle a post was saved under: its own (collect's), else the last part of its account's address."""
    acct = (post.get("account_url") or "").rstrip("/")
    return (post.get("extra") or {}).get("handle") or (acct.rsplit("/", 1)[-1].lstrip("@") if acct else None) or None


def _caption(text: str | None) -> str:
    """The caption once: a listing's cut-off title ("…the video,...") ahead of the full text it starts is dropped."""
    first, _, rest = (text or "").strip().partition("\n")
    cut = re.sub(r"(?:\.\.\.|…)\s*$", "", first).strip()
    return rest.strip() if rest and cut != first.strip() and rest.strip().startswith(cut) else (text or "").strip()


UNDESCRIBED = re.compile(r"(?i)^picked by the picture search\b|not yet described\.?$")  # scan.py's placeholder for a pick


def public_ids(case: Case) -> list[dict]:
    """The possible identifier the ids session locked in (hunt/recordsmap/lockin.py): case meta 'public_id', one object
    {identifier, type, issuer, state, name, city, issued, expires, status, url, checked_at, screenshot}, refreshed first;
    else its earlier 'locked_id' (its own describe-only `quote`). [] when none."""
    before = {k: case.meta(k) for k in ("public_id", "locked_id")}
    try:  # current at report time (the ids session's lock_in writes meta public_id; {} when nothing is locked)
        from .recordsmap.lockin import lock_in
        fresh = lock_in(case)
    except Exception:  # noqa: BLE001  not in this copy, or it failed: what was saved stands
        fresh = None
    for k, v in before.items():  # nothing locked this time: an ID saved earlier (or set by hand) is not wiped
        if not fresh and v:
            case.db.execute("insert or replace into meta values (?, ?)", (k, v))
    try:
        got = json.loads(case.meta("public_id") or "{}")
        if not (isinstance(got, dict) and (got.get("identifier") or got.get("url"))) and not isinstance(got, list):
            locked = json.loads(case.meta("locked_id") or "null")  # its first shape, from before it wrote public_id
            return [locked] if isinstance(locked, dict) and locked.get("quote") else []
    except ValueError:
        return []
    return [r for r in (got if isinstance(got, list) else [got]) if isinstance(r, dict) and (r.get("identifier") or r.get("url"))]


def _agreed(r: dict) -> str | None:
    """'Agrees with the subject on: middle name, town' (her own call and the name alone left out)."""
    keep = [a for a in r.get("agreed") or [] if isinstance(a, str) and a not in ("name", "her own call")]
    return f"Agrees with the subject on: {', '.join(keep)}." if keep else None


def public_sentence(r: dict) -> str:
    if r.get("quote"):  # lockin's own sentence: already describe-only, every date with its year
        return r["quote"].rstrip(".") + "." + (f" Source: {r['url']}." if r.get("url") else "")
    return _public_sentence(r)


def _public_sentence(r: dict) -> str:
    """Describe only: what the record lists, to whom as printed on it, from where; never that the subject holds it.
    'A public record from the Florida Board of Nursing lists license RN 1234567, issued to Dana Mercer of Tampa on
    March 3, 2019 (status: Active; expires April 30, 2027), as read on December 5, 2026. Source: <url>.'"""
    day = lambda v: _long(str(v)) if v and re.match(r"\d{4}-\d\d-\d\d", str(v)) else v
    src = r.get("issuer") or (f"{r['state']} public records" if r.get("state") else "a public source")
    what = " ".join(filter(None, (r.get("type"), r.get("identifier")))) or "a record"
    to = f", issued to {r['name']}" if r.get("name") else ""
    of = f" of {r['city']}" if r.get("city") and r.get("name") else ""
    on = f" on {day(r['issued'])}" if r.get("issued") else ""
    extra = "; ".join(filter(None, (r.get("status") and f"status: {r['status']}", r.get("expires") and f"expires {day(r['expires'])}")))
    read = f", as read on {day(r['checked_at'])}" if r.get("checked_at") else ""
    return (f"A public record from {src} lists {what}{to}{of}{on}" + (f" ({extra})" if extra else "") + read + "."
            + (f" Source: {r['url']}." if r.get("url") else ""))


# rank's three friends-list ties (rank, 2026-12-05); other circle ties (comments, a bio's employer) aren't about the list
FRIEND_TIES = ("Its friends or followers include", "It is in the friends or followers of a possible account of", "Friends include")


def _friends_line(cand: dict | None) -> str | None:
    """Her answer 7: what the account's friends list showed (rank's friends_list), described only. 'not read' says
    nothing: Hunt holds no Facebook sign-in, so it wasn't looked at, which isn't the same as empty. Relatives are named
    only from the account's own 'circle' ties."""
    state = (cand or {}).get("friends_list")
    if state == "private":
        return "No visible friends list is available, which may be due to privacy settings."
    if state == "not listed":
        return "The account is public but lists no friends."
    if state == "listed":
        named = [t["text"].rstrip(".") for t in (cand or {}).get("ties") or [] if isinstance(t, dict) and t.get("kind") == "circle" and str(t.get("text") or "").startswith(FRIEND_TIES)]
        return " ".join(["Its friends list was read."] + [f"{n}." for n in named])  # rank's ties are whole sentences
    return None


def area_sentence(area: dict) -> str | None:
    """Rank's running possible current area (case meta 'possible_area': {place, signals: [{kind, what, url, date}],
    checked_at}) as one described sentence: where public material places activity, each piece with its address.
    `what` is rank's own phrase with any date written out with the year ("a check-in posted March 3, 2026"). Never that
    the subject lives there; a signal without a url doesn't count."""
    sig = [x for x in (area or {}).get("signals") or [] if isinstance(x, dict) and x.get("what") and x.get("url")]
    sig += [{"what": _piece(x), "url": x["url"], "date": x.get("date"), "whole": True} for x in (area or {}).get("pieces") or []  # rank's build["area"]: each names its place
            if isinstance(x, dict) and x.get("url") and x.get("agrees", True) is not False and _piece(x)]
    if not (area or {}).get("place") or not sig:
        return None
    sig.sort(key=lambda x: x.get("date") or "")
    place = str(area.get("read") or area["place"]).strip().rstrip(".")
    out = []
    for x in sig:  # one sentence each: "A check-in posted March 3, 2026 places one possible account in Orlando, Florida (link)."
        what = _dates_long(str(x["what"]).strip().rstrip("."))
        what = what[:1].upper() + what[1:]
        out.append(f"{what} ({x['url']})." if x.get("whole") else f"{what} {place} ({x['url']})." if re.search(r"\blists(?: the (?:location|school|place))?$", what)
                   else f"{what} places one possible account in {place} ({x['url']}).")
    return " ".join(out)


def _piece(x: dict) -> str:
    """A piece of rank's area or hometown ({place, said, url, date} or {text, url, date}) in her words: what the page
    lists, never 'lives in', 'is from' or 'theirs'; any date written out with its year."""
    if x.get("text"):
        t = str(x["text"])
    else:
        said, place = str(x.get("said") or "").strip(), str(x.get("place") or "").strip()
        said = re.sub(r"\bsays (?:it |they )?lives in\b", "lists the location", said)
        said = re.sub(r"\bsays (?:it |they )?(?:went to school at|studied at)\b", "lists the school", said)
        said = re.sub(r"\bsays (?:it |they )?(?:is|are) from\b", "lists the hometown", said)
        said = re.sub(r"^the record locked as theirs$", "the public record selected in this case lists", said)
        said = re.sub(r":\s*location$", " lists the location", said)
        # a quoted post ("A video posted March 3, 2026 says: “…”") names its place first: "Denver, CO: A video …"
        t = f"{place}: {said}" if place and re.match(r"A (?:video|photo|post|reel|story)\b.* says: “", said) else f"{said} {place}".strip() if said else place
    t = re.sub(r"(?i)\b(?:lives in|is from|theirs)\b", "lists", t)
    when = f", dated {_long(str(x['date'])[:10])}" if x.get("date") and not re.search(r"\b\d{4}\b", t) else ""
    return _dates_long(t) + when


def hometown_sentence(h: dict) -> str | None:
    """Rank's possible hometown (build["hometown"]: {place, read, pieces: [{text, url, date}]}), its own line, never
    merged with the current area: "A possible
    hometown, Athens, Pennsylvania: one possible account lists Athens Area High School (link)." The town with its state,
    never its county. Never 'lives in' or 'is from'; a piece without a link doesn't count."""
    from .sources.courts import STATES
    pieces = [x for x in (h or {}).get("pieces") or [] if isinstance(x, dict) and x.get("url") and _piece(x)]
    town, _, st = str((h or {}).get("place") or "").partition(", ")
    place = f"{town}, {STATES[st.strip().upper()]}" if st.strip().upper() in STATES else \
        str((h or {}).get("read") or (h or {}).get("place") or "").strip().rstrip(".")
    if not place or not pieces:
        return None
    parts = [f"{_piece(x).rstrip('.')} ({x['url']})" for x in sorted(pieces, key=lambda x: str(x.get("date") or ""))]
    return f"A possible hometown, {place}: {_and(parts)}."


def kin_sentence(r: dict) -> str | None:
    """One of rank's possible relatives (search.build's possible_relatives: {key, name, relation, said, reasons: [{text,
    url}], accounts, decision}) as her report says it: one she confirmed is "named by the investigator as the subject's
    mother"; one she hasn't decided on is "a possible mother", every reason with its link. One she rejected, a possible
    minor prints like any other, marked "(possible minor)". One with no linked
    reason never prints."""
    reasons = [x for x in r.get("reasons") or [] if isinstance(x, dict) and x.get("url") and x.get("text")]
    if r.get("decision") in ("not her", "no") or not r.get("name") or not reasons:
        return None
    rel = (r.get("relation") or "relative").strip()
    head = (f"{r['name']}, named by the investigator as the subject's {rel}" if r.get("decision") == "her" and rel != "relative"
            else f"{r['name']}, named by the investigator as a relative of the subject" if r.get("decision") == "her"
            else f"{r['name']}, a possible {rel}") + (" (possible minor)" if r.get("minor") or r.get("possible_minor") else "")
    accts = ["@" + a.rstrip("/").rsplit("/", 1)[-1].lstrip("@") if "/" in a else a for a in r.get("accounts") or [] if a]
    if accts:
        head += f"; one possible account: {accts[0]}" if len(accts) == 1 else f"; possible accounts: {_and(accts)}"
    why = [f"{_file_relation(_dates_long(str(x['text']).strip().rstrip('.')))} ({x['url']})." for x in reasons]
    return " ".join([f"{head}."] + [w[:1].upper() + w[1:] for w in why])


PROFILE_AT = {"instagram": "https://www.instagram.com/{}/", "tiktok": "https://www.tiktok.com/@{}", "x": "https://x.com/{}",
              "threads": "https://www.threads.net/@{}", "bluesky": "https://bsky.app/profile/{}"}


def seen_sentence(p: dict) -> str | None:
    """One person from collect.people_seen (the ai session's: {handle, name, platform, comments, tagged, mentions,
    tagged_them, posts, first, last}), described with counts and full dates: "@mom.doe (Mary Doe,
    https://www.instagram.com/mom.doe/) appears on 6 posts between March 1, 2025 and November 20, 2026: 7 comments on
    the possible accounts' posts, and tagged in 2 of them." Nothing about who they are to the subject."""
    h = str(p.get("handle") or "").lstrip("@")
    if not h or not p.get("posts"):
        return None
    n = lambda k: int(p.get(k) or 0)  # noqa: E731
    parts = [f"{n('comments')} comment{'s' * (n('comments') != 1)} on the possible accounts' posts" if n("comments") else None,
             f"tagged in {n('tagged_them')} of them" if n("tagged_them") else None,
             f"@-named in {n('mentions')} of their captions" if n("mentions") else None,
             f"{n('tagged')} post{'s' * (n('tagged') != 1)} of their own that name{'s' * (n('tagged') == 1)} one possible account" if n("tagged") else None]
    link = (PROFILE_AT.get(str(p.get("platform") or "").lower()) or "").format(h) if str(p.get("platform") or "").lower() in PROFILE_AT else ""
    who = f"@{h}" + (f" ({', '.join(filter(None, (p.get('name'), link)))})" if p.get("name") or link else "")
    span = (f" on {_long(p['first'])}" if p.get("first") == p.get("last") else f" between {_long(p['first'])} and {_long(p['last'])}") \
        if p.get("first") else ""
    posts = int(p["posts"]) if not isinstance(p["posts"], (set, list)) else len(p["posts"])
    return f"{who} appears on {posts} post{'s' * (posts != 1)}{span}" + (f": {_and([x for x in parts if x])}." if any(parts) else ".")


def people_seen(case: Case, most: int = 10) -> list[str]:
    """The people seen most on and around the possible accounts' posts (collect.people_seen), those on two posts or more
    or with a post of their own naming an account, at most `most`. [] where collect hasn't got it."""
    try:
        from .collect import people_seen as seen
        rows = seen(case)
    except Exception:  # noqa: BLE001  the ai session's reader not merged, or nothing collected
        return []
    count = lambda p: len(p["posts"]) if isinstance(p.get("posts"), (set, list)) else int(p.get("posts") or 0)  # noqa: E731
    keep = [p for p in rows if count(p) >= 2 or int(p.get("tagged") or 0)]
    return [t for p in keep[:most] if (t := seen_sentence(p))]


def _possibly(label: str) -> str:
    """'a possible spouse', 'a possible relative (lives with them)': a relationship is never stated as fact (her rule)."""
    low = (label or "possible relative").lower()
    if low in ("spouse", "partner", "parent", "brother or sister", "grown child", "child"):
        return f"a possible {low}"
    return "a possible relative" if low == "possible relative" else f"a possible relative ({low})"


def possible_relatives(case: Case) -> list[dict]:
    """The family search's people (circle.json, hunt/circle.py people_view) as her report lists them: each a possible
    relative with what ties them, the page that says so and any possible accounts. Described only: never that
    they are family, only what the record or post says."""
    try:
        from . import circle
        ring = circle.load(case)
    except Exception:  # noqa: BLE001  the family search never ran here
        return []
    ran = case.rows("select ts from audit where action = 'family search' order by rowid desc limit 1")
    try:
        said_no = {str(d.get("name") or "").strip().lower() for d in json.loads(case.meta("relative_decisions") or "{}").values()
                   if isinstance(d, dict) and d.get("decision") in ("not her", "no")}  # rank's search.relative_decisions
    except ValueError:  # unreadable: nothing ruled out
        said_no = set()
    out = []
    for p in ring.get("people") or []:
        if not p.get("name"):
            continue
        # rank's reason when it saved one ("same surname, tagged in 4 posts 2024-2026"), else circle's plain `how`
        reason = p.get("reason") or "; ".join(str(r) for r in p.get("reasons") or [] if r) or p.get("why") or ""
        reason = reason.strip() if isinstance(reason, str) else ""
        how = str(p.get("how") or "").strip()
        if str(p.get("decision") or "").lower() in ("not her", "not him", "no") or p["name"].strip().lower() in said_no:
            continue  # her "no" is kept for the search, never printed as a finding
        how = f"{reason[:1].upper() + reason[1:]}" if reason else \
            "Listed in the subject file provided for this case." if how in ("You told us.", "") else how
        out.append({"name": p["name"], "label": p.get("label") or "Possible relative", "how": how, "url": p.get("source_url"),
                    "accounts": [a.get("url") if isinstance(a, dict) else str(a) for a in p.get("accounts") or [] if a],
                    "minor": bool(p.get("minor")), "searched": ran[0]["ts"][:10] if ran else None,
                    "looked_up": bool(p.get("searched") or p.get("accounts"))})  # a possible minor's own accounts were looked for
    return out


def _plain_what(text: str) -> str:
    from .vlm import plain_what  # the scan's own cleaning (interpreting words, guessed weights), applied again at export
    return plain_what(text)


def undescribed(h: dict) -> bool:
    """A moment the picture search picked (by category) that no one has described: an export never shows its category
    as if it said what the picture shows."""
    return bool(UNDESCRIBED.search((h.get("what") or "").strip()))


def describe(h: dict, edited: str | None = None, person: str = "the subject", caption: str | None = None,
             items: list[str] | None = None, handle: str | None = None, tag: dict | None = None, at: str | None = None) -> str:
    """Her sentence, nothing paraphrased, never saying the account is theirs (AGENTS.md): "On May 10, 2026, the TikTok
    account @name (one possible account) posted a video with the caption '<caption copied exactly>'." Then what the picture shows ("The video shows a person lifting a box.") and what is said, copied
    exactly ("In the video the subject states, '<words>' (at 0:42).") Her own wording wins when she edited it."""
    if edited:
        return edited
    kind = {"video": "video", "image": "photo", "photo": "photo"}.get(media_kind(h) or "", "post")
    when = f"On {_long(h['posted_at'])}, " if h.get("posted_at") else "On a date the platform does not show, "
    caption = (caption if caption is not None else h.get("caption") or "").strip()
    many = [k for k in (items or []) if k in ("image", "photo", "video")]  # the post's own media, from the post data
    if len(many) > 1:  # a carousel: say how many, and of what (Instagram's dots)
        v = sum(k == "video" for k in many)
        posted = f" {len(many)} photos" if not v else f" {len(many)} videos" if v == len(many) else \
            f" {len(many)} items ({len(many) - v} photo{'s' * (len(many) - v != 1)} and {v} video{'s' * (v != 1)})"
    else:
        posted = f" a {kind}" if kind != "post" else ""
    site = h.get("source") or ""
    who = (f"the {site} account @{handle.lstrip('@')} (one possible account)" if handle else
           f"one possible {site} account").replace("  ", " ")
    posted += f" at {at.strip()}" if at and at.strip() else ""  # the post's own location tag or check-in
    out = [f"{when}{who} posted{posted}" + (f" with the caption '{caption}'" + "." * (caption[-1:] not in ".!?") if caption else ".")]  # no '…today.'.
    if tag:  # someone else's post: who posted it and whom it tags; the subject is never said to be in it
        person = "a person"
        on = f" on {_long(h['posted_at'])}" if h.get("posted_at") else " on a date the platform does not show"
        names = [f"one possible account, @{t}" if len(tag["tags"]) == 1 else f"@{t}" for t in tag["tags"]]
        tagged = _and([(f"possible accounts {_and(names)}" if len(tag["tags"]) > 1 else _and(names)) if tag["tags"] else None]
                      + [f"@{t}" for t in tag["others"][:5]]) or "no account Hunt could read"  # every account it tags, named
        verb = "tags" if tag.get("tagged") else "names"  # a caption's @mention names an account; a photo tag tags it
        out = [f"{f'A {kind} posted' if kind != 'post' else 'A post'} by the {site} account @{str(tag['by'] or '').lstrip('@')}{on} {verb} {tagged}."
               .replace("by the  account", "by the account")
               + (f" Its caption reads '{caption}'" + "." * (caption[-1:] not in ".!?") if caption else "")]
    if len(many) > 1:
        kind = f"{kind} in the post" if kind != "post" else "post"
    what = (h.get("what") or "").strip().rstrip(".")
    said = re.match(r"(?i)said in the video:\s*[“\"'](.+?)[”\"']?$", what)
    quotes = [q for q in h.get("quotes") or [] if isinstance(q, dict) and q.get("text")]
    if said or h.get("said") or quotes:
        mmss = lambda t: f" (at {int(t) // 60}:{int(t) % 60:02d})" if isinstance(t, (int, float)) else ""
        lang = f" from {h['lang']}" if h.get("lang") and str(h["lang"]).lower() not in ("en", "english") else ""
        tr = lambda q: f" (English translation{lang}: '{q['translation'].strip()}')" if q.get("translation") else ""
        first = quotes[0] if quotes else {}
        text = (h.get("said") or first.get("text") or (said[1] if said else "")).strip()
        t = next((x for x in (h.get("said_at"), first.get("t"), h.get("t0")) if isinstance(x, (int, float))), None)
        out.append(f"In the video {person} states, '{text}'{mmss(t)}.{tr(first) if first and not h.get('said') else ''}")
        for q in quotes[1:4] if not h.get("said") else [q for q in quotes if q["text"].strip() not in text][:3]:
            out.append(f"At {mmss(q.get('t')).strip(' ()').replace('at ', '') or 'another point'} {person} states, "
                       f"'{q['text'].strip()}'.{tr(q)}")
    elif what and not re.match(r"(?i)caption:|picked by the picture search", what) and (what := _plain_what(what).rstrip(".")):
        out.append(f"The {kind} shows {what[:1].lower() + what[1:]}.")
    elif undescribed(h) or ((raw := (h.get("what") or "").strip()) and not re.match(r"(?i)caption:", raw)):  # a placeholder, or one cleaned to nothing
        out.append(f"What the {kind} shows has not been described yet.")
    return " ".join(out)


GENERIC_COMMENT = re.compile(r"(?i)^\W*(?:happy (?:birthday|bday|anniversary)|hbd|congrat\w*|love (?:this|you|it)|nice|"
                             r"beautiful|gorgeous|wow|amazing|so cute|cute|lol|lmao|haha\w*|yes+|❤️|🔥|😍|🙌|👏)\W*\w{0,12}\W*$")


def saved_comments(case: Case, post_id) -> list[dict] | None:
    """The comments that matter as collect kept them (its comments table: the owner's replies and anything about the injury,
    work or an activity), with how many others weren't kept; None where collect hasn't stored any."""
    if post_id is None or not case.rows("select 1 from sqlite_master where name = 'comments'"):
        return None
    rows = case.rows("select author, handle, text, posted_at from comments where post_id = ? order by posted_at, id", post_id)
    return rows or None


def _comments(post: dict, saved: list[dict] | None = None, most: int = 3) -> list[str]:
    """Only the comments that matter: collect's own choice when it stored one, else from what was visible, leaving out a
    birthday post's hundred "happy birthday"s and anything very short; then how many others weren't shown.
    shortcut: the fallback is a word filter, not the model; upgrade if she finds it keeps the wrong ones."""
    if saved:
        out = [_said(c.get("handle") or c.get("author"), c.get("posted_at"), c["text"]) for c in saved[:most]]
        read = ((post.get("extra") or {}).get("comments_read") or {})
        rest = (read.get("total") or 0) - len(out)
        return out + ([f"{rest} other comments not shown"] if rest > 0 else [])
    out = []
    for c in post.get("visible_comments") or []:
        text = (c.get("text") if isinstance(c, dict) else str(c) or "").strip()
        who = c.get("author") or c.get("user") or c.get("handle") if isinstance(c, dict) else None
        if len(text.split()) < 3 or GENERIC_COMMENT.match(text):
            continue
        out.append(_said(who, (c.get("posted_at") or c.get("at") or c.get("timestamp")) if isinstance(c, dict) else None, text))
        if len(out) == most:
            break
    return out


def _said(who: str | None, when, text: str) -> str:
    """One comment on an exhibit: the commenter's username and the date when there is one, then the words exactly."""
    if isinstance(when, (int, float)):  # yt-dlp's epoch seconds
        when = datetime.fromtimestamp(when, UTC).isoformat()
    head = ", ".join(filter(None, (f"@{str(who).lstrip('@')}" if who and " " not in str(who) else who, _long(str(when)) if when else None)))
    return f"{head}: {text}" if head else text


# the owner (2026-12-05): "nothing in the report should feel like the investigation was automated": the investigator reviews and
# confirms everything, so an export never names the software or a machine step. The court-rules walk fails on these.
MACHINE = re.compile(r"(?i)\b(?:automated|automatic\w*|hunt|software|code|tools?|models?|algorithms?|machine\w*|detected|"
                     r"detection|flagged|scan(?:s|ned|ning)?|generated|found by|photo hash)\b|\bAI\b|"
                     # the owner (2026-12-05, "i dont want one"): no lookup is handed to her as a to-do
                     r"[+-]?\d+(?:\.\d+)? bits\b|\blikelier\b|\bodds\b|"  # rank's per-fact grades stay in the app
                     r"\bneeds? you\b|\byourself\b|\bhuman check\b|\bmanual(?:ly)?\b|\b(?:search|narrow|open|check|look)\w* (?:\w+ ){0,4}by hand\b|\bto-?dos?\b")


def machine_words(text: str) -> list[str]:
    """Words that make an export read as automated (MACHINE): [] when it reads as the investigator's review. Only her
    report's own prose counts: quoted captions and comments, and what a picture shows, are exempt ('a rowing machine')."""
    prose = QUOTED.sub(" ", text or "")
    return [m[0] for m in MACHINE.finditer(SHOWS.sub(" ", prose))]


QUOTED = re.compile(r"(?<!\w)'[^'\n]*?'(?!\w)|\"[^\"\n]*\"|\u201c[^\u201d]*\u201d|\u2018[^\u2019]*\u2019(?!\w)")
SHOWS = re.compile(r"\bshows?\b[^.]*")  # a description of what a photo or video shows, to the end of its sentence


def forbidden(text: str) -> list[str]:
    """Words an export must never use (FORBIDDEN): [] when the text obeys the rules."""
    return [m[0] for m in FORBIDDEN.finditer(text or "")]


def _handle(c: dict) -> str:
    if c["seed"]["kind"] in ("username", "email"):  # an email registration has no handle of its own
        return c["seed"]["value"]
    return c["url"].rstrip("/").rsplit("/", 1)[-1]


def _visibility(c: dict) -> str:
    if c["seed"]["kind"] == "email":
        return "registered; no public profile seen"
    flag = c["attrs"].get("is_private", c["attrs"].get("private"))
    return "private" if flag in (True, "true", "True", 1) else "public"


def exhibit_files(case: Case) -> dict[str, dict]:
    """SHA-256 → {name, saved_at, url, ...}: each evidence file under the name the evidence bundle gives
    it (the same rules as bundle.make(); test_report.py checks them against a real bundle)."""
    info, used, out = bundle.describe(case), set(), {}
    for f in sorted(p for p in (case.dir / "evidence").iterdir() if EVIDENCE_NAME.match(p.name)):
        sha, ext = f.name.split(".")
        d = info.get(sha, {})
        ext = bundle._image_ext(f) if ext == "img" else ext
        name = d.get("exhibit") or bundle._exhibit(sha, ext, (d.get("posted_at") or "")[:10] or local_day(d.get("saved_at")),
                                                   *d.get("parts", ()))
        name = name if name not in used else f"{sha}.{ext}"
        used.add(name)
        out[sha] = {**d, "name": name}
    return out


class _Doc:
    def __init__(self, screening: bool):
        self.screening, self.sentences = screening, []

    def say(self, section: str, text: str, cites: list[str], boilerplate: bool = False):
        """boilerplate: fixed text about the report itself, never about the subject, so screening keeps it."""
        if self.screening and not boilerplate and (PROTECTED.search(text) or RELATION.search(text)):
            return
        self.sentences.append({"section": section, "text": unprivate(text), "cites": list(dict.fromkeys(cites))})


# --- composing --------------------------------------------------------------------------------------

def compose(case: Case, snap: dict, posts: list[dict], hits: list[dict], checks: dict,
            screening: bool = False, labels: dict | None = None, prefs: dict | None = None, update_since: str | None = None,
            accounts_only: bool = False) -> dict:
    """The report dict of the project notes. `snap` is search.build(); `checks` is case.verify(); `prefs` is
    settings() (read here when not given). `screening` (asked for, never forced by the case's kind) is the version
    without protected characteristics."""
    d = case.details()
    background = d["kind"] == "background"
    labels, doc, prefs = labels or {}, _Doc(screening), prefs or settings()
    kind_of_report = report_kind(case)
    person = person_word(case)
    mining = kind_of_report == "mining"
    tpl = template(kind_of_report)
    tz = prefs["timezone"]
    _ZONE["tz"] = tz
    log, decided, audit = {}, {}, {}  # action → citations; norm_url ('' = the person) → its decisions; id → row
    for a in snap["audit"]:
        cid = f"M-a{a['rowid']}"
        audit[cid] = a
        log.setdefault(a["action"], []).append(cid)
        if a["action"] == "decision":
            decided.setdefault(json.loads(a["detail"]).get("url") or "", []).append(cid)
    own = lambda c: decided.get(norm_url(c["url"]), []) + decided.get("", [])
    opened = log.get("case opened", ["M-a1"])[:1]
    scope = log.get("case details", opened)[:1]
    cands = [c for c in snap["candidates"] if not (screening and _screened(c))]
    methodology = [r for r in snap["methodology"] if not (screening and r["source"] in SCREENED)]
    people = [c for c in cands if search.in_person(c) and not _record(c)]  # accounts
    records = [c for c in cands if search.in_person(c) and _record(c) and (mining or _record(c) not in MENTIONS)]
    ruled_out = [c for c in cands if c["decision"] == "not him"]
    confirmed = snap["decision"] == "him" or any(c["decision"] == "him" for c in people)
    names = [s["value"] for s in snap["subject_seeds"] if s["kind"] == "name"]
    subject = names[0] if names else "the subject"
    who = subject if confirmed else "a person matching the details supplied"
    acc = lambda c: f"A-{c['finding_ids'][0]}"
    by_post = {p["id"]: p for p in posts}
    tagmap = {pid: t for pid, p in by_post.items() if (t := _tagging(p, people))}  # posts by others that tag a possible account
    in_group = lambda h: bool(GROUP.search((by_post.get(h.get("post_id")) or {}).get("url") or h.get("url") or "")
                              or ((by_post.get(h.get("post_id")) or {}).get("extra") or {}).get("group"))
    if not mining:  # group posts belong to the Internet Mining report
        hits = [h for h in hits if not in_group(h)]
    if screening:
        hits = [h for h in hits if h.get("category") != "injury" and not any(
            r.search(f"{h.get('what', '')} {h.get('caption', '')}") for r in (PROTECTED, RELATION))]
    # Her window: from the date of loss forward; with none, the last six months. Stories are left out (highlights stay).
    window = _window_start(d["injury_date"])  # the same start collection and the Reel use
    story = lambda h: bool(STORY.search((by_post.get(h.get("post_id")) or {}).get("url") or h.get("url") or "")) or \
        ((by_post.get(h.get("post_id")) or {}).get("extra") or {}).get("kind") == "story"
    hits = [h for h in hits if not story(h) and (not h.get("posted_at") or h["posted_at"][:10] >= window)]
    if update_since:  # an update: only what is new since the last report, every new post on her possible accounts kept
        # new = posted since, or read since (a monthly look can find an older post in her window that wasn't there before)
        cut = lr if (lr := last_report(case)) and lr[:10] == update_since[:10] else update_since[:10]  # the report's own time when known
        fresh = {r["id"] for r in case.rows("select id from posts where fetched_at > ?", cut)} \
            if case.rows("select 1 from sqlite_master where name = 'posts'") else set()
        hits = [h for h in hits if (h.get("posted_at") or "")[:10] >= update_since[:10] or h.get("post_id") in fresh]
        mine_ = [{"url": c["url"], "from": update_since[:10]} for c in cands if c["decision"] == "him"] + \
            [{"url": s_["value"], "from": update_since[:10]} for s_ in snap["subject_seeds"] if s_["kind"] == "url"]
        hits = hits + _keep_all(case, posts, hits, update_since[:10], d["injury_date"], mine_, also=fresh)
    else:
        hits = hits + _keep_all(case, posts, hits, window, d["injury_date"])  # "Keep all from this account"
    if not mining:  # again after "keep all": a group post stays in the Internet Mining report even from a kept account
        hits = [h for h in hits if not in_group(h)]
    if accounts_only:  # the accounts summary: the possible accounts, no posts
        hits = []
    kept = sorted((h for h in hits if h.get("status") in KEPT), key=lambda h: (h.get("posted_at") or "9999", str(h["id"])))  # date order
    seen_ = set()  # one exhibit per picture: two kept moments on the same photo (same post, file and frame) print once
    kept = [h for h in kept if not h.get("post_id") or (k_ := (h["post_id"], h.get("file"), h.get("t0"), h.get("posted_at"))) not in seen_ and not seen_.add(k_)]
    pixelate = prefs.get("pixelate_children", False)  # off by default
    ev = lambda hs: [f"E-{h['id']}" for h in hs]
    runs = [_run(r) for r in methodology]
    files = exhibit_files(case)

    # Exhibits, numbered in the order her report shows them: each account's capture, then its kept posts
    exhibits, numbered = [], {}

    def exhibit(cid: str, file: str | None, **info) -> int:
        sha = Path(file).stem if file else None
        f = files.get(sha, {})
        no = len(exhibits) + 1
        exhibits.append({"no": no, "id": cid, "file": file, "name": f.get("name"), "sha256": sha,
                         "zip_name": bundle.exhibit_path(no, f["name"]) if f.get("name") else None,
                         "captured": f.get("saved_at"), **info})
        numbered[cid] = len(exhibits)
        return len(exhibits)

    # her monthly looks: a full report taken after an earlier one marks what Hunt read since that report
    prior = None if update_since else last_report(case)
    read_at = {r["id"]: r["fetched_at"] for r in case.rows("select id, fetched_at from posts")} \
        if prior and case.rows("select 1 from sqlite_master where name = 'posts'") else {}

    def post_exhibit(h):
        post = by_post.get(h.get("post_id"), {})
        tag_ = tagmap.get(h.get("post_id"))
        acct_url = (tag_ or {}).get("target") or post.get("account_url") or ""
        exhibit(f"E-{h['id']}", h.get("file"), kind={"video": "video (chosen frame)", "image": "photo"}.get(media_kind(h) or "",
                                                                                                  "post" if not h.get("file") else "post media"),
                platform=h.get("source") or post.get("source"), url=h.get("url") or post.get("url"),
                account=acct_url or None,
                username=(tag_ or {}).get("by") or (post.get("extra") or {}).get("handle") or (acct_url.rstrip("/").rsplit("/", 1)[-1].lstrip("@") if acct_url else None),
                caption=_caption(post.get("text") or h.get("caption")) or None,
                comments=_comments(post, saved_comments(case, post.get("id"))), posted_at=h.get("posted_at"),
                date_how=(post.get("extra") or {}).get("date_how"), item=h.get("item"), frame=h.get("frame"),
                description=describe(h, sentences(case).get(str(h["id"])), person, _caption(post.get("text")), _kinds(post),
                                     _post_handle(post), tag_),
                relevance=_relevance(h, labels, screening),
                blurred=bool(pixelate and (h.get("blur") or h.get("child_visible") or h.get("children"))),
                children=h.get("children") or None,
                t0=h["frame_t"] if isinstance(h.get("frame_t"), (int, float)) else h.get("t0"),  # footage's chosen frame (frame_t, else t0)
                new_since=prior[:10] if prior and (read_at.get(h.get("post_id")) or "") > prior else None)

    aerial_ = [] if screening else [a for a in json.loads(case.meta("aerial_views") or "[]") if isinstance(a, dict) and a.get("file")]
    for i, a in enumerate(aerial_):  # dated aerial photographs of an address she looked at (api2/report.py aerial, hunt/aerial.py)
        exhibit(f"P-{i + 1}", a["file"], kind="aerial photograph", platform=a.get("source") or "Aerial photograph", url=a.get("url"),
                posted_at=None, taken=a.get("date"), description=a.get("quote") or "")
    # screening leaves out health and political records (SCREENED), so an NPI or voter ID never prints there
    pids = [r for r in public_ids(case) if not (screening and re.search(r"\b(npi|fec|voter|health|medical|nurs)", " ".join(str(r.get(k) or "") for k in ("type", "issuer", "source")), re.I))]
    for i, r in enumerate(pids):
        if r.get("screenshot") and not screening:
            f_ = r["screenshot"] if str(r["screenshot"]).startswith("evidence/") else f"evidence/{r['screenshot']}"
            exhibit(f"R-{i + 1}", f_, kind="record page", platform=r.get("issuer") or "Public record", url=r.get("url"),
                    posted_at=None, description=public_sentence(r))

    shots = {}
    by_acct = {}  # her report shows each account's picture, then its posts: number them in that order, so exhibits read 1, 2, 3…
    for h in kept:
        t_ = tagmap.get(h.get("post_id")) or {}  # someone else's post goes with the possible account it tags
        by_acct.setdefault(norm_url(t_.get("target") or by_post.get(h.get("post_id"), {}).get("account_url") or ""), []).append(h)
    if case.meta("media_since"):  # a pull: "the posts in order from the most recent post back to the date of loss"
        for hs in by_acct.values():
            hs.sort(key=lambda h: h.get("posted_at") or "", reverse=True)  # stable: a post's own items keep their order
    # the investigator (interview, 2026-12-05): an account whose newest post is before the date of loss gets its front page only,
    # "and nothing more from that profile"; on Instagram also that newest post, with its date. A pull's start date is
    # her date of loss.
    loss_day = (d["injury_date"] or case.meta("media_since") or "")[:10]
    for c in people if loss_day and not screening else []:
        k = norm_url(c["url"])
        newest = max((p for p in posts if norm_url(p.get("account_url") or "") == k and p.get("posted_at")),
                     key=lambda p: p["posted_at"], default=None)
        flagged = (newest or {}).get("extra") or {}  # a pull keeps that one post from before her date, flagged (collect, ai 2a8efbb)
        if not newest or not (newest["posted_at"][:10] < loss_day or flagged.get("last_before_start")):
            continue
        by_acct.pop(k, None)
        if "instagram" in str(c.get("site") or "").lower():
            media = [m for m in newest.get("media") or [] if isinstance(m, dict)]
            first = sorted(media, key=lambda m: (m.get("kind") != "image", m.get("id") or 0))[0] if media else {}
            by_acct[k] = [{"id": f"p{newest['id']}", "post_id": newest["id"], "status": "kept", "what": "", "category": None,
                           "verdict": None, "source": newest.get("source"), "posted_at": newest["posted_at"], "url": newest.get("url"),
                           "caption": newest.get("text"), "who": "unknown", "timing": "before", "days_after": None,
                           "file": first.get("file"), "media_kind": first.get("kind")}]
    order = []
    for c in people + records:
        order += [(None, c)] + [(h, None) for h in by_acct.pop(norm_url(c["url"]), [])]
    order += [(h, None) for hs in by_acct.values() for h in hs]
    for h, c in order:
        if c is None:
            post_exhibit(h)
            continue
        if not screening and (s := [e for e in c["evidence"] if e["kind"] == "screenshot"]):
            shots[acc(c)] = s[-1]
            page = [e for e in c["evidence"] if e["kind"] == "rendered page"]
            exhibit(acc(c), s[-1]["file"], kind="record page" if _record(c) else "account screenshot", platform=c["site"],
                    url=c["url"], posted_at=None, username=None if _record(c) or "@" in _handle(c) else _handle(c).lstrip("@"),  # every exhibit names its username (an email isn't one)
                    description=f"{c['site']} {'record' if _record(c) else 'profile page'} as captured, logged out",
                    page_source=files.get(Path(page[-1]["file"]).stem, {}).get("name") if page else None)
    ex = lambda cid: f"Exhibit {numbered[cid]}" if cid in numbered else None

    # Online presence table
    last = {}  # account → its newest collected post
    for p in posts:
        if p.get("account_url") and p.get("posted_at"):
            k = norm_url(p["account_url"])
            last[k] = max(last.get(k, ""), p["posted_at"])
    relevant = {norm_url(by_post.get(h.get("post_id"), {}).get("account_url") or "") for h in kept}
    scanned = "scan" in log or "scan finished" in log
    presence = [{"row": i + 1, "id": acc(c), "platform": c["site"], "url": c["url"], "username": _handle(c),
                 "visibility": _visibility(c), "last_activity": last.get(norm_url(c["url"])),
                 "relevant": "yes" if norm_url(c["url"]) in relevant else "no" if scanned and c["decision"] == "him" else "not reviewed",
                 "status": "possible account" if c["decision"] == "him" else cap(c["verdict"]),
                 "found": min((str(e_["at"]) for e_ in c["evidence"] if e_.get("at")), default=None),  # its first capture
                 "exhibit": numbered.get(acc(c))} for i, c in enumerate(people)]
    # Accounts the client gave by link (a "scan these links" case has no people search): listed as given
    listed_urls = {norm_url(c["url"]) for c in people + records}
    given_links = [s_["value"] for s_ in snap["subject_seeds"] if s_["kind"] == "url" and norm_url(s_["value"]) not in listed_urls]
    for u in dict.fromkeys(given_links):
        k = norm_url(u)
        presence.append({"row": len(presence) + 1, "id": f"U-{len(presence) + 1}", "platform": next((n for key, n, _ in search.MAIN if key == search.platform_of(u)),
                                                                                  re.sub(r"^www\.", "", urlsplit(u).netloc) or u),
                         "url": u, "username": u.rstrip("/").rsplit("/", 1)[-1].lstrip("@"), "visibility": "public" if k in last else "unknown",
                         "last_activity": last.get(k), "relevant": "yes" if k in relevant else "no" if scanned else "not reviewed",
                         "status": "given by the client", "exhibit": None})

    # Synopsis
    doc.say("summary", f"{prefs['firm'] or 'The investigator'} was asked by {d['client'] or 'the client'} to review the "
                       "public online presence of the subject" + (f", {subject}" if names else "")
                       + (f", in connection with {'claim' if d['kind'] == 'insurance' else 'reference'} {d['reference']}"
                          if d["reference"] else "") + ".", scope)
    if confirmed:
        mine = [c for c in people if c["decision"] == "him"] or people
        doc.say("summary", f"The investigator identified {_many(len(mine), 'possible account')}: "
                           f"{', '.join(c['site'] for c in mine)}.", [acc(c) for c in mine] + decided.get("", []))
    elif people:
        doc.say("summary", f"{_many(len(people), 'possible account')} were found; the investigator hasn't reviewed them yet.",
                [acc(c) for c in people])
    elif runs:
        doc.say("summary", f"The search found no account likely to belong to {who}.", runs)
    if kept:
        one = len(kept) == 1
        doc.say("summary", f"{_many(len(kept), 'post')} {'was' if one else 'were'} kept for "
                           f"this report (Exhibit{'' if one else 's'} {_span([numbered[x] for x in ev(kept)])}).", ev(kept))
    elif scanned:
        doc.say("summary", "No public posts or media were kept for this report.",
                log.get("scan finished", log.get("scan", opened)))

    # Assignment and scope
    got = f"Assigned {_iso_long(d['assignment_date'])}" if d["assignment_date"] else f"Case opened {_when(d['created'], tz, False)}"
    by = f" by {d['client']}" + (f" (adjuster: {d['adjuster']})" if d["adjuster"] else "") if d["client"] else ""
    doc.say("scope", f"{got}{by}.", opened + scope)
    if case.purpose:
        doc.say("scope", f"Purpose on record: {_end(case.purpose)}", opened)  # alone, so screening can drop just this
    if d["kind"]:
        ref = f"; {'claim' if d['kind'] == 'insurance' else 'reference'} {d['reference']}" if d["reference"] else ""
        doc.say("scope", f"Case type: {d['kind']}{ref}" + (f"; file {d['file_number']}" if d["file_number"] else "") + ".",
                scope)
    if d["look_for"]:
        doc.say("scope", "Asked to look for: " + ", ".join(labels.get(k, k) for k in d["look_for"]) + ".", scope)
    if d["limits"]:
        doc.say("scope", f"Stated restrictions: {_end(d['limits'])}", scope)
    if d["injury_date"]:
        doc.say("scope", f"Date of injury or loss: {_iso_long(d['injury_date'])}; findings are dated before or after it.", scope)

    # Search methodology: when, and the latest run of each source for each seed, citing every run
    if methodology:
        times = sorted(r["ts"] for r in methodology)
        first, last_run = _when(times[0], tz, False), _when(times[-1], tz, False)
        span = f"on {first}" if first == last_run else f"from {first} to {last_run}"
        doc.say("method", f"{prefs['investigator'] or 'The investigator'} ran the searches {span}, logged out.", runs)
    said = {}  # one line per thing searched, never per tool: what was looked up, how widely, what came of it
    for r in methodology:  # in time order
        if r["source"] != "-" and not (r["note"] or "").startswith("not run"):  # those are limitations
            g = said.setdefault((r["seed_kind"], r["seed"]), {"latest": {}, "cites": [], "ts": r["ts"]})
            g["latest"][r["source"]] = r
            g["cites"].append(_run(r))
            g["ts"] = max(g["ts"], r["ts"])
    for (kind, seed), g in said.items():
        ok = [r for r in g["latest"].values() if r["status"] != "failed"]
        by_handle = kind in ("username", "email", "phone")
        n, found = sum(r["checked"] or 0 for r in ok), sum(r["found"] or 0 for r in ok)
        doc.say("method", f"{_many(n, 'site' if by_handle else 'source')} {'was' if n == 1 else 'were'} checked for the {'link' if kind == 'url' else kind} "
                          f"'{seed}' on {_when(g['ts'], tz, False)}: {_many(found, 'possible account' if by_handle else 'possible match').replace('matchs', 'matches')}"
                          + ("; one search did not complete." if len(ok) < len(g["latest"]) else "."), g["cites"])
    if "geocode" in log:
        doc.say("method", "Locations were placed on this computer from GeoNames' town table (CC BY 4.0) where it knew them, and otherwise "
                    "with OpenStreetMap's Nominatim (© OpenStreetMap contributors, ODbL), sending only place names.", log["geocode"])
    if "capture" in log:
        at = _when(audit[log["capture"][-1]]["ts"], tz)
        doc.say("method", f"Profile pages of the possible accounts were captured as screenshots, logged out (latest {at}).",
                log["capture"])
    if "scan" in log or "posts collected" in log:
        doc.say("method", "Public posts from the possible accounts the investigator selected were collected and reviewed for "
                          "the listed activities.",
                log.get("scan", []) + log.get("posts collected", []) + log.get("scan finished", []))
    detail = lambda cid: json.loads(audit[cid]["detail"])
    if again := log.get("recheck"):  # hunt/recheck.py
        new, changes = (sum(detail(x).get(k) or 0 for x in again) for k in ("new_posts", "changes"))
        when = _when(audit[again[0]]["ts"], tz, False) + ("" if len(again) == 1 else f" to {_when(audit[again[-1]]['ts'], tz, False)}")
        doc.say("method", f"The possible accounts were looked at again {_many(len(again), 'time')} ({when}): {_many(new, 'new post')}, "
                          f"{_many(changes, 'change')}.", again)
    for cid in log.get("watch on", []) + log.get("watch off", []):  # hunt/watch.py
        if audit[cid]["action"] == "watch on":
            doc.say("method", f"From {_when(audit[cid]['ts'], tz, False)}, the possible accounts were watched every "
                              f"{_many(detail(cid).get('every_days') or 0, 'day')}.", [cid])
        else:
            doc.say("method", f"Watching stopped on {_when(audit[cid]['ts'], tz, False)}: {detail(cid).get('why') or 'turned off'}.",
                    [cid])
    if saves := [x for x in log.get("wayback save", []) if detail(x).get("ok")]:  # hunt/watch.py
        doc.say("method", f"Copies of the possible profiles were saved to the Internet Archive's Wayback Machine "
                          f"{_many(len(saves), 'time')}, latest {_when(audit[saves[-1]]['ts'], tz, False)}.", saves)
    area_line = None if screening else area_sentence(snap.get("area") or json.loads(case.meta("possible_area") or "{}"))
    home_line = None if screening else hometown_sentence(snap.get("hometown") or {})
    # the stated window covers every post the report quotes (an own video in the area, hometown, work or family lines)
    shown = window if screening else min([window] + _cited_dates([area_line, home_line] + _story_lines(case, people)
                                         + [t_ for r_ in snap.get("possible_relatives") or [] if (t_ := kin_sentence(r_))]))
    doc.say("method", ("Posts from the period the client asked about were reviewed." if screening else
                       f"Posts from {_long(shown)} onward were reviewed" + (
                           f" (the earliest post quoted in this report; the date of loss is {_long(window)})." if shown < window and d["injury_date"] else
                           " (the earliest post quoted in this report)." if shown < window else " (the date of loss)." if d["injury_date"] else
                           " (six months before this report; no date of loss was given).")) + " Stories were not reviewed.", scope,
            boilerplate=True)
    if "file added" in log:  # one entry per file, written by hunt.posts
        doc.say("method", f"The investigator added {_many(len(log['file added']), 'file')} by hand.", log["file added"])

    # Online presence
    if people:
        mine = [c for c in people if c["decision"] == "him"]
        doc.say("presence", f"{_many(len(people), 'account')} {'were' if len(people) != 1 else 'was'} identified as "
                            f"possibly belonging to {who}; {len(mine)} selected by the investigator. Each is "
                            "listed in the table below.", [acc(c) for c in people])
        active = [(last[norm_url(c["url"])], c) for c in people if norm_url(c["url"]) in last]
        if active:
            when, c = max(active, key=lambda x: x[0])
            doc.say("presence", f"The most recent public post found was on {c['site']}, {_when(when, tz, False)}.", [acc(c)])
    for line_ in ([] if screening else [m for m in mugshot_sentences(case) if "free booking source" not in m]):  # where a source exists or not is Hunt's note to itself, not a finding  # booking records, county by county (her §4), in "How the search was done"
        doc.say("method", line_, scope)
    from . import factcalls  # her That's right / Not right on what their posts state: not right is left out, right drops "possible"
    area_line, home_line = (next(iter(factcalls.apply(case, k, [x] if x else [])), None) for k, x in (("area", area_line), ("hometown", home_line)))
    for line_ in (area_line, home_line):  # the detailed layout's copy of her PROFILE lines, each its own
        if line_:
            doc.say("presence", line_, scope)

    # Their own talk of insurance or the claim, from the date of loss on: in the text with its date and
    # words, never as a screenshot unless the client asks (she keeps that post herself), never before the date of loss
    site_of = {norm_url(c["url"]): c["site"] for c in people}
    claim_mentions = []
    for m_ in ([] if screening else keepmod.claim_mentions(
            [p_ for p_ in posts if norm_url(p_.get("account_url") or "") in site_of], d["injury_date"])):
        site_ = next((s_ for u_, s_ in site_of.items() if u_ and (norm_url(m_["url"] or "").startswith(u_)
                      or norm_url(next((p_.get("account_url") for p_ in posts if p_.get("id") == m_["post_id"]), "") or "") == u_)), "")
        line_ = (f"On {_long(m_['date'])}, one possible {site_ + ' ' if site_ else ''}account posted "
                 + (f"a video in which the speaker says, “{m_['quote']}”" if m_["spoken"] else f"the words “{m_['quote']}”")
                 + f" ({m_['url']}).")
        claim_mentions.append({**m_, "sentence": line_, "screenshot": False})
        doc.say("presence", line_, scope)

    # Identity confirmation
    for c in people:
        why = "; ".join(_plain(r) for r, t in zip(c["reasons"], c["tags"])
                        if t != "confirmed" and not r.startswith(("+0.0", "-")))  # the decision gets its own sentence
        shot = f" ({ex(acc(c))})" if ex(acc(c)) else ""
        pro, con = _ties(c)
        if pro or con:  # search's ties: how we know it's theirs, in plain words, strongest first
            doc.say("identity", f"The {c['site']} account{shot}, {c['url']}, "
                                + (f"is one possible account: {'; '.join(t['text'].rstrip('.') for t in pro)}." if pro else
                                   "has nothing in common with what is known about them yet."), [acc(c)])
            if con:
                doc.say("identity", f"Against it: {'; '.join(t['text'].rstrip('.') for t in con)}.", [acc(c)])
        elif c["decision"] == "him":
            doc.say("identity", f"The {c['site']} account{shot}, {c['url']}, is one possible account: {why or 'selected by the investigator'}.",
                    [acc(c)])
        else:
            doc.say("identity", f"The {c['site']} account{shot}, {c['url']}, is a possible account ({cap(c['verdict'])})"
                                + (f": {why}." if why else "."), [acc(c)])
        for line_ in clue_sentences(c):  # each piece behind the ties, described, with its own link and date
            doc.say("identity", line_, [acc(c)])
        if c["decision"]:
            ts = [audit[x]["ts"] for x in own(c) if x in audit]
            doc.say("identity", MARKED[c["decision"]].format(site=c["site"], when=f" on {_when(max(ts), tz, False)}" if ts else ""),
                    [acc(c)] + own(c))
    if ruled_out:
        doc.say("identity", f"The investigator ruled out {_many(len(ruled_out), 'other account')}: "
                            f"{', '.join(c['site'] for c in ruled_out)}.",  # cited to her decisions: the accounts are in no table
                [x for c in ruled_out for x in decided.get(norm_url(c["url"]), [])] or log.get("decision", []))
    namesakes = [c for c in cands if not search.in_person(c) and c["probability"] < 0.2 and c not in ruled_out
                 and not _record(c)
                 and any(t == "name" and r.startswith("+") and not r.startswith("+0.0")
                         for r, t in zip(c["reasons"], c["tags"]))]  # the name matches; the rest doesn't
    if namesakes:
        one = len(namesakes) == 1
        doc.say("identity", f"{_many(len(namesakes), 'other account')} {'shares' if one else 'share'} the name but "
                            f"{'was' if one else 'were'} judged unlikely to be {who}'s.", [acc(c) for c in namesakes])
    if snap["pivots"] and not screening:
        listing = [c for c in people if set(c["attrs"].get("other_usernames", [])) & set(snap["pivots"])]
        doc.say("identity", "Other usernames seen on these possible accounts, not supplied by the client: "
                            f"{', '.join(snap['pivots'])}.", [acc(c) for c in listing] or [acc(c) for c in people])
    single = [c for c in people if c["decision"] != "him" and any("no second identifier" in r for r in c["reasons"])]
    if single:
        doc.say("identity", f"{_many(len(single), 'possible account')} rest on a single identifier and should not be relied on "
                            "on their own.", [acc(c) for c in single])

    # People around the subject : only what the case already holds, each as
    # observed and cited, never a relationship label; none in the screening version
    if screening:
        doc.say("people", "This screening version leaves out the people around the subject.", opened, boilerplate=True)
    else:
        hidden = set(json.loads(case.meta("people_hidden") or "[]"))
        around = [x for x in graph.associates(posts, cands, case.seeds(), graph.photo_labels(case))["people"]
                  if x["id"] not in hidden and any(ct["kind"] != "name" for ct in x["cites"])]  # a surname is never a tie
        kept_post = {h["post_id"]: f"E-{h['id']}" for h in kept if h.get("post_id")}
        account = {norm_url(c["url"]): c for c in people + records}
        marked = {json.loads(r["detail"]).get("label"): f"M-a{r['rowid']}"
                  for r in case.rows("select rowid, detail from audit where action = 'person marked in photo'")}

        def seen(ct):  # one citation, in the source's own words: (what was observed, [citations]) or None
            if ct["kind"] == "post":
                post = by_post.get(int(str(ct["ref"]).removeprefix("E-")) if str(ct["ref"]).removeprefix("E-").isdigit() else None)
                if not post:
                    return None
                own_acc = account.get(norm_url(post.get("account_url") or ""))
                cites = [kept_post[post["id"]]] if post["id"] in kept_post else [acc(own_acc)] if own_acc else []
                day_ = f" of {_when(post['posted_at'], tz, False)}" if post.get("posted_at") else ""
                return (f"a post{day_} reads \u201c{ct['quote']}\u201d", cites) if cites else None
            c = account.get(norm_url(ct["url"] or ""))
            if ct["kind"] == "bio" and c:
                return f"the {c['site']} bio reads \u201c{ct['quote']}\u201d", [acc(c)]
            if ct["kind"] == "record" and c:
                return ("a public record lists them at the subject's address" if ct["type"] == "same address"  # never their address (A2)
                        else f"is a party in {ct['quote']}"), [acc(c)]
            if ct["kind"] == "photo" and (m := marked.get(ct["quote"].removeprefix("marked by the investigator: "))):
                return f"the investigator marked \u201c{ct['quote'].removeprefix('marked by the investigator: ')}\u201d in a kept photo", \
                    [kept_post.get(int(str(ct["ref"])[2:]), m) if str(ct["ref"]).startswith("E-") else m]
            return None
        said = []
        for x in around:
            obs = [o for o in map(seen, x["cites"]) if o]
            if obs:
                who_ = x["name"] or "someone not named"
                text = "; ".join(dict.fromkeys(o[0] for o in obs))
                line = f"{who_[0].upper() + who_[1:]}: {text}" if not text.startswith("is a party") else f"{who_[0].upper() + who_[1:]} {text}"
                said.append((line + ("" if re.search(r"[.!?]\u201d$", line) else "."), [ci for o in obs for ci in o[1]]))
        n = len(said)
        doc.say("people", f"The possible accounts' own posts, bios and public records name {f'{n} other person' if n == 1 else f'{n} other people' if n else 'no one else'}"
                          + ("; nothing about them is a finding." if said else "."),
                log.get("search finished", log.get("search", opened))[:1])
        for text, cites in said:
            doc.say("people", text, cites)

    # Public records: what each one says, and how it was tied to the subject
    if searched_records := [r for r in methodology if r["source"] in RECORDS and not (r["note"] or "").startswith("not run")]:
        kinds = list(dict.fromkeys(RECORDS[r["source"]] for r in searched_records))
        doc.say("records", f"The subject's name was searched in {', '.join(kinds)}.", [_run(r) for r in searched_records])
    for c in records:
        why = "; ".join(_plain(r) for r, t in zip(c["reasons"], c["tags"]) if t != "confirmed" and not r.startswith(("+0.0", "-")))
        shot = f" ({ex(acc(c))})" if ex(acc(c)) else ""
        tie = (f"the investigator selected it as possibly concerning {who}" if c["decision"] == "him"
               else f"{cap(c['verdict'])} to concern {who}" + (f" ({why})" if why else ""))
        doc.say("records", f"{c['site']}{shot}: {_summary(c, None if screening else d['injury_date'], screening)}; {tie}.",
                [acc(c)] + (own(c) if c["decision"] else []))
    if others := [c for c in cands if _record(c) and not search.in_person(c) and c["decision"] != "not him"]:
        doc.say("records", f"{_many(len(others), 'other record')} under the same name {'was' if len(others) == 1 else 'were'} "
                           f"judged unlikely to concern {who}.", [acc(c) for c in others])

    # Findings, by platform: only what the investigator kept, each with her notes on it (cited N-<id>)
    on_item = {}
    for n in notesmod.list_notes(case):
        if not n["replaced_by"]:  # a corrected note shows as its correction
            on_item.setdefault((n["about"], n["ref"]), []).append(n)
    for h in kept:
        cid = f"E-{h['id']}"
        loss = "the date of injury"
        timing = "" if screening or h.get("timing") not in ("before", "after") else (
            f", {_many(h['days_after'], 'day')} after {loss}" if h["timing"] == "after" and h.get("days_after") is not None
            else f", {h['timing']} {loss}")
        post_ = by_post.get(h.get("post_id")) or {}
        doc.say("found", f"{ex(cid)}: {describe(h, sentences(case).get(str(h['id'])), person, post_.get('text'), None, _post_handle(post_), tagmap.get(h.get('post_id')))}", [cid])
        doc.sentences[-1]["platform"] = h.get("source") or "Other"
        if (shown := audience(h, by_post)) not in (None, "", "Public"):
            doc.say("found", f"It was shown to {shown}, not the public.", [cid])
            doc.sentences[-1]["platform"] = h.get("source") or "Other"
        for n in on_item.pop(("hit", str(h["id"])), []) + on_item.pop(("post", str(h.get("post_id"))), []):
            before = len(doc.sentences)
            doc.say("found", f"Investigator's note {n['cite']}, {_when(n['ts'], tz, False)}: “{n['text']}”", [n["cite"]])
            if len(doc.sentences) > before:  # screening drops a note in protected words
                doc.sentences[-1]["platform"] = h.get("source") or "Other"
    if not kept:
        doc.say("found", "No posts or media were kept for this report.", log.get("scan finished", log.get("scan", opened)))

    # Conclusion and recommendations
    if kept:
        dated = [h for h in kept if h.get("posted_at")]
        if dated:
            newest = max(dated, key=lambda h: h["posted_at"])
            doc.say("conclusion", f"The kept items run to {_when(newest['posted_at'], tz, False)} "
                                  f"({ex('E-' + str(newest['id']))}).", ev(dated))
        days = Counter(date.fromisoformat(h["posted_at"][:10]).weekday() for h in dated)
        if len(dated) >= 3 and days and days.most_common(1)[0][1] >= max(2, 0.4 * len(dated)):
            day = days.most_common(1)[0][0]
            on = [h for h in dated if date.fromisoformat(h["posted_at"][:10]).weekday() == day]
            doc.say("conclusion", f"{len(on)} of the {len(dated)} dated items were posted on {WEEKDAYS[day]}; if surveillance "
                                  "is considered, those days may be the most productive.", ev(on))
    elif scanned:
        doc.say("conclusion", "No public posts worth noting were found; a re-check before the file "
                              "closes may still be worthwhile, as accounts can change.", log.get("scan finished", log.get("scan", [])))
    if d["recommendations"]:
        set_by = [x for x in log.get("case details", []) if "recommendations" in json.loads(audit[x]["detail"])] or scope
        doc.say("conclusion", f"The investigator recommends: {d['recommendations']}", set_by[-1:])
    status = case.status()
    if status["closed"] and log.get("case closed"):
        why = detail(log["case closed"][-1]).get("reason")
        doc.say("conclusion", f"The case was closed on {_when(status['closed'], tz, False)}" + (f": {_end(why)}" if why else "."),
                log["case closed"][-1:])
    doc.say("conclusion", f"Descriptions in this report are worded no stronger than '{CEILING}'; only the "
                          "investigator's own review goes further.", log.get("decision", opened))
    if exhibits:
        doc.say("conclusion", "The original captures, their page sources and a SHA-256 manifest are kept in the case file "
                              "and can be supplied as an evidence bundle.",
                log.get("evidence exported", []) + log.get("capture", [])[:1] + log.get("posts collected", [])[:1] or opened)

    # Limitations: what we couldn't see (automatic)
    for r in methodology:
        if (r["note"] or "").startswith("not run"):
            doc.say("couldnt_see", f"{r['source']} was not available for this search.", [_run(r)])  # the owner: no lookups handed to her
        elif r["source"] == "-":
            doc.say("couldnt_see", f"No source searches {r['seed_kind']} details yet, so '{r['seed']}' was only used to "
                                   "compare accounts.", [_run(r)])
        elif r["status"] == "failed":
            doc.say("couldnt_see", f"One search for '{r['seed']}' did not complete.", [_run(r)])
    for c in people:
        if c["seed"]["kind"] == "email":
            doc.say("couldnt_see", f"{c['site']}: the email is registered there, but no public profile was seen, so nothing "
                                   "there was reviewed.", [acc(c)])
        elif not READ_AUTOMATICALLY.search(c["url"]) and not any(
                norm_url(p.get("account_url") or "") == norm_url(c["url"]) for p in posts):  # read by Hunt or her capture
            doc.say("couldnt_see", f"Posts on {c['site']} weren't read: posts were read on Bluesky, Mastodon, YouTube and "
                                   "public TikTok videos only, with no login anywhere, so content visible only to signed-in viewers "
                                   "wasn't seen.", [acc(c)])
    if ruled := [h for h in hits if h.get("status") == "not relevant"]:
        doc.say("couldnt_see", f"{_many(len(ruled), 'item')} {'was' if len(ruled) == 1 else 'were'} reviewed and ruled "
                               "not relevant by the investigator.", ev(ruled))
    if undated := [h for h in hits if not h.get("posted_at") and h.get("status") != "new"]:  # she has looked at it
        doc.say("couldnt_see", f"{_many(len(undated), 'item')} {'has' if len(undated) == 1 else 'have'} no date, so "
                               f"{'it' if len(undated) == 1 else 'they'} can't be placed in time.", ev(undated))
    if runs:
        doc.say("couldnt_see", "The searches show what was public when they ran; anything removed earlier, hidden since by privacy "
                               "settings, or posted since isn't covered.", runs[-1:])
    searched = [r for r in methodology if r["source"] in RECORDS and not (r["note"] or "").startswith("not run")]
    if searched:
        kinds = list(dict.fromkeys(RECORDS[r["source"]] for r in searched))
        courts = any(r["source"] == "courts" for r in searched)
        doc.say("couldnt_see", f"Public records were limited to {', '.join(kinds)}; " + (
            "criminal and property records weren't searched, and state and county court records only where a court "
            "publishes them as open data." if courts else "state and county court, criminal and property records weren't searched."),
            [_run(r) for r in searched], boilerplate=True)  # about the method, not the subject
    else:
        doc.say("couldnt_see", "Court and other public records weren't searched.", log.get("search", opened)[:1])

    # Disclaimers
    method = runs[:1] + log.get("capture", [])[:1] + log.get("posts collected", [])[:1] or opened
    doc.say("disclaimers", "Everything in this report came from information open to the public. No account was created, no pretext was used, "
                           "and no one was contacted, friended, followed or messaged in the course of this review.", method, boilerplate=True)  # D15 (a)
    doc.say("disclaimers", f"Each exhibit was saved with its file fingerprint (SHA-256) when captured; all {checks['checked']} evidence "
                           f"files were checked against it again for this report, and {len(checks['tampered'])} had changed.",
            log.get("capture", [])[:1] + log.get("file added", [])[:1] + log.get("posts collected", [])[:1] or opened)
    doc.say("disclaimers", "Online content can be edited, deleted, misdated or posted by someone else; dates are as each "
                           "platform displayed them, and times are given in " + tz + ".", runs[:1] or opened)
    doc.say("disclaimers", FCRA if background else NOT_CONSUMER, opened, boilerplate=True)
    if screening:
        doc.say("disclaimers", "This screening version leaves out protected characteristics (such as age, health, "
                               "religion and family status), political-contribution and health-related records, and "
                               "profile screenshots.", opened, boilerplate=True)
    if status["legal_hold"] and log.get("legal hold"):
        doc.say("disclaimers", f"The case has been on legal hold since {_when(status['legal_hold'], tz, False)}.",
                log["legal hold"][-1:], boilerplate=True)
    doc.say("disclaimers", prefs["confidentiality"], opened)

    # --- the brief's report pieces: identifiers, findings, timeline, also noted, surveillance, wording ----------
    edits = sentences(case)
    extra = lambda h: (by_post.get(h.get("post_id")) or {}).get("extra") or {}
    tone = lambda h: h.get("tone") or extra(h).get("tone")  # footage/ui may mark an item neutral or favourable
    noted_hits = [h for h in kept if tone(h) in ("neutral", "favourable", "favorable")]
    window_label = _long(window)
    findings, all_notes = [], [] if screening else [n for n in notesmod.list_notes(case) if not n["replaced_by"]]
    hits_by_post = {}
    for h_ in hits:
        hits_by_post.setdefault(h_.get("post_id"), []).append(h_)
    for h in kept:
        x, cid = extra(h), f"E-{h['id']}"
        post = by_post.get(h.get("post_id"), {})
        findings.append({
            "id": cid, "hit": h["id"], "exhibit": numbered.get(cid), "platform": h.get("source") or "Other",
            "account": (tagmap.get(h.get("post_id")) or {}).get("target") or post.get("account_url"), "url": h.get("url") or post.get("url"),
            "posted": _when(h.get("posted_at"), tz), "posted_at": h.get("posted_at"),
            "days_after": None if screening else h.get("days_after"), "timing": None if screening else h.get("timing"),
            "sentence": describe(h, edits.get(str(h["id"])), person, _caption(post.get("text")), None, _post_handle(post), tagmap.get(h.get("post_id")),
                                 at=keepmod.place(post, tagged_only=True) if post else None), "edited": str(h["id"]) in edits,
            "keep_reason": h.get("keep_reason") or keepmod.reason(post or {"text": h.get("caption")}, hits_by_post.get(h.get("post_id")) or [h]),
            "face": h.get("category") in FACE or bool(h.get("clear_face") or x.get("clear_face")),
            "who": h.get("who_text") or WHO.get(h.get("who") or "unknown", h.get("who")),
            "category": None if undescribed(h) else labels.get(h.get("category"), h.get("category")),
            "date_confidence": x.get("date_confidence") or ("as the platform shows it" if h.get("posted_at") else "undated"),
            "date_reason": x.get("date_how") or x.get("date_reason") or x.get("date_confidence_reason"),
            "noted": h in noted_hits, "cites": [cid],
            "shown_to": None if (aud := audience(h, by_post)) in (None, "", "Public") else aud,
            "notes": [{"cite": n["cite"], "date": _when(n["ts"], tz, False), "text": n["text"]} for n in all_notes
                      if (n["about"], n["ref"]) in (("hit", str(h["id"])), ("post", str(h.get("post_id"))))]})

    # Subject identifiers: what the client supplied, and what the search developed (seeds taken from an account,
    # other usernames, and what the confirmed accounts show)
    rows_ = case.rows("select kind, value, source from seeds order by rowid")
    from . import intake  # the TLO report or sheet she started from: its aliases, addresses, employers and vehicles
    sf = intake.subject_file(case)
    known_aka = {a.lower() for a in sf.get("aliases") or []}
    supplied = [{"kind": "alias" if r["kind"] == "name" and r["value"].lower() in known_aka else r["kind"], "value": r["value"]}
                for r in rows_ if not r["source"]]  # an alias she gave is searched as a name and listed as another name
    developed = [{"kind": r["kind"], "value": r["value"], "from": r["source"]} for r in rows_ if r["source"]]
    if d["subject_dob"] and not any(s_["kind"] == "dob" for s_ in supplied):
        supplied.append({"kind": "dob", "value": d["subject_dob"]})
    seen_s = {s_["value"].lower() for s_ in supplied}
    for kind_, vals in (("alias", sf.get("aliases") or []), ("address", [a["address"] for a in sf.get("addresses") or []]),
                        ("employer", [", ".join(filter(None, (e["name"], e.get("city"), " to ".join(filter(None, (e.get("from"), e.get("to")))))))
                                      for e in sf.get("employers") or []]),
                        ("vehicle", [" ".join(str(v[k]) for k in ("year", "colour", "make", "model") if v.get(k))
                                     + (f", {v['plate_state']} plate" if v.get("plate_state") else "") for v in sf.get("vehicles") or []])):
        for v in vals:
            if v and v.lower() not in seen_s:
                seen_s.add(v.lower())
                supplied.append({"kind": kind_, "value": v})
    seen_v = {s_["value"].lower() for s_ in supplied + developed}
    for c in people:
        if c["decision"] != "him":
            continue
        for k, label in (("fullname", "name"), ("location", "place"), ("employer", "employer"), ("city", "place")):
            v = c["attrs"].get(k)
            if isinstance(v, str) and v.strip() and v.lower() not in seen_v:
                seen_v.add(v.lower())
                developed.append({"kind": label, "value": v.strip(), "from": c["url"]})
    for u in snap["pivots"]:
        if u.lower() not in seen_v:
            developed.append({"kind": "username", "value": u, "from": None})
    if screening:
        supplied = [s_ for s_ in supplied if s_["kind"] not in ("dob",)]
        developed = [s_ for s_ in developed if s_["kind"] in ("username", "email")]
    if supplied:
        doc.say("identifiers", f"The client supplied {_many(len(supplied), 'identifier')}; the search developed "
                               + (f"{len(developed)} more." if developed else "no others."), log.get("search", opened)[:1] + scope)

    # Online presence: the main platforms with no account found get a row too
    listed = {p_["platform"].split(" ")[0].lower() for p_ in presence}
    platforms = snap.get("platforms") or []  # search session's [{key, name, status, candidates}] when it lands
    searched_any = any(r["status"] != "failed" and r["source"] != "-" for r in methodology)
    none_found = [p_["name"] for p_ in platforms if p_.get("status") in ("none", "no account", "not found") and
                  not p_.get("candidates")] if platforms else [m for m in MAIN if searched_any and m.lower() not in listed]

    # How each account was tied: the clues (match.py's {type, weight, url, quote}) in plain sentences, no weights
    ties = []
    for c in people:
        clues = [k for k in c["attrs"].get("clues") or [] if k.get("url")]
        kinds = {str(k.get("type") or "").lower() for k in clues}
        name_only = (kinds <= {"name"} and not c["decision"] == "him") if clues else \
            all(t == "name" for r, t in zip(c["reasons"], c["tags"]) if r.startswith("+") and not r.startswith("+0.0"))
        parts = [CLUE_WORDS.get(str(k.get("type")).lower(), str(k.get("type") or "a marker"))
                 + (f": “{k['quote']}”" if k.get("quote") else "") for k in clues]
        pro, con = _ties(c)
        ties.append({"id": acc(c), "platform": c["site"], "url": c["url"], "handle": _handle(c), "markers": parts,
                     "name_only": name_only, "sources": [k["url"] for k in clues], "confirmed": c["decision"] == "him",
                     "exhibit": numbered.get(acc(c)), "for": pro, "against": con,
                     "confirmed_on": _when(max(ts_), tz, False) if c["decision"] == "him" and (ts_ := [audit[x]["ts"] for x in own(c) if x in audit]) else None,
                     "fallback": [] if pro or con else [_plain(r) for r, t in zip(c["reasons"], c["tags"])
                                                         if t != "confirmed" and not r.startswith(("+0.0", "-"))]})
        if name_only and c["decision"] != "him":
            doc.say("identity", f"The possible {c['site']} account matches on the name only.", [acc(c)])

    # Timeline: kept items and dated events, the date of loss marked
    timeline = []
    add_t = lambda day, what, kind, cites_: day and timeline.append({"date": str(day)[:10], "what": what, "kind": kind, "cites": cites_})
    if not screening:
        add_t(d["injury_date"], "Date of loss", "loss", scope)
    add_t(d["assignment_date"], "Assignment received", "case", scope)
    for k in key_dates(case):
        add_t(k["date"], k["label"], "key date", scope)
    for f in findings:
        if f["posted_at"]:
            add_t(f["posted_at"], f"Exhibit {f['exhibit']}: {f['platform']}: {f['sentence']}", "item", f["cites"])
    for g in gone_posts(case):
        a_ = next((c for c in people if norm_url(c["url"]) == norm_url(g["account_url"] or "")), None)
        add_t(g["noticed"], f"A {g['source'] or ''} post from {(g['posted_at'] or 'an unknown date')[:10]} was no longer "
                            f"public (last seen {(g['last_seen'] or '?')[:10]}): {g['url']}", "deleted",
              [acc(a_)] if a_ else log.get("posts gone", opened)[-1:])
    for e_ in circle_days(case):  # the circle session's day entries, when that lands
        add_t(e_.get("date"), e_.get("text") or e_.get("what") or "", "circle", e_.get("cites") or opened)
    timeline.sort(key=lambda t: (t["date"], t["kind"] != "loss"))
    for g in [t for t in timeline if t["kind"] == "deleted"]:
        doc.say("found", g["what"] + ".", g["cites"])
        doc.sentences[-1]["platform"] = "Deleted since first seen"

    # Also noted: neutral or favourable facts, said as plainly as the rest
    for f in findings:
        if f["noted"]:
            doc.say("noted", f"Exhibit {f['exhibit']}, {f['platform']}, {f['posted']}: {f['sentence']}", f["cites"])
    for n in notesmod.list_notes(case, "case"):
        if not n["replaced_by"] and n["text"].lower().startswith(("noted:", "also noted:", "favourable:", "favorable:")):
            doc.say("noted", n["text"].split(":", 1)[1].strip(), [n["cite"]])

    # Suggested surveillance: recurring day, time and place in the possible accounts' posts after the date of loss
    mine_urls = {norm_url(c["url"]) for c in people if c["decision"] == "him"}
    slots = {}
    for p_ in posts:
        t_ = p_.get("posted_at") or ""
        if len(t_) <= 10 or norm_url(p_.get("account_url") or "") not in mine_urls or (d["injury_date"] and t_[:10] < d["injury_date"]):
            continue
        local = datetime.fromisoformat(t_.replace("Z", "+00:00")).astimezone(ZoneInfo(tz))
        part = next(lbl for hr, lbl in reversed(DAYPARTS) if local.hour >= hr) if local.hour >= 5 else DAYPARTS[-1][1]
        place = keepmod.place(p_, tagged_only=True)  # a tag or check-in (Instagram's location is {name, id})
        slots.setdefault((local.weekday(), part, place), []).append(p_)
    dated_n = sum(len(v) for v in slots.values())
    surveillance = []
    for (wd, part, place), ps in sorted(slots.items(), key=lambda kv: -len(kv[1])):
        if len(ps) >= 2 and dated_n >= 3:
            a_ = [acc(c) for c in people if norm_url(c["url"]) in {norm_url(x.get("account_url") or "") for x in ps}]
            surveillance.append({"day": WEEKDAYS[wd], "time": part, "place": place or "not stated in the posts",
                                 "posts": len(ps), "last": max(x["posted_at"] for x in ps)[:10], "cites": a_})
    if not screening:
        for s_ in surveillance[:5]:
            doc.say("surveillance", f"{s_['posts']} posts on {s_['day']}, {s_['time']}"
                                    + (f", at {s_['place']}" if s_["place"] != "not stated in the posts" else "")
                                    + f" (latest {s_['last']}).", s_["cites"])
    else:
        surveillance = []

    # Synopsis: key observations, most relevant first, and a one-line result
    order = sorted([f for f in findings if not f["noted"] and not f["face"]], key=lambda f: (-(next((h.get("p") or 0 for h in kept if h["id"] == f["hit"]), 0)),
                                                                              f["days_after"] is None, -(f["days_after"] or 0)))
    observations = [{"exhibit": f["exhibit"], "text": f["sentence"], "cites": f["cites"]} for f in order[:8]]
    # Her synopsis, per profile: the site, "one possible account", its address, when it was last updated, then the posts
    # worth noting in date order
    profiles = []
    for p_ in presence:
        if not p_.get("id"):
            continue
        k = norm_url(p_["url"])
        mine_f = sorted((f for f in findings if norm_url(f.get("account") or "") == k and not f["noted"]),
                        key=lambda f: f["posted_at"] or "")
        cand = next((c for c in people if acc(c) == p_["id"]), None)
        a_ = (cand or {}).get("attrs") or {}
        counts = {k: a_[src] for k, src in (("boards", "boards"), ("boards", "saved_boards"), ("followers", "followers"),
                                           ("followers", "follower_count"), ("following", "following"),
                                           ("following", "following_count"), ("posts", "posts"), ("posts", "post_count"))
                  if isinstance(a_.get(src), (int, float)) or str(a_.get(src) or "").isdigit()}
        pro_ = _ties(cand)[0] if cand else []
        kinds_ = {t.get("kind") for t in pro_} | set((cand or {}).get("tags") or [])
        how = ("through profiles of possible relatives" if kinds_ & {"relative", "relatives", "family"} else
               "that had a matching username to an email address" if (cand or {}).get("seed", {}).get("kind") == "email" or "email" in kinds_ else
               "that had a matching profile photo" if kinds_ & {"photo", "face"} else
               "that had a matching username" if kinds_ & {"username", "handle"} else
               "listing the subject's city" if kinds_ & {"city", "place", "location"} else
               "listing the subject's employer" if "employer" in kinds_ else
               "given by the client" if p_["status"] == "given by the client" else
               "from the profile link the investigator provided" if (cand or {}).get("seed", {}).get("kind") == "url" else
               "under the subject's name")
        loss_ = None
        if k in last and loss_day and not screening:
            loss_ = "prior to the date of loss" if last[k][:10] < loss_day else "after the date of loss"
        injury_said = any(h.get("category") == "injury" and norm_url((by_post.get(h.get("post_id")) or {}).get("account_url") or "") == k
                          for h in hits)
        profiles.append({"id": p_["id"], "platform": p_["platform"], "url": p_["url"], "username": p_["username"],
                         "counts": counts, "how": how, "last_vs_loss": loss_, "collected": any(
                             norm_url(x.get("account_url") or "") == k for x in posts),
                         "mentions_loss": injury_said,
                         "private": p_["visibility"] == "private",
                         "friends": _friends_line(cand),
                         "last_updated": _long(last[k]) if k in last else None,
                         # her synopsis lists the posts from the date of loss on (six months back without one); earlier
                         # kept posts stay in the results with their exhibits
                         "posts": [{"exhibit": f["exhibit"], "text": f["sentence"], "face": f["face"], "cites": f["cites"]} for f in mine_f
                                   if not f["posted_at"] or update_since or f["posted_at"][:10] >= window]})
    after = [f for f in order if f["timing"] == "after"]
    if order:
        result = f"{_many(len(order), 'post')} worth noting {'is' if len(order) == 1 else 'are'} described below" + \
            ("." if screening else f", from {window_label} on.")
    else:
        checked_ = sum(1 for p_ in posts if norm_url(p_.get("account_url") or "") in mine_urls)
        given_n = sum(p_["status"] == "given by the client" for p_ in presence)
        checked_ += sum(1 for p_ in posts if norm_url(p_.get("account_url") or "") in {norm_url(u) for u in given_links})
        result = (f"Nothing relevant was kept: {_many(len(people), 'possible account')} found"
                  + (f", {_many(given_n, 'account')} given by the client" if given_n else "") + f", {_many(checked_, 'post')} reviewed"
                  + (f", {len(none_found)} main platforms with no account found" if none_found else "")
                  + "; what could not be seen is listed under Limits.")

    # Internet Mining: the web mentions the circle found that are tied to them (detective.load_mentions), described only
    mentions = []
    if mining and not screening:
        try:
            from . import detective
            found = (detective.load_mentions(case) or {}).get("mentions") or []
        except Exception:  # circle's mentions not merged, or never run for this case
            found = []
        have = {norm_url(r_["url"]) for r_ in records}
        for m_ in found:
            if not m_.get("url") or norm_url(m_["url"]) in have or m_.get("keep") is False:  # tied to them, unless she skipped it
                continue
            have.add(norm_url(m_["url"]))
            dated = m_.get("date")
            day_ = _long(dated) if dated and len(str(dated)) == 10 else str(dated) if dated else None  # never a yearless date
            ties_ = [f"{t_.get('value')}" for t_ in m_.get("ties") or [] if t_.get("value")]
            read_ = (m_.get("read") or {}).get("status") == "read" and m_.get("quote")
            words = (m_["quote"] if read_ else m_.get("text") or "").strip()
            line = (f"A page on {m_.get('where') or urlsplit(m_['url']).netloc}" + (f" dated {day_}" if day_ else "") + f" names {subject}"
                    + (f" alongside {', '.join(ties_)}" if ties_ else "") + (f": '{words}'" if words else "") + "."
                    + ("" if read_ or not words else " (search excerpt; the page could not be opened)")
                    + (f" The page also reads: '{m_['tie_quote'].strip()}'." if read_ and m_.get("tie_quote") else ""))
            shot_ = ((m_.get("saved") or {}).get("png") or "")
            cid_ = f"W-{len(mentions) + 1}"
            # her exhibit: the full-page screenshot circle saved, else one taken at export (exhibit.make)
            exhibit(cid_, f"evidence/{Path(shot_).name}" if shot_ and EVIDENCE_NAME.match(Path(shot_).name) else None,
                    kind="web page", platform=m_.get("where"), url=m_["url"],
                    posted_at=dated if dated and len(str(dated)) == 10 else None, description=line)
            mentions.append({"id": cid_, "category": m_.get("category"), "where": m_.get("where"), "date": dated,
                             "title": m_.get("title"), "url": m_["url"], "text": line, "exhibit": numbered.get(cid_),
                             "quoted": bool(read_)})
            doc.say("mentions", line + f" ({m_['url']})", [cid_])
        # the circle's leads: posts by other people that show or name them, and dated web traces (side jobs, race results)
        try:
            from . import circle as circlemod
            ring = circlemod.load(case)
        except Exception:  # noqa: BLE001  circle never run for this case
            ring = {}
        leads_ = [("post by others", f"Instagram (@{p_.get('posted_by')})" if p_.get("posted_by") else "Instagram", p_.get("url"),
                   p_.get("posted_at"), f"{p_['why'][:1].upper()}{p_['why'][1:]}" if p_.get("why") else None, p_.get("text"))
                  for p_ in ring.get("by_others") or []]
        leads_ += [("web" if s_.get("source") == "web search" else "record", s_.get("what"), s_.get("url"), s_.get("date"), None,
                    s_.get("quote")) for s_ in ring.get("side_jobs") or []]
        for cat_, where_, url_, dated, why_, words in leads_:
            if not url_ or norm_url(url_) in have:
                continue
            have.add(norm_url(url_))
            day_ = _long(str(dated)[:10]) if dated and re.match(r"\d{4}-\d\d-\d\d", str(dated)) else None
            line = (f"A {'post' if cat_ == 'post by others' else 'page'} on {where_ or urlsplit(url_).netloc}"
                    + (f" dated {day_}" if day_ else "") + (f" {why_[:1].lower()}{why_[1:]}" if why_ else "")
                    + (f", with the {'caption' if cat_ == 'post by others' else 'text'} '{words.strip()}'" if words and words.strip() else "") + ".")
            cid_ = f"W-{len(mentions) + 1}"
            exhibit(cid_, None, kind="post by others" if cat_ == "post by others" else "web page", platform=where_, url=url_,
                    posted_at=str(dated)[:10] if day_ else None, description=line)
            mentions.append({"id": cid_, "category": cat_, "where": where_, "date": dated, "title": None, "url": url_,
                             "text": line, "exhibit": numbered.get(cid_), "quoted": bool(words)})
            doc.say("mentions", line + f" ({url_})", [cid_])

    # Videos: photos are always in; saving the videos is her choice (Preserve videos). Many videos that show the person doing
    # something physical or talking about the injury: one line she can pass to the client.
    seen = [h for h in hits if media_kind(h) == "video" and h.get("status") != "not relevant" and not undescribed(h)]
    vids = {h.get("media_id") or h.get("file") for h in seen if h.get("category") not in FACE}  # a pick's category isn't what it shows
    talk = {h.get("media_id") or h.get("file") for h in seen if h.get("category") == "about_case"}
    what = _and([x for x, n in (("a person speaking", len(talk)),  # seen and heard; what it is about is the client's call
                                ("physical activity", len(vids - talk))) if n])
    videos = {"preserve": preserve_videos(case), "worth": len(vids), "talk": len(talk),
              "line": f"{len(vids)} videos may be worth preserving." if len(vids) >= VIDEOS_WORTH else None,
              # her recommendation to the client (answer 5): describes what the videos show, concludes nothing
              "recommend": (f"Additionally, {len(vids)} videos were located that show {what}. "
                            + ("These videos have been preserved and are included with this report." if preserve_videos(case)
                               else "It is recommended that these videos be preserved.")) if len(vids) >= VIDEOS_WORTH else None}

    # Wording check: opinion words, with suggestions; never blocks
    wording = []
    for where, text in [("sentence", s_["text"]) for s_ in doc.sentences] + [(f"Exhibit {f['exhibit']}", f["sentence"]) for f in findings]:
        for m in OPINION_RE.finditer(text):
            word = m.group(1)
            fix = next(v for k, v in OPINION.items() if re.fullmatch(k, word, re.I))
            wording.append({"where": where, "word": word, "text": text, "suggestion": fix})

    # Private means stop: each private account is listed as theirs and private, with how it was tied; said plainly if all are
    private_accounts = []
    for c in people:
        if _visibility(c) != "private":
            continue
        pro, _ = _ties(c)
        how = "; ".join(t["text"].rstrip(".") for t in pro[:3]) or "; ".join(
            _plain(r) for r, t in zip(c["reasons"], c["tags"]) if t != "confirmed" and not r.startswith(("+0.0", "-"))) or "the investigator"
        private_accounts.append({"id": acc(c), "platform": c["site"], "url": c["url"], "how": how, "selected": c["decision"] == "him"})
        doc.say("identity", f"The {c['site']} account, {c['url']}, is one possible account: {how}. {NO_VISIBLE}", [acc(c)])
    if people and len(private_accounts) == len(people):
        result = (f"On every possible account found ({_many(len(people), 'account')}), no visible content is available, which "
                  "may be due to privacy settings: they are listed below.") + (f" {result}" if order else "")
        doc.say("summary", f"On every possible account found, n{NO_VISIBLE[1:]}", [acc(c) for c in people])
    if tpl.get("synopsis"):  # her own synopsis wording, from a template she dropped in
        fields = {"claimant": subject, "client": d["client"] or "the client", "claim_no": d["reference"] or "",
                  "accounts": ", ".join(f"{c['site']}" for c in people) or "none", "kept": len(order), "result": result,
                  "date_of_loss": d["injury_date"] or "", "investigator": prefs["investigator"] or "the investigator"}
        try:
            doc.sentences.insert(0, {"section": "summary", "text": tpl["synopsis"].format(**fields), "cites": scope})
        except (KeyError, IndexError, ValueError):
            pass  # a template field Hunt doesn't know: her wording is skipped, the rest stays
    said = {s["section"] for s in doc.sentences}
    gaps = [s for s in doc.sentences if s["section"] == "couldnt_see"]
    review_done = scanned and not any(h.get("status") == "new" for h in hits)
    decisions = bool(case.decisions())
    done = {"summary": bool(runs), "scope": True, "method": bool(runs), "presence": bool(people), "identity": decisions,
            "identifiers": True, "timeline": True, "noted": True, "surveillance": True,
            "records": True, "people": True, "faces": True, "mentions": True,
            "found": review_done, "conclusion": decisions, "couldnt_see": True, "disclaimers": True}
    n_new = sum(1 for h in hits if h.get("status") in KEPT)
    header = {"title": f"Update: {_many(n_new, 'new post')} since {_long(update_since)}" if update_since else
              "ACCOUNTS SUMMARY" if accounts_only else tpl.get("title") or (KINDS_OF_REPORT["mining"] if mining else TITLES.get(d["kind"], "Online Investigation Report")),
              "kind": kind_of_report, "firm": prefs["firm"],
              "investigator": prefs["investigator"], "licence": prefs["licence"], "contact": prefs["contact"],
              "logo": prefs["logo"], "client": d["client"], "adjuster": d["adjuster"], "reference": d["reference"],
              "file_number": d["file_number"] or case.name, "subject": names[0] if names else None if case.meta("quickscan") else d["label"] or subject,  # a quick scan's label isn't a name
              "subject_dob": None if screening else d["subject_dob"],
              "injury_date": None if screening else d["injury_date"], "assignment_date": d["assignment_date"],
              "report_date": _when(now(), tz, False), "timezone": tz, "confidentiality": prefs["confidentiality"],
              **{k: prefs.get(k) or "" for k in ("phone", "fax", "website", "office", "disclaimer", "closing", "layout")},
              **{k: case.meta(k) for k in ("claim_type", "alleged_injury", "insured", "client_address", "client_city")}}
    if kind_of_report == "profile":  # her pick in the Report tab's picker: the profile layout, whatever Report details say
        header["layout"] = "profile"
    missing = [k for k in ("client", "reference", "assignment_date", "investigator", "licence") if not header[k]]
    cited = {c for s in doc.sentences for c in s["cites"] if c.startswith("M-")}
    return alleged({  # the last word on every string: possible, never chosen or private
        "screening": screening,
        "header": header,
        "sections": [{"id": k, "title": (tpl.get("sections") or {}).get(k) or
                      ("Mentions on the web and public records" if k == "records" and mining else t), "done": done[k] and (k in said or k in ("timeline", "noted", "surveillance", "faces", "mentions"))} for k, t in SECTIONS],
        "sentences": [s for s in doc.sentences if s["section"] != "couldnt_see"],
        "presence": presence, "accounts_only": accounts_only,
        "observations": observations, "result": result, "profiles": profiles, "window": None if screening else window,
        "claim_mentions": claim_mentions,
        "faces": [f for f in findings if f["face"]], "videos": videos, "mentions": mentions,
        "relatives": [] if screening else possible_relatives(case),
        "area_line": area_line, "hometown_line": home_line,
        "quotes": [] if screening else quotes_of(people),
        "looks": [] if screening else looks(case, kept, numbered),
        "aerial_line": aerial_sentence(aerial_, numbered),
        "profile": None if screening else (lambda p: p | {k: factcalls.apply(case, k, p.get(k)) for k in ("work", "school", "vehicles")})(
            profile_lines(case, people, snap, findings, numbered, acc, d, sf)),
        "seen": [] if screening else people_seen(case),
        "kin": [] if screening else [t_ for r_ in snap.get("possible_relatives") or [] if (t_ := kin_sentence(r_))],
        "public_ids": [r | {"sentence": public_sentence(r), "agrees": _agreed(r), "exhibit": numbered.get(f"R-{i + 1}")}
                       for i, r in enumerate(pids)],
        "quickscan": bool(case.meta("quickscan")),
        "pixelate_children": bool(pixelate),  # exhibit.make and the download read it
        "new_since": prior[:10] if prior else None,  # the earlier report's date; exhibits read since then carry new_since  # the links were given (hunt/api2/quickscan.py): nothing was searched for
        "records_searched": json.loads(case.meta("records_searched") or "[]"),  # the records map's searches (meta, when saved)
        "subject_file": {k: v for k, v in sf.items() if not (screening and k in ("dob", "birthday", "physical", "addresses"))},
        "sources_run": {r_["source"]: r_["found"] for r_ in methodology if r_["source"] != "-" and r_["status"] != "failed"}, "findings": findings, "timeline": timeline,
        "identifiers": {"supplied": supplied, "developed": developed}, "ties": ties, "surveillance": surveillance,
        "changes": _changes_since(case, update_since) if update_since else [],
        "none_selected": not any(c["decision"] == "him" for c in people),
        "wording": wording, "no_account": none_found, "kind": kind_of_report, "private": private_accounts, "update_since": update_since, "person": person,
        "records": [{"row": i + 1, "id": acc(c), "source": _record(c), "site": c["site"], "url": c["url"], "summary": _summary(c, None if screening else d["injury_date"], screening),
                     "status": "selected" if c["decision"] == "him" else cap(c["verdict"]),
                     "exhibit": numbered.get(acc(c))} for i, c in enumerate(records)],
        "exhibits": exhibits,
        "evidence": [{"id": f"E-{h['id']}", "exhibit": numbered.get(f"E-{h['id']}"), "date": h.get("posted_at"),
                      "what": "not described yet" if undescribed(h) else h.get("what"), "source": h.get("source"),
                      "verdict": cap(h["verdict"]) if h.get("verdict") in VERDICTS else h.get("verdict"),
                      "file": h.get("file")} for h in kept],
        "accounts": [{"id": acc(c), "site": c["site"], "url": c["url"], "verdict": cap(c["verdict"]),
                      "decision": c["decision"], "screenshot": shots.get(acc(c), {}).get("file"),
                      "captured": shots.get(acc(c), {}).get("at")} for c in people],
        # a bullet list in the app; still cited, so the citations ride along in the same order
        "couldnt_see": [s["text"] for s in gaps],
        "couldnt_see_cites": [s["cites"] for s in gaps],
        "log": [_log_entry(cid, methodology, audit, tz) for cid in sorted(cited, key=_log_order)],
        "certification": {"text": CERTIFY, "investigator": prefs["investigator"], "licence": prefs["licence"],
                          "firm": prefs["firm"], "date": header["report_date"]},
        "checks": {"every_sentence_cited": all(s["cites"] for s in doc.sentences),  # the bullets too
                   "files_checked": checks["checked"], "tampered": checks["tampered"], "missing": missing},
    })


def sentences(case: Case) -> dict[str, str]:
    """The investigator's own wording for kept items: hit id → sentence (replaces hits.what in the report)."""
    return json.loads(case.meta("hit_sentences") or "{}")


def set_sentence(case: Case, hit_id: int, text: str) -> dict:
    """Her sentence for one hit ('' puts the machine's back). Audited; returns the wording check for it."""
    text = (text or "").strip()
    if len(text) > 2000:
        raise ValueError("a sentence must be under 2,000 characters")
    if not case.rows("select 1 from hits where id = ?", hit_id):
        raise KeyError(f"no hit {hit_id}")
    saved = sentences(case)
    saved.pop(str(hit_id), None) if not text else saved.update({str(hit_id): text})
    case.db.execute("insert or replace into meta values ('hit_sentences', ?)", (json.dumps(saved, ensure_ascii=False),))
    case.audit("sentence edited", {"hit": hit_id, "text": text})
    return {"hit": hit_id, "text": text, "wording": check_wording(text)}


def check_wording(text: str) -> list[dict]:
    return [{"word": m.group(1), "suggestion": next(v for k, v in OPINION.items() if re.fullmatch(k, m.group(1), re.I))}
            for m in OPINION_RE.finditer(text or "")]


def key_dates(case: Case) -> list[dict]:
    """[{label, date}] the case's exam, deposition, hearing… (meta key_dates), oldest first."""
    try:
        return sorted((k for k in json.loads(case.meta("key_dates") or "[]") if k.get("date")), key=lambda k: k["date"])
    except (ValueError, TypeError):
        return []


def gone_posts(case: Case) -> list[dict]:
    """Posts that disappeared on a re-check (recheck.py's post_gone), with when each was noticed."""
    if not case.rows("select 1 from sqlite_master where name = 'post_gone'"):
        return []
    seen = "coalesce(s.last, p.fetched_at)" if case.rows("select 1 from sqlite_master where name = 'post_seen'") else "null"
    join = "left join post_seen s on s.post_id = p.id" if seen != "null" else ""
    return case.rows(f"select p.id, p.source, p.url, p.account_url, p.posted_at, g.noticed, {seen} as last_seen "
                     f"from post_gone g join posts p on p.id = g.post_id {join} order by g.noticed")


def circle_days(case: Case) -> list[dict]:
    """The circle session's day entries [{date, text, cites}] for the timeline, once hunt/circle.py has them."""
    try:
        from . import circle
        return list(getattr(circle, "days", lambda c: [])(case) or [])
    except Exception:  # not merged yet, or nothing for this case
        return []


VIDEOS_WORTH = 5  # this many videos of the person doing something physical: worth telling the client


def preserve_videos(case: Case) -> bool:
    return case.meta("preserve_videos") == "1"


def set_preserve_videos(case: Case, on: bool) -> bool:
    case.db.execute("insert or replace into meta values ('preserve_videos', ?)", ("1" if on else "0",))
    case.audit("preserve videos", {"on": bool(on)})
    return bool(on)


def person_word(case: Case) -> str:
    """What the report calls the person: "the subject" unless she chose another ("the claimant", "Mr. Vell")."""
    return (case.meta("person_word") or "").strip() or "the subject"


def set_person_word(case: Case, word: str) -> str:
    word = (word or "").strip()
    if len(word) > 60 or FORBIDDEN.search(word):
        raise ValueError("the word for the person must be short and plain, like \"the subject\" or \"the claimant\"")
    case.db.execute("insert or replace into meta values ('person_word', ?)", (word,))
    case.audit("person word", {"word": word})
    return person_word(case)


def kept_accounts(case: Case) -> list[dict]:
    """[{url, from}]: the accounts she keeps whole, each from a date (None: the report's window)."""
    try:
        got = json.loads(case.meta("kept_accounts") or "[]")
    except ValueError:
        return []
    return [k if isinstance(k, dict) else {"url": k, "from": None} for k in got]


def default_keep_from(case: Case) -> str:
    """Her "keep all from …" date: the date of loss, else six months back."""
    return _window_start(case.details()["injury_date"])


def _cited_dates(texts: list) -> list[str]:
    """The ISO dates of every "posted March 3, 2026" in these lines."""
    out = []
    for m in re.finditer(r"\bposted ([A-Z][a-z]+ \d{1,2}, \d{4})", " ".join(t for t in texts if t)):
        try:
            out.append(datetime.strptime(m[1], "%B %d, %Y").date().isoformat())
        except ValueError:
            pass
    return out


def _story_lines(case: Case, people: list[dict]) -> list[str]:
    from .search import own_story
    story = own_story(case, [{**c, "decision": "him"} for c in people])
    return story["work"] + story["school"] + story["vehicles"]


def _window_start(injury: str | None) -> str:
    """Her window's start (answer 5), one rule for collection, the Reel and every export: collect.window_start."""
    from .collect import window_start
    return window_start(injury)


def set_keep_account(case: Case, url: str, keep: bool, start: str | None = None) -> list[dict]:
    """Keep every saved post from this account on or after `start` (default: default_keep_from) in the report, or take
    them back out. ValueError on a bad date. Audited."""
    if keep:
        start = start or default_keep_from(case)
        try:
            start == "all" or date.fromisoformat(start)  # "all": every saved post, whatever its date
        except ValueError:
            raise ValueError('from must be a date like 2026-03-02, or "all"')
    have = [k for k in kept_accounts(case) if norm_url(k["url"]) != norm_url(url)] + ([{"url": url, "from": start}] if keep else [])
    case.db.execute("insert or replace into meta values ('kept_accounts', ?)", (json.dumps(have),))
    case.audit("keep account", {"url": url, "keep": bool(keep), "from": start if keep else None})
    return have


def _keep_all(case: Case, posts: list[dict], hits: list[dict], window: str, injury: str | None,
              accounts: list[dict] | None = None, also: set | None = None) -> list[dict]:
    """For each account she chose to keep whole: every saved post in the window without a kept item of its own becomes one,
    its first picture (or video) as the exhibit, its caption copied. ids are 'p<post id>'."""
    keep = {norm_url(k["url"]): "" if k.get("from") == "all" else k.get("from") or window
            for k in (accounts if accounts is not None else kept_accounts(case))}
    if not keep:
        return []
    have = {h.get("post_id") for h in hits if h.get("status") in KEPT + ("not relevant",)}  # her call on a post wins
    raw_pick = case.meta("picked_posts")  # "Get their media": exactly the photos and videos she ticked, each its own item
    picked = {}
    for t in json.loads(raw_pick) if raw_pick else []:
        t = t if isinstance(t, dict) else {"post_id": t, "item": 0}
        picked.setdefault(t["post_id"], []).append(t)
    picked = picked if raw_pick else None
    frames = json.loads(case.meta("picked_frames") or "{}")  # "<post>:<item>" → seconds into the video
    pull = bool(case.meta("media_since"))  # a MediaPuller pull: she exports what she pulled; no keep filter
    on_post = {}
    for h in hits:
        on_post.setdefault(h.get("post_id"), []).append(h)
    scanned = {r["media_id"] for r in case.rows("select distinct media_id from scanned")} \
        if case.rows("select 1 from sqlite_master where name = 'scanned'") else set()
    out = []
    for p in posts:
        if norm_url(p.get("account_url") or "") not in keep or p["id"] in have or STORY.search(p.get("url") or ""):
            continue
        if picked is not None and p["id"] not in picked:
            continue
        start = _window_start(injury) if also and p["id"] in also else keep[norm_url(p.get("account_url") or "")]
        if p.get("posted_at") and p["posted_at"][:10] < start:
            continue  # nothing before her "keep all from" date (a post read since an update's date: her window's start)
        media = sorted(p.get("media") or [], key=lambda m: (m.get("kind") != "image", m.get("id") or 0)) if \
            isinstance((p.get("media") or [None])[0], dict) else []
        why = keepmod.reason(p, on_post.get(p["id"]))
        if picked is None and not pull and why is None and (
                media and all(m.get("id") in scanned for m in media)  # pictures the scan checked: a sunset, a meme
                or not media and keepmod.CLAIM.search(str(p.get("text") or ""))):  # insurance talk: in the text, no screenshot
            continue  # the investigator: only posts they're in, or that show an activity or a place (a pull's posts are hers to pick)
        first = media[0] if media else {}
        days = (date.fromisoformat(p["posted_at"][:10]) - date.fromisoformat(injury)).days if injury and p.get("posted_at") else None
        base = {"post_id": p["id"], "status": "kept", "what": "", "category": None, "verdict": None,
                "source": p.get("source"), "posted_at": p.get("posted_at"), "url": p.get("url"), "caption": p.get("text"),
                "who": "unknown", "timing": None if days is None else "after" if days >= 0 else "before", "days_after": days,
                "keep_reason": why}
        for t in (picked or {}).get(p["id"]) or [{"item": 0}]:
            at = frames.get(f"{p['id']}:{t['item']}")
            if at is not None and t.get("video"):  # the frame she chose: the video at that second is the exhibit's picture
                out.append({**base, "id": f"p{p['id']}" + (f"-{t['item']}" if t["item"] else ""), "item": t["item"],
                            "file": t["video"], "media_kind": "video", "t0": at, "frame": True})
            elif t["item"]:  # a later photo of a post of several: its own exhibit, a card of that photo (the page shows the first)
                out.append({**base, "id": f"p{p['id']}-{t['item']}", "item": t["item"], "file": t.get("file"),
                            "media_kind": "video" if t.get("kind") == "video" else "image"})
            else:
                out.append({**base, "id": f"p{p['id']}", "file": first.get("file"), "media_kind": first.get("kind")})
    return out


def _changes_since(case: Case, since: str) -> list[str]:
    """The monitoring alerts since `since`, oldest first, in their own describe-only words ("the Bluesky account's bio
    changed", "2 new posts on TikTok since the date of loss"); flagged-post counts are left to the report's own list."""
    if not case.rows("select 1 from sqlite_master where name = 'alerts'"):
        return []
    return list(dict.fromkeys(a["text"] for a in case.rows("select text, kind from alerts where ts >= ? order by id", since[:10])
                              if a["kind"] != "flagged"))


def last_report(case: Case) -> str | None:
    """When she last took a report or update out of Hunt (PDF or download), for "new since the last report"."""
    rows = case.rows("select ts, detail from audit where action = 'report exported' order by rowid desc")
    return next((r["ts"] for r in rows if json.loads(r["detail"]).get("format") in ("pdf", "zip", "update")), None)


def report_kind(case: Case) -> str:
    """'social' (her regular report, the default) or 'mining' (Internet Mining Search), as chosen on the Report tab."""
    k = case.meta("report_kind")
    return k if k in KINDS_OF_REPORT else "social"


def set_report_kind(case: Case, kind: str) -> str:
    if kind not in KINDS_OF_REPORT:
        raise ValueError(f"kind must be one of {', '.join(KINDS_OF_REPORT)}")
    case.db.execute("insert or replace into meta values ('report_kind', ?)", (kind,))
    case.audit("report kind", {"kind": kind})
    return kind


TEMPLATE_KEYS = {"title", "sections", "synopsis"}


def templates_dir() -> Path:
    return casemod.HOME / "report-templates"


def template(kind: str) -> dict:
    """Her template for a report kind, dropped in as HUNT_HOME/report-templates/<kind>.json: {title, sections: {section id:
    her heading}, synopsis: her opening sentence with {claimant} {client} {claim_no} {accounts} {kept} {result}
    {date_of_loss} {investigator}}. {} when there is none or it can't be read."""
    f = templates_dir() / f"{kind}.json"
    try:
        t = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in t.items() if k in TEMPLATE_KEYS} if isinstance(t, dict) else {}


def template_from_file(kind: str, path: Path) -> dict:
    """Her cleaned report or template (from Clean a document) kept as the template for a report kind: the file is copied to
    HUNT_HOME/report-templates/<kind>/, and what can be read from it plainly (her headings in order, her title, the
    synopsis as she wrote it) goes in <kind>.found.json. Her title is used at once; the headings and the synopsis wording
    are kept for the owner to match exactly until a model-read of the layout is reliable.
    {kind, folder, file, title, headings, synopsis_sample}. ValueError on an unknown kind or an unreadable file."""
    from . import intake, sanitize
    if kind not in KINDS_OF_REPORT:
        raise ValueError(f"kind must be one of {', '.join(KINDS_OF_REPORT)}")
    data, low = path.read_bytes(), path.name.lower()
    if low.endswith(".pdf"):
        text = intake.pdf_text(data)[0]
    elif low.endswith(".docx"):
        text = "\n".join(sanitize._docx_paragraphs(data))
    else:
        text = data.decode("utf-8", "replace")
    folder = templates_dir() / kind
    folder.mkdir(parents=True, exist_ok=True)
    (folder / path.name).write_bytes(data)
    lines = [l.strip() for l in text.splitlines()]
    heading = lambda l: 3 <= len(l) <= 70 and not l.endswith((".", ",")) and (
        (l.upper() == l and sum(ch.isalpha() for ch in l) >= 3) or (l.endswith(":") and len(l.split()) <= 6))
    headings = list(dict.fromkeys(l.rstrip(":") for l in lines if heading(l)))
    syn, on = [], False
    for l in lines:
        if heading(l):
            if on:
                break
            on = bool(re.search(r"(?i)synopsis|summary", l))
        elif on and l:
            syn.append(l)
    found = {"kind": kind, "folder": str(folder), "file": path.name, "title": headings[0].title() if headings else None,
             "headings": headings, "synopsis_sample": " ".join(syn)[:3000] or None}
    earlier = [f for f in template_found(kind).get("files", []) if f.get("file") != path.name]  # several files: each kept
    (templates_dir() / f"{kind}.found.json").write_text(json.dumps({**found, "files": earlier + [found]}, indent=1,
                                                                   ensure_ascii=False), encoding="utf-8")
    if found["title"] and not template(kind).get("title"):
        save_template(kind, {**template(kind), "title": found["title"]})
    return found


def template_found(kind: str) -> dict:
    f = templates_dir() / f"{kind}.found.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    except ValueError:
        return {}


def save_template(kind: str, t: dict) -> dict:
    """Drop in a template (see template()). ValueError on an unknown kind or field."""
    if kind not in KINDS_OF_REPORT:
        raise ValueError(f"kind must be one of {', '.join(KINDS_OF_REPORT)}")
    if not isinstance(t, dict) or set(t) - TEMPLATE_KEYS or not isinstance(t.get("sections", {}), dict) \
            or set(t.get("sections", {})) - {k for k, _ in SECTIONS}:
        raise ValueError(f"a template has {', '.join(sorted(TEMPLATE_KEYS))}; sections use these ids: "
                         + ", ".join(k for k, _ in SECTIONS))
    templates_dir().mkdir(parents=True, exist_ok=True)
    (templates_dir() / f"{kind}.json").write_text(json.dumps(t, indent=1, ensure_ascii=False), encoding="utf-8")
    return template(kind)


FACE_TIE = re.compile(r"(?i)(\d+) of (?:the )?(\d+) posts?(?: looked at)?(?: on this account)? shows? (?:the same face as|a similar face to|a different face from) (.+?)\.?$")


def _face_words(t: dict) -> dict:
    """A face match as the reviewer's observation, never an identification and never as a
    machine's: 'in 3 of the 5 posts looked at on this account, a face compared side
    by side with <whose> appears similar to it'.
    Reads face.py's matched/looked/whose when the tie has them, else its sentence; any other 'same face' wording is
    softened the same way."""
    text = t["text"]
    if t.get("kind") != "face" and not re.search(r"(?i)same face|similar face|different face", text):
        return t
    m = FACE_TIE.search(text)
    n, of, whose = (t.get("matched"), t.get("looked"), t.get("whose")) if t.get("matched") is not None else \
        ((int(m[1]), int(m[2]), m[3]) if m else (None, None, None))
    if n is not None and whose:
        where = "the one post looked at" if of == 1 else f"{n} of the {of} posts looked at"
        how = "appears similar to" if t.get("for") else "appears different from"
        text = f"in {where} on this account, a face compared side by side with {whose} {how} it"
    else:  # one photo ("the same face as the reference photo (0.82)"), or a wording this doesn't know
        text = re.sub(r"(?i)\b(shows?) the same face as\b", r"\1 a face that, compared side by side, appears similar to", text)
        text = re.sub(r"(?i)\bthe same face as\b|\ba similar face to\b", "a face that, compared side by side, appears similar to", text)
        text = re.sub(r"\s*\(0\.\d+\)", "", text)  # a raw score reads as a machine's, not a reviewer's
    text = re.sub(r"(?i)\byour reference photo\b", "the reference photo", text)
    text = re.sub(r"(?i)\bthe confirmed (@[\w.-]+)", r"the account \1 the investigator selected", text)  # never "confirmed" as theirs
    return t | {"text": text}


COMMENTED = re.compile(r"^(?P<who>.+?) commented on (?P<n>\d+) of (?P<owner>.+?)'s (?:\([^)]*\) )?(?P<site>\w+) posts?"
                       r"(?:; one(?:, posted (?P<day>\d{4}-\d{2}-\d{2}),)? reads '(?P<said>.*)')?$")


FILE_RELATION = re.compile(r"\b([A-Z][\w'.-]+(?: [A-Z][\w'.-]+)+) \((spouse|wife|husband|partner|mother|father|parent|son|daughter|child|"
                           r"brother|sister|sibling|cousin|aunt|uncle|niece|nephew|grand\w+|[a-z]+-in-law|relative|friend|"
                           r"ex-\w+|girlfriend|boyfriend|fianc[ée]e?)\)")


def _file_relation(text: str) -> str:
    """'Luis Mercer (spouse)' → 'Luis Mercer (named as spouse in the case file)': a relation in a tie comes from the
    people she listed, so it never reads as Hunt saying it."""
    return FILE_RELATION.sub(lambda m: f"{m[1]} (named as {m[2]} in the case file)", text)


def quote_sentence(k: dict) -> str | None:
    """An exact quote the judge session checked (hunt/evidence.py: {type post_*, url (the post), quote, on, by, date (the
    post's: Hunt keeps no comment's own time)}), described: "A comment by @x on a post dated March 3, 2026 reads 'happy
    40th' (url)." With the comment's own date (comment_date): "A comment dated March 4, 2026 by @x on a post dated March 3,
    2026 reads …"; the post's date is never given as the comment's. None without a quote, a link, or for a tie against."""
    if not k.get("quote") or not k.get("url") or (k.get("weight") or 0) <= 0:
        return None
    day = f" dated {_long(str(k['date'])[:10])}" if k.get("date") else ""
    said = f" dated {_long(str(k['comment_date'])[:10])}" if k.get("comment_date") else ""  # the comment's own date, when the platform gave one
    who = (f"A comment{said}" + (f" by @{str(k['by']).lstrip('@')}" if k.get("by") else "")) if k.get("on") == "comment" else None
    lead = f"{who} on a post{day}" if who else f"The caption of a post{day}"
    return f"{lead} reads '{str(k['quote']).strip()}' ({k['url']})."


def looks(case: Case, hits: list[dict], numbered: dict) -> list[str]:
    """What the scan saw of the person in kept pictures (the ai session's hit_extra.looks: [{kind tattoo|hair, what, t}],
    empty where a child is visible), one described line each, cited to its exhibit: "A photo posted May 10, 2026 shows
    a rose tattoo on the right calf (Exhibit 3)." Her §3: hair colour and tattoos are unknown until found."""
    if not hits or not case.rows("select 1 from sqlite_master where name = 'hit_extra'"):
        return []
    extra = {r["hit_id"]: json.loads(r["extra"] or "{}") for r in case.rows(
        f"select hit_id, extra from hit_extra where hit_id in ({', '.join('?' * len(hits))})", *[h["id"] for h in hits])}
    out = []
    for h in sorted(hits, key=lambda h: str(h.get("posted_at") or "")):
        for lk in (extra.get(h["id"]) or {}).get("looks") or h.get("looks") or []:
            what = str((lk or {}).get("what") or "").strip().rstrip(".")
            if not what or (lk.get("kind") not in ("tattoo", "hair")):
                continue
            kind = {"video": "video", "image": "photo"}.get(media_kind(h) or "", "post")
            at = f", at {int(lk['t']) // 60}:{int(lk['t']) % 60:02d}," if kind == "video" and isinstance(lk.get("t"), (int, float)) else ""
            when = f" posted {_long(h['posted_at'])}" if h.get("posted_at") else ""
            cite = f" (Exhibit {numbered[f'E-{h['id']}']})" if f"E-{h['id']}" in numbered else ""
            out.append(f"A {kind}{when}{at} shows {what}{cite}.")
    return list(dict.fromkeys(out))


def aerial_sentence(views: list[dict], numbered: dict) -> str | None:
    """Her PROFILE line for the dated aerial photographs kept of an address ({address, date, source, quote, file}):
    "Aerial photographs of 400 S Orange Ave, Orlando, FL 32801 taken January 12, 2023 (Exhibit 1) and March 3, 2025
    (Exhibit 2) were reviewed (USDA NAIP aerial photograph (public domain), via Microsoft Planetary Computer)." Describes
    when and where only; what a picture shows is hers to say."""
    by: dict = {}
    for i, a in enumerate(views):
        if a.get("address") and a.get("date"):
            by.setdefault(a["address"], []).append(f"{_long(a['date'])}" + (f" (Exhibit {numbered[f'P-{i + 1}']})" if f"P-{i + 1}" in numbered else ""))
    if not by:
        return None
    src = next((a.get("source") for a in views if a.get("source")), None)
    return " ".join(f"{'An aerial photograph' if len(ds) == 1 else 'Aerial photographs'} of {addr} taken {_and(ds)} "
                    f"{'was' if len(ds) == 1 else 'were'} reviewed" + (f" ({src})." if src else ".") for addr, ds in by.items())


MUGSHOT = (("searched", "Booking records were searched in {}."),
           ("free source", "A free booking source exists for {} (not searched)."),
           ("no free source", "No free booking source was found for {}."),
           ("state law restricts booking photos", "State law restricts booking photos in {}."),
           ("no online roster", "No online booking roster was found for {}."))


def mugshot_sentences(case: Case) -> list[str]:
    """The ids session's booking-record coverage for every county in her subject file (meta mugshot_coverage:
    {"Orange County, FL": "searched" | "free source" | "no free source" | "state law restricts booking photos" |
    "no online roster"}), as ids last stored it (it refreshes after each lock-in and records search), else worked out
    now. Only "searched" is said as searched."""
    cov = json.loads(case.meta("mugshot_coverage") or "null")
    if not isinstance(cov, dict):
        try:
            from . import recordsmap
            cov = recordsmap.mugshot_coverage(case)
        except Exception:  # noqa: BLE001  the ids session's code not here: nothing to say
            cov = {}
    return [said.format(_and(sorted(k for k, v in cov.items() if v == status))) for status, said in MUGSHOT
            if any(v == status for v in cov.values())]


def observation_sentence(k: dict) -> str | None:
    """Steer's observation clue ({type observation, weight, url, quote}: "Posts show a black sport motorcycle (3 posts,
    2025–2026)") as one linked line, its own words."""
    said = str(k.get("quote") or k.get("say") or "").strip().rstrip(".")
    if not said or not k.get("url") or (k.get("weight") or 1) <= 0:
        return None
    said = _dates_long(_file_relation(said))
    day = f" ({_long(str(k['date'])[:10])})" if k.get("date") and not re.search(r"\b\d{4}\b", said) else ""
    return f"{said[:1].upper() + said[1:]}{day} ({k['url']})."


def profile_lines(case: Case, people: list[dict], snap: dict, findings: list[dict], numbered: dict, acc, d: dict,
                  sf: dict | None = None) -> dict:
    """The profile report's sections, each a list of described
    lines, every one with its link (or "(case file)" for what her documents say): who, accounts, work, school,
    vehicles, observations. Family, places, quotes, looks and aerials come from their own rep keys."""
    from . import intake
    sf = sf or intake.subject_file(case)
    who = []
    if sf.get("aliases"):
        who.append(f"Names on record for the subject: {_and(sf['aliases'])} (case file).")
    if d.get("subject_dob"):
        born = date.fromisoformat(str(d["subject_dob"])[:10])
        today = date.today()
        age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
        who.append(f"The case file gives a date of birth of {_long(str(born))}; that is age {age} on {_long(str(today))} (case file).")
    who += [public_sentence(r) + (f" ({r['url']})" if r.get("url") else "") for r in public_ids(case)]
    accounts = []
    for c in people:
        pro, _ = _ties(c)
        ex = f" (Exhibit {numbered[acc(c)]})" if acc(c) in numbered else ""
        hd = _handle(c)
        head = (f"One possible {c['site']} account registered to {hd} ({c['url']}){ex}" if "@" in hd and not hd.startswith("@")
                else f"One possible {c['site']} account, @{hd.lstrip('@')} ({c['url']}){ex}")
        accounts.append({"head": head, "summary": f": {'; '.join(t['text'].rstrip('.') for t in pro[:3])}." if pro else ".",
                         "why": clue_sentences(c)[:6]})
    work, school = [], []
    for e_ in sf.get("employers") or []:
        if e_.get("name"):
            when = " to ".join(filter(None, (e_.get("from"), e_.get("to"))))
            work.append(f"The case file lists the employer {e_['name']}" + (f", {e_['city']}" if e_.get("city") else "") + (f" ({when})" if when else "") + " (case file).")
    for c in people:
        for k in (c.get("attrs") or {}).get("clues") or []:
            if isinstance(k, dict) and k.get("type") in ("record_employer", "post_employer", "learned_employer") and (k.get("weight") or 0) > 0:
                work += [l for l in clue_sentences({**c, "attrs": {"clues": [k]}})]
                if k.get("type") == "post_employer" and (q := quote_sentence(k)):
                    work.append(q)
    area = snap.get("area") or {}
    school += [f"{_piece(p)} ({p['url']})." for p in area.get("pieces") or [] if "school" in str(p.get("said") or "") and p.get("url")]
    from .search import own_story  # what their own videos say (extract.life_story): possible, describe-only
    story = own_story(case, [{**c, "decision": "him"} for c in people])
    work += story["work"]
    school += story["school"]
    vehicles = []
    for v in sf.get("vehicles") or []:
        car = " ".join(str(v[k]) for k in ("year", "colour", "make", "model") if v.get(k))
        if car:
            vehicles.append(f"The case file lists a {car}" + (f" registered in {v['plate_state']}" if v.get("plate_state") else "") + " (case file).")
    vehicles += story["vehicles"]
    makes = {str(v.get("make") or "").lower() for v in sf.get("vehicles") or [] if v.get("make")}
    vehicles += [f"{f['sentence']} (Exhibit {f['exhibit']})" for f in findings
                 if f.get("exhibit") and makes and any(m in f["sentence"].lower() for m in makes)]
    observations = []
    for c in people:
        for k in (c.get("attrs") or {}).get("clues") or []:
            if isinstance(k, dict) and k.get("type") == "observation" and (line := observation_sentence(k)):
                observations.append(line)
    dedupe = lambda xs: list(dict.fromkeys(xs))  # noqa: E731
    elsewhere = set(work) | set(observations)  # said once: under work or observations, not again under the account
    for a in accounts:
        a["why"] = [w for w in a["why"] if w not in elsewhere]
    return {"who": dedupe(who), "accounts": accounts, "work": dedupe(work), "school": dedupe(school),
            "vehicles": dedupe(vehicles), "observations": dedupe(observations)}


def quotes_of(people: list[dict]) -> list[str]:
    """The judge's checked quotes on the accounts she chose, oldest post first, each once."""
    ks = [k for c in people if c.get("decision") == "him" for k in (c.get("attrs") or {}).get("clues") or []
          if isinstance(k, dict) and str(k.get("type") or "").startswith("post_")]
    return list(dict.fromkeys(q for k in sorted(ks, key=lambda k: str(k.get("date") or "")) if (q := quote_sentence(k))))


NUMBER = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def _at(url_or_handle: str) -> str:
    v = str(url_or_handle or "").rstrip("/")
    return "@" + (v.rsplit("/", 1)[-1] if "/" in v else v).lstrip("@")


def _shared(people: list) -> str:
    """The people two accounts share, by handle with each one's link; one she named as family says so, one Hunt only
    guessed is 'a possible …'."""
    out = []
    for p in people or []:
        p = p if isinstance(p, dict) else {"handle": str(p)}
        who = _at(p.get("handle") or p.get("url") or "")
        rel = (p.get("relation") or "").strip()
        if rel and p.get("decided") in ("her", "him", True):
            who += f", named by the investigator as the subject's {rel}"
        elif rel:
            who += f", a possible {rel}"
        out.append(who + (f" ({p['url']})" if p.get("url") else ""))
    return _and(out)


def second_sentence(k: dict, c: dict) -> str | None:
    """Rank's possible second account (a clue on the alt's finding: {type second_account, url: the chosen account it was
    found in, quote: "Possible second account: in the lists of …; it shows the name 'D. Vell'; it is private"}),
    described with its link. Never 'burner'."""
    said = re.sub(r"(?i)^possible second account:\s*", "", str(k.get("quote") or "").strip()).rstrip(".")
    said = re.sub(r"(?i)\b(?:it|the account) is private\b", "no visible content is available on it, which may be due to privacy settings", said)
    if not said or not k.get("url"):
        return None
    return f"A second possible account, {_at(c.get('url') or '')}: {_dates_long(_file_relation(said))} ({k['url']})."


def overlap_sentence(o: dict, c: dict) -> str | None:
    """Rank's follower overlap (the build's candidate["overlap"]: {of, via chosen|family, mutual, count, shared:
    [{handle, url}], person?, relation?}), described: "The possible account @x and one possible account, @y, are both
    followed by three accounts, including @a (link) and @b (link)." Each shared person by handle with their link."""
    n = int(o.get("count") or len(o.get("shared") or []))
    if not o.get("of") or not n:
        return None
    alt, of, many = _at(c.get("url") or ""), _at(o["of"]), NUMBER.get(n, str(n))
    incl = f", including {_shared(o.get('shared'))}" if o.get("shared") else ""
    if o.get("via") == "family" and o.get("person"):
        rel = f" ({o['relation']})" if o.get("relation") else ""
        line = (f"The possible account {alt} and an account of {o['person']}{rel}, {of}, are both followed by {many} "
                f"account{'s' * (n != 1)}{incl}.")
    else:
        line = (f"The possible account {alt} and one possible account, {of}, are both followed by {many} "
                f"account{'s' * (n != 1)}{incl}.")
    return line + (" The two accounts follow each other." if o.get("mutual") else "")


def clue_sentences(c: dict) -> list[str]:
    """The clues behind an account's ties (attrs 'clues': {type, weight, url, quote}, rank's and the ids session's),
    one described sentence each with the exact link and any date written out with its year: the same photograph,
    a face comparison on a post, a licence record's street, employer or town, a comment on a relative's post, a
    friends list. Clues against it and clues without a link are left out; nothing says whose account it is."""
    out, seen = [], set()
    for k in (c.get("attrs") or {}).get("clues") or []:
        if not isinstance(k, dict) or not k.get("url") or (k.get("weight") or 0) <= 0:
            continue
        kind, url, quote = k.get("type") or k.get("kind"), k["url"], str(k.get("quote") or k.get("text") or "").strip().rstrip(".")
        when = _long(k["date"][:10]) if k.get("date") else None
        if kind == "second_account":  # rank's possible second account
            if not (line := second_sentence(k, c)):
                continue
        elif str(kind).startswith("post_"):  # the judge's exact quotes (hunt/evidence.py): on her chosen accounts they're identifiers
            if c.get("decision") == "him" or not (line := quote_sentence(k)):
                continue
        elif kind == "photo":
            other = (m[1].rstrip(",") if (m := re.search(r"(?i)same (?:profile )?photo(?:graph)? as (\S+)", quote)) else url)
            where = "as the profile picture of" if re.search(r"(?i)profile (?:photo|picture)", quote) else "on"
            line = f"The same photograph appears {where} {other}" + (f" ({url})" if url != other else "") + f" and on this profile ({c['url']})."
        elif kind == "face":
            line = (f"A face in a post" + (f" dated {when}" if when else "") + f" ({url}) was compared with the reference "
                    "photographs; the faces appear similar.")
        elif kind and str(kind).startswith("record_"):
            line = f"{_dates_long(quote)} ({url})."
        elif m := COMMENTED.match(quote):
            more = int(m["n"]) - 1
            line = (f"An account named {m['who']} commented" + (f" '{m['said']}'" if m["said"] else "") + f" on a post by {m['owner']}"
                    + (f" dated {_long(m['day'])}" if m["day"] else "") + f" ({url})"
                    + (f", and on {more} more of {m['owner']}'s posts" if more > 0 else "") + ".")
        elif k.get("kind") or re.match(r"(?:Its|It is|Friends|An? |The )", quote):  # a tie already written as a sentence
            line = f"{_dates_long(quote)} ({url})."
        elif kind == "observation":  # steer's: the same line the profile's OBSERVATIONS section prints
            if not (line := observation_sentence(k)):
                continue
        elif str(kind).startswith("learned_") and k.get("say"):  # what a chosen account taught, said by the judge session
            line = f"{_dates_long(str(k['say']).strip().rstrip('.'))} ({url})."
        elif kind == "circle":  # a post's own words naming or tagging the account
            line = f"A post ({url})" + (f" dated {when}" if when else "") + f" reads '{quote[:200]}'."
        else:  # every other marker as before, now with its link
            line = f"{CLUE_WORDS.get(str(kind).lower(), 'a marker')}: '{_dates_long(quote)}' ({url})."
        line = _file_relation(line)
        if quote and line not in seen:
            seen.add(line)
            out.append(line[:1].upper() + line[1:])
    for o in (c.get("overlap") if isinstance(c.get("overlap"), list) else [c.get("overlap")]):  # rank's follower overlap
        if isinstance(o, dict) and (line := overlap_sentence(o, c)) and line not in seen:
            seen.add(line)
            out.append(line)
    return [unprivate(x) for x in out]


def _dates_long(text: str) -> str:
    """2025-01-01 → January 1, 2025 inside a sentence (her rule: every date written out with its year)."""
    return re.sub(r"\b(\d{4}-\d{2}-\d{2})(?:T[\d:.+Z-]+)?\b", lambda m: _long(m[1]), text)


def _face_said(text: str) -> str:
    """Search's "The face matches: '…'" says what was compared: a bare quote ('a face') reads as nothing quoted."""
    if p := re.match(r"(?i)^the same picture as the (?:file|subject)'s:?\s*'(.*)'\.?$", text.strip()):  # match.py's photo tie
        if o := re.search(r"(?i)same (profile )?photo(?:graph)? as (\S+?)[,;.]?(?:\s|$)", p[1]):
            return f"The same photograph appears {'as the profile picture of' if o[1] else 'on'} {o[2]} and on this account"
        return re.sub(r"(?i),?\s*found by [^,;']*", "", text)  # how it was found is the method's, not the sentence's
    m = re.match(r"(?i)^the face matches:?\s*['\u2018\u201c]?(.*?)['\u2019\u201d]?\.?$", text.strip())
    if not m:
        return text
    said = m[1].strip()
    if len(said.split()) <= 3:
        return "The profile picture was compared with the reference photographs; the faces appear similar"
    return f"The profile picture was compared with the reference photographs; the faces appear similar: '{said}'"


def _ties(c: dict) -> tuple[list[dict], list[dict]]:
    """(ties for, ties against) from search's c["ties"] [{kind, for, strong, text, to, url}], strongest first, each said
    once; name-only noise ('as every namesake does') left out of 'for'."""
    ts = [{**t, "text": unprivate(_face_said(_file_relation(_dates_long(t["text"]))))} for t in (_face_words(t) for t in c.get("ties") or [] if isinstance(t, dict) and t.get("text"))]
    seen, pro, con = set(), [], []
    for t in sorted(ts, key=lambda t: not t.get("strong")):
        if t["text"] in seen:
            continue
        seen.add(t["text"])
        if t.get("for") and "every namesake" not in t["text"]:
            pro.append(t)
        elif not t.get("for"):
            con.append(t)
    return pro, con


def _run(r: dict) -> str:
    """A source run's citation: its case-log row (in the bundle's audit-log.csv), or the run itself for older cases."""
    return f"M-a{r['audit']}" if r.get("audit") else f"M-{r['rowid']}"


def _record(c: dict) -> str | None:
    """The public-record source behind a candidate, or None for an account."""
    return next((src for src in c["found_by"] if src in RECORDS), None)


def _screened(c: dict) -> bool:
    """Left out of a screening report: political or health records, and court cases about either."""
    src = _record(c)
    if src in SCREENED:
        return True
    text = " ".join(str(c["attrs"].get(k) or "") for k in ("case", "case_type", "nature_of_suit", "cause"))
    return bool(src) and src.startswith("court") and bool(SENSITIVE_CASE.search(text) or PROTECTED.search(text))  # courtlistener, courts, courts_*


def audience(h: dict, by_post: dict) -> str | None:
    """Who the platform showed the item to, when it showed it: the hit's own, else its post's (the capture's)."""
    return h.get("audience") or ((by_post.get(h.get("post_id")) or {}).get("extra") or {}).get("audience")


def _summary(c: dict, injury: str | None = None, screening: bool = False) -> str:
    """What a public record says, in one line, from the fields its source sets; with the injury date, the
    competition results after it. Screening gives a court record's court and docket only: its caption names others."""
    a, src = c["attrs"], _record(c)
    if screening and src and src.startswith("court"):
        return ", ".join(str(b) for b in (a.get("court"), f"docket {a['docket_number']}" if a.get("docket_number") else None) if b) \
            or c["site"]
    bits = []
    if src == "fec":
        bits = [f"{a.get('contributions')} itemized contributions" + (f" totalling ${a['total_usd']:,.0f}" if a.get("total_usd") else ""),
                f"{a['first_date']} to {a['last_date']}" if a.get("first_date") else None,
                f"listing {a['location']}" if a.get("location") else None,
                f"employer {a['employer']}" if a.get("employer") else None,
                f"occupation {a['occupation']}" if a.get("occupation") else None,
                "to " + ", ".join(a["recipients"][:3]) + (" and others" if len(a["recipients"]) > 3 else "")
                if a.get("recipients") else None]
    elif src == "npi":
        bits = [f"NPI {a['npi']}" if a.get("npi") else None, a.get("credential"), a.get("specialty"),
                f"practice location {a['location']}" if a.get("location") else None,
                f"status {a['status']}" if a.get("status") else None]
    elif src == "edgar":
        bits = ([f"SEC filer CIK {a['cik']}", f"{a['filings']} filings" if a.get("filings") else None,
                 f"address of record {a['location']}" if a.get("location") else None] if a.get("cik") else
                [f"named in {a.get('filings') or 'some'} filings by {a.get('filer')}",
                 f"filer located in {a['filer_location']}" if a.get("filer_location") else None])
    elif src == "licences":
        bits = [a.get("licence"), f"licence {a['licence_number']}" if a.get("licence_number") else None, a.get("business"),
                f"status {a['status']}" if a.get("status") else None, f"issued {a['issued']}" if a.get("issued") else None,
                f"expires {a['expires']}" if a.get("expires") else None, a.get("location"),
                f"under {a['sponsor']}" if a.get("sponsor") else None]
    elif src == "businesses":
        bits = [" and ".join(a["roles"]) + " of " + a["business"] if a.get("roles") and a.get("business") else a.get("business"),
                a.get("entity_type"), f"formed {a['formed']}" if a.get("formed") else None,
                f"listing {a['location']}" if a.get("location") else None,
                f"business in {a['business_location']}" if a.get("business_location") not in (None, a.get("location")) else None]
    elif src == "fmcsa":
        bits = [" and ".join(a["roles"]) if a.get("roles") else None,
                a["carrier"] + (f" (trading as {a['dba']})" if a.get("dba") else "") if a.get("carrier") else None,
                f"USDOT {a['usdot']}" if a.get("usdot") else None, a.get("status"), a.get("operation"),
                f"{a['power_units']} power units, {a.get('drivers') or 0} drivers" if a.get("power_units") else None,
                a.get("location"), f"registration updated {a['last_update']}" if a.get("last_update") else None]
    elif src == "courtlistener":
        bits = [a.get("case"), f"{a['court']}, docket {a.get('docket_number')}" if a.get("court") else None,
                f"filed {a['filed']}" if a.get("filed") else None, f"terminated {a['terminated']}" if a.get("terminated") else None,
                f"nature of suit: {a['nature_of_suit']}" if a.get("nature_of_suit") else None]
    elif src == "courts" or (src or "").startswith("courts_"):
        bits = [a.get("case"), a.get("case_type"), f"as {' and '.join(a['roles'])}" if a.get("roles") else None, a.get("court"),
                f"docket {a['docket_number']}" if a.get("docket_number") else None, f"filed {a['filed']}" if a.get("filed") else None,
                a.get("status"), a.get("disposition"), f"employer {a['employer']}" if a.get("employer") else None, a.get("location")]
    elif src == "voter":  # V6: name, address, registration date and date of birth, as corroboration, with the extract's date
        bits = [a.get("fullname"), f"born {a['dob']}" if a.get("dob") else None, a.get("address"),
                f"registered {a['registered']}" if a.get("registered") else None, a.get("status"),
                f"{STATE_NAMES.get(a.get('state'), a.get('state') or 'Florida')} voter extract dated {a['data_date']}" if a.get("data_date") else None]
    elif src == "activity":
        n, after = a.get("meet_count") or 0, [m for m in a.get("meets", []) if injury and m.get("date", "") >= injury]
        bits = [f"1 powerlifting meet on {a['first_date']}" if n == 1 else f"{n} powerlifting meets from {a['first_date']} to {a['last_date']}",
                ", ".join(a.get("federations", [])), f"best total {a['best_total_kg']:g} kg" if a.get("best_total_kg") else None,
                f"home {a['location']}" if a.get("location") else None,
                f"{_many(len(after), 'meet')} after the date of injury: " + "; ".join(
                    f"{m['date']}, {m.get('meet') or 'a meet'}" + (f", total {m['total_kg']:g} kg" if m.get("total_kg") else "")
                    for m in after[-3:]) + (" and earlier ones" if len(after) > 3 else "") if after else None]
    return ", ".join(str(b) for b in bits if b) or c["site"]


def _version() -> str:
    from importlib.metadata import version
    return version("hunt-osint")


def _relevance(h: dict, labels: dict, screening: bool) -> str:
    what = labels.get(h.get("category"), h.get("category") or "the listed activities")
    if not screening and h.get("timing") == "after" and h.get("days_after") is not None:
        return f"posted {_many(h['days_after'], 'day')} after the date of loss"
    return ""


def _span(nos: list[int]) -> str:
    return f"{nos[0]}–{nos[-1]}" if len(nos) > 1 and nos == list(range(nos[0], nos[-1] + 1)) else ", ".join(map(str, nos))


def _log_order(cid: str) -> tuple:
    return (cid.startswith("M-a"), int(cid.split("a")[-1] if cid.startswith("M-a") else cid[2:]))


ACTIONS = {"scan": "posts read for the listed activities", "scan finished": "posts reviewed", "search": "searches started",
           "search finished": "searches finished", "capture": "profile pages captured", "recheck": "possible accounts looked at again",
           "case details": "case details entered"}  # MACHINE-free log lines


def _log_entry(cid: str, methodology: list[dict], audit: dict, tz: str) -> dict:
    """An Appendix B line. Case-log entries carry their id in the evidence bundle's audit-log.csv."""
    if cid in audit:
        a = audit[cid]
        detail = json.loads(a["detail"])
        kept = {"him": "kept as possible", "not him": "set aside"}.get(detail.get("decision"), "left open")
        what = ACTIONS.get(a["action"], a["action"]) + (f": {detail['url'] or 'the subject as a whole'} reviewed and {kept}" if a["action"] == "decision" else "")
        kind = {"decision": kept, "source run": "search"}.get(a["action"], "")
        if a["action"] == "source run":
            what = _searched(detail)
        return {"id": cid, "when": _when(a["ts"], tz), "day": _when(a["ts"], tz, False), "kind": kind, "what": what, "audit_log_id": a["rowid"]}
    r = next((r for r in methodology if _run(r) == cid), None)
    return {"id": cid, "audit_log_id": None, "when": _when(r["ts"], tz) if r else "", "day": _when(r["ts"], tz, False) if r else "",
            "kind": "search" if r else "", "what": _searched(r) if r else cid}


def _searched(r: dict) -> str:
    """One search in the log, by what was looked up (never by the tool that did it)."""
    return (f"search for the {'link' if r['seed_kind'] == 'url' else r['seed_kind']} '{r['seed']}': " + ("did not complete" if r["status"] == "failed" else
            f"{_many(r['checked'] or 0, 'place')} checked, {r['found'] or 0} possible"))


def _log_brief(log: list[dict]) -> list[tuple[str, str]]:
    """Her layout's log: one line per day, what was reviewed that day (searches and decisions counted, the rest named once)."""
    days: dict[str, list] = {}
    for x in log:
        days.setdefault(x.get("day") or x["when"], []).append(x)
    out = []
    for day, rows in days.items():
        n = Counter(x.get("kind") or "" for x in rows)
        parts = list(dict.fromkeys(x["what"] for x in rows if not x.get("kind")))
        if n["search"]:
            parts.append(_many(n["search"], "search") .replace("searchs", "searches") + " run")
        for k in ("kept as possible", "set aside", "left open"):
            if n[k]:
                parts.append(f"{_many(n[k], 'possible account or record')} reviewed and {k}".replace("account or records", "accounts or records"))
        out.append((day, "; ".join(parts) + "."))
    return out


# --- exports ------------------------------------------------------------------------------------------

CSS = """
:root{--ink:#14171c;--mute:#5e6673;--line:#dfe3e8;--soft:#f4f6f8;--accent:#1d3557;--mark:#b23a2b}
html{background:#fff;color-scheme:light}
body{font:10pt/1.55 "Helvetica Neue",Helvetica,Arial,sans-serif;color:var(--ink);max-width:7in;margin:0 auto;padding:0.4in 0}
h1{font-size:22pt;line-height:1.15;margin:18pt 0 4pt;letter-spacing:-0.2pt;color:var(--accent)}
h2{font-size:13pt;margin:26pt 0 8pt;padding-bottom:4pt;border-bottom:2px solid var(--accent);color:var(--accent);
   break-after:avoid;page-break-after:avoid}
h2 .n{display:inline-block;min-width:22pt;color:var(--mute);font-weight:500}
h3{font-size:10.5pt;margin:14pt 0 6pt;color:var(--ink);break-after:avoid;page-break-after:avoid}
p{margin:0 0 6pt}.mute{color:var(--mute)}a{color:inherit;text-decoration:none}
table{border-collapse:collapse;width:100%;margin:6pt 0 12pt;font-size:8.8pt}
th,td{border-bottom:1px solid var(--line);padding:5pt 6pt;text-align:left;vertical-align:top}
th{background:var(--soft);font-weight:600;color:var(--mute);font-size:7.8pt;text-transform:uppercase;letter-spacing:0.3pt}
tr{break-inside:avoid;page-break-inside:avoid}td.url{word-break:break-all;color:var(--mute)}
cite{font-style:normal;font-size:7.2pt;color:var(--mute);margin-left:3pt;white-space:nowrap}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:20pt;padding-bottom:10pt;border-bottom:1px solid var(--line)}
.top img{max-height:0.65in;max-width:2.2in}.top .firm{text-align:right;font-size:9pt;color:var(--mute)}
.top .firm strong{display:block;color:var(--ink);font-size:10.5pt}
.subject{font-size:12pt;color:var(--mute);margin:0 0 14pt}
.facts{display:grid;grid-template-columns:1fr 1fr;gap:0 28pt;margin:4pt 0 12pt}
.facts div{display:flex;justify-content:space-between;gap:10pt;border-bottom:1px solid var(--line);padding:4.5pt 0;font-size:9.2pt}
.facts span{color:var(--mute)}.facts b{font-weight:600;text-align:right}
.conf{background:var(--soft);border-left:3px solid var(--accent);padding:6pt 10pt;font-size:8.6pt;color:var(--mute);margin:0 0 6pt}
.box{border:1px solid var(--line);border-radius:6pt;padding:10pt 14pt;margin:8pt 0 10pt}
.result{font-size:11pt;font-weight:600;margin:4pt 0 8pt}
.chips{display:flex;flex-wrap:wrap;gap:5pt;margin:4pt 0 8pt}.chips span{background:var(--soft);border-radius:10pt;padding:2pt 8pt;font-size:8.6pt}
ol.obs{margin:4pt 0 2pt;padding-left:16pt}ol.obs li{margin:0 0 4pt}
.item{display:grid;grid-template-columns:62pt 1fr;gap:10pt;padding:8pt 0;border-bottom:1px solid var(--line);
      break-inside:avoid;page-break-inside:avoid}
.ex-no{font-weight:700;color:var(--accent);font-size:9pt}.item .what{font-size:10.2pt;margin:0 0 3pt}
.meta{font-size:8.4pt;color:var(--mute)}.meta b{color:var(--ink);font-weight:600}
.t-loss td{background:#fbeeec;font-weight:600}tr.none td{color:var(--mute);padding:3pt 6pt}
.prof{padding:6pt 0;border-top:1px solid var(--line);break-inside:avoid;page-break-inside:avoid}.prof p{margin:0 0 2pt}
ul.ties{margin:4pt 0 0;padding-left:14pt;font-size:9.4pt}li.against{color:var(--mark)}
.note{margin:4pt 0 0;padding-left:8pt;border-left:2px solid var(--line);font-size:9pt}.t-deleted td{color:var(--mark)}
.warn{background:#fdecec;border:1px solid var(--mark);padding:6pt 8pt;margin:8pt 0}
ul{margin:0 0 6pt;padding-left:16pt}li{margin:0 0 3pt}
.sig{margin-top:34pt;display:grid;grid-template-columns:1.4fr 1fr;gap:28pt}.sig div{border-top:1px solid var(--ink);padding-top:4pt;font-size:9pt}
.exh{break-before:page;page-break-before:always}
.exh h3{font-size:13pt;color:var(--accent);margin:0 0 2pt}.exh .img{text-align:center;margin:10pt 0}
.exh img{max-width:100%;max-height:4.4in;border:1px solid var(--line)}
.exh table{font-size:8.4pt}.exh td{padding:3.5pt 6pt}
.exh table td:first-child{width:26%;color:var(--mute)}
.appendix{break-before:page;page-break-before:always}
@media print{body{max-width:none;padding:0}}
"""


def _css_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _running(header: dict) -> str:
    """Running header and footer for printing the HTML from a browser (CSS paged media)."""
    top_left, top_right = header["firm"] or header["title"], f"File {header['file_number']}"
    return ("@page{size:Letter;margin:0.9in 0.85in;"
            f"@top-left{{content:{_css_string(top_left)};font-size:8pt;color:#5e6673}}"
            f"@top-right{{content:{_css_string(top_right)};font-size:8pt;color:#5e6673}}"
            f"@bottom-left{{content:{_css_string(header['confidentiality'])};font-size:7.5pt;color:#5e6673}}"
            "@bottom-right{content:\"Page \" counter(page) \" of \" counter(pages);font-size:8pt;color:#5e6673}}")


def _cite_label(cid: str, rep: dict) -> str:
    if ex := next((e["no"] for e in rep["exhibits"] if e["id"] == cid), None):
        return f"Ex. {ex}"
    if row := next((p["row"] for p in rep["presence"] if p["id"] == cid), None):
        return f"Acct. {row}"
    if row := next((r["row"] for r in rep.get("records", []) if r["id"] == cid), None):
        return f"Rec. {row}"
    if row := next((i + 1 for i, entry in enumerate(rep["log"]) if entry["id"] == cid), None):
        return f"Log {row}"
    if cid.startswith("N-"):  # the investigator's note, in the evidence bundle's notes.csv
        return f"Note {cid[2:]}"
    return cid


KINDS = {"alias": "other name", "vehicle": "vehicle", "dob": "date of birth", "username": "username", "email": "email", "phone": "phone", "name": "name",
         "employer": "employer", "place": "place", "address": "address"}
VIDEO = {".mp4", ".mov", ".webm", ".m4v", ".mkv", ".avi"}


def _embed(case: Case, file: str | None, alt: str, blur: bool = False, children: list | None = None) -> str:
    """An evidence image as an <img> with a data URI, or '' if it isn't a small enough image; a video becomes a
    contact sheet of four stills. With pixelate_children on: `children` boxes ([x, y, w, h] as fractions, from the
    footage scan) are pixelated; with no boxes but `blur` set, the whole picture is blurred. Originals never change."""
    path = _evidence_path(case, file)
    if path and path.suffix.lower() in VIDEO and path.is_file():
        data, mime = _contact_sheet(path), "image/jpeg"
        if not data:
            return ""
    else:
        if path and path.suffix == ".img":
            mime = f"image/{bundle._image_ext(path).replace('jpg', 'jpeg')}"
        else:
            mime = mimetypes.guess_type(path.name)[0] if path else None
        if not (path and path.is_file() and (mime or "").startswith("image/") and path.stat().st_size <= MAX_EMBED):
            return ""
        data = path.read_bytes()
    if blur or children:
        data, mime = _hide_children(data, children, blur) or (data, mime)
    data, mime = _smaller(data, mime)
    return f'<img alt="{html.escape(alt)}" src="data:{mime};base64,{base64.b64encode(data).decode()}">'


EMBED_SIDE = 1400  # px: a page's picture is at most ~6.5 in wide; the full-size original is in the download


def _smaller(data: bytes, mime: str) -> tuple[bytes, str]:
    """A picture for the PDF page: no larger than EMBED_SIDE, as JPEG, so a 300-post report stays a reasonable file."""
    if len(data) < 150_000:
        return data, mime
    from PIL import Image, ImageOps
    try:
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        im.thumbnail((EMBED_SIDE, EMBED_SIDE))
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=80)
    except OSError:
        return data, mime
    return (out.getvalue(), "image/jpeg") if out.tell() < len(data) else (data, mime)


def _hide_children(data: bytes, boxes: list | None, blur: bool) -> tuple[bytes, str] | None:
    from PIL import Image, ImageFilter
    try:
        img = Image.open(io.BytesIO(data)).convert("RGB")
    except OSError:
        return None  # one Pillow can't read goes in as it is
    if boxes:
        img = pixelate(img, boxes)
    elif blur:
        img = img.filter(ImageFilter.GaussianBlur(max(img.size) / 25))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=82)
    return out.getvalue(), "image/jpeg"


def pixelate(img, boxes: list):
    """The picture (a Pillow image) with each [x, y, w, h] box (fractions of it) pixelated, a little past the face."""
    from PIL import Image
    if boxes:
        W, H = img.size
        for b in boxes:
            try:
                x, y, w, h = (float(v) for v in b[:4])
            except (TypeError, ValueError):
                continue
            pad = 0.15  # a little past the face box, so a chin or hairline doesn't show
            l, t = int(max(0, (x - w * pad) * W)), int(max(0, (y - h * pad) * H))
            r, btm = int(min(W, (x + w * (1 + pad)) * W)), int(min(H, (y + h * (1 + pad)) * H))
            if r - l < 2 or btm - t < 2:
                continue
            face = img.crop((l, t, r, btm))
            cells = max(1, (r - l) // 12)
            img.paste(face.resize((cells, max(1, cells * (btm - t) // (r - l))), Image.BILINEAR)
                      .resize(face.size, Image.NEAREST), (l, t))
    return img


def _contact_sheet(path: Path) -> bytes | None:
    """Four stills from a video, two by two, as a JPEG (imageio-ffmpeg's bundled ffmpeg; None without it)."""
    import subprocess
    import tempfile
    from PIL import Image
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        try:
            probe = subprocess.run([exe, "-i", str(path)], capture_output=True, text=True, timeout=30).stderr
            m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", probe)
            dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 4.0
            stills = []
            for i in range(4):
                out = Path(tmp) / f"{i}.jpg"
                subprocess.run([exe, "-v", "error", "-ss", f"{dur * (i + 0.5) / 4:.2f}", "-i", str(path), "-frames:v", "1",
                                "-vf", "scale=640:-2", "-y", str(out)], capture_output=True, timeout=60)
                if out.is_file():
                    stills.append(Image.open(out).convert("RGB"))
        except (OSError, subprocess.SubprocessError):
            return None
        if not stills:
            return None
        w, h = stills[0].size
        sheet = Image.new("RGB", (w * 2 + 6, h * 2 + 6), "white")
        for i, im in enumerate(stills):
            sheet.paste(im.resize((w, h)), ((i % 2) * (w + 6), (i // 2) * (h + 6)))
        buf = io.BytesIO()
        sheet.save(buf, "JPEG", quality=82)
        return buf.getvalue()


def _evidence_path(case: Case, file: str | None) -> Path | None:
    name = Path(file or "").name
    return case.dir / "evidence" / name if EVIDENCE_NAME.match(name) else None


def to_html(case: Case, rep: dict, pdf: bool = False, layout: str | None = None) -> str:
    """The report as HTML: her own layout (investigator, the default) or Hunt's longer one (detailed), as the Report
    details setting or `layout` says."""
    chosen = layout or rep["header"].get("layout") or DEFAULT_LAYOUT
    if chosen == "detailed":
        return _to_html_detailed(case, rep, pdf)
    if chosen == "profile":
        return _to_html_profile(case, rep, pdf)
    return _to_html_investigator(case, rep, pdf)


def _to_html_profile(case: Case, rep: dict, pdf: bool = False) -> str:
    """The profile report: who
    the person is, every possible account with its linked reasons, family, hometown and current area, work and school,
    vehicles, the investigator's observations, checked quotes and aerials, in her house style. Every line describes and
    carries its link; nothing says an account is theirs. When the case went on to Fetch (kept posts), her investigator
    report follows it in the same document."""
    e, h, tz = html.escape, rep["header"], rep["header"]["timezone"]
    pr = rep.get("profile") or {}
    out = [f"<!doctype html><html lang=en><meta charset=utf-8><title>Profile report: {e(h['file_number'])}</title>",
           f"<style>{HER_CSS}{'' if pdf else HER_SCREEN}</style><body class=her>"]
    out.append("<h1>PROFILE REPORT</h1>")
    out.append(f"<table class=grid><tr><td colspan=4 class=bar>{e(h['firm'] or '')}</td></tr>"
               f"<tr><td class=k>Subject:</td><td>{e(h['subject'] or '')}</td><td class=k>File #:</td><td>{e(str(h.get('file_number') or ''))}</td></tr>"
               f"<tr><td class=k>Report Date:</td><td colspan=3>{e(h.get('report_date') or '')}</td></tr></table>")
    para = lambda xs: "".join(f"<p>{e(x)}</p>" for x in xs if x)  # noqa: E731
    sec = lambda title, body: body and out.append(f"<div class='box'><div class=bar>{e(title)}</div><div class=in>{body}</div></div>")  # noqa: E731
    sec("WHO THE PERSON IS", para(pr.get("who") or []))
    by_id = {x["id"]: x for x in rep["exhibits"]}
    sec("POSSIBLE ACCOUNTS", "".join(f"<p><b>{e(a['head'])}</b>{e(a.get('summary') or '.')}</p>" + para(a["why"]) for a in pr.get("accounts") or []))
    sec("FAMILY AND PARTNER", para(rep.get("kin") or []) + "".join(
        f"<p>{e(r_['name'])}, {e(_possibly(r_['label']))}" + (" (possible minor)" if r_.get("minor") else "")
        + f". {e(r_['how'].rstrip('.'))}" + (f" ({e(r_['url'])})" if r_.get("url") else "") + ".</p>"
        for r_ in rep.get("relatives") or [] if not any(t_.startswith(r_["name"] + ",") for t_ in rep.get("kin") or [])))
    sec("PLACES", para([rep.get("hometown_line"), rep.get("area_line")]))
    sec("WORK AND SCHOOL", para((pr.get("work") or []) + (pr.get("school") or [])))
    sec("VEHICLES SEEN", para(pr.get("vehicles") or []))
    sec("OBSERVATIONS", para(pr.get("observations") or []))
    sec("QUOTES FROM POSTS AND COMMENTS", para((rep.get("quotes") or []) + (rep.get("looks") or [])))
    sec("PEOPLE SEEN ON THE POSSIBLE ACCOUNTS' POSTS", para(rep.get("seen") or []))
    sec("AERIAL PHOTOGRAPHS", para([rep.get("aerial_line")]))
    fetched = any(f.get("exhibit") for f in rep.get("findings") or [])
    if not fetched:  # the pictures once, in exhibit order (with Fetch, her investigator report that follows shows them)
        sec("EXHIBITS", "".join(_her_exhibit(case, x, tz) for x in sorted(rep["exhibits"], key=lambda x: x["no"]) if x.get("file")))
    disc = [h["disclaimer"]] if h.get("disclaimer") else [s_["text"] for s_ in rep["sentences"] if s_["section"] == "disclaimers"]
    out.append("".join(f"<p class=disc>{e(t)}</p>" for t in disc))
    if fetched:  # Fetch ran: her investigator report follows
        rest = _to_html_investigator(case, rep, pdf)
        out.append("<div style='break-before:page'></div>" + rest.split("<body class=her>", 1)[1])
    else:
        out.append("</body></html>")
    return "".join(out)


def _to_html_detailed(case: Case, rep: dict, pdf: bool = False) -> str:
    """A standalone, printable HTML report: everything escaped, images inlined as data URIs. With pdf=True the
    running header and footer are left to to_pdf() (Chromium's own), so they don't print twice."""
    e, h, tz = html.escape, rep["header"], rep["header"]["timezone"]
    cites = lambda ids: f"<cite>[{e('; '.join(_cite_label(c, rep) for c in ids))}]</cite>" if ids else ""
    lines = lambda sid: [s for s in rep["sentences"] if s["section"] == sid]
    para = lambda ss: "".join(f"<p>{e(s_['text'])}{cites(s_['cites'])}</p>" for s_ in ss)
    logo = ""
    if h["logo"] and (path := logo_path()):
        logo = f'<img alt="" src="data:image/{"png" if path.suffix == ".png" else "jpeg"};base64,' \
               f'{base64.b64encode(path.read_bytes()).decode()}">'
    out = [f"<!doctype html><html lang=en><meta charset=utf-8><title>{e(h['title'])}: {e(h['file_number'])}</title>",
           f"<style>{CSS}{'' if pdf else _running(h)}</style><body>",
           f"<div class=top><div>{logo}</div>"
           f"<div class=firm><strong>{e(h['firm'] or '')}</strong>{e(h['contact'] or '')}</div></div>",
           f"<h1>{e(h['title'])}</h1><p class=subject>{e(h['subject'] or '')}"
           "</p>"]
    day = lambda v: _long(v) if v else None
    facts = [("Client", h["client"]), ("Claimant", h["subject"]), ("Adjuster", h["adjuster"]),
             ("Date of birth", day(h["subject_dob"])), ("Claim number", h["reference"]), ("Date of loss", day(h["injury_date"])),
             ("Our file", h["file_number"]), ("Assignment date", day(h["assignment_date"])), ("Investigator", h["investigator"]),
             ("Report date", day(h["report_date"])), ("Licence", h["licence"]), ("Firm", h["firm"])]
    out.append("<div class=facts>" + "".join(f"<div><span>{e(k)}</span><b>{e(v or '—')}</b></div>" for k, v in facts) + "</div>")
    out.append(f"<p class=conf>{'Screening version: protected characteristics and profile screenshots removed. ' if rep['screening'] else ''}"
               f"{e(h['confidentiality'])}</p>")
    if rep["checks"]["tampered"]:
        out.append(f"<p class=warn>Changed since saved (its hash no longer matches): {e(', '.join(rep['checks']['tampered']))}</p>")
    n = 0

    def section(sid: str, body: str):
        nonlocal n
        if body:
            n += 1
            title = next((x["title"] for x in rep.get("sections", []) if x["id"] == sid), dict(SECTIONS)[sid])
            out.append(f"<h2><span class=n>{n}</span>{e(title)}</h2>{body}")

    # 1 Synopsis
    syn = [f"<div class=box><p class=result>{e(rep['result'])}</p>"]
    for pr in rep.get("profiles", []):  # her synopsis: site, one possible account, address, last updated, posts in date order
        syn.append(f"<div class=prof><p><b>{e(pr['platform'])}</b>: one possible {'profile' if pr['platform'] == 'Facebook' else 'account'}"
                   f", {e(pr['url'])}.{' ' + NO_VISIBLE if pr['private'] else ''}</p>"
                   f"<p class=meta>{'Last updated ' + e(pr['last_updated']) + '.' if pr['last_updated'] else 'When it was last updated could not be seen.'}</p>"
                   + ("<ol class=obs>" + "".join(f"<li>{e(x['text'])} <cite>[Exhibit {x['exhibit']}]</cite></li>" for x in pr["posts"])
                      + "</ol>" if pr["posts"] else "<p class=meta>No posts worth noting.</p>") + "</div>")
    syn.append("</div>")
    section("summary", "".join(syn) + para(lines("summary")))
    section("scope", para(lines("scope")))
    # Identifiers: supplied vs developed
    ids = rep["identifiers"]
    body = para(lines("identifiers")) + "".join(f"<p>{e(q_)}</p>" for q_ in (rep.get("quotes") or []) + (rep.get("looks") or []))
    if ids["supplied"] or ids["developed"]:
        body += ("<table><tr><th>Identifier</th><th>Value</th><th>Origin</th></tr>" + "".join(
            f"<tr><td>{e(KINDS.get(x['kind'], x['kind']))}</td><td>{e(x['value'])}</td><td>supplied by the client</td></tr>" for x in ids["supplied"])
            + "".join(f"<tr><td>{e(KINDS.get(x['kind'], x['kind']))}</td><td>{e(x['value'])}</td><td class=url>developed"
                      f"{': ' + e(x['from']) if x.get('from') else ''}</td></tr>" for x in ids["developed"]) + "</table>")
    section("identifiers", body)
    # Online presence
    body = para(lines("presence"))
    rows_ = rep["presence"] + [{"row": len(rep["presence"]) + i + 1, "id": None, "platform": m, "status": "no account found"}
                               for i, m in enumerate(rep.get("no_account", []))]
    if rows_:
        body += ("<table><tr><th>#</th><th>Platform</th><th style='width:34%'>Account</th><th>Visibility</th>"
                 "<th>Last activity</th><th>Relevant</th><th>Status</th><th>Exhibits</th></tr>" + "".join(
                     (f"<tr><td>{p['row']}</td><td>{e(p['platform'])}</td><td>{e(p['username'])}"
                      f"<div class='meta url'>{e(p['url'])}</div></td><td>{e(p['visibility'])}</td>"
                      f"<td>{e(_when(p['last_activity'], tz, False) if p['last_activity'] else 'unknown')}</td>"
                      f"<td>{e(p['relevant'])}</td><td>{e(p['status'])}</td>"
                      f"<td>{', '.join(str(x) for x in _acct_exhibits(rep, p))}</td></tr>") if p["id"] else
                     f"<tr class=none><td>{p['row']}</td><td>{e(p['platform'])}</td><td colspan=6>{e(p['status'])}</td></tr>"
                     for p in rows_) + "</table>")
    section("presence", body)
    body = para(lines("records"))
    if rep["records"]:
        body += ("<table><tr><th>#</th><th>Record</th><th>What it says</th><th>URL</th><th>Status</th></tr>" + "".join(
            f"<tr><td>{r['row']}</td><td>{e(r['site'])}</td><td>{e(r['summary'])}</td><td class=url>{e(r['url'])}</td>"
            f"<td>{e(r['status'])}</td></tr>" for r in rep["records"]) + "</table>")
    section("records", body)
    blocks = []
    for t in sorted(rep.get("ties", []), key=lambda t: not t.get("confirmed")):
        reasons = [(x["text"], x.get("strong"), x.get("to")) for x in t.get("for", [])] or [(x, False, None) for x in t.get("fallback", [])]
        if not (reasons or t.get("against")):
            continue
        exh = f"Exhibit {t['exhibit']}" if t.get("exhibit") else ""
        blocks.append(f"<div class=item><div class=ex-no>{exh}</div><div><p class=what>{e(t['platform'])} · {e(t.get('handle') or '')}"
                      f"{f' · <b>selected by the investigator {e(t["confirmed_on"] or "")}</b>' if t.get('confirmed') else ''}</p><div class='meta url'>{e(t['url'])}</div><ul class=ties>"
                      + "".join(f"<li>{'<b>' if strong else ''}{e(text)}{'</b>' if strong else ''}"
                                f"{f' <span class=mute>(compared with {e(to)})</span>' if to else ''}</li>" for text, strong, to in reasons)
                      + "".join(f"<li class=against>Against: {e(x['text'])}</li>" for x in t.get("against", []))
                      + "</ul></div></div>")
    rest = [s_ for s_ in lines("identity") if not re.match(r"The .+ account( \(Exhibit \d+\))?, \S+, (is one possible account|may be theirs|has nothing|"
                                                         r"was tied|is (?:almost certain|very likely|likely|roughly|unlikely))", s_["text"])
            and not s_["text"].startswith(("Against it:", "Markers shared by", "The investigator selected the "))]
    section("identity", ("<p>What each page shows that may tie it to them, strongest first. None of this is definitive.</p>" + "".join(blocks) if blocks else "")
            + para(rest if blocks else lines("identity")))
    section("people", para(lines("people")) + "".join(f"<p>{e(t_)}</p>" for t_ in (rep.get("kin") or []) + (rep.get("seen") or [])))  # rank's possible relatives, then who shows up on their posts
    # Findings by platform: one block per kept item
    body, group = [], None
    for f in sorted((f for f in rep["findings"] if not f["noted"] and not f.get("face")), key=lambda f: (f["platform"], f["posted_at"] or "")):
        if f["platform"] != group:
            group = f["platform"]
            body.append(f"<h3>{e(group)}</h3>")
        bits = [f"Posted <b>{e(f['posted'])}</b>"]
        if f["timing"] == "after" and f["days_after"] is not None:
            bits.append(f"<b>{_many(f['days_after'], 'day')}</b> after the date of loss")
        elif f["timing"] in ("before",):
            bits.append("before the date of loss")
        if f["who"]:
            bits.append(f"shows {e(f['who'])}")
        bits.append(f"date: {e(f['date_confidence'])}" + (f" ({e(f['date_reason'])})" if f.get("date_reason") else ""))
        if f.get("shown_to"):
            bits.append(f"shown to {e(f['shown_to'])}, not the public")
        body.append(f"<div class=item><div class=ex-no>Exhibit {f['exhibit']}</div><div><p class=what>{e(f['sentence'])}"
                    f"</p><div class=meta>{' · '.join(bits)}</div>"
                    + "".join(f"<p class=note>Investigator's note, {e(n['date'])}: \u201c{e(n['text'])}\u201d{cites([n['cite']])}</p>"
                              for n in f.get("notes", []))
                    + (f"<div class='meta url'>{e(f['url'])}</div>" if f.get("url") else "") + "</div></div>")
    gone = [s_ for s_ in lines("found") if s_.get("platform") == "Deleted since first seen"]
    if gone:
        body.append("<h3>Deleted since first seen</h3>" + para(gone))
    if not rep["findings"]:
        body.append(para([s_ for s_ in lines("found") if s_.get("platform") != "Deleted since first seen"]))
    section("found", "".join(body))
    section("mentions", para(lines("mentions")))
    section("faces", "<p>Posts kept because a face is clearly visible in them, separate from the activity above.</p>" + "".join(
        f"<div class=item><div class=ex-no>Exhibit {f['exhibit']}</div><div><p class=what>{e(f['sentence'])}</p>"
        f"<div class='meta url'>{e(f['url'] or '')}</div></div></div>" for f in rep.get("faces", [])) if rep.get("faces") else "")
    # Timeline
    if rep["timeline"]:
        section("timeline", "<table><tr><th style='width:14%'>Date</th><th>What</th></tr>" + "".join(
            f"<tr class=t-{t['kind'].replace(' ', '-')}><td>{e(t['date'])}</td><td>{e(t['what'])}{cites(t['cites'])}</td></tr>"
            for t in rep["timeline"]) + "</table>")
    section("noted", para(lines("noted")))
    if rep["surveillance"]:
        section("surveillance", "<p>Days and times the possible accounts posted repeatedly after the date of loss.</p>"
                "<table><tr><th>Day</th><th>Time</th><th>Place</th><th>Posts</th><th>Latest</th></tr>" + "".join(
                    f"<tr><td>{e(s_['day'])}</td><td>{e(s_['time'])}</td><td>{e(s_['place'])}</td><td>{s_['posts']}</td>"
                    f"<td>{e(s_['last'])}</td></tr>" for s_ in rep["surveillance"][:8]) + "</table>")
    section("conclusion", para(lines("conclusion")))
    section("couldnt_see", "<ul>" + "".join(f"<li>{e(t)}{cites(c)}</li>" for t, c in zip(rep["couldnt_see"], rep["couldnt_see_cites"]))
            + "</ul>" if rep["couldnt_see"] else "")
    section("method", para(lines("method")))
    section("disclaimers", para(lines("disclaimers")))
    c = rep["certification"]
    out.append(f"<h2><span class=n>{n + 1}</span>Certification</h2><p>{e(c['text'])}</p><div class=sig>"
               f"<div>{e(c['investigator'] or 'Investigator')}<br><span class=mute>{e(c['firm'] or '')}"
               f"{' · Licence ' + e(c['licence']) if c['licence'] else ''}</span></div>"
               f"<div>Date: {e(c['date'])}<br><span class=mute>Signature</span></div></div>")
    if rep["exhibits"]:
        out.append("<section class=appendix><h2>Appendix A: Exhibits</h2><p class=mute>One exhibit per page. File "
                   "names are the ones in the download's Exhibits folder; each SHA-256 was re-checked when this report "
                   "was produced.</p></section>")
        for x in rep["exhibits"]:
            stamp = lambda ts: f"{_when(ts, tz)}  ·  {_utc(ts)}" if _utc(ts) and len(str(ts)) > 10 else _when(ts, tz)
            facts = [("Username", x.get("username")), ("Caption", x.get("caption")),
                     ("Comments", " · ".join(x.get("comments") or []) or None),
                     ("Posted", f"{_long(x['posted_at'])} ({stamp(x['posted_at'])})" if x.get("posted_at") else None),
                     ("How the date was found", x.get("date_how")),
                     ("URL", x.get("url")), ("Account", x.get("account")),
                     ("Captured", f"{_long(x['captured'])} ({stamp(x['captured'])})" if x.get("captured") else None),
                     ("Timing", x.get("relevance")), ("File in the download", x.get("zip_name") or x["name"]),
                     ("SHA-256", x["sha256"]), ("Page source", x.get("page_source")),
                     ("Children", ("children's faces are pixelated here" if x.get("children") or x.get("hidden") else "a child may be visible, "
                                   "so the picture is blurred here") + "; the original is kept unchanged by the investigator"
                      if x.get("blurred") else None)]
            img = _embed(case, x["file"], f"Exhibit {x['no']}", x.get("blurred") and not x.get("children") and not x.get("hidden"),
                         x.get("children") if x.get("blurred") else None)
            out.append(f"<div class=exh><h3>Exhibit {x['no']}</h3><p class=mute>{e(x.get('platform') or '')} "
                       f"{e(x['kind'])}</p><p>{e(x.get('description') or '')}</p>"
                       + (f"<div class=img>{img}</div>" if img else "") + "<table>"
                       + "".join(f"<tr><td>{k}</td><td class=url>{e(str(v))}</td></tr>" for k, v in facts if v)
                       + "</table></div>")
    if rep["log"]:
        out.append("<section class=appendix><h2>Appendix B: Search log</h2><p class=mute>Case-log entries carry "
                   "their row id in the download's audit-log.csv.</p><table><tr><th>Log</th><th>When</th><th>What</th>"
                   "<th>Row</th></tr>" + "".join(
                       f"<tr><td>{i}</td><td>{e(x['when'])}</td><td>{e(x['what'])}</td><td>{x['audit_log_id'] or ''}</td></tr>"
                       for i, x in enumerate(rep["log"], 1)) + "</table></section>")
    out.append(f"<p class=mute>{rep['checks']['files_checked']} evidence files re-hashed when this report was produced.</p>"
               "</body></html>")
    return "\n".join(out)


def _acct_exhibits(rep: dict, p: dict) -> list[int]:
    """Exhibit numbers for an account row: its capture, then the kept items from it."""
    own = [p["exhibit"]] if p.get("exhibit") else []
    return own + [f["exhibit"] for f in rep["findings"] if f.get("exhibit") and p.get("url")
                  and norm_url(f.get("account") or "") == norm_url(p["url"])]


DEFAULT_LAYOUT = "investigator"  # her report's own layout; "detailed" is Hunt's longer one
# Her REPORT FINDINGS counts, by kind of site
SITE_KINDS = [("SOCIAL NETWORKING", {"facebook", "instagram", "x", "threads", "bluesky", "mastodon", "reddit", "snapchat", "vk"}),
              ("PICTURE & VIDEO SHARING", {"tiktok", "youtube", "pinterest", "flickr", "vimeo", "twitch", "vsco", "loops"}),
              ("BUSINESS CONNECTION", {"linkedin", "business", "businesses", "registries", "opencorporates", "edgar"}),
              ("SEARCH ENGINE", {"web", "google", "search"}),
              ("NEWS & LOCAL MEDIA", {"news"}),
              ("SPORTS ENTHUSIAST", {"strava", "results", "activity", "athlinks", "ultrasignup", "usapl", "crossfit", "utr"}),
              ("META SEARCH/DEEP WEB", {"record", "records"}),
              ("OTHER RESULTS", set())]
# Her records sections, in her order, and the record sources (and subject-file parts) that fill each
RECORD_SECTIONS = [("COUNTY COURT", {"courts"}, None), ("FEDERAL COURT RECORDS", {"courtlistener"}, None),
                   ("LIENS AND JUDGMENTS", {"liens", "judgments"}, None), ("NATIONAL SEX OFFENDER REGISTRY", {"sex_offender", "nsopw"}, None),
                   ("PROPERTY RECORDS", {"parcels"}, None), ("DRIVER'S LICENSE INFORMATION", {"dl"}, None),
                   ("VEHICLE REGISTRATION RECORDS", {"fmcsa"}, "vehicles"),
                   ("PROFESSIONAL LICENSING", {"licences", "boards", "discipline", "npi"}, None),
                   ("UNIFORM COMMERCIAL CODE FILINGS", {"ucc"}, None),
                   ("US CORPORATE/BUSINESS AFFILIATIONS", {"businesses", "registries", "opencorporates", "edgar"}, "businesses"),
                   ("VOTER REGISTRATION", {"voter"}, None)]
# the records map's kinds of site (hunt/recordsmap, run from the circle's Records tab) and the section each fills
def _day(s) -> str | None:
    """A record's date as YYYY-MM-DD: ISO as is, or a county site's US form (03/04/2025, maybe with a time); else None."""
    if re.match(r"\d{4}-\d\d-\d\d", str(s or "")):
        return str(s)[:10]
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})\b", str(s or "").strip())
    return f"{m[3]}-{int(m[1]):02d}-{int(m[2]):02d}" if m else None


MAP_SECTION = {"court": "COUNTY COURT", "official_records": "LIENS AND JUDGMENTS", "sex_offender": "NATIONAL SEX OFFENDER REGISTRY",
               "property": "PROPERTY RECORDS", "vehicle": "VEHICLE REGISTRATION RECORDS", "license": "PROFESSIONAL LICENSING",
               "ucc": "UNIFORM COMMERCIAL CODE FILINGS", "business": "US CORPORATE/BUSINESS AFFILIATIONS", "voter": "VOTER REGISTRATION"}


def _mention_kind(m: dict) -> str:
    """REPORT FINDINGS kind of an Internet Mining entry: its site when that names a kind (a race-results page, a post on
    Instagram), else its category (a web page, a news story, a record)."""
    by_site = _kind_of_site(re.split(r"[\s(]", m.get("where") or "")[0])
    return by_site if by_site != "OTHER RESULTS" else _kind_of_site(m.get("category") or "")


def _mention_group(m: dict) -> str:
    """Which of her results sections an Internet Mining entry goes under."""
    return {"record": "META SEARCH / DEEP WEB RESULTS", "post by others": "OTHER RESULTS"}.get(
        m.get("category"), "SEARCH ENGINE RESULTS" if m.get("category") in ("web", "news", "review", "group") else "OTHER RESULTS")


def _kind_of_site(name: str) -> str:
    key = re.sub(r"[^a-z]", "", (name or "").lower())
    return next((label for label, keys in SITE_KINDS if key in keys or any(key.startswith(k) for k in keys if len(k) > 3)),
                "OTHER RESULTS")


def _to_html_investigator(case: Case, rep: dict, pdf: bool = False) -> str:
    """Her report as she writes it : FINAL REPORT; SUBJECT INFORMATION;
    INSTRUCTIONS / OBJECTIVE; SYNOPSIS in her sentences; PROFILE with the address history; the records paragraphs (Internet
    Mining only, where Hunt has them); REPORT FINDINGS counts; the results sections, each entry "Website:" / "URL:" then its
    pictures; her closing lines and disclaimer. Then two appendices for court: the exhibit index with hashes, and how the
    search was done. Every sentence describes; nothing says an account is theirs."""
    e, h, tz = html.escape, rep["header"], rep["header"]["timezone"]
    mining, sf = rep.get("kind") == "mining", rep.get("subject_file") or {}
    firm = h["firm"] or "The investigator"
    firm_mid = h["firm"] or "the investigator"  # mid-sentence: "During the course of the search, the investigator …"
    name = h["subject"] or "the subject"
    lines = lambda sid: [s_ for s_ in rep["sentences"] if s_["section"] == sid]
    out = [f"<!doctype html><html lang=en><meta charset=utf-8><title>{e(h['title'])}: {e(h['file_number'])}</title>",
           f"<style>{HER_CSS}{'' if pdf else HER_SCREEN}</style><body class=her>"]
    logo = ""
    if h["logo"] and (path := logo_path()):
        logo = f'<img alt="" src="data:image/{"png" if path.suffix == ".png" else "jpeg"};base64,{base64.b64encode(path.read_bytes()).decode()}">'
    out.append(f"<div class=logo>{logo}</div>")
    update = bool(rep.get("update_since"))
    out.append(f"<h1>{e(h['title'] if h['title'] not in TITLES.values() and h['title'] not in KINDS_OF_REPORT.values() else 'FINAL REPORT')}</h1>")
    v = lambda x: e(str(x)) if x else ""
    short = (h["firm"] or "").split()[0] if h.get("firm") else ""
    claim = [("Company:", v(h.get("client")), "Client File #:", v(h.get("reference"))),
             ("Client:", v(h.get("adjuster")), f"{e(short)} File #:".strip(), v(h.get("file_number"))),
             ("Address:", v(h.get("client_address")), "Type of Claim:", v(h.get("claim_type")) or "Unfurnished"),
             ("City/State/Zip:", v(h.get("client_city")), "Date of Loss:", v(_short(h.get("injury_date")))),
             ("Date Ordered:", v(_short(h.get("assignment_date"))), "Alleged Injury:", v(h.get("alleged_injury")) or "Unfurnished"),
             ("Report Date:", v(_short(h.get("report_date"))), "Insured:", v(h.get("insured")) or "Unfurnished")]
    out.append(f"<table class=grid><tr><td colspan=4 class=bar>{e(h['firm'] or '')}</td></tr>" + "".join(
        f"<tr><td class=k>{a}</td><td>{b}</td><td class=k>{c_}</td><td>{d_}</td></tr>" for a, b, c_, d_ in claim) + "</table>")
    if rep["checks"]["tampered"]:
        out.append(f"<p class=warn>Changed since saved (its hash no longer matches): {e(', '.join(rep['checks']['tampered']))}</p>")
    sec = lambda title, body: body and out.append(f"<h2>{e(title)}</h2>{body}")  # her underlined headings (PROFILE, the records)
    boxed = lambda title, body, cls="": body and out.append(f"<div class='box {cls}'><div class=bar>{e(title)}</div>"
                                                         f"<div class=in>{body}</div></div>")
    # SUBJECT INFORMATION
    addr = (sf.get("addresses") or [{}])[0]
    street = (addr.get("address") or "").split(",")[0] if addr else ""
    rows = [("Name", h["subject"]), ("Date of Birth", _long(h["subject_dob"]) if h.get("subject_dob") else None),
            ("Address", street or None),
            ("City/State/Zip", " ".join(filter(None, [f"{addr.get('city')}," if addr.get("city") else None, addr.get("state"), addr.get("zip")])) or None),
            ("Sex", (sf.get("physical") or {}).get("sex"))]
    got = dict(rows)
    update or out.append(
        "<table class=grid><tr><td colspan=4 class=bar>SUBJECT INFORMATION</td></tr>"
        f"<tr><td class=k>Name:</td><td>{v(got['Name'])}</td><td class=k>Date of Birth:</td><td>{v(got['Date of Birth'])}</td></tr>"
        f"<tr><td class=k>Address:</td><td colspan=3>{v(got['Address'])}</td></tr>"
        f"<tr><td class=k>City/State/Zip:</td><td>{v(got['City/State/Zip'])}</td><td class=k>Sex:</td><td>{v(got['Sex'])}</td></tr></table>")
    # INSTRUCTIONS / OBJECTIVE
    what = "Background Check and Internet Mining Search" if mining else "Social Media Investigation"
    update or boxed("INSTRUCTIONS / OBJECTIVE", f"<p>{e(firm)} received authorization to conduct a {what} on {e(name)}.</p>")
    # SYNOPSIS, her sentences
    profs = rep.get("profiles", [])
    syn = []
    search = "Internet Mining Search" if mining else "Social Media Investigation"
    sites = [p_["platform"] for p_ in profs]
    if update:
        syn.append(f"This update covers what was posted, or first found, since {_long(rep['update_since'])} on the possible accounts listed below; "
                   "the earlier report is unchanged.")
        if rep.get("changes"):  # what the monitoring checks found since then, first (hunt/watch.py alerts)
            syn.append(f"Since {_long(rep['update_since'])}, the monitoring checks found: " + "; ".join(rep["changes"]) + ".")
    if rep.get("quickscan") and not update:  # she gave the profile links: say so, never that Hunt searched for them
        syn.append(f"During the course of the {search}, {firm_mid} reviewed the public posts of the "
                   + (f"{_many(len(profs), 'social media profile')} provided for the subject, on {_and(sites)}." if profs
                      else "social media profiles provided for the subject; none could be reviewed."))
    else:
        syn.append(f"During the course of the {search}, {firm_mid} conducted searches of multiple social media sites in an effort to "
               f"locate profiles related to {name}. " + (f"These searches found possible profiles for the subject on {_and(sites)}."
                                                          if sites else "These searches found no possible profiles for the subject."))
    person = rep.get("person") or "the subject"
    per_site = Counter(p_["platform"] for p_ in profs)
    for p_ in profs:
        word = "profile" if p_["platform"] == "Facebook" else "account"
        verb = "located" if word == "profile" else "discovered"
        # two namesakes on one site read apart: each named by its handle (or address), never one sentence printed twice
        which = "" if per_site[p_["platform"]] < 2 else \
            f", @{str(p_['username']).lstrip('@')}," if p_.get("username") and "@" not in str(p_["username"]) else f", {p_['url']},"
        t = [f"On {p_['platform']}, one possible {word}{which} was {verb} for {person} {p_['how']}."]
        if p_.get("private"):
            t.append(NO_VISIBLE)
        if p_.get("friends"):
            t.append(p_["friends"])
        cnt = p_.get("counts") or {}
        bits = [f"{int(float(cnt['boards'])):,} saved boards" if "boards" in cnt else None,
                f"{int(float(cnt['followers'])):,} followers" if "followers" in cnt else None,
                f"was following {int(float(cnt['following'])):,} accounts" if "following" in cnt else None]
        bits = [b for b in bits if b]
        if bits:
            t.append(f"The account had {_and(bits)}.")
        if p_.get("last_updated"):
            t.append(f"The last update was on {p_['last_updated']}" + (f", {p_['last_vs_loss']}." if p_.get("last_vs_loss") else "."))
        if p_.get("collected") and not p_.get("mentions_loss") and rep["header"].get("injury_date"):
            t.append("There was no mention of the date of loss.")
        syn.append(" ".join(t))
        for x in p_.get("posts", []):
            syn.append(f"{x['text']} (Exhibit {x['exhibit']})" if x.get("exhibit") else x["text"])
    if not update and (fresh := [x["no"] for x in rep["exhibits"] if x.get("new_since")]):
        syn.append(f"Since the report of {_long(rep['new_since'])}, {_many(len(fresh), 'new post')} {'was' if len(fresh) == 1 else 'were'} found "
                   f"({'Exhibit' if len(fresh) == 1 else 'Exhibits'} {_span(fresh)}).")
    if (rep.get("videos") or {}).get("recommend"):
        syn.append(rep["videos"]["recommend"])
    if not update:  # what saved files say about themselves (hunt/exif.py), described only
        from .exif import gps_sentence
        syn += [gps_sentence(g, _long) for g in json.loads(case.meta("exif_gps") or "[]")]
    if mining and not update:
        sfound = [w for w, ok in (("age", sf.get("dob")), ("previous addresses", len(sf.get("addresses") or []) > 1),
                                 ("possible relatives", sf.get("relatives"))) if ok]
        syn.append(f"Additionally, {firm_mid} conducted searches of various search engines, meta-search engines, and deep websites in an "
                   f"effort to locate information related to {name}. " + (f"These searches returned the subject's {_and(sfound)}."
                                                                          if sfound else "These searches found no further information."))
        kinds = {_mention_kind(m_) for m_ in rep.get("mentions", [])} | \
            {_kind_of_site(r_.get("source") or "") for r_ in rep.get("records", [])}
        if not kinds & {"BUSINESS CONNECTION", "SPORTS ENTHUSIAST"}:
            syn.append("Multiple business-related, as well as sports enthusiast sites were searched; however, these searches found "
                       "no identifiable matches for the subject.")
    syn += [m_["sentence"] for m_ in rep.get("claim_mentions") or []]  # insurance or claim talk: words only, no screenshot
    if rep.get("none_selected") and not mining and not update and not rep.get("quickscan"):
        syn = nothing_found(rep.get("relatives") or [])  # the investigator's own words, word for word, when no account was selected
    boxed("SYNOPSIS", "".join(f"<p>{e(x)}</p>" for x in syn), "syn")
    # PROFILE
    prof = []
    if h.get("subject_dob"):
        prof.append(f"<p>{e(name)}'s date of birth was given as {e(_long(h['subject_dob']))}.</p>")
    for q_ in (rep.get("quotes") or []) + (rep.get("looks") or []):  # exact quotes on the accounts she chose; tattoos and hair seen
        prof.append(f"<p>{e(q_)}</p>")
    if sf.get("aliases"):  # every other name her documents give (intake: AKA, maiden name, née), described only
        prof.append(f"<p>Names on record for the subject: {e(_and(sf['aliases']))}.</p>")
    if sf.get("addresses"):
        prof.append("<p>The subject's ten-year address history, developed from various sources, is as follows:</p>"
                    "<table class=addr><tr><th>ADDRESS</th><th>COUNTY</th><th>DATES</th></tr>" + "".join(
                        f"<tr><td>{e(a['address'])}</td><td>{e(a.get('county') or '')}</td>"
                        f"<td>{e(' to '.join(filter(None, (a.get('from'), a.get('to')))))}</td></tr>" for a in sf["addresses"]) + "</table>")
    if sf.get("phones"):
        prof.append(f"<p>The highest-confidence mobile number associated with the subject is {e(sf['phones'][0])}.</p>")
    for line_ in (rep.get("area_line"), rep.get("hometown_line"), rep.get("aerial_line")):  # area and hometown never merged; aerials
        if line_:
            prof.append(f"<p>{e(line_)}</p>")
    pr_ = rep.get("profile") or {}  # work, school and vehicles: the same lines as the Profile report
    said_ = "".join(out + prof)  # a line printed elsewhere (a clue under the account's own entry) isn't said twice
    said_set = {s_["text"] for s_ in rep["sentences"]}
    prof += [f"<p>{e(x_)}</p>" for k_ in ("work", "school", "vehicles") for x_ in pr_.get(k_) or []
             if e(x_) not in said_ and x_ not in said_set]
    prof += [_her_exhibit(case, x_, tz) for x_ in rep["exhibits"] if str(x_["id"]).startswith("P-")]  # the aerial photographs themselves
    # her stock line, only for an address she opened on the map herself (case meta 'places_viewed', hunt/api2/places.py),
    # then her own words about it; Hunt never describes the house itself
    for v_ in json.loads(case.meta("places_viewed") or "[]"):
        if v_.get("address"):
            prof.append(f"<p>Additionally, a Google Maps search of the subject's provided address, {e(v_['address'])}, was conducted"
                        + (f" on {e(_long(v_['opened_at'][:10]))}." if v_.get("opened_at") else ".")
                        + (f" {e(v_['her_words'].strip())}" if (v_.get("her_words") or "").strip() else "") + "</p>")
    update or sec("PROFILE", "".join(prof))
    # PUBLIC RECORDS: the license or ID the ids session locked in, described only
    if (pids_ := rep.get("public_ids")) and not update:
        ex_ = {x["id"]: x for x in rep["exhibits"]}
        sec("POSSIBLE IDENTIFIER", "".join(f"<p>{e(r_['sentence'])}" + (f" (Exhibit {r_['exhibit']})" if r_.get("exhibit") else "") + "</p>"
                                      + (f"<p>{e(r_['agrees'])}</p>" if r_.get("agrees") else "")
                                      + (_her_exhibit(case, ex_[f"R-{i + 1}"], tz) if f"R-{i + 1}" in ex_ else "")
                                      for i, r_ in enumerate(pids_)))
    # POSSIBLE RELATIVES: the family search's people, each with how Hunt came to them and where it says so
    rels, kin_ = rep.get("relatives") or [], rep.get("kin") or []
    if (rels or kin_) and not update:
        when_ = f" (family search of {_long(rels[0]['searched'])})" if rels and rels[0].get("searched") else ""
        sec("POSSIBLE RELATIVES", f"<p>The following people were identified as possible relatives of the subject{e(when_)}:</p>"
            + "".join(f"<p>{e(t_)}</p>" for t_ in kin_ if not any(t_.startswith(r_["name"] + ",") for r_ in rels)) + "".join(
            f"<p><b>{e(r_['name'])}</b>, {e(_possibly(r_['label']))}"
            + (" (possible minor" + ("" if r_.get("looked_up") else ", not searched") + ")" if r_["minor"] else "") + f". {e(r_['how'])}" + "." * (not r_["how"].endswith((".", "!", "?")))
            + (f" Source: {e(r_['url'])}." if r_.get("url") else "")
            + (f" One possible account: {e(r_['accounts'][0])}." if len(r_["accounts"]) == 1 else
               f" Possible accounts: {e(', '.join(r_['accounts']))}." if r_["accounts"] else "") + "</p>" for r_ in rels))
    if (seen_ := rep.get("seen")) and not update:  # who shows up on and around their posts, counted, nothing said about who they are
        sec("PEOPLE SEEN ON THE POSSIBLE ACCOUNTS' POSTS", "".join(f"<p>{e(t_)}</p>" for t_ in seen_))
    # Records sections (Internet Mining only), where Hunt has them
    if mining and not update:
        ran = rep.get("sources_run") or {}
        for title, sources, part in RECORD_SECTIONS:
            recs = [r_ for r_ in rep.get("records", []) if any((r_.get("source") or "").startswith(s_) for s_ in sources)]
            body = [f"{r_['site']}: {r_['summary']}." for r_ in recs]
            if part == "vehicles":
                body += [f"A {' '.join(str(v[k]) for k in ('year', 'colour', 'make', 'model') if v.get(k))}"
                         + (f" registered in {v['plate_state']}" if v.get("plate_state") else "") + " is listed for the subject."
                         for v in sf.get("vehicles") or []]
            if part == "businesses":
                body += [f"{b_['name']}" + (f", {b_['city']}, {b_['state']}" if b_.get("city") else "") + " is listed as a business affiliation."
                         for b_ in sf.get("employers") or [] if b_.get("kind") == "business"]
            # what was really searched: search's record sources that ran, and the records map's county and state sites
            names = [RECORDS.get(src, src) for src in ran if any(src.startswith(s_) for s_ in sources)]
            failed = []
            for x_ in rep.get("records_searched") or []:
                if MAP_SECTION.get(x_.get("type")) != title:
                    continue
                where_ = f"{x_.get('name')}" + (f" ({x_['county']} County, {x_.get('state')})" if x_.get("county") else
                                                 f" ({x_['state']})" if x_.get("state") else "")
                got_ = x_.get("results") or {}
                if got_.get("error") or got_.get("needs_human"):
                    failed.append(where_)
                    continue
                names.append(where_)
                rows_ = got_.get("rows") or []
                if rows_:
                    body.append(f"A search of {where_} returned {_many(len(rows_), 'record')} under the subject's name" + (": " + "; ".join(
                        " ".join(filter(None, (r_.get("doc_type") or r_.get("type") or "a record",
                                               f"recorded {_long(_day(r_['date']))}" if _day(r_.get("date")) else
                                               f"dated {r_['date']}" if r_.get("date") else None)))
                        for r_ in rows_[:5]) if any(r_.get("doc_type") or r_.get("date") for r_ in rows_[:5]) else "") + ".")
            searched = bool(names)
            names = list(dict.fromkeys(names))
            if body and names:
                body.append(f"Sources searched: {_and(names)}.")
            body += [f"{w_} was not available for this search." for w_ in failed]
            if not body and not searched:
                body = [f"No search of {title.lower().replace('us corporate/business', 'corporate and business')} was run for this report."]
            elif not any(b_ for b_ in body if not b_.endswith("was not available for this search.")) and searched:
                body.insert(0, f"A search of {_and(names)} found no records for the subject.")
            sec(title, "".join(f"<p>{e(b_)}</p>" for b_ in body))
    # REPORT FINDINGS: counts by kind of site
    counts = Counter()
    for p_ in rep["presence"]:
        if p_.get("id"):
            counts[_kind_of_site(p_["platform"])] += 1
    if mining:
        for m_ in rep.get("mentions", []):
            counts[_mention_kind(m_)] += 1
        for r_ in rep.get("records", []):
            counts["META SEARCH/DEEP WEB"] += 1
    shown = [label for label, _ in SITE_KINDS if mining or counts.get(label) or label in ("SOCIAL NETWORKING", "PICTURE & VIDEO SHARING")]
    on = lambda label: _and(sorted({p_["platform"] for p_ in rep["presence"] if p_.get("id") and _kind_of_site(p_["platform"]) == label}
                                   | ({re.split(r"\s\(", m_.get("where") or "")[0] for m_ in rep.get("mentions", [])
                                       if m_.get("where") and _mention_kind(m_) == label} if mining else set())))
    update or out.append(
        "<table class=find><tr><td colspan=2 class=big>REPORT FINDINGS</td></tr><tr><td colspan=2 class=lead>Research and examination "
        "found the following information on various web sites including but not limited to the following sources:</td></tr>"
        + "".join(f"<tr><td class=kind>{e(label)}: <span class=n>{counts.get(label, 0)}</span></td>"
                  f"<td class=logos>{e(on(label))}</td></tr>" for label in shown) + "</table>")
    # Results sections: "Website:" / "URL:" then the pictures
    by_id = {x["id"]: x for x in rep["exhibits"]}
    findings = rep.get("findings", [])

    def entry(site, url, exhibit_ids, text=None):
        head = (f"<table class=site><tr><td class=k>Website:</td><td class=name>{e(site or '')}</td></tr>"
                f"<tr><td class=k>URL:</td><td class=link>{e(url or '')}</td></tr></table>" + (f"<p class=note>{e(text)}</p>" if text else ""))
        shots = [_her_exhibit(case, by_id[i], tz) for i in exhibit_ids if i in by_id]
        # the Website/URL lines stay on the page with their first picture
        return f"<div class=entry><div class=keep>{head}{shots[0] if shots else ''}</div>" + "".join(shots[1:]) + "</div>"
    social = []
    for p_ in rep["presence"]:
        if not p_.get("id"):
            continue
        ids = [p_["id"]] + [f["id"] for f in findings if norm_url(f.get("account") or "") == norm_url(p_["url"])]
        who_ = p_.get("username") or ""  # an email registration has no handle: it is named as the email
        line_ = ((f"The account registered to {who_}" if "@" in who_ else f"@{who_}") + ": one possible account" + (f", found {_long(p_['found'])}" if p_.get("found") else "")
                 + ".") if rep.get("accounts_only") and p_.get("username") and p_.get("status") == "possible account" else None  # the accounts summary names each one
        if not line_ and not any(i in by_id for i in ids):  # no picture under it: say why, so the entry isn't left empty
            vis_ = str(p_.get("visibility") or "")
            line_ = ("The email address in the case file is registered on this site; no public profile was seen." if vis_.startswith("registered")
                     else NO_VISIBLE if "private" in vis_
                     else "No page of this account could be captured.")
        social.append(entry(p_["platform"], p_["url"], ids, line_))
    placed = {i for p_ in rep["presence"] if p_.get("id") for i in [p_["id"]]} | {
        f["id"] for f in findings for p_ in rep["presence"] if p_.get("id") and norm_url(f.get("account") or "") == norm_url(p_["url"])}
    left: dict = {}  # a kept post filed under an account the table doesn't list: still shown, never a numbered gap
    for f in findings:
        if f["id"] not in placed and f["id"] in by_id:
            left.setdefault((f.get("platform") or by_id[f["id"]].get("platform"), f.get("account") or by_id[f["id"]].get("url")), []).append(f["id"])
    social += [entry(site, url, ids) for (site, url), ids in left.items()]
    results = lambda title, body: body and out.append(f"<div class=results><div class=rbar>{e(title)}</div>{body}</div>")
    if case.meta("media_since") and not update:  # a MediaPuller document opens on the results: no intro or findings pages for now
        del out[2:]
    results("SOCIAL MEDIA RESULTS", "".join(social))
    if mining:
        groups = {"SEARCH ENGINE RESULTS": [], "META SEARCH / DEEP WEB RESULTS": [], "OTHER RESULTS": []}
        for m_ in rep.get("mentions", []):
            groups[_mention_group(m_)].append(entry(m_.get("where"), m_["url"], [m_["id"]], m_["text"]))
        for r_ in rep.get("records", []):
            groups["META SEARCH / DEEP WEB RESULTS"].append(entry(r_["site"], r_["url"], [r_["id"]], r_["summary"]))
        for title, body in groups.items():
            results(title, "".join(body))
    # Closing and disclaimer
    contact = " offices" if not h.get("office") else f" {e(h['office'])} offices"
    close = [f"<p>{e(h.get('closing') or 'Closed, pending further instructions.')}</p>",
             "<p>Thank you for the opportunity to be of service. Should you have any questions regarding this assignment, please "
             + (f"feel free to contact our{contact} at {e(h['phone'])}.</p>" if h.get("phone") else "feel free to contact us.</p>")]
    tail = len(out)  # where the closing, disclaimer and appendices start
    out.append("<div class=closing>")
    boxed("CASE STATUS", "".join(close))
    disc = [h["disclaimer"]] if h.get("disclaimer") else [s_["text"] for s_ in lines("disclaimers")]
    out.append("".join(f"<p class=disc>{'<b>*Disclaimer:</b> ' if i == 0 else ''}{e(t)}</p>" for i, t in enumerate(disc)) + "</div>")
    # Appendices for court: the exhibit index, then how the search was done
    if rep["exhibits"]:
        out.append("<section class=appendix><h2>Appendix A: Exhibits</h2><p class=mute>Each picture above, its file in the "
                   "download, and the file fingerprint (SHA-256) it was saved under (re-checked when this report was produced).</p>"
                   "<table><tr><th>#</th><th>What</th><th>File</th><th>File fingerprint (SHA-256)</th></tr>" + "".join(
                       f"<tr><td>{x['no']}</td><td>{e((x.get('platform') or '') + ' ' + x['kind'])}</td>"
                       f"<td class=url>{e(x.get('zip_name') or x.get('name') or '')}</td><td class=url>{e(x.get('sha256') or '')}</td></tr>"
                       for x in rep["exhibits"]) + "</table></section>")
    how = []
    for sid, title in (("identity", "Why each possible account was considered"), ("method", "How the search was done"),
                       ("timeline", None), ("couldnt_see", "What could not be seen")):
        if sid == "couldnt_see":
            body = "".join(f"<li>{e(t)}</li>" for t in rep["couldnt_see"])
            body = f"<ul>{body}</ul>" if body else ""
        elif sid == "timeline":
            continue
        else:
            body = "".join(f"<p>{e(s_['text'])}</p>" for s_ in lines(sid))
        if body:
            how.append(f"<h3>{e(title)}</h3>{body}")
    if rep.get("accounts_only"):  # the short accounts summary: why each was considered, without the whole search log
        how, rep = [h_ for h_ in how if h_.startswith("<h3>Why each")], {**rep, "log": []}
    if how or rep["log"]:
        out.append("<section class=appendix><h2>Appendix B: How the search was done</h2>" + "".join(how)
                   + ("<h3>What was reviewed, by day</h3><table><tr><th>When</th><th>What</th></tr>" + "".join(
                       f"<tr><td>{e(day)}</td><td>{e(what)}</td></tr>" for day, what in _log_brief(rep["log"]))
                      + "</table>" if rep["log"] else "") + "</section>")
    if case.meta("media_since") and not update:  # a MediaPuller document is its results only: no closing, disclaimer or appendices
        del out[tail:]
    out.append("</body></html>")
    return "\n".join(out)


NOTHING_FOUND = (  # the investigator's exact wording : word for word, her spelling and punctuation
    "The analysts attempt to locate social media profiles for the subject by searching all provided information (name "
    "variations, location, phone number, as well as additional database located information ( email addresses, usernames, "
    "additional phone numbers, possible relatives): however, no results were found for the subject.",
    "The analyst also searched for the subject's relatives, (listed here). A profile was located for (listed here), but no "
    "information about the subject was present. Generic profiles under the subject's name were located, but were not "
    "included within this report as they do not contain any information of value. Any profile that was not definitively "
    "identified as associated with the subject was not included to maintain the clarity of this report. After exhausting "
    "efforts to locate the subject and following up with every lead located, the social media search was discontinued with "
    "limited findings.")


def nothing_found(relatives: list[dict]) -> list[str]:
    """Her two paragraphs for a social media report with no account selected. The first "(listed here)": the relatives
    searched ("Name, Name and Name"); the second: those with a profile found. No relative profile: that one sentence goes;
    no relatives searched: the sentence naming them goes too. Nothing else changes."""
    names = lambda xs: ", ".join(xs[:-1]) + f" and {xs[-1]}" if len(xs) > 1 else "".join(xs)  # noqa: E731  her "Name, Name and Name"
    searched = list(dict.fromkeys(r["name"] for r in relatives if r.get("name") and (r.get("looked_up") or r.get("accounts"))))
    found = list(dict.fromkeys(r["name"] for r in relatives if r.get("name") and r.get("accounts")))
    first, second = NOTHING_FOUND
    s1 = "The analyst also searched for the subject's relatives, (listed here). "
    s2 = "A profile was located for (listed here), but no information about the subject was present. "
    second = second.replace(s2, s2.replace("(listed here)", names(found)) if found else "")
    second = second.replace(s1, s1.replace("(listed here)", names(searched)) if searched else "")
    return [first, second]


def _and(items: list[str]) -> str:
    items = [str(i) for i in items if i]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f", and {items[-1]}" if len(items) > 2 else " and ".join(items)


def _exhibit_block(case: Case, x: dict, tz: str) -> str:
    """One picture with its facts: the image, the username, the caption, the comments that matter, the full dates, the link."""
    e = html.escape
    stamp = lambda ts: f"{_when(ts, tz)}" if len(str(ts)) > 10 else _long(ts)
    facts = [("Username", x.get("username")), ("Caption", x.get("caption")), ("Comments", " · ".join(x.get("comments") or []) or None),
             ("Posted", f"{_long(x['posted_at'])} ({stamp(x['posted_at'])})" if x.get("posted_at") else None),
             ("How the date was found", x.get("date_how")), ("URL", x.get("url")),
             ("Captured", f"{_long(x['captured'])} ({stamp(x['captured'])})" if x.get("captured") else None),
             ("Children", "a child's face is hidden here; the original is kept unchanged by the investigator" if x.get("blurred") else None)]
    img = _embed(case, x["file"], f"Exhibit {x['no']}", x.get("blurred") and not x.get("children") and not x.get("hidden"),
                 x.get("children") if x.get("blurred") else None)
    return (f"<div class=hex><p class=mute>Exhibit {x['no']}</p>" + (f"<p>{e(x['description'])}</p>" if x.get("description") else "")
            + (f"<div class=img>{img}</div>" if img else "") + "<table>"
            + "".join(f"<tr><td>{k}</td><td class=url>{e(str(v))}</td></tr>" for k, v in facts if v) + "</table></div>")


def _her_exhibit(case: Case, x: dict, tz: str) -> str:
    """Her results page: the screenshot filling the width first, then the facts her rules need (exhibit number, username,
    full date with the year, caption, the comments that matter, URL) in one compact block underneath."""
    e = html.escape
    img = _embed(case, x["file"], f"Exhibit {x['no']}", x.get("blurred") and not x.get("children") and not x.get("hidden"),
                 x.get("children") if x.get("blurred") else None)
    posted = f"Posted {_long(x['posted_at'])}" if x.get("posted_at") else f"Taken {_long(x['taken'])}" if x.get("taken") else None
    captured = f"Captured {_long(x['captured'])}" if x.get("captured") else None
    if posted and x.get("date_shown") and x["date_shown"] not in posted:  # the page hid the year: what it showed, beside the date Hunt read
        posted += f" (the page shows \u201c{x['date_shown']}\u201d)"
    if x.get("posted_line"):  # hunt/exhibit.py: day, month, year and time in her zone, and where it came from
        posted = f"{x['posted_line']} ({x.get('posted_source')})" + \
            (f"; the page shows \u201c{x['date_shown']}\u201d" if x.get("date_shown") and x["date_shown"] not in x["posted_line"] else "")
    head = " · ".join(e(str(v)) for v in (f"Exhibit {x['no']}", x.get("username") and f"@{str(x['username']).lstrip('@')}",
                                          posted, captured, x.get("new_since") and f"New since the report of {_long(x['new_since'])}") if v)
    if x.get("url"):  # "Exhibit N" links to the original post, in the PDF too
        head = head.replace(e(f"Exhibit {x['no']}"), f"<a class=post href=\"{e(x['url'])}\">{e(f'Exhibit {x['no']}')}</a>", 1)
    head += "".join(f"<br><span class=flag>{e(f)}</span>" for f in x.get("flags") or [])
    if (x.get("capture") or "").startswith("composed"):  # why this one isn't a screenshot of the page, in one line
        why = re.search(r"no real screenshot: (.+)\)$", x["capture"])
        head += f"<br><span class=mute>Not a screenshot of the post's page: {e(why[1] if why else 'none was possible')}.</span>"
    more = [("Caption", x.get("caption")), ("Comments", " · ".join(x.get("comments") or []) or None), ("URL", x.get("url"))]
    if x.get("screenshot"):  # the exhibit screenshot (hunt/exhibit.py) already shows the caption, comments and link
        more = []
    if x.get("taken"):  # an aerial photograph: what it covers and whose picture it is
        more = [("Source", x.get("platform"))]  # what it covers is already its description line
    more.append(("Children", "a child's face is hidden here; the original is kept unchanged by the investigator" if x.get("blurred") else None))
    tip = _embed(case, x["tip_file"], "the date, hovered") if x.get("tip_file") else ""
    tip = (f"<div class=tip>{tip}<span>The platform's own date tooltip, hovered"
           + (f": {e(x.get('date_tip') or x['date_shown'])}" if x.get("date_tip") or x.get("date_shown") else "") + "</span></div>") if tip else ""
    return (f"<div class=hex>" + (f"<div class=shot>{img}</div>" if img else "") + tip
            + f"<div class=facts><b>{head}</b>" + (f"<br>{e(x['description'])}" if x.get("description") else "")
            + "".join(f"<br><span class=mute>{k}:</span> <span class=url>{e(str(v))}</span>" for k, v in more if v) + "</div></div>")


HER_CSS = """
.her{font:11pt/1.18 Cambria,Caladea,"Charis SIL",Georgia,serif;font-variant-numeric:lining-nums;color:#000;margin:0;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.her p{margin:0 0 11pt;text-align:justify}.her a{color:#00f}
.her .logo{height:84pt;width:90pt;margin:-14pt auto 13pt;text-align:center}.her .logo img{max-width:90pt;max-height:84pt}
.her h1{font:bold 12pt Tahoma,Verdana,sans-serif;text-decoration:underline;text-align:center;margin:0 0 14pt;letter-spacing:0}
.her h2{font:bold 11pt Cambria,Caladea,Georgia,serif;text-decoration:underline;margin:16pt 0 11pt;border:0;letter-spacing:0}
.her table{border-collapse:collapse;width:100%}
.her .grid{margin:0 0 14pt;border:1px solid #000}.her .grid td{border:1px solid #000;padding:0 5pt;vertical-align:top;line-height:1.15}
.her .grid td.k{background:#d9d9d9;width:20%}.her .grid td.k+td{width:30%}
.her td.bar{background:#0099d6;color:#fff;font-weight:bold;text-align:center;padding:0.5pt 5pt;line-height:1.15;border:1px solid #000}
.her .box{margin:0 0 14pt}.her .box .bar{background:#0099d6;color:#fff;font-weight:bold;text-align:center;padding:0.5pt 5pt;line-height:1.15;border:1px solid #000;
  break-after:avoid;page-break-after:avoid}
.her .box .bar{position:relative;margin-bottom:-1px}.her .box .in{padding:0 5pt;border:1px solid #000;-webkit-box-decoration-break:clone;box-decoration-break:clone}
.her .box .in p:last-child{margin-bottom:0}
.her .addr{width:94%;margin:0 auto 14pt;border:1px solid #bfbfbf}.her .addr th{background:#2b8fc2;color:#fff;text-align:left;padding:3pt 5pt;
  font-weight:bold}.her .addr td{border-top:1px solid #bfbfbf;padding:3pt 5pt;font-size:10pt}
.her .find{break-before:page;page-break-before:always;border:1px solid #000}.her .find td{border:1px solid #000}
.her .find td.big{background:#0099d6;color:#fff;font-weight:bold;font-size:24pt;text-align:center;padding:4pt}
.her .find td.lead{text-align:center;font-size:12pt;padding:4pt 40pt;border-bottom:3px solid #000}
.her .find td.kind{width:50%;height:50pt;font-weight:bold;font-size:12pt;padding:0 8pt}.her .find .n{color:#0099d6}
.her .find td.logos{background:#d9d9d9;font-size:9pt;color:#595959;text-align:center;vertical-align:middle}
.her .results{break-before:page;page-break-before:always}
.her .rbar{background:#0099d6;color:#fff;font-weight:bold;font-size:12pt;text-align:center;padding:2pt;border:1px solid #000;margin:0 0 14pt}
.her .entry+.entry{break-before:page;page-break-before:always}
.her .site{border:1px solid #000;margin:0 0 12pt}.her .site td{border:1px solid #000;padding:0 5pt;font-size:12pt}
.her .site td.k{background:#d9d9d9;width:60pt}.her .site td.link{color:#00f;text-decoration:underline;font-size:9pt;word-break:break-all}
.her .note{font-size:10pt}
.her .hex{break-inside:avoid;page-break-inside:avoid;margin:0 0 14pt}
.her .shot{border:1px solid #bfbfbf;text-align:center;line-height:0}.her .shot img{width:100%;max-height:7.4in;object-fit:contain;object-position:top}
.her .tip{display:flex;align-items:center;gap:8pt;margin:4pt 0 0;font-size:8.5pt;color:#595959}.her .tip img{max-height:40pt;border:1px solid #bfbfbf}
.her .facts{font-size:8.5pt;line-height:1.3;margin:4pt 0 0;color:#000}.her .flag{color:#b00;font-weight:bold}.her .hex p{font-size:10pt;margin:0 0 4pt}
.her .hex table{font-size:9pt;border:1px solid #bfbfbf}.her .hex td{padding:1pt 5pt;border-top:1px solid #bfbfbf;vertical-align:top}
.her .hex td:first-child{background:#d9d9d9;width:24%}.her .url{word-break:break-all}.her .mute{color:#595959}
.her .keep{break-inside:avoid;page-break-inside:avoid}
.her .closing{break-before:page;page-break-before:always}.her .disc{font-style:italic;font-size:10pt;line-height:1.2}
.her .appendix{break-before:page;page-break-before:always}.her .appendix h2{text-decoration:none;background:#0099d6;color:#fff;
  text-align:center;padding:2pt;font-size:12pt}.her .appendix table{font-size:8pt}.her .appendix td,.her .appendix th{border:1px solid #bfbfbf;
  padding:1pt 4pt;text-align:left}.her .appendix h3{font-size:11pt}.her .warn{color:#b00}
"""
HER_SCREEN = "html{background:#fff;color-scheme:light}.her{max-width:7.33in;margin:0.6in auto;padding:0 0.2in}"
HER_MARGIN = {"top": "0.69in", "bottom": "0.95in", "left": "0.58in", "right": "0.61in"}


def _swap_first(doc: bytes, first: bytes) -> bytes:
    """doc with its page 1 replaced by first's only page (pypdfium2, on both the Mac and the PC)."""
    import pypdfium2 as pdfium
    d, f, out = pdfium.PdfDocument(doc), pdfium.PdfDocument(first), io.BytesIO()
    d.del_page(0)
    d.import_pages(f, [0], 0)
    d.save(out)
    return out.getvalue()


def _short(ts) -> str | None:
    """Her table dates: MM/DD/YYYY."""
    try:
        return date.fromisoformat(str(ts)[:10]).strftime("%m/%d/%Y") if ts else None
    except ValueError:
        return str(ts)


def to_json(case: Case, rep: dict) -> dict:
    """The report plus a manifest of every evidence file in the case, under its bundle name, and whether its
    hash still holds."""
    tampered, names = set(rep["checks"]["tampered"]), exhibit_files(case)
    files = sorted(f for f in (case.dir / "evidence").iterdir() if EVIDENCE_NAME.match(f.name))
    return {"case": case.name, "generated": now(), "report": rep,
            "manifest": [{"file": f"evidence/{f.name}", "exhibit_name": names.get(f.name.split(".")[0], {}).get("name"),
                          "sha256": f.name.split(".")[0], "ok": f"evidence/{f.name}" not in tampered} for f in files]}


async def _browser(p):
    """Playwright's own Chromium (headless shell, else the full build). Run `playwright install chromium` first."""
    from playwright.async_api import Error
    # never installed Edge/Chrome, and on Windows never the full Chromium build either: on the host PC each of their launches
    # fails a Windows sign-in as the owner (Security 4625, 2026-12-04, even in an Interactive task); only the headless shell
    for channel in ((None,) if os.name == "nt" else (None, "chromium")):
        try:
            from .browser import NO_OS_AUTH, guard
            guard()
            return await p.chromium.launch(args=NO_OS_AUTH, **({"channel": channel} if channel else {}))
        except Error as e:
            err = e
    raise err


async def to_pdf(page_html: str, rep: dict | None = None, plain: bool = False) -> bytes:
    """The HTML export (made with pdf=True) printed by headless Chromium on US Letter, with a running header
    (firm, file number) and footer (confidentiality line, page X of Y). Offline: images are already inlined."""
    from . import postshot
    if not postshot.can_spawn():  # a selector loop on Windows can't start the browser: its own thread and loop
        return await postshot.own_loop(to_pdf, page_html, rep, plain)
    from playwright.async_api import async_playwright
    h = (rep or {}).get("header") or {"firm": "", "title": "", "file_number": "", "confidentiality": CONFIDENTIAL}
    e = html.escape
    style = "font:7.5pt Helvetica,Arial,sans-serif;color:#5b6270;width:100%;margin:0 0.75in;display:flex;justify-content:space-between"
    header = f'<div style="{style}"><span>{e(h["firm"] or h["title"])}</span><span>File {e(h["file_number"])}</span></div>'
    line = " | ".join(x for x in (f"T: {h['phone']}" if h.get("phone") else "", f"F: {h['fax']}" if h.get("fax") else "",
                                  h.get("website") or "") if x)  # her footer: T: phone | F: fax | site
    footer = (f'<div style="{style}"><span>{e(line or h["confidentiality"])}</span>'
              '<span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span></div>')
    margin = {"top": "0.85in", "bottom": "0.85in", "left": "0.75in", "right": "0.75in"}
    if (h.get("layout") or DEFAULT_LAYOUT) in ("investigator", "profile") and "class=her" in page_html:  # her footer on both
        bits = [f"T: {e(h['phone'])}" if h.get("phone") else "", f"F: {e(h['fax'])}" if h.get("fax") else "",
                f"<b>{e(h['website'])}</b>" if h.get("website") else ""]
        header = "<div></div>"
        footer = ('<div style="-webkit-print-color-adjust:exact;position:absolute;left:0;right:0;bottom:0;height:54pt;background:#2b8fc2;'
                  'display:flex;align-items:center;justify-content:center;gap:16pt;font:9pt Calibri,Carlito,Helvetica,sans-serif;'
                  f'color:#d9d9d9">{"".join(f"<span>{x}</span>" for x in bits if x)}</div>')
        margin = HER_MARGIN
    async with async_playwright() as p:
        browser = await _browser(p)
        try:
            page = await browser.new_page()
            await page.route("**/*", lambda route: route.abort())  # nothing leaves the machine
            await page.set_content(page_html, wait_until="load")
            made = await page.pdf(format="Letter", print_background=True, display_header_footer=not plain,
                                  header_template=header, footer_template=footer, margin=margin)
            if margin is HER_MARGIN and not plain:  # her first page has no footer band: page 1 printed again without it
                first = await page.pdf(format="Letter", print_background=True, page_ranges="1", margin=margin)
                made = _swap_first(made, first)
            return made
        finally:
            await browser.close()
