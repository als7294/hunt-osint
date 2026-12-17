"""A comment thread as facts, for family finding: who says what to the subject, where, and when.

    extract.comments(thread, post=None, subject=None) -> [fact]

thread   comments as posts.py keeps them: {author, handle, account_url, text, posted_at, reply_to, url}
post     the post they're on: {url, posted_at, text} (its url backs a comment without its own)
subject  {"names": [...], "handles": [...]}: whose post this is, so their own replies count and their own words aren't
         read as someone else's

Facts (each with the comment's date as `date`, its words as `quote`, its url):
  relative  {name, handle, account_url, relation, said, possible_minor, slang}: the relation of the COMMENTER to the
            subject. "love you son" from @x → @x is a parent; the subject replying "thanks sis" to @y → @y is a sibling.
            bro/sis/cuz are what friends say too: confidence 0.5, else 0.7. Uses graph's own words (ADDRESSED,
            COMMENT_KIN, RELATIONS), so the family tree and these facts agree.
  birthday  {month, day, wishes, year}: two or more birthday wishes to the subject within a day of each other (or a
            birthday post with wishes under it) give the month and day; the investigator's dead giveaway. "happy 38th" also
            gives an `age` fact as of that date.
  place     a town a comment names, role "mentioned" (places.py), dated.
"""

import re
from collections import Counter
from datetime import date, timedelta

from .. import graph
from . import places as placesmod, text as textmod
from .schema import fact

WISH = re.compile(r"(?i)\b(?:happy\s+(?:(\d{1,3})(?:st|nd|rd|th)\s+)?(?:birthday|bday|b-day|bday)|hbd|feliz\s+(?:(\d{1,3})\s+)?"
                  r"cumplea[ñn]os|feliz cumple|happy belated(?: birthday)?)\b")


INVERSE = {"parent": "child", "child": "parent", "grandparent": "grandchild", "grandchild": "grandparent"}  # else the same
TO_KIN = re.compile(rf"(?i:\b(?:to|for)\s+(?:my|mi|the\s+(?:best|greatest|most\s+\w+|world'?s\s+best))\s+{graph._ADJ})({graph._WORDS})\b")
WISH_KIN = re.compile(rf"(?i:\b(?:hbd|happy\s+b-?day|feliz\s+cumple)[\s,!.]*(?:(?:my|mi)\s+)?)({graph._KIN})\b")
SAID_PLACE = re.compile(r"(?i:\b(?:miss(?:ing)? you|see you|visit(?:ing)?|come (?:back|home)|welcome (?:back|home)|have fun|"
                        r"stay safe|back home)\b[^.!?\n]{0,15}?\b(?:in|to|at)\s+)([A-Z][a-z]+(?: [A-Z][a-z]+)?)")
_POSS_KIN = {**{w: graph.COMMENT_KIN[w] for w in ("son", "daughter", "hijo", "hija", "mijo", "mija", "brother", "sister", "hermano",
                                                  "hermana", "hermanito", "hermanita", "nephew", "niece", "sobrino", "sobrina",
                                                  "cousin", "primo", "prima", "grandson", "granddaughter", "nieto", "nieta",
                                                  "husband", "wife", "hubby", "esposo", "esposa")},
             "boy": ("parent", False), "girl": ("parent", False)}
# "my baby brother all grown up", "that's my boy!", "ese es mi hijo": the commenter calls the subject theirs. Never "my
# son would love this" (the commenter's own son, someone else).
POSS = re.compile(r"(?i)\b(?:my|mi)\s+(?:(?:baby|little|lil|big|twin|younger|older|favorite|fav|only|beautiful|handsome)\s+)*("
                  + "|".join(sorted(_POSS_KIN, key=len, reverse=True)) + r")\b(?!['’]s)(?!\s+(?:would|will|is|was|has|had|loves?|"
                  r"wants?|needs?|can|could|just|and|said|says|gonna|got|thinks?|did|does|tho|too|also|has|plays|works|lives|y|es|"
                  r"está|tiene|va)\b)")
_VOC = "|".join(sorted(map(re.escape, graph.COMMENT_KIN), key=len, reverse=True))
YOU = r"(?:you|you're|youre|ur|u|your|te|tu|tú|estás|estas|eres|look|looking|lookin)"
# a family word said TO them: first, then "you…" ("mijo te ves bien", "cuz you crazy"), or last ("you look great mom")
VOC_START = re.compile(rf"(?i)^\W*({_VOC})\b[\s,!.]*{YOU}\b")
VOC_END = re.compile(rf"(?i)\b{YOU}\b[^.!?\n]{{0,40}}?[\s,]+({_VOC})(?!['’]s)\W*$")
OWN_REPLY = re.compile(rf"(?i)\b(?:love you|luv you|love ya|thank you|thanks|thx|ty|gracias|te quiero|te amo)\s+(?:too|also|tambi[eé]n|so much|"
                       rf"lots)?[\s,!.]*({_VOC})\b|^\W*({_VOC})\b[\s,!.]*$")
SLANG = set(graph._SLANG) | {"boy", "girl"}  # what friends call each other: never family on its own
THATS = re.compile(r"(?i)\b(?:that'?s|that is|thats|this is|ese es|esa es|ese es mi|he'?s|she'?s)\s*$")
BIG_FOLLOWERS, BIG_LIKES = 10000, 500  # an account this big: its commenters are fans
NOT_PLACE = set("monday tuesday wednesday thursday friday saturday sunday january february march april may june july august "
                "september october november december christmas easter church work school home practice the".split())


def _day(s) -> date | None:
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)", str(s or ""))
    try:
        return date(int(m[1]), int(m[2]), int(m[3])) if m else None
    except ValueError:
        return None


def _is(c: dict, subject: dict) -> bool:
    handles = {h.lstrip("@").lower() for h in subject.get("handles") or []}
    names = {" ".join(n.lower().split()) for n in subject.get("names") or []}
    return (c.get("handle") or "").lstrip("@").lower() in handles or " ".join(str(c.get("author") or "").lower().split()) in names


def _to_subject(c: dict, subject: dict) -> bool:
    """A top-level comment on their post, or a reply to them."""
    to = str(c.get("reply_to") or "").lstrip("@").lower()
    return not to or to in {h.lstrip("@").lower() for h in subject.get("handles") or []} or \
        to in {" ".join(n.lower().split()) for n in subject.get("names") or []}


def _family_name(c: dict, subject: dict) -> bool:
    """The commenter's name shares the subject's surname: family, even on a big account."""
    last = {n.split()[-1].lower() for n in subject.get("names") or [] if len(n.split()) > 1}
    name = str(c.get("author") or "").split()
    return bool(last) and len(name) > 1 and name[-1].lower() in last


def comments(thread: list[dict], post: dict | None = None, subject: dict | None = None, size: dict | None = None) -> list[dict]:
    """size: the account's size (collect.account_sizes: followers, likes_typical). On a big account the commenters are
    fans: their "love you bro" is no family, unless they share the subject's surname; the subject's own replies count."""
    post, subject, out = post or {}, subject or {}, []
    size = size or {}
    big = (size.get("followers") or 0) >= BIG_FOLLOWERS or (size.get("likes_typical") or 0) >= BIG_LIKES
    by_name = {}
    for c in thread:
        for k in (c.get("author"), c.get("handle")):
            if k:
                by_name[str(k).lstrip("@").lower()] = c
    wishes = []
    for c in thread:
        said = str(c.get("text") or "")
        if not said.strip():
            continue
        handle = (c.get("handle") or "").lstrip("@")
        who = c.get("author") or (f"@{handle}" if handle else None)
        quote = f"@{handle}: {said}" if handle else f"{who}: {said}" if who else said
        url = c.get("url") or post.get("url") or ""
        when = (c.get("posted_at") or "")[:10] or None
        mine = _is(c, subject)

        def add(f):  # the comment's own permalink when the row has one (comment_url says which), else the post's
            if isinstance(f["value"], dict) and f["kind"] == "relative":
                f["value"]["comment_url"] = c.get("url") or None
            out.append(f | {"url": url, "date": when, "about": "other" if f["kind"] == "relative" else "unknown"})

        m = graph.ADDRESSED.search(said) or WISH_KIN.search(said)
        t = None if m else TO_KIN.search(said)
        kinname = _family_name(c, subject)
        fan_risk = big and not kinname
        if t and who and not mine and _to_subject(c, subject) and not fan_risk:  # "happy bday to my wife": they're the commenter's wife
            role, kind, minor = graph.RELATIONS[t[1].lower()]
            add(fact("relative", {"name": who, "handle": handle or None, "account_url": c.get("account_url"),
                                  "relation": INVERSE.get(kind, kind), "said": t[0].strip(), "possible_minor": False, "slang": False},
                     quote, "comment", "comment", 0.7))
        elif not mine and who and _to_subject(c, subject) and not fan_risk:
            word, said_how, possible = None, None, False
            if m:  # "love you son": what the commenter is to them
                word, said_how = (m[1] or (m[2] if m.re is graph.ADDRESSED else None) or "").lower(), m[0].strip()
            elif (p := POSS.search(said)) and (THATS.search(said[:p.start()]) or kinname):
                # "that's my boy", "ese es mi hijo", or "my baby brother" from someone with their surname. A bare "my
                # sister …" is the commenter's own sister far more often
                word, said_how, possible = p[1].lower(), p[0].strip(), p[1].lower() in ("boy", "girl")
            elif (v := VOC_START.search(said) or VOC_END.search(said)):  # "mijo te ves bien", "you look great mom"
                word, said_how = v[1].lower(), v[0].strip()
            kin = graph.COMMENT_KIN.get(word) or _POSS_KIN.get(word) if word else None
            if kin and (word not in SLANG or kinname):  # bro, sis, cuz, my boy: what friends call each other, unless the name matches
                slang = word in graph._SLANG
                add(fact("relative", {"name": who, "handle": handle or None, "account_url": c.get("account_url"), "relation": kin[0],
                                      "said": said_how, "possible_minor": kin[1], "slang": slang, "possible": possible or None},
                         quote, "comment", "comment", 0.4 if possible else 0.5 if slang else 0.7))
        elif mine and c.get("reply_to"):  # their own reply: "thanks sis", "love you too dad" → the one they answer is family
            r = m if m and m.re is graph.ADDRESSED else OWN_REPLY.search(said) or VOC_END.search(said)
            word = ((r[1] or (r[2] if r.re is not VOC_END and r.lastindex and r.lastindex >= 2 else None)) or "").lower() if r else ""
            other = by_name.get(str(c["reply_to"]).lstrip("@").lower(), {})
            rel = graph.RELATIONS.get(word)
            warm = bool(WISH.search(said) or re.search(r"(?i)\b(love you|luv you|love ya|miss you|proud of you|te quiero|te amo)\b", said))
            # their own "happy bday sis" or "love you bro"; "thanks bro"
            # is what friends say
            if rel and (word not in SLANG or warm or _family_name(other or {"author": c["reply_to"]}, subject)):
                add(fact("relative", {"name": other.get("author") or c["reply_to"], "handle": (other.get("handle") or "").lstrip("@") or None,
                                      "account_url": other.get("account_url"), "relation": rel[1], "said": r[0].strip(),
                                      "possible_minor": rel[2], "slang": word in SLANG, "possible": (word in SLANG) or None},
                         quote, "comment reply", "comment", 0.5 if word in graph._SLANG else 0.75))
        if (w := WISH.search(said)) and not mine and _to_subject(c, subject):
            wishes.append((_day(c.get("posted_at")), int(w[1] or w[2]) if (w[1] or w[2]) else None, quote, url))
        for p in SAID_PLACE.finditer(said):  # "miss you in Plano": a town said with no state
            if p[1].lower() not in NOT_PLACE:
                add(fact("place", {"place": p[1], "city": p[1], "state": None, "role": "mentioned", "date": when}, quote, "comment", "comment", 0.55))
        for f in placesmod.derive(textmod._read(said), "post"):  # a town the comment names
            if f["kind"] == "place":
                f["value"]["date"] = f["value"]["date"] or when
                add({**f, "quote": quote, "where": "comment"})
    out += _birthday(wishes, post)
    return out


def _birthday(wishes: list[tuple], post: dict) -> list[dict]:
    """Two or more wishes within a day of each other (or one under a birthday post on the same day) → the month and day."""
    days = [d for d, *_ in wishes if d]
    if WISH.search(str(post.get("text") or "")) and (pd := _day(post.get("posted_at"))):
        days.append(pd)
    if not days:
        return []
    best, n = max(((d, sum(abs((x - d).days) <= 1 for x in days)) for d in days), key=lambda t: (t[1], -t[0].toordinal()))
    if n < 2:
        return []
    near = [w for w in wishes if w[0] and abs((w[0] - best).days) <= 1]
    on = Counter(w[0] for w in near).most_common(1)[0][0] if near else best  # the day most wishes came on
    first = near[0] if near else (None, None, str(post.get("text") or ""), post.get("url") or "")
    out = [fact("birthday", {"month": on.month, "day": on.day, "wishes": n, "year": on.year}, first[2], "comments: birthday wishes",
                "comment", 0.75 if n >= 3 else 0.6) | {"url": first[3], "date": on.isoformat(), "about": "subject"}]
    for d, age, quote, url in near:  # "happy 38th birthday"
        if age and 1 <= age <= 115:
            out.append(fact("age", age, quote, "comment: birthday wish", "comment", 0.7) | {"url": url, "date": d.isoformat(), "about": "subject"})
            break
    return out
