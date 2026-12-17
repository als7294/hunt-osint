"""Why a post is worth an exhibit, and what it names about the claim.

Exhibits: only posts the claimant is in, or that show or allege an activity or a place ("they took a picture there");
never sunsets, memes or AI pictures with nobody in them.

    reason(post, hits)  -> "subject_in_frame" | "activity" | "place" | None
    place(post)         -> the place the post itself names (its location tag or check-in, a "📍" or "at <Place>"), or ""
    claim_mentions(posts, injury) -> [{post_id, url, date, quote}]: insurance or claim talk in their own captions and
                           speech from the date of loss on (never before), for the report's text only: no screenshot

post: posts.list_posts' shape ({id, url, posted_at, text, extra}); hits: scan's hits on that post (category, who, verdict,
status). Reads what is already there (the scan's face and activity checks, the caption); asks no model.
"""

import re

FACE = {"face", "clear_face", "portrait"}  # scan's picture-of-their-face categories (report.FACE)
NOT_ACTIVITY = FACE | {"about_case"}  # words about the claim are not something the picture shows
# a caption that says what they did: the scan's own activity words, plus everyday ones the investigator reads as an activity
DOING = re.compile(r"(?i)\b(gym|workout|work ?out|lift\w*|deadlift\w*|squat\w*|bench(?:ed)? press|run(?:ning)?|ran|race|marathon|"
                   r"\d+ ?k\b|hik\w*|trail|climb\w*|bik(?:e|ing)|cycl\w*|swim\w*|surf\w*|ski(?:ing)?|snowboard\w*|kayak\w*|"
                   r"fish(?:ing)?|hunt(?:ing)?|golf\w*|tennis|pickleball|basketball|football|soccer|softball|baseball|volleyball|"
                   r"yoga|pilates|danc\w*|concert|festival|moving day|moved|mov(?:e|ing) (?:boxes|furniture)|yard ?work|mow\w*|"
                   r"shovel\w*|roof\w*|build\w*|construction|shift|my job|at work|work(?:ed|ing)? on|road ?trip|vacation|trip|"
                   r"flight|cruise|camping|boat\w*|jet ?ski\w*|riding|ride|drove|driving|played|playing|game day|carry\w*|haul\w*|load(?:ed|ing)?|unload\w*)\b")
PLACE_TAG = re.compile(r"📍\s*([^\n#@]{2,60})")
AT_PLACE = re.compile(r"(?:^|[\s(])(?:at|@ ?the|in)\s+((?:the\s+)?[A-Z][\w'’&.-]*(?:\s+(?:[A-Z][\w'’&.-]*|of|on|the|de|la)){0,5})")
NOT_PLACE = re.compile(r"(?i)^(?:the\s+)?(?:I|me|my|this|that|it|least|last|first|all|home|work|night|morning|lunch|dinner|"
                       r"love|times?|once|mind|bed|church|school|town|line|stock|time|end|moment|general|fact|case|total|"
                       r"january|february|march|april|may|june|july|august|september|october|november|december|"
                       r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)$")
# their own talk of the claim: the insurer, the claim, the adjuster, their lawyer
CLAIM = re.compile(r"(?i)\b(insurance|insurer|adjuster|claims? (?:adjuster|department|number|denied|approved)|my claim|the claim|"
                   r"workers'? ?comp\w*|work comp|comp check|settlement|settle(?:d)?\b|lawsuit|my lawyer|my attorney|"
                   r"personal injury (?:lawyer|attorney|case)|disability (?:check|claim|benefits)|state farm|geico|progressive|"
                   r"allstate|liberty mutual|nationwide|farmers insurance|usaa|travelers|the hartford|sedgwick|gallagher bassett)\b")


def _text(post: dict) -> str:
    x = post.get("extra") or {}
    return " ".join([str(post.get("text") or post.get("caption") or ""), *[str(t) for t in x.get("slide_text") or []]])


def place(post: dict, tagged_only: bool = False) -> str:
    """The place the post itself names, as written: its location tag or check-in first, then a "📍 X" or (not
    tagged_only) "at X" in the caption. Never a guess from the picture. The report's "posted a photo at <place>" takes
    only a tag, a check-in or a pin: the caption's own words are quoted anyway."""
    x = post.get("extra") or {}
    loc = x.get("location") or x.get("place") or ""
    if isinstance(loc, dict):
        loc = loc.get("name") or ""
    if str(loc).strip():
        return str(loc).strip()
    text = _text(post)
    if m := PLACE_TAG.search(text):
        return m[1].strip(" .,!")
    if tagged_only:
        return ""
    for m in AT_PLACE.finditer(text):
        p = re.sub(r"\s+(?:of|on|the|de|la)$", "", m[1].strip(" .,!"))
        if p and not NOT_PLACE.match(p) and len(p) > 2:
            return p
    return ""


def reason(post: dict, hits: list[dict] | None = None) -> str | None:
    """subject_in_frame: the scan saw their face (a face match, or a clear-face pick); activity: the scan saw one, or the
    caption says what they did; place: the post names where it was taken. None: nothing that makes it an exhibit."""
    live = [h for h in hits or [] if h.get("status") != "not relevant"]
    if any(h.get("who") == "him" or h.get("category") in FACE for h in live):
        return "subject_in_frame"
    if any(h.get("category") and h["category"] not in NOT_ACTIVITY and h.get("verdict") not in ("no", "unlikely") for h in live):
        return "activity"
    if DOING.search(_text(post)):
        return "activity"
    if place(post):
        return "place"
    return None


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def claim_mentions(posts: list[dict], injury: str | None) -> list[dict]:
    """Their own words about insurance or the claim, in captions, slides and what their videos say, from the date of loss
    on; with no date of loss, nothing."""
    if not injury:
        return []
    out = []
    for p in posts or []:
        day = str(p.get("posted_at") or "")[:10]
        x = p.get("extra") or {}
        if not day or day < str(injury)[:10] or x.get("by_others"):
            continue
        said = " ".join([_text(p), *[str(t) for t in (x.get("transcripts") or {}).values()]])
        for s in _sentences(said):
            if CLAIM.search(s):
                out.append({"post_id": p.get("id"), "url": p.get("url"), "date": day, "quote": s[:300],
                            "spoken": s not in _text(p)})
                break  # one quote a post: the first sentence that says it
    return sorted(out, key=lambda m: m["date"])


if __name__ == "__main__" or __name__ == "selftest":
    assert reason({"text": "Beautiful sunset tonight"}) is None
    assert reason({"text": "leg day"}, [{"category": "face", "who": "unknown"}]) == "subject_in_frame"
    assert reason({"text": "Saturday hike with the crew"}) == "activity"
    assert reason({"text": "Dinner 📍 Joe's Crab Shack"}) == "place" and place({"text": "Brunch at Lula Cafe today"}) == "Lula Cafe"
    assert reason({"text": "mood", "extra": {"location": {"name": "Clearwater Beach"}}}) == "place"
    assert reason({"text": "no thoughts"}, [{"category": "sport", "verdict": "likely", "status": "not relevant"}]) is None
    m = claim_mentions([{"id": 1, "url": "u1", "posted_at": "2026-03-01", "text": "My insurance is screwing me. Whatever."},
                        {"id": 2, "url": "u2", "posted_at": "2026-01-01", "text": "Called my insurance today"}], "2026-02-01")
    assert m == [{"post_id": 1, "url": "u1", "date": "2026-03-01", "quote": "My insurance is screwing me.", "spoken": False}], m
    assert claim_mentions([{"posted_at": "2026-03-01", "text": "insurance"}], None) == []
    print("ok")
