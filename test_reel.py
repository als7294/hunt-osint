"""Offline self-check for hunt/reel.py and the reel routes: the picture model is a stub (red pictures, blue
pictures, plain ones). Run: uv run python test_reel.py

Everything here is made up.
"""

import atexit
import os
import random
import shutil
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before importing hunt: never touch the real cases
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # nothing is left on the disk

import numpy as np
from PIL import Image

from hunt import posts, reel
from hunt.case import Case

tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, ignore_errors=True)
TINT = {None: (255, 255, 255), "red": (255, 60, 60), "blue": (60, 60, 255)}


def picture(name: str, seed: int, tint: str | None = None) -> Path:
    rnd, top = random.Random(seed), TINT[tint]
    im = Image.new("RGB", (64, 48))
    im.putdata([tuple(rnd.randrange(t) for t in top) for _ in range(64 * 48)])
    im.save(tmp / name)
    return tmp / name


class FakeEmbedder:
    """Three numbers per picture: red, plain, blue. "ladder" reads as red, "jet ski" as blue."""
    made, side, name = 0, 32, reel.MODEL

    def __init__(self, name=reel.MODEL, device=None):
        FakeEmbedder.made += 1

    def images(self, pictures):
        out = []
        for a in pictures:
            r, g, b = a.reshape(-1, 3).mean(axis=0)
            out.append([1, 0, 0] if r > g + 40 else [0, 0, 1] if b > g + 40 else [0, 1, 0])
        return np.array(out, np.float32).reshape(len(out), 3)

    def text(self, texts):
        return np.array([[1, 0, 0] if "ladder" in t.lower() else [0, 0, 1] if "jet ski" in t.lower() else [0.6, 0.6, 0.53]
                         for t in texts], np.float32)

    def close(self):
        pass


reel.Embedder = FakeEmbedder
reel.head = lambda model: None  # no trained head here: every item is matched by its words

case = Case("reel test", purpose="self-check with made-up posts")
case.db.executescript(posts.SCHEMA + posts.EXTRA)
[ladder] = posts.add_files(case, [picture("ladder.jpg", 1, "red")], None, "2026-04-02T10:00:00")
[ski] = posts.add_files(case, [picture("ski.jpg", 2, "blue")], None, "2026-04-03T10:00:00")
[sofa] = posts.add_files(case, [picture("sofa.jpg", 3)], None, "2026-02-01T10:00:00")
case.db.execute("update posts set text = 'Up the ladder again' where id = ?", (sofa,))
all_posts = posts.list_posts(case)
media = [(p, m) for p in all_posts for m in p["media"]]

# Build: every picture once; the index is saved beside case.db and reopened without the model
index, e = reel.Index(case), FakeEmbedder()
stats = reel.build(case, media, e, index)
reel.captions(case, all_posts, e, index)
index.save()
assert stats["media"] == 3 and stats["frames"] == 3 and len(index) == 4 and (case.dir / reel.FILE).exists()
again = reel.Index(case)
assert len(again) == 4 and again.done == {m["id"] for _, m in media} and again.matrix().shape == (4, 3)
assert reel.build(case, media, e, again)["media"] == 0  # nothing is embedded twice
assert len(reel.Index(case, model="another/model")) == 0  # another model's numbers aren't comparable: start again

# Anything typed is a lookup: the red picture for "ladder", the blue one for "jet ski", and the caption that says it
found = reel.search(case, "ladder")
assert [(m["post_id"], m["kind"]) for m in found] == [(ladder, "photo"), (sofa, "caption")], found
assert reel.search(case, "jet ski")[0]["post_id"] == ski and reel.search(case, "  ") == []
made = FakeEmbedder.made
assert reel.search(case, "ladder")[0]["post_id"] == ladder and FakeEmbedder.made == made  # asked before: no model loaded

# Frames close in time are one moment, shown by its best frame; photos stand alone
rows = {"media": np.array([7, 7, 7, 7, 8], np.int32), "post": np.array([1, 1, 1, 1, 2], np.int32),
        "t": np.array([10, 12, 14, 30, -1], np.float32), "kind": np.array([0, 0, 0, 0, 1], np.uint8)}
got = reel.moments(np.array([0.6, 0.9, 0.7, 0.8, 0.5], np.float32), rows, least=0.55)
assert [(m["media_id"], m["t0"], m["t1"], m["t"], m["frames"]) for m in got] == [(7, 10.0, 14.0, 12.0, 3), (7, 30.0, 30.0, 30.0, 1)]

# The head's arithmetic: one linear layer and a sigmoid; with a hidden layer, GELU between
assert np.allclose(reel.apply([(np.array([[2.0, 0, 0]]), np.array([-1.0]))], np.array([[1.0, 0, 0], [0, 1, 0]])),
                   [[0.7311], [0.2689]], atol=1e-3)

# Sound worth transcribing: a clip with a tone has it, a silent clip doesn't
import subprocess  # noqa: E402
for name, src in (("tone.mp4", "sine=frequency=440:duration=3"), ("quiet.mp4", "anullsrc=r=16000:cl=mono")):
    subprocess.run([reel.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x48:d=3", "-f", "lavfi", "-i", src,
                    "-shortest", "-t", "3", str(tmp / name)], check=True)
reel._vad[0] = False  # the loudness gate alone here: the tests below hear this tone through a stand-in whisper
assert reel.voice(tmp / "tone.mp4")[:4] == b"RIFF" and reel.voice(tmp / "quiet.mp4") is None

# The routes' answer: ranked moments with a picture to show, the post's date against the injury, who, children's boxes
from hunt.api2 import reel as api  # noqa: E402
case.set_details(injury_date="2026-03-01", look_for=["ladder"])
out = api.ranked(case, None, 50)
assert [m["post_id"] for m in out["moments"]] == [ladder] and out["indexed"]["media"] == 3
m = out["moments"][0]
assert m["thumb"].startswith(f"/evidence/{case.name}/") and (m["timing"], m["days_after"]) == ("after", 32)
assert m["categories"] == ["ladder"] and m["who"] == "unknown" and m["children"] == [] and m["sentence"] is None
assert m["clip"] is None and m["platform"] == m["source"]  # a photo has nothing to play
# A video moment carries a playable clip: the saved video with the stretch as a media fragment
subprocess.run([reel.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=64x48:d=4", "-pix_fmt", "yuv420p",
                str(tmp / "red.mp4")], check=True)
[vid] = posts.add_files(case, [tmp / "red.mp4"], None, "2026-04-05T10:00:00")
index = reel.Index(case)
reel.build(case, [(p, md) for p in posts.list_posts(case) for md in p["media"]], e, index)
v = next(x for x in api.ranked(case, None, 50)["moments"] if x["post_id"] == vid)
assert v["kind"] == "frame" and v["thumb"].startswith(f"/api/cases/{case.name}/reel/frame?media=")
assert v["clip"].startswith(f"/evidence/{case.name}/") and v["clip"].endswith(f".mp4#t=0.0,{v['t1'] + 2:.1f}"), v["clip"]
# A case with nothing indexed yet (never scanned, the demo case) answers with no moments, not an error
blank = Case("reel blank", purpose="self-check")
blank.db.executescript(posts.SCHEMA + posts.EXTRA)
blank.set_details(look_for=["lifting", "ladder"])
assert api.ranked(blank, None, 50)["moments"] == [] and api.ranked(blank, "ladder", 50)["moments"] == []
# ...and when it has hits (written by an older scan, or the demo's by hand) those are its reel
from hunt import scan  # noqa: E402
[old] = posts.add_files(blank, [picture("old.jpg", 9)], None, "2026-04-02T10:00:00")
p_old = next(p for p in posts.list_posts(blank) if p["id"] == old)
scan._hit(blank, lambda e: None, p_old, p_old["media"][0], "lifting", "A person carrying a box", None, None, 0.7, "2026-03-01",
          p_old["media"][0]["file"])
[only] = api.ranked(blank, None, 50)["moments"]
assert (only["post_id"], only["categories"], only["sentence"], only["verdict"]) == (old, ["lifting"], "A person carrying a box", "likely")
assert only["hit_id"] and only["thumb"].startswith(f"/evidence/{blank.name}/")
# A clear-face picture the scan kept is a moment of its own, shown by the kept frame; it never lends its sentence to another
p_vid = next(p for p in posts.list_posts(case) if p["id"] == vid)
kept = case._store((tmp / "ladder.jpg").read_bytes(), "jpg")[1]
scan._hit(case, lambda e: None, p_vid, p_vid["media"][0], scan.FACE, "A clear, front-on view of the face", 1.0, 1.0, 0.8, "2026-03-01", kept)
both = [x for x in api.ranked(case, None, 50)["moments"] if x["post_id"] == vid]
face_m, red_m = next(x for x in both if x["categories"] == [scan.FACE]), next(x for x in both if x["categories"] != [scan.FACE])
assert face_m["thumb"] == f"/evidence/{case.name}/{Path(kept).name}" and face_m["sentence"].startswith("A clear") and face_m["who_text"] is None
assert red_m["sentence"] is None and red_m["thumb"].startswith(f"/api/cases/{case.name}/reel/frame")
# What is said in a video: transcribed with times, a keyword in it read by the model, then a moment with the quote
import asyncio, types  # noqa: E402, E401
from hunt import vlm  # noqa: E402
[talk] = posts.add_files(case, [tmp / "tone.mp4"], None, "2026-04-06T10:00:00")
p_talk = next(p for p in posts.list_posts(case) if p["id"] == talk)
vlm.WHISPER_HOST = "http://stub"


async def heard(wav):
    return ("Hola a todos. Me duele la espalda desde el accidente. Mi abogado dice que la demanda sigue.",
            [[0.0, " Hola a todos."], [1.0, " Me duele la espalda desde el"], [1.6, " accidente."], [2.0, " Mi abogado dice que la demanda sigue."]], "es")


async def english(lines):
    return [f"(in English) {line}" for line in lines]


async def yes(caption, questions):
    return {k: "yes" for k in questions}
vlm.transcribe, vlm.says, vlm.translate = heard, yes, english
cats = scan.categories(scan.wanted(case, ["ladder"]))
assert list(cats)[0] == scan.ABOUT and not cats[scan.ABOUT]["prompts"]  # always looked for, first, in words only
# Filed as about the claim only when the words name something of it, from her restrictions text: with none typed,
# "me duele ... el accidente ... la demanda" is not enough
assert scan.claim_terms("Lower back (espalda) injury; no lifting over 10 lbs") == ["lowe", "back", "espa", "inju", "lift"]
assert not scan._names_claim("my back hurts", {}) and scan._names_claim("Me duele la espalda", {"claim": ["espa"]})
asyncio.run(scan._spoken(case, [(p_talk, p_talk["media"][0])], cats, "2026-03-01", lambda e: None,
                         types.SimpleNamespace(found=0), {"unavailable": None, "waiting": set(), "claim": []}))
assert not [h for h in scan.hits(case) if h["post_id"] == talk and h["category"] == scan.ABOUT]
case.db.execute("delete from post_extra where post_id = ?", (talk,))  # read again, now for a case with restrictions
asyncio.run(scan._spoken(case, [(p_talk, p_talk["media"][0])], cats, "2026-03-01", lambda e: None,
                         types.SimpleNamespace(found=0), {"unavailable": None, "waiting": set(),
                                                          "claim": scan.claim_terms("Lower back (espalda) injury; no lifting over 10 lbs")}))
[said] = [h for h in scan.hits(case) if h["post_id"] == talk]
assert (said["category"], said["t0"], said["lang"], said["media_kind"]) == (scan.ABOUT, 1.0, "es", "video"), said
assert said["what"] == f"{scan.SAID} “Me duele la espalda desde el accidente.”" and said["file"].endswith(".jpg")  # the frame kept
# only the sentence that names the claim's details (the back) is quoted: the lawyer sentence names nothing of it
assert said["quotes"] == [{"t": 1.0, "text": "Me duele la espalda desde el accidente.", "end": 2.0, "translation": "(in English) Me duele la espalda desde el accidente."}]
assert (said["t0"], said["t1"]) == (1.0, 2.0)  # the moment runs to the end of the sentence
assert (said["said"], said["said_at"]) == ("Me duele la espalda desde el accidente.", 1.0)  # the whole sentence, for the report
cut = [[3.0, " So yeah."], [40.5, " Ever since the"], [42.0, " accident my back has been kil"], [44.1, "ling me."], [47.0, " Anyway."]]
assert scan._sentences(cut) == [(3.0, "So yeah.", 40.5), (40.5, "Ever since the accident my back has been killing me.", 47.0),
                                (47.0, "Anyway.", None)]  # lines cut mid-sentence and mid-word are made whole, as said
assert scan._sentences([[0.0, "Hola."], [1.0, "Me duele"], [2.0, "la espalda."]])[1] == (1.0, "Me duele la espalda.", None)  # trimmed lines get a space
kept_extra = next(p for p in posts.list_posts(case) if p["id"] == talk)["extra"]
assert kept_extra["transcript_times"][str(p_talk["media"][0]["id"])][1] == [1.0, " Me duele la espalda desde el"] and kept_extra["transcript_lang"] == {str(p_talk["media"][0]["id"]): "es"}
case.db.execute("update posts set text = 'Six months since the accident and my lawyer finally called' where id = ?", (sofa,))
scan._hit(case, lambda e: None, next(p for p in posts.list_posts(case) if p["id"] == sofa), None, scan.ABOUT,
          "Caption: “Six months since the accident and my lawyer finally called”", None, None, 0.7, "2026-03-01", None)
whole = api.ranked(case, None, 50)
first, second = whole["moments"][:2]  # their own words come first, newest day first: the video, then the caption
assert (first["post_id"], first["categories"], first["quote_t"], first["day"]) == (talk, [scan.ABOUT, "talks"], 1.0, "2026-04-06"), first
assert first["quote"] == "Me duele la espalda desde el accidente." and first["quote_translation"].startswith("(in English)") and len(first["quotes"]) == 1
assert first["clip"].endswith("#t=0.0,4.0") and first["thumb"].startswith(f"/evidence/{case.name}/") and first["lang"] == "es"
assert (second["post_id"], second["categories"], second["kind"], second["quote"]) == (sofa, [scan.ABOUT], "caption", None), second
assert second["caption"] == "Six months since the accident and my lawyer finally called" and face_m["quote"] is None
c_ = whole["counts"]
assert (c_["all"], c_["talks"], c_[scan.ABOUT], c_["injury_talks"], c_["face"]) == (len(whole["moments"]), 1, 2, 2, 1) and c_["activity"] == 0, c_
assert whole["days"][0] == {"day": "2026-04-06", "moments": 1, scan.ABOUT: 1} and sum(x["moments"] for x in whole["days"]) == c_["all"], whole["days"]
assert scan.hits(case)[0]["clear_face"] in (True, False) and next(h for h in scan.hits(case) if h["category"] == scan.FACE)["clear_face"] is True
case.db.execute("update posts set text = 'Up the ladder again' where id = ?", (sofa,))
case.db.execute("delete from hits where post_id = ? and category = ?", (sofa, scan.ABOUT))
# Her window: with a date of loss, what came after it first; with none, the last six months first
from datetime import date, timedelta  # noqa: E402
case.set_details(injury_date=None, look_for=["ladder", "jet ski"])
case.db.execute("update posts set posted_at = ? where id = ?", ((date.today() - timedelta(days=20)).isoformat() + "T10:00:00", ski))
case.db.execute("update posts set posted_at = '2019-05-01T10:00:00' where id = ?", (ladder,))
order = [m["post_id"] for m in api.ranked(case, None, 50)["moments"] if m["post_id"] in (ski, ladder)]
assert order == [ski, ladder], order  # the three-week-old picture before the 2019 one, whatever their scores
# the investigator's order: what is seen in her window, then the pictures kept for a clear face, then everything from before
tiers = list(dict.fromkeys("face" if m["categories"] == [scan.FACE] else m["post_id"] for m in api.ranked(case, None, 50)["moments"]
                           if m["post_id"] in (ski, ladder) or m["categories"] == [scan.FACE]))
assert tiers == [ski, "face", ladder], tiers
typed = api.ranked(case, "jet ski", 50)
assert typed["q"] == "jet ski" and typed["moments"][0]["post_id"] == ski
assert {r.path for r in api.ROUTES} == {"/api/cases/{slug}/reel", "/api/cases/{slug}/reel/search", "/api/cases/{slug}/reel/frame"}
print("ok")

# No speech, no whisper: a loud tone (music, a dance) is not sent to be transcribed when the voice detector is here;
# without it (offline, never fetched) every loud video is, as before, so nothing is lost
import subprocess as _sp  # noqa: E402

tone = tmp / "tone_only.m4a"
_sp.run([reel.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=6", str(tone)], check=True)
reel._vad[0] = None  # the real detector now, when it can be had
if reel._vad_session():
    assert reel.voice(tone) is None and reel.speech_seconds(np.zeros(16000 * 3, np.int16)) == 0.0
else:
    print("voice detector not fetched here: only the fallback is checked")
had, reel._vad[0] = reel._vad[0], False
assert reel.voice(tone) is not None and reel.speech_seconds(np.zeros(16000, np.int16)) is None  # the loudness gate alone
reel._vad[0] = had
print("ok")
