"""The shapes extract returns. Plain dicts (JSON as is), so the board, the cache and the API need no conversion.

Fact: one thing a page or document states, with where it says it.
    {kind, value, quote, url, where, read_at, confidence, by, about}
    kind        one of KINDS
    value       a string, number or bool; a small dict for relative / address / record / post
    quote       the words on the page that state it, as written (None only when the reader could not locate them:
                such a fact carries confidence <= 0.6 and the board should show it as unquoted)
    url         the page or file it came from
    where       where on the page: "meta og:description", "ld+json Person.birthDate", "embedded $.user.uniqueId",
                "section Relatives", "table row 3", "text @1234", "pdf page 2", "ocr page 1", "model"
    read_at     ISO time the page was read
    confidence  0-1: how sure the READER is that the page states this (never how sure anyone is that it's the person)
    about       "subject" (the page's one person), "other" (a relative's or associate's own details), "unknown" (page facts,
                articles, records, data, a results list's listings): who it describes, apart from the reader's confidence
    date        (optional) when the source said it: a comment's date, a place's date
    by          the reader: ld+json, meta, embedded, recipe, section, table, text, pdf, ocr, tlo, sheet, model:<id>

Page: what read() returns.
    {url, type, site, title, read_at, sha256, size: {raw, text, brief}, facts: [Fact], text, missing: [kind],
     profile: {kind: value}, people: [..], relatives: [..], places: [..], records: [..], posts: [Post], document: {..},
     changes: diff() against the last read of the same url, or None}
    type        profile | post | person | obituary | article | record | document | page | data (an API's JSON answer)
    profile     the first value of each single-valued kind (name, handle, bio, followers ...): a quick look
    posts       Hunt's Post contract: {url, posted_at, text, media}
"""

import re
KINDS = {
    # who
    "name": "a person's or account's display name", "handle": "the account's username, without @",
    "alias": "another name the person is known by", "age": "age in years as stated", "birth": "date of birth (ISO, "
    "YYYY-MM or YYYY when that's all it says)", "death": "date of death (ISO)", "bio": "the profile's own description",
    "job_title": "a job title", "employer": "an employer or business", "school": "{name, level (high school | college), field?, from?, to?, current?}", "relative": "{name, relation, "
    "age, city}", "associate": "{name, age, city}", "physical": "{race, sex, height, weight, eyes, hair}", "vehicle": "a vehicle: {type, make, model, year, colour, event, mine, plate, state, date, words} from posts; seen in their pictures: {type, make?, model?, years?, colour?, plate?, seen: true, person: in|on|beside} (a TLO's rows keep their own keys)", "routine": "{what, days, time, end, place, count, first, last, said}: something posts say is regular, or a place checked in at 3+ times across 2+ months",
    # where and how to reach
    "home": "where the page says they live now", "place": "{place, city, state, role, when, date, person?}: when is hometown, current or unknown; role is lives, lived, from, born, school, work, visited, "
    "record_address, relative or mentioned (places.py)", "address": "{address, city, "
    "state, zip, from, to, past}", "phone": "E.164", "email": "an email address", "link": "a link the page gives (fact.label: its words)",
    "mention": "an @handle the text names",
    # the account
    "followers": "count", "following": "count", "posts_count": "count", "likes": "count", "verified": "bool",
    "private": "bool", "joined": "ISO date",
    # the page
    "title": "the page's title or headline", "description": "the page's own summary", "published": "ISO date the page "
    "was published", "updated": "ISO date", "author": "the byline", "image": "the page's preview image url",
    "date": "a date stated: {iso} or {month, day}, with its words", "post": "Post contract", "record": "a table row "
    "{column: cell}", "case_number": "a court or claim number", "claim": "{field: value} from an assignment sheet", "birthday": "{month, day, wishes, year}: the month and day birthday wishes "
    "came on (comments.py)", "tagged_person": "{handle, name?, post_id}: someone a post tags",  "activity": "{category, label, words, first_person}: scan's activity words said "
    "aloud in a video, as said (speech.py)", "account": "{platform, handle, followers?}: the same person's account elsewhere, as a bio cross-links it", "degree": "{degree, field?, year?}",
    "highlight": "{title, id?}: a profile's titled highlight", "funeral_home": "{name, date?}: an obituary's funeral home and its service date", "pet": "{name?, species}: a pet the creator says is theirs", "milestone": "{what, year?}: a moment the creator says happened to them (moved, graduated, started a company)", "domain": "a personal or business web domain (a site the owner names or links, an email's own domain)",  "text_in_image": "{text, role, box, px, score, state?}: role plate, "
    "sign, business_name, shirt, document, screen or other (image.py)",
}
SINGLE = {"name", "handle", "age", "birth", "death", "bio", "job_title", "home", "followers", "following", "posts_count",
          "likes", "verified", "private", "joined", "title", "description", "published", "updated", "author", "image"}
TYPES = ("profile", "post", "person", "obituary", "article", "record", "document", "page", "data")
CONF = {"ld+json": 0.95, "embedded": 0.9, "meta": 0.9, "recipe": 0.9, "tlo": 0.9, "sheet": 0.85, "section": 0.85,
        "table": 0.85, "pdf": 0.8, "text": 0.75, "ocr": 0.6, "model": 0.5}


PAST = re.compile(r"(?i)\b(was|were|worked|formerly|former|previously|used to|ex-|retired|went to|graduated|alum(?:na|nus|ni)?|class of)\b")
NOW = re.compile(r"(?i)\b(works?|working|currently|now|present|studies|studying|attends|goes to|based in|lives|living)\b")


def when(v: dict, quote: str | None) -> str:
    """A place's time, for rank's hometown vs current area
    location"): hometown (from, born, a high school), current (lives there, a present-tense school or job), else unknown."""
    role, q = v.get("role"), quote or ""
    if role in ("from", "born"):
        return "hometown"
    if role == "lives":
        return "current"
    if role == "school":
        return "hometown" if re.search(r"(?i)high school|\bhs\b|class of", q) or not q else \
            "current" if NOW.search(q) and not PAST.search(q) else "unknown"
    if role == "work":
        return "current" if NOW.search(q) and not PAST.search(q) else "unknown"
    return "unknown"


def fact(kind: str, value, quote: str | None, where: str, by: str, confidence: float | None = None) -> dict:
    """A fact without url/read_at (read() fills those in). A fact with no quote is capped at 0.6."""
    c = CONF.get(by.split(":")[0], 0.5) if confidence is None else confidence
    q = " ".join(str(quote).split())[:300] if quote not in (None, "") else None
    if kind == "place" and isinstance(value, dict) and "when" not in value:
        value = {**value, "when": when(value, q)}
    return {"kind": kind, "value": value, "quote": q, "where": where, "by": by,
            "confidence": round(min(c, 0.6) if q is None else c, 2)}
