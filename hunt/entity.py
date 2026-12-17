"""Entity resolution: one person across many accounts, the way people-search engines tie a name and a place to
one record, but explainably.

Accounts that share an independent identifier have one owner:
  - the same profile photo (photo.dhash of the stored avatars);
  - one links to or names the other, the same email or Gravatar, or the same personal website (graph.build);
  - the same phone number, from a phone field or written in the bio (match.phones: never an ID or a URL's digits);
  - the same distinctive display name: six letters or more, rare across the case, never part of a handle (the
    account's own, or the subject's, or its letters: "ALS" for example-user is just the handle), never the subject's own name (already
    counted, and every namesake shows it).
Two URLs of one account (tiktok.com/@x and tiktok.com/@x?lang=en) are a duplicate, not a tie.
An account tied this way to one already locked (likely or better, or confirmed by the investigator) gets that as
a named reason, "same profile photo as Chess.com (very likely)", weighed by how independent the tie is.

Never circular:
  - one pass over the first ratings, as build's photo pass was: a lock this pass gives can't lock anything else;
  - a tie counts only between two different accounts, and never through a seed taken from the receiving account
    (case.derived());
  - an account showing a real name that conflicts with the subject's ("Kevin Smith" against "Dorian Vell") is
    cut out of every cluster: it neither gets nor passes anything;
  - at most two hops, the second at half weight and only over a strong tie (never a display name), so a chain
    can't run on.
"""

import re
from collections import Counter

from . import graph, match, photo, pivot

# bits a tie passes, by kind (log2 m/u, as match.py's): the same photo as build's photo pass gave; a link or named
# account as graph.BITS; the same phone or email near-unique; a rare shared display name less, as namesakes exist.
BITS = {"avatar": match.bits(0.5, 0.0005),  # one photo on two accounts: near-unique (a re-post or stock picture is the risk);
        # it must outweigh a people search's crowd (1 in ~4,000 "Dorian Vell"s) once she has chosen the other account
        "link": graph.BITS["link"][0], "website": graph.BITS["website"][0],
        "email": graph.BITS["email"][0], "gravatar": graph.BITS["gravatar"][0], "phone": match.bits(0.9, 0.0001),
        "name": match.bits(0.5, 0.02), "handle": match.bits(0.6, 0.25),
        # the owner, 12-05: "some people have completely different pfps", so other independent ties, none deciding alone:
        "family": match.bits(0.6, 0.1),  # one username family: dorianvell_media / dorianvellmedia2 (never the bare name)
        "bio": match.bits(0.6, 0.05),  # a five-word phrase both bios share
        "people": match.bits(0.7, 0.01)}  # two or more of the same people in both friends or followers lists  # a shared handle is one weak channel (search.tier), never a verdict
TAG = {"family": "username", "bio": "bio", "people": "circle", "handle": "username", "avatar": "photo", "link": "link", "website": "link", "email": "email", "gravatar": "email", "phone": "phone",
       "name": "name"}
WHAT = {"family": "a username of the same family as", "bio": "the same bio phrase as",
        "people": "the same people in its friends or followers as", "handle": "the same rare username as", "avatar": "same profile photo as", "link": "linked with", "website": "the same personal website as",
        "email": "the same email as", "gravatar": "the same Gravatar as", "phone": "the same phone number as",
        "name": "the same rare display name as"}
SAME_PHOTO = 10  # dHash bits two profile pictures may differ by and still be one photo: each platform crops and
# recompresses its own way (his Facebook and Instagram pictures: 6 apart); different photos land ~30 apart
FLOOR = 0.2  # accounts below this (namesakes) neither get nor pass anything: keeps build() quick on a big case
RARE = 3  # a display name on at most this many accounts in the case is distinctive...
LONG = 6  # ...and at least this long (letters and digits): initials and fragments match strangers


def corroborate(candidates: list[dict], faces: dict[str, str], subject: list, derived: dict[str, str] | None = None,
                in_person=None) -> dict[str, list[tuple[float, str, str]]]:
    """Per candidate URL, (bits, tag, reason) for match.score's `extra`: its ties to accounts already locked.

    `candidates` are build()'s, rated once; `faces` maps a candidate's URL to its stored avatar's dHash; `subject`
    is the case's seeds; `derived` is case.derived(); `in_person` is search.in_person (passed in: search imports this).
    """
    from .search import in_person as default
    in_person = in_person or default
    # The investigator's own call anchors: once she confirms an account, every account sharing its picture or its rare
    # handle is in the pool too, however low it scored alone (a name-search hit, a handle-only hit on a small site).
    confirmed = [c for c in candidates if c.get("decision") == "him"]
    theirs = {_own_handle(c) for c in confirmed} - {""}
    # and any account whose picture is a locked account's picture, however low it ranks: a Facebook people search's
    # 149th "Dorian Vell" whose photo is his Instagram's (live: 6 of 64 bits apart) is his, not one more namesake
    locked = [faces[c["url"]] for c in candidates if c["url"] in faces and c.get("decision") != "not him" and in_person(c)]
    # and, with no photo at all, any account sharing her chosen account's username family, a bio phrase or friends
    names = {match._alnum(s.value) for s in subject if s.kind == "name"}
    chosen = [_keys(c) for c in confirmed]
    pool = [c for c in candidates if c.get("decision") != "not him" and not _conflicting(c)
            and (in_person(c) or c["probability"] >= FLOOR or confirmed and (c["url"] in faces or _own_handle(c) in theirs)
                 or c["url"] in faces and any(photo.same_image(faces[c["url"]], h, SAME_PHOTO) for h in locked)
                 or chosen and _shared(_keys(c), chosen, names))]
    if len(pool) < 2:
        return {}
    by_url = {match.norm_url(c["url"]): c for c in pool}
    edges = _edges(pool, candidates, faces, subject)
    anchors = {u for u, c in by_url.items() if in_person(c)}
    near = {}  # url -> [(anchor url, kinds along the path, the account in between or None)]
    for a in anchors:
        for b, kind in edges.get(a, []):
            if b not in anchors and _independent(by_url[a], b, derived) \
                    and (kind != "link" or _vouched(by_url[a], by_url[b], subject, derived)):
                near.setdefault(b, []).append((a, kind, None))
    for a in (match.norm_url(c["url"]) for c in confirmed):  # her call: the same rare handle on another site
        if a not in by_url or not (h := _own_handle(by_url[a])) or match.username_u(h)[0] >= match.COMMON:
            continue
        for b, c in by_url.items():
            shown = match._alnum(next((str(c["attrs"][k]) for k in ("fullname", "name") if c["attrs"].get(k)), ""))
            if b not in anchors and h in (_own_handle(c), shown) and _platform(c) != _platform(by_url[a]) \
                    and _independent(by_url[a], b, derived):  # the same handle, or her handle as its display name
                near.setdefault(b, []).append((a, "handle", None))
    for b in list(near):  # a second hop, at half weight, only from a first-hop account, only over a strong tie
        for c, kind in edges.get(b, []):
            if kind not in ("name", "family", "bio") and c not in anchors and c not in near and c != b \
                    and _independent(by_url[b], c, derived):
                a, first, _ = max(near[b], key=lambda t: BITS[t[1]])
                near.setdefault(c, []).append((a, kind, b))
    out = {}
    for b, ties in near.items():
        reasons = {}
        for a, kind, via in ties:
            w = BITS[kind] / (2 if via else 1)
            anchor = by_url[a]
            # What Hunt may say: never that an account is theirs; her pick is "the chosen account"
            said = lambda c: f"the chosen {c['site']} account" if c.get("decision") == "him" else \
                f"the {c['site']} account, another possible account"
            why = f"{WHAT[kind]} {said(by_url[via]) if via else said(anchor)}"
            why += f", which is tied to {said(anchor)}" if via else ""
            if w > reasons.get(kind, (0,))[0]:  # one reason per kind of tie: the strongest
                reasons[kind] = (w, TAG[kind], why)
        out[by_url[b]["url"]] = sorted(reasons.values(), key=lambda r: -r[0])
    return out


def _edges(pool: list[dict], everyone: list[dict], faces: dict[str, str], subject: list) -> dict[str, list]:
    """url -> [(other url, kind)] for the strong ties between accounts in the pool."""
    norm = {match.norm_url(c["url"]): c for c in pool}
    dh = {match.norm_url(u): h for u, h in faces.items()}
    same = {frozenset((a, b)): None for a in norm for b in norm if a < b and a in dh and b in dh
            and photo.same_image(dh[a], dh[b], SAME_PHOTO)}
    out = {}
    nodes = {n["id"]: n for n in graph.build(pool, {})["nodes"]}
    one = lambda a, b: nodes[a]["platform"] == nodes[b]["platform"] and nodes[a]["handle"].lower() == nodes[b]["handle"].lower()

    def add(a, b, kind):
        if not one(a, b):  # two URLs of one account are a duplicate, not a tie
            out.setdefault(a, []).append((b, kind))
            out.setdefault(b, []).append((a, kind))
    for e in graph.build(pool, same)["edges"]:
        if e["strong"]:
            add(e["a"], e["b"], e["kind"])
    phones = {}
    for u, c in norm.items():
        for n in match.phones(c["attrs"]):
            phones.setdefault(n, set()).add(u)
    for us in phones.values():
        for a in us:
            for b in us:
                if a < b:
                    add(a, b, "phone")
    # A distinctive display name: rare across the whole case, not the account's own handle, not the subject's
    # own name or handle (those already count, and namesakes share them)
    theirs = {match._alnum(s.value) for s in subject if s.kind in ("name", "username")}
    handles = theirs | {match._alnum(n["handle"]) for n in nodes.values()}
    shown = {match.norm_url(c["url"]): _display(c) for c in everyone}
    count = Counter(n for n in shown.values() if n)
    named = {}
    names = [s.value for s in subject if s.kind == "name"]
    for u in norm:
        if (n := shown.get(u)) and len(n) >= LONG and count[n] <= RARE and n not in theirs \
                and not any(n in h or h in n or n == re.sub(r"\d", "", h) for h in handles if h) \
                and not _their_name(norm[u], names):
            named.setdefault(n, []).append(u)
    for us in named.values():
        for a in us:
            for b in us:
                if a < b:
                    add(a, b, "name")
    # username family, bio phrase, people in common: each its own channel (search.tier), between different platforms
    names = {match._alnum(s.value) for s in subject if s.kind == "name"}
    k = {u: _keys(c) for u, c in norm.items()}
    order = sorted(norm)
    for i, a in enumerate(order):
        for b in order[i + 1:]:
            for kind in _shared(k[a], [k[b]], names):
                add(a, b, kind)
    return out


def _keys(c: dict) -> dict:
    """What a no-avatar tie compares: platform, handle, its family stem, bio phrases, people in its lists."""
    return {"platform": _platform(c), "handle": _own_handle(c), "stem": _stem(_own_handle(c)),
            "bio": _grams(" ".join(str(c["attrs"].get(k) or "") for k in match.BIO_KEYS)),
            "people": {_who(e) for k in ("friends", "followers", "following") if isinstance(c["attrs"].get(k), list)
                       for e in c["attrs"][k]} - {""}}


def _shared(a: dict, others: list[dict], names: set[str]) -> list[str]:
    """The kinds of no-avatar tie between account a and any of others on another platform."""
    out = []
    for b in others:
        if a["platform"] == b["platform"]:
            continue
        short, long_ = sorted((a["handle"], b["handle"]), key=len)
        if a["stem"] and a["stem"] == b["stem"] and len(a["stem"]) >= 6 and a["stem"] not in names \
                and a["handle"] != b["handle"]:  # the very same handle is the handle again, not a family
            out.append("family")
        elif len(short) >= 6 and short not in names and long_ != short and long_.startswith(short) \
                and not long_[len(short):].isdigit() and match.username_u(short)[0] < match.COMMON:
            # glendalopez19 → glendalopez19media: more than the name, and more than another number (…hayes4 → …hayes42)
            out.append("family")
        if a["bio"] & b["bio"]:
            out.append("bio")
        # shared people in friends/followers: search.list_overlap, weighed by how rare each one is (not counted here too)
    return list(dict.fromkeys(out))


SUFFIX = re.compile(r"(?:official|media|tv|real|the|hq|films?|photo(?:graphy)?|tech|music|art|studio|dev|\d+)+$")


def _stem(handle: str) -> str:
    """A handle's family: letters and digits, its creator suffix and numbers cut ("dorianvell_media2" → "dorianvell";
    "vellmedia" → "vellm")."""
    h = match._alnum(handle or "")
    return SUFFIX.sub("", h) or h


COMMON_BIO = set("the and for with from this that your you are our its his her them they have love life live just "
                 "follow link below here more about".split())


def _grams(text: str, n: int = 5) -> set[tuple]:
    """Five-word runs of a bio, lowercase, ignoring runs of only everyday words: a copied phrase, not a shared cliché."""
    w = re.findall(r"[a-z0-9']+", text.lower())
    return {g for g in zip(*(w[i:] for i in range(n))) if sum(x not in COMMON_BIO and len(x) > 2 for x in g) >= 3}


def _who(entry) -> str:
    """One friends-list entry as a comparable key: its profile address, else its handle or name."""
    if isinstance(entry, dict):
        entry = entry.get("url") or entry.get("username") or entry.get("handle") or entry.get("name") or ""
    s = str(entry).strip().lower()
    return match.norm_url(s) if "/" in s else s


def _their_name(c: dict, names: list[str]) -> bool:
    """Its display name is a form of the subject's own name ("R. Manning" for Richard Manning): every namesake with that
    initial shows it, so two of them sharing it is no tie (eval/cases_hard initial: a namesake rose to 99.5% on it)."""
    shown = next((str(c["attrs"][k]) for k in ("fullname", "name") if c["attrs"].get(k)), "")
    return any((r := match.compare_names(shown, n)) and r[0] > 0 for n in names)


def _vouched(anchor: dict, other: dict, subject: list, derived: dict[str, str] | None = None) -> bool:
    """Does a link between a locked account and another say they're one person? Only if the other links back, the
    locked one names it as its own ("ig: x", a twitter_username field), or its handle carries the subject's name or a
    handle of theirs. A one-way link is often to someone else (an employer, a brand: the owner's TikTok → 'iconfactory')."""
    mine, theirs = _own_handle(anchor), _own_handle(other)
    back = any(f["kind"] == "username" and match._alnum(f["value"]) == mine or f["kind"] == "url"
               and match.norm_url(f["value"]) == match.norm_url(anchor["url"]) for f in pivot.facts(other["attrs"], other["url"]))
    labelled = any(f["kind"] == "username" and match._alnum(f["value"]) == theirs and f["how"].startswith("names the ")
                   for f in pivot.facts(anchor["attrs"], anchor["url"]))
    lead = lambda v: str((derived or {}).get(v.lower(), "")).startswith("lead:")  # a lead handle isn't theirs
    words = {match._alnum(s.value) for s in subject if s.kind == "username" and not lead(s.value)} | \
        {w for s in subject if s.kind == "name" for w in pivot._words(s.value) if len(w) >= 4}
    related = bool(theirs) and any(w and len(w) >= 4 and (w in theirs or len(theirs) >= 4 and theirs in w) for w in words)
    return back or labelled or related


def _own_handle(c: dict) -> str:
    """The account's handle, letters and digits only ('' when its address names none)."""
    return match._alnum((c["seed"]["value"] if c["seed"]["kind"] == "username" else match._handle(c["url"])) or "")


def _platform(c: dict) -> str:
    from urllib.parse import urlparse
    return (urlparse(match.norm_url(c["url"])).hostname or "").split(".")[-2:][0]


def _display(c: dict) -> str:
    """The account's display name, letters and digits only, or "" if it only echoes its own handle."""
    handle = c["seed"]["value"] if c["seed"]["kind"] == "username" else match._handle(c["url"]) or ""
    name = next((str(c["attrs"][k]) for k in ("fullname", "name") if c["attrs"].get(k)), "")
    n = match._alnum(name)
    return "" if not n or n == match._alnum(handle) or len(n) < 3 else n


def _conflicting(c: dict) -> bool:
    """It shows a real name that conflicts with the subject's: cut out of every cluster."""
    return any(t == "name" and r.startswith("-") for r, t in zip(c.get("reasons", []), c.get("tags", [])))


def _independent(giver: dict, receiver: str, derived: dict[str, str] | None) -> bool:
    """False if the giver's own rating leans on a seed taken from the receiving account."""
    from_it = [v for v, src in (derived or {}).items() if match.norm_url(src.removeprefix("lead:").removeprefix("link:")) == receiver]
    said = " ".join(r for r in giver.get("reasons", []) if r.startswith("+")).lower()
    return not any(v in said for v in from_it)
