"""Offline self-check for the two identity clues the footage side gives the search: face.gallery() / face.check()
(the subject's face learned from their own posts) and similar.crossposts() (the same post on two accounts).
The models are stood in for: a red picture is one person's face, a blue one another's. Run: uv run python test_gallery.py

Everything here is made up.
"""

import hashlib
import atexit
import os
import random
import shutil
import tempfile
import types
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before importing hunt: never touch the real cases
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # nothing is left on the disk

import numpy as np
from PIL import Image

from hunt import face, posts, reel, similar
from hunt.case import Case

tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, ignore_errors=True)
TINT = {None: (255, 255, 255), "red": (255, 60, 60), "blue": (60, 60, 255)}
ME, PAGE = "https://www.tiktok.com/@examplehandle", "https://www.facebook.com/example.page"


def picture(name: str, seed: int, tint: str | None = None) -> Path:
    rnd, top = random.Random(seed), TINT[tint]
    im = Image.new("RGB", (96, 72))
    im.putdata([tuple(rnd.randrange(t) for t in top) for _ in range(96 * 72)])
    im.save(tmp / name)
    return tmp / name


def who(rgb) -> int | None:  # 0: the red person, 1: the blue one, None: no face in the picture
    r, g, b = np.asarray(rgb).reshape(-1, 3).mean(axis=0)
    return 0 if r > g + 40 else 1 if b > g + 40 else None


def vector(rgb) -> np.ndarray:  # a person's direction, plus a little that differs per picture
    noise = np.random.default_rng(int(hashlib.sha1(np.asarray(rgb).tobytes()).hexdigest()[:8], 16)).normal(size=510)
    v = np.concatenate([np.eye(2)[who(rgb)], 0.4 * noise / np.linalg.norm(noise)])
    return v / np.linalg.norm(v)


# The detector, the child check and the embedder, stood in for
real_gate = face._gate
face._cv2 = lambda: types.SimpleNamespace(FaceDetectorYN=types.SimpleNamespace(create=lambda *a: None))
face._path = lambda model: ""
def detect(cv2, det, rgb):  # one face per picture; a picture whose halves differ shows two people side by side
    if who(rgb[:, :48]) != who(rgb[:, 48:]):
        return [np.array([x, 8, 40, 60] + [0] * 10 + [0.99], np.float32) for x in (0, 48) if who(rgb[:, x:x + 48]) is not None]
    return [] if who(rgb) is None else [np.array([8, 8, 60, 60] + [0] * 10 + [0.99], np.float32)]


face._detect = detect
face._align = lambda cv2, rgb, x: (rgb if x[2] == 60 else rgb[:, int(x[0]):int(x[0]) + 48],
                                   {"face_px": 60, "detector": 0.99, "yaw": 0, "sharpness": 150})
# ...the red person reads 24 years old, the blue one 78
face._gate = lambda faces: [f["quality"].update(child=0.0, not_real=0.0, age=78 if who(f["aligned"]) else 24) for f in faces]
face._embed = lambda faces: {id(f): vector(f["aligned"]) for f in faces}

case = Case("gallery test", purpose="self-check with made-up posts")
case.db.executescript(posts.SCHEMA + posts.EXTRA)


def post(file: Path, account: str, n: int, text: str = "") -> int:
    [pid] = posts.add_files(case, [file], "TikTok", f"2026-04-{n:02d}T10:00:00")
    case.db.execute("update posts set account_url = ?, url = ?, text = ?, origin = 'fetched' where id = ?",
                    (account, f"{account}/video/{n}", text, pid))
    return pid


for n in range(1, 7):  # six posts of her own face, two with a friend, one of a view
    post(picture(f"me{n}.jpg", n, "red"), ME, n, "Unboxing the new standing desk and wiring up both monitors" if n == 1 else "")
for n in (7, 8):
    post(picture(f"friend{n}.jpg", n, "blue"), ME, n)
post(picture("view.jpg", 9), ME, 9)
post(picture("other.jpg", 10, "blue"), PAGE, 10)  # another account's post: never part of her gallery
case.decide(ME, "him")

# The subject's face: the one in the most posts of the confirmed account; the friend's and the other account's aren't it
g = face.gallery(case)
assert g["found"] and (g["posts"], g["of"], g["faces"]) == (6, 8, 8), g
assert g["embeddings"].shape == (7, 512), g["embeddings"].shape  # the centre of the six, then each of them
assert (case.dir / g["crop"]).is_file() and g["accounts"] == [ME], g["accounts"]
assert face.gallery(case) is g  # asked again: nothing is detected or embedded twice
assert len(g["clearest"]) == 6 and {c["post_id"] for c in g["clearest"]} == set(range(1, 7)), g["clearest"]  # her pictures, one a post
assert all(c["file"].startswith("evidence/") and c["t"] is None and c["media_id"] and 0 < c["clarity"] <= 1 for c in g["clearest"])
assert not any((case.dir / "frames").glob("*.npy")) and not list(case.dir.glob("*.npz"))  # no face template on disk
face._GALLERIES.clear()  # the newest posts first: no face leads in the newest four, so the rest are looked at too
face.GALLERY_FIRST, face.GALLERY_ENOUGH = 4, 3
again = face.gallery(case)
assert (again["found"], again["posts"], again["of"]) == (True, 6, 8), again
face.GALLERY_FIRST, face.GALLERY_ENOUGH = 7, 3  # ...and when one does (her face in 4 of the newest 7), they aren't
face._GALLERIES.clear()
early = face.gallery(case)
assert (early["found"], early["posts"], early["of"]) == (True, 4, 6), early

# face.crop: the one clear face in a picture (intake makes a licence photo a reference with it), None without one
assert face.crop(picture("crop_one.jpg", 70, "red")) is not None and face.crop(picture("crop_none.jpg", 71)) is None

# One-to-one: does a candidate's picture show that face?
same, other, nobody = picture("cand_same.jpg", 50, "red"), picture("cand_other.jpg", 51, "blue"), picture("cand_view.jpg", 52)
yes, no, unclear = face.check(g, [("https://x.example/a", same), ("https://x.example/b", other), ("https://x.example/c", nobody)])
assert (yes["match"], no["match"], unclear["match"]) == ("yes", "no", "unclear") and unclear["why"] == "no face found: not comparable"
assert yes["tie"] == {"kind": "face", "for": True, "strong": True, "to": ME, "url": "https://x.example/a",
                      "text": "shows the same face as the face in 6 of their own posts", "matched": 1, "looked": 1,
                      "whose": "the face in 6 of their own posts", "score": yes["score"], "weight": face.WEIGHTS["strong"]}, yes["tie"]
face.SURE_ONE = 0.99  # a match past YES but short of the margin: "a similar face", a weak tie
[weak] = face.check(g, [("https://x.example/a", same)])
face.SURE_ONE = 0.45
assert weak["match"] == "yes" and not weak["tie"]["strong"] and "a similar face to" in weak["tie"]["text"] and weak["tie"]["weight"] == face.WEIGHTS["weak"], weak["tie"]
both = Image.new("RGB", (96, 72))  # her beside a friend: a group picture with her face in it is still her
both.paste(Image.open(same).crop((0, 0, 48, 72)), (0, 0))
both.paste(Image.open(other).crop((0, 0, 48, 72)), (48, 0))
both.save(tmp / "cand_both.png")
[group] = face.check(g, [("https://x.example/d", tmp / "cand_both.png")])
assert (group["match"], group["faces_found"], group["tie"]["for"]) == ("yes", 2, True), group
clear, face._align = face._align, lambda cv2, rgb, x: (rgb, {"face_px": 60, "detector": 0.87, "yaw": 0, "sharpness": 150})  # sunglasses, a hood
[hidden] = face.check(g, [("https://x.example/e", other)])
face._align = clear
assert hidden["match"] == "unclear" and hidden["tie"] is None and "hidden" in hidden["why"], hidden  # never "someone else"
assert no["tie"] is None and "a different face" in no["why"] and unclear["tie"] is None  # one picture never counts against

# An account that shows no one face often enough has no gallery, and a check against it is "unclear"
none = face.gallery(case, [PAGE])
assert not none["found"] and none["embeddings"] is None and "enough" in none["why"], none
assert face.check(none, [(None, same)])[0]["match"] == "unclear"

# A picture known to be them (a proven account's profile photo) is enough on its own, and decides whose face it is
ref = face.gallery(case, [PAGE], known=[other])
assert ref["found"] and (ref["known"], ref["posts"]) == (1, 1) and "known to be them" in ref["why"], ref
is_ref, not_ref = face.check(ref, [("https://x.example/f", other), ("https://x.example/g", same)])
assert is_ref["match"] == "yes" and "their known picture" in is_ref["tie"]["text"], is_ref
assert ref["thin"] and not_ref["match"] == "unclear" and not_ref["tie"] is None and "isn't enough" in not_ref["why"]  # two faces: can't rule out
# A picture from elsewhere (a fitting LinkedIn profile's photo) against candidates: named in the tie, never against
got = face.match_reference(case, other, "the LinkedIn photo of Kay Vale in Tampa", [("https://x.example/h", other), ("https://x.example/i", same)])
assert got["https://x.example/h"]["for"] and "the LinkedIn photo of Kay Vale in Tampa" in got["https://x.example/h"]["text"], got
assert got["https://x.example/i"] is None, got  # one known picture never rules an account out
# The face the case knows (its confirmed accounts' posts) against any candidates' pictures, e.g. people-search results
by_case = face.match(case, [("https://www.facebook.com/kay.vale.1", same), ("https://www.facebook.com/kay.vale.2", other),
                            ("https://www.facebook.com/kay.vale.3", nobody), (ME, same)])
assert by_case["https://www.facebook.com/kay.vale.1"]["for"] and by_case["https://www.facebook.com/kay.vale.1"]["weight"] > 0, by_case
assert by_case["https://www.facebook.com/kay.vale.2"] is None and by_case["https://www.facebook.com/kay.vale.3"] is None, by_case  # one picture: never against
assert ME not in by_case  # her confirmed account isn't a candidate of itself
# Dorian: "some people have completely different pfps": a candidate whose profile picture shows someone else, and whose
# posts show her, is lifted by the posts alone (strong, +4); the profile picture on its own says nothing either way
LIFT = "https://www.tiktok.com/@kay.alt"
lifted = face.match(case, [(LIFT, other), (LIFT, picture("alt_post1.jpg", 61, "red")), (LIFT, picture("alt_post2.jpg", 62, "red")),
                           (LIFT, picture("alt_post3.jpg", 63, "red"))])[LIFT]
assert lifted["for"] and lifted["strong"] and lifted["weight"] == face.WEIGHTS["strong"] and lifted["matched"] == 3, lifted
assert face.match(case, [(LIFT, other)])[LIFT] is None  # the profile picture alone: no tie, never "different"
friend = face.gallery(case, known=[other])  # ...even when another face is in more of the account's posts
assert friend["found"] and friend["posts"] == 2 and friend["age"]["band"] == "70+" and not friend["thin"], friend
assert face.check(friend, [("https://x.example/h", same)])[0]["match"] == "no"  # a known picture and two posts can
assert not face.gallery(case, [PAGE], known=[nobody])["found"]  # a known picture with no face in it adds nothing

# Apparent age against the date of birth: only the clear cases say anything
assert g["age"] == {"looks": 24, "band": "teens-20s", "faces": 6}, g["age"]
fits = face.age(g["age"], "2001-05-01", ME, on="2026-12-03")
assert (fits["fits"], fits["years"]) == (True, 25) and fits["tie"] == {
    "kind": "age", "for": True, "strong": False, "text": "Looks about the age their date of birth gives", "to": None, "url": ME}
older = face.age([other, nobody], "2001-05-01", PAGE, on="2026-12-03")  # the pictures of a candidate account
assert (older["looks"], older["band"], older["fits"], older["faces"]) == (78, "70+", False, 1), older
assert older["tie"] == {"kind": "age", "for": False, "strong": True, "text": "Looks decades older than their date of birth",
                        "to": None, "url": PAGE}, older["tie"]
assert face.age([same], "1950-01-01", ME)["tie"] is None  # looks younger than on paper: an old picture, says nothing
# The one-to-one check gives the same answer for free when it is told the date of birth: the faces were already read
aged = face.check(g, [(PAGE, other), ("https://x.example/a", same), ("https://x.example/c", nobody)], born="2001-05-01")
assert aged[0]["age"]["tie"] == older["tie"] | {"url": PAGE} and aged[0]["age"]["looks"] == 78, aged[0]["age"]
assert aged[1]["age"]["fits"] and aged[1]["age"]["tie"]["for"] and not aged[1]["age"]["tie"]["strong"] and aged[2]["age"]["tie"] is None, aged[1:]
assert "age" not in yes  # not asked for: nothing added
assert face.age([other], "1960-01-01", on="2026-12-03")["fits"] is None  # 66 on paper, looks 78: neither decades apart nor a fit
# The head's arithmetic, with the picture model stood in for: one weight per number of the face's vector, plus a constant
gate, face._age_head = real_gate, lambda: (np.array([10.0, 0, 0], np.float32), 20.0)
similar.labels = lambda images, prompts, vectors=False: (np.tile([0.9, 0.05, 0.0, 0.05, 0.0], (len(images), 1)), np.tile([[4.0, 9, 9]], (len(images), 1)))
probe = [{"crop": None, "quality": {"face_px": 60, "detector": 0.99, "yaw": 0, "sharpness": 150}, "why": None}]
gate(probe)
assert probe[0]["quality"]["age"] == 60 and probe[0]["quality"]["child"] == 0.05 and probe[0]["why"] is None, probe
assert face.age([nobody], "2001-05-01")["band"] is None and face.age([same], None)["fits"] is None


# --- the same post on two accounts ------------------------------------------------------------------------------------
class FakeEmbedder:
    """Three numbers for the tint and five that differ per picture: the same pixels give the same vector."""
    side, name = 32, reel.MODEL

    def __init__(self, name=reel.MODEL, device=None):
        pass

    def images(self, pictures):
        out = []
        for a in pictures:
            noise = np.random.default_rng(int(hashlib.sha1(a.tobytes()).hexdigest()[:8], 16)).normal(size=5)
            v = np.array(list(np.eye(3)[{0: 0, 1: 2, None: 1}[who(a)]]) + list(0.9 * noise / np.linalg.norm(noise)), np.float32)
            out.append(v / np.linalg.norm(v))
        return np.array(out, np.float32).reshape(len(out), 8)

    def text(self, texts):  # "Ford F-150" reads as the red pictures; any other words as nothing in particular
        return np.array([[1, 0, 0, 0, 0, 0, 0, 0] if "Ford F-150" in t else [0, 0.6, 0.8, 0, 0, 0, 0, 0] for t in texts], np.float32)

    def close(self):
        pass


reel.Embedder = FakeEmbedder
Image.open(tmp / "me3.jpg").save(tmp / "repost.png")  # her third post, saved again by another site
found = similar.crossposts(case, [
    {"url": "https://www.instagram.com/p/AAA/", "image": tmp / "repost.png", "caption": "new week"},
    {"url": "https://www.instagram.com/p/BBB/", "image": picture("unrelated.jpg", 60, "red"), "caption": "gym"},
    {"url": "https://www.instagram.com/p/CCC/", "image": None,
     "caption": "Unboxing the new standing desk & wiring up both monitors #desksetup @examplehandle"},
    {"url": "https://www.instagram.com/p/DDD/", "image": None, "caption": "ok"}])
assert [m["url"][-4:-1] for m in found] == ["AAA", "CCC"], found
pic, cap = found
assert pic["same"] == "picture" and pic["picture"] >= similar.SAME_PICTURE and pic["post"] == f"{ME}/video/3" and pic["account"] == ME
assert pic["tie"] == {"kind": "post", "for": True, "strong": True, "to": ME, "url": "https://www.instagram.com/p/AAA/",
                      "text": f"the same picture was posted on both accounts ({ME}/video/3)"}, pic["tie"]
assert cap["same"] == "caption" and cap["caption"] >= similar.CAPTION_SAME and cap["post"] == f"{ME}/video/1" and cap["picture"] is None
assert cap["tie"]["strong"] is False and "the same caption" in cap["tie"]["text"]  # short words alone: a lead, not proof
assert similar.caption_words("New DESK!! https://t.co/x #setup @me") == "new desk!!"
assert similar.crossposts(case, [{"url": "u", "image": tmp / "repost.png"}], accounts=[PAGE]) == []  # not her account's post

# --- the case's vehicles in posts ---------------------------------------------------------------------------------------
from hunt import intake, scan  # noqa: E402
truck = {"year": 2019, "make": "Ford", "model": "F-150", "colour": "silver", "plate": None}
intake.subject_file = lambda c: {"vehicles": [truck, {"year": 2011, "make": "Honda", "model": "Civic", "colour": None}, {"make": None, "model": "?"}]}
assert similar.of_case(case) == [truck, {"year": 2011, "make": "Honda", "model": "Civic", "colour": None}]
seen, unseen = similar.vehicles(case, embedder=FakeEmbedder())  # the red pictures stand in for the truck: her six posts
assert (seen["vehicle"], seen["posts"], seen["of"]) == ("silver Ford F-150", 6, 9) and len(seen["moments"]) == 6, seen
assert seen["tie"] == {"kind": "vehicle", "for": True, "strong": True, "to": None, "url": seen["moments"][0]["url"],
                       "text": "A silver Ford F-150 like the one registered to them, in 6 posts"}, seen["tie"]
assert (unseen["vehicle"], unseen["posts"], unseen["tie"]) == ("Honda Civic", 0, None)
[cand, _] = similar.vehicles(case, items=[{"url": "https://www.instagram.com/p/EEE/", "image": tmp / "cand_same.jpg"},
                                          {"url": "https://www.instagram.com/p/FFF/", "image": tmp / "cand_other.jpg"}],
                             embedder=FakeEmbedder())  # a candidate account's pictures: one shows it, a lead not proof
assert (cand["posts"], cand["of"], cand["tie"]["strong"], cand["tie"]["url"]) == (1, 2, False, "https://www.instagram.com/p/EEE/"), cand
assert similar.vehicles(case, []) == [] and similar.vehicle_words({"make": "Ford", "model": "Transit 250", "colour": None}) == "Ford Transit 250"
assert scan.wanted(case, ["ladder", "Honda Civic"]) == [scan.ABOUT, "ladder", "Honda Civic", "silver Ford F-150"]  # the scan and the Reel look for them
assert list(scan.categories(scan.wanted(case, ["lifting"]))) == [scan.ABOUT, "lifting", "silver Ford F-150", "Honda Civic"]
assert list(scan.categories([]))[:2] == [scan.ABOUT, "activity"] and scan.ABOUT not in scan.CATEGORIES  # named nothing: everything, their words first

# --- clear faces in the Reel: the pictures that show the account's main face best become hits of their own ------------
import asyncio  # noqa: E402
case.db.executescript(scan.SCHEMA)
face._GALLERIES.clear()
face.GALLERY_FIRST = 60
events, scan.SMALL = [], 1000  # a small account: FACE_FEW clear faces, not all six
assert asyncio.run(scan._clear_faces(case, "2026-04-03", events.append)) == scan.FACE_FEW == len(events)
case.db.execute("delete from hits")
events, scan.SMALL = [], 0
assert asyncio.run(scan._clear_faces(case, "2026-04-03", events.append)) == 6 and len(events) == 6
kept = [h for h in scan.hits(case) if h["category"] == scan.FACE]
assert {h["post_id"] for h in kept} == set(range(1, 7)) and all(h["file"].startswith("evidence/") for h in kept)
assert all(h["what"] == "A clear, front-on view of the face that appears most often in this account's posts" for h in kept)
assert {h["timing"] for h in kept} == {"before", "after"} and kept[0]["who_text"] is None  # no name, no "the subject"
assert asyncio.run(scan._clear_faces(case, "2026-04-03", events.append)) == 0  # a second scan lists nothing twice
assert scan.WHO["him"] == "matches the reference face"

# --- the same face on the other possible accounts' posts ----------------------------------------------------------------
INSTA = "https://www.instagram.com/example.other"
for n in (11, 12):  # an account not confirmed yet whose posts show her face...
    post(picture(f"insta{n}.jpg", n, "red"), INSTA, n)
for n in (13, 14):  # ...and one whose posts show somebody else (three posts of him by now) and a view
    post(picture(f"page{n}.jpg", n, "blue"), PAGE, n)
post(picture("page_view.jpg", 15), PAGE, 15)
seen = face.others(case)
assert set(seen) == {INSTA, PAGE}, set(seen)  # her confirmed account isn't one of the others
hers, his = seen[INSTA], seen[PAGE]
assert (hers["match"], hers["posts"], hers["looked"], hers["best"]["url"]) == ("yes", 2, 2, f"{INSTA}/video/12"), hers
pics = hers["tie"].pop("pics")  # the two pictures for the app: this account's post, then the subject's face from their own post
assert hers["tie"] == {"kind": "face", "for": True, "strong": True, "to": ME, "url": f"{INSTA}/video/12",
                       "text": "2 of 2 posts on this account show the same face as the face in 6 of their own posts",
                       "matched": 2, "looked": 2, "whose": "the face in 6 of their own posts", "score": hers["best"]["score"],
                       "weight": face.WEIGHTS["strong"]}, hers["tie"]
assert [set(x) for x in pics] == [{"src", "site", "date", "url"}] * 2 and all(x["src"].startswith(f"/evidence/{case.name}/") for x in pics), pics
assert (pics[0]["site"], pics[0]["url"], pics[1]["site"]) == ("Instagram", f"{INSTA}/video/12", "TikTok") and pics[0]["date"] and pics[1]["url"].startswith(ME), pics
assert (his["match"], his["posts"], his["different"], his["of"], his["looked"]) == ("no", 0, 3, 3, 4), his
assert his["tie"]["for"] is False and his["tie"]["url"] == PAGE and "a different face" in his["tie"]["text"] and his["tie"]["weight"] == face.WEIGHTS["against"]
case.db.execute("delete from posts where account_url = ? and url like '%/13'", (PAGE,))
face._GALLERIES.clear()
assert face.others(case)[PAGE]["match"] == "unclear"  # two posts of somebody else aren't enough to rule an account out
in_hand = face.others(case, items={"https://x.example/acct": [("https://x.example/p1", same), ("https://x.example/p2", nobody)]})
assert in_hand["https://x.example/acct"]["match"] == "yes" and in_hand["https://x.example/acct"]["looked"] == 2

# An account just confirmed, nothing collected yet: its own profile photo is the face to match from that moment on
import json  # noqa: E402
NEW = "https://www.tiktok.com/@newhandle"
fresh = Case("gallery fresh", purpose="self-check with made-up posts")
fresh.db.executescript(posts.SCHEMA + posts.EXTRA)
fresh.db.execute("insert into findings values (null, '', 'test', 'handle', 'newhandle', 'TikTok', ?, ?, null, null)",
                 (NEW, json.dumps({"image": "https://cdn.example/new.jpg"})))
fresh.add_avatar("https://cdn.example/new.jpg", same.read_bytes(), "0")
fresh.decide(NEW, "him")
face._GALLERIES.clear()
g2 = face.gallery(fresh)
assert g2["found"] and g2["thin"] and (g2["known"], g2["posts"]) == (1, 0), g2
assert g2["why"] == "from 1 profile photo on an account marked as theirs", g2["why"]
[r] = face.check(g2, [("https://x.example/h", picture("cand2.jpg", 60, "red"))])
assert r["match"] == "yes" and r["tie"]["text"] == "shows the same face as the profile photo on an account marked as theirs", r
assert face.gallery(fresh) is g2  # kept: not worked out again

# Posts held only as covers that show no face: the frames a scan kept of their moments are looked at too. Once the
# posts settle a face, that is the face, and the profile photo is no longer what it rests on
for n in (1, 2, 3):
    [pid] = posts.add_files(fresh, [picture(f"cover{n}.jpg", 70 + n)], "TikTok", f"2026-05-0{n}T10:00:00")
    fresh.db.execute("update posts set account_url = ?, url = ?, origin = 'fetched' where id = ?", (NEW, f"{NEW}/video/{n}", pid))
    p = next(x for x in posts.list_posts(fresh) if x["id"] == pid)
    frame = fresh._store(picture(f"frame{n}.jpg", 80 + n, "blue").read_bytes(), "jpg")[1]
    fresh.db.executescript(scan.SCHEMA)
    scan._insert(fresh, p, p["media"][0], "lifting", "A person carries a box.", 1.0, 2.0, 0.7, None, frame, {"frame_t": 1.5})
g3 = face.gallery(fresh)
assert g3["found"] and (g3["known"], g3["posts"], g3["of"]) == (0, 3, 3) and "3 of the 3 posts" in g3["why"], g3
assert all(c["file"].startswith("evidence/") and c["media_id"] for c in g3["clearest"]) and len(g3["clearest"]) == 3
print("ok")

# one vehicle on two accounts
from hunt import similar as _sim
_a = [{"post_url": "https://www.instagram.com/p/A/", "type": "sport motorcycle", "colour": "black", "plate": "", "crop_box": [1, 2, 3, 4], "t": None}]
_b = [{"post_url": "https://www.tiktok.com/@x/video/1", "type": "motorcycle", "colour": "matte black", "plate": "", "crop_box": [5, 6, 7, 8], "t": 3.0},
      {"post_url": "https://www.tiktok.com/@x/video/2", "type": "pickup truck", "colour": "black", "plate": "", "crop_box": None, "t": None}]
_t = _sim.vehicle_tie(_a, _b)
assert _t["tier"] == "loose" and _t["quote"] == "A black motorcycle appears in posts on both accounts" and 0 < _t["weight"] < 2, _t
assert _sim.vehicle_tie(_a, _b, same={(0, 0): 0.9})["tier"] == "same"
assert _sim.vehicle_tie([{**_a[0], "plate": "ABC 123"}], [{**_b[0], "plate": "abc123"}])["tier"] == "plate"
assert _sim.vehicle_tie(_a, [{**_b[0], "colour": "red"}]) is None, "a red bike and a black bike tie nothing"
assert _sim.vehicle_tie(_a, [_b[1]]) is None
print("ok: vehicle tie")
assert _sim.vehicle_words_in("Kawasaki Ninja 400") == ["kawasaki", "ninja"]
assert _sim.vehicle_words_in("NINJA", "@ninja.fan TikTok", badge=True) == ["ninja"], "a watermark's handle never counts"
_m = _sim.vehicle_tie([{**_a[0], "words": ["ninja"]}], [{**_b[0], "words": ["ninja", "kawasaki"]}])
assert _m["tier"] == "model" and "Ninja" in _m["quote"] and _t["weight"] < _m["weight"] < _sim.vehicle_tie(_a, _b, same={(0, 0): 0.9})["weight"], _m
assert _m["pictures"][1]["media_id"] is None and _m["pictures"][1]["t"] == 3.0
print("ok: same model")

# live: sightings per account and the clue on the other account once she chose one (stubbed index, describer, no OCR)
import asyncio as _aio
import json as _json
from PIL import Image as _PI
from hunt import posts as _posts, reel as _reel, vlm as _vlm
from hunt.case import Case as _Case
from hunt.seed import Finding as _F, Seed as _S
_vc = _Case("vehicle clue test", purpose="self-check with made-up accounts")
_d = tempfile.mkdtemp()
_urls = {"https://www.instagram.com/dana.test/": "Instagram", "https://www.tiktok.com/@dana.t": "TikTok"}
for _n, (_u, _src) in enumerate(_urls.items()):
    _p = os.path.join(_d, f"v{_n}.jpg"); _PI.new("RGB", (200, 200), ("black", "gray")[_n]).save(_p)
    _posts.add_posts(_vc, [{"source": _src, "url": f"{_u}p{_n}", "text": "new ride #ninja" if _n else "", "media": [_p], "account_url": _u}])
    _vc.add_finding(_F("test", _S("name", "Dana Test"), _src, _u, {}))
_vc.decide("https://www.instagram.com/dana.test/", "him")
_media = _vc.rows("select m.id, m.post_id from media m order by m.id")
class _Idx:
    model, post, media, t, kind = "m", [r["post_id"] for r in _media], [r["id"] for r in _media], [-1.0] * len(_media), [1] * len(_media)
    def matrix(self):
        return np.ones((len(_media), 2), np.float32)
_Tv, _Vv, _Ix = _reel.text_vectors, _vlm.vehicle, _reel.Index
_reel.text_vectors = lambda case, texts, model, emb=None: np.array([[1, 0]] * 5 + [[0, 0]] * len(_reel.NOTHING), np.float32)
async def _veh(path):
    return {"type": "sport motorcycle", "colour": "black", "make_model": "", "marks": "", "plate": "", "box": [100, 100, 900, 900]}
_vlm.vehicle, _reel.Index = _veh, lambda case: _Idx()
_ocr0, _sim._ocr = _sim._ocr, lambda: None
_oc0, _sim.of_case = _sim.of_case, lambda case: []  # no subject file here
_added = _aio.run(_sim.vehicle_clues(_vc))
assert len(_added) == 1 and _added[0]["account"] == "https://www.tiktok.com/@dana.t" and _added[0]["tier"] == "loose", _added
_cl = [c for r in _vc.rows("select attrs from findings") for c in _json.loads(r["attrs"]).get("clues", [])]
assert [c["type"] for c in _cl] == ["vehicle"] and len(_cl[0]["pictures"]) == 2 and _cl[0]["pictures"][0]["box"] == [20, 20, 180, 180]
_aio.run(_sim.vehicle_clues(_vc))  # asked once: the second run reads vehicle_seen
assert len(_vc.rows("select 1 from vehicle_seen")) == 2
_reel.text_vectors, _vlm.vehicle, _reel.Index, _sim._ocr, _sim.of_case = _Tv, _Vv, _Ix, _ocr0, _oc0
print("ok: vehicle clue live")
_f = _sim.vehicle_tie([{**_a[0], "words": ["nnja"]}], [{**_b[0], "words": ["ninja"]}])
assert _f["tier"] == "model" and "Ninja" in _f["quote"] and _sim._same_word("nnja", "ninja") and not _sim._same_word("r6", "r1")
assert not _sim._same_word("honda", "hondo1") and not _sim._same_word("civic", "tacoma")
print("ok: badge read one letter off")
assert _aio.run(_sim.vehicle_clues(_Case("no posts yet", purpose="self-check"))) == [], "a case with no posts table"
print("ok: no posts yet")
