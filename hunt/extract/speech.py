"""What is said aloud in a video, as facts with the second it is said: from the transcript the footage scan already
keeps (post_extra.transcripts / transcript_times, whisper's lines), never a second speech-to-text.

    extract.transcript(lines, url="", posted_at=None, lang=None) -> [fact]
    extract.transcripts(post_extra, url="", posted_at=None) -> [fact]     every video of one post

lines   [[second, text], ...] as scan keeps them; joined into whole sentences with scan's own _sentences()
Each fact: quote = the whole sentence as said, where = "video 1:42" (and `at`: the second), date = the post's date.
  activity  {category, label, words}: scan's own category keywords (lifting, activity, sport, injury, other_job ...)
            heard in the sentence, the words as said, and first_person when the speaker says I / we / me / my. Describe,
            never interpret: what was said, not what was done.
  relative  {name, relation}: "me and my brother Jake" (graph's relation words), about "other"
  place, date, employer, age, birthday, email, phone: the text readers on each sentence, plus "here in X" / "back in X"
"""

import re

from .. import graph
from . import places as placesmod, text as textmod
from .schema import fact

FIRST = re.compile(r"(?i)\b(i|i'm|i've|i'll|i'd|me|my|we|we're|we've|us|our|yo|me|mi|mis|nosotros)\b")
HERE_IN = re.compile(r"\b(?i:here in|back in|down in|up in|out in|over in|live in|living in|we're in|i'm in|aqui en|aquí en)\s+"
                     r"([A-Z][a-z]+(?: [A-Z][a-z]+)?)")
SAID_DATE = re.compile(rf"\b({textmod.MONTH} \d{{1,2}}(?:st|nd|rd|th)?(?:,? \d{{4}})?|\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?)\b")


def _clock(t) -> str:
    t = int(float(t or 0))
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def transcript(lines: list, url: str = "", posted_at: str | None = None, lang: str | None = None) -> list[dict]:
    from .. import scan  # its keywords and sentence joiner, so the scan and these facts never disagree
    out = []
    for start, sentence, _ in scan._sentences([(float(t), str(x)) for t, x in lines or [] if str(x).strip()]):
        where, extra = f"video {_clock(start)}", {"url": url, "at": round(float(start), 1), "date": (posted_at or "")[:10] or None}

        def add(f, about="unknown"):
            out.append({**f, "quote": sentence[:300], "where": where, "about": f.get("about", about), **extra})
        first = bool(FIRST.search(sentence))
        for key, cat in scan.CATEGORIES.items():
            hits = [m.group(0) for rx in cat.get("keywords") or [] for m in re.finditer(rf"(?i)\b{rx}\b", sentence)]
            if hits:
                add(fact("activity", {"category": key, "label": cat["label"], "words": list(dict.fromkeys(hits)),
                                      "first_person": first}, sentence, where, "speech", 0.7))
        for m in graph.POSSESSIVE.finditer(sentence):  # "my brother Jake", "mi hermana Rosa"
            if m[2]:
                add(fact("relative", {"name": m[2], "relation": graph.RELATIONS[m[1].lower()][0]}, sentence, where, "speech", 0.65), "other")
        for f in placesmod.derive(textmod._read(sentence), "post"):
            if f["kind"] in ("place", "employer", "age", "birthday", "email", "phone", "alias", "school", "home"):
                add({**f, "by": "speech", "confidence": min(f["confidence"], 0.65)})
        for m in HERE_IN.finditer(sentence):
            add(fact("place", {"place": m[1], "city": m[1], "state": None, "role": "mentioned", "date": extra["date"]},
                     sentence, where, "speech", 0.55))
        for m in SAID_DATE.finditer(sentence):  # a date said aloud: with its year as ISO, else month and day
            d = textmod.iso(re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", m[1]))
            mo = re.match(rf"({textmod.MONTH})\s+(\d{{1,2}})", m[1])
            v = {"iso": d} if d else {"month": textmod.MONTHS[mo[1][:3].lower()], "day": int(mo[2])} if mo else None
            if v:
                add(fact("date", {**v, "words": m[1]}, sentence, where, "speech", 0.6))
    return out


def transcripts(post_extra: dict, url: str = "", posted_at: str | None = None) -> list[dict]:
    """Every transcribed video of one post (post_extra as scan keeps it), each fact with its media id."""
    times, langs = post_extra.get("transcript_times") or {}, post_extra.get("transcript_lang") or {}
    return [{**f, "media_id": key} for key, lines in times.items()
            for f in transcript(lines, url=url, posted_at=posted_at, lang=langs.get(key))]
