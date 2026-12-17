"""Is the face in this picture the subject's? 1:1 verification against the case's reference photo.

How it works:
  - On for every case that has a picture of the subject: the investigator's reference photos, or the
    profile photo of an account confirmed as theirs. disable() turns it off for a case.
  - Results are leads, never evidence: one capped reason in the matcher, never a verdict.
  - 1:1 only: the case's own reference photos against this case's candidate images. No face
    index, no face search, nothing compared across cases.
  - Nothing kept: face embeddings exist in memory only (gallery() holds one case's while the process runs). Only
    the result is stored: match, score, quality numbers, which image.
  - gallery() learns the subject's face from the posts of the accounts confirmed as theirs (the face in the most
    posts); check() says whether a candidate account's picture shows it. Still one-to-one, inside one case.
  - The investigator decides the hard cases: no face, several faces, a small, blurred or turned
    face, a drawing or animal, or a probable child come back "unclear" with the reason, never
    as a guess or a score.
  - Local only, one model at a time, each unloaded after use: YuNet (detect), then CLIP (child
    and not-a-real-face gates), then AuraFace (embed).
Models: YuNet 2023mar (MIT) and AuraFace v1 (Apache-2.0; its own weights, not InsightFace's
non-commercial glintr100), both run by OpenCV. download() fetches them once (261 MB), pinned.
Install the extra first: uv sync --extra face
"""

import hashlib
import json
import math
import sqlite3
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import similar
from .seed import now

DETECTOR = ("opencv/face_detection_yunet", "3cc26e7f1014a5ee5d74a42acee58bafc9d0a310", "face_detection_yunet_2023mar.onnx")
EMBEDDER = ("fal/AuraFace-v1", "af6d057c9b0ec4071d4c49c80e3539258798b609", "glintr100.onnx")
MODEL = "yunet-2023mar+auraface-v1"
# Cosine of AuraFace embeddings, from scripts/eval_face.py .
# Provisional, from the first run (4,800 compared pairs): picked at 0.32 on the tuning folds, raised
# above the one held-out false match (0.33). ponytail: re-pick from the full re-run's results.json.
YES = 0.35
NO = 0.18
# A match strong enough to confirm an account, with a margin (scripts/eval_face_confirm.py, 2026-12-05: the face
# learned from half of the subject's 194 TikTok posts against the other half and 37 same-name strangers' profile
# pictures): one picture at SURE_ONE (own pictures 71%, strangers 0, the highest stranger 0.341), or two at SURE_MANY
# (an own account with 3 pictures compared 93%, with 5 100%). Between YES and those: "a similar face", a weak tie.
SURE_ONE = 0.45
SURE_MANY = 0.40
# What a face tie weighs in the score (bits), carried on every tie as "weight" for search._build: a strong "same face"
# as before, a weak "similar face" far less (it shouldn't make a tier on its own), a clear different face against.
# Proposed to the rank session (match.py / search.py), 2026-12-05; change it here, once.
WEIGHTS = {"strong": 4.0, "weak": 1.5, "against": -3.0}


def weight(tie: dict | None) -> float:
    return 0.0 if not tie else WEIGHTS["against"] if not tie.get("for") else WEIGHTS["strong" if tie.get("strong", True) else "weak"]
# Score -> P(same person) per quality bucket, (a, b, base rate): logit = a + b * score, fitted on
# LFW and its degraded copies by the eval. learning.py starts from these and refits from decisions.
CALIBRATION = {"good": (-8.47, 41.84, 0.5), "poor": (-8.89, 38.67, 0.5)}
GOOD_SHARP = 99  # sharpness at or above which a big frontal face is "good" quality (learning buckets)
# Quality gate. Below any of these the faces aren't compared ("unclear").
DETECT_MIN = 0.6  # YuNet score that counts as a face at all
SURE = 0.85  # ...and that's sure enough to compare
MIN_FACE = 40  # px across, in the image as found
MIN_SHARP = 0.0  # Laplacian variance of the aligned 112 px face; set by the eval
MAX_YAW = 45  # degrees, estimated from the eyes and nose
BACKGROUND = 0.6  # a face under this share of the largest one's width is someone in the background (LFW: 8% of photos have a second face above it)
# CLIP zero-shot on a loose crop. Logos, scenery and cartoons rarely get this far (no face, or the
# detector isn't sure); this catches pets and drawings that do. Measured on LFW (scripts/eval_face.py):
# P(not real) >= 0.8 stops ~2% of real faces, P(child) >= 0.5 ~5% of LFW's adults. Its recall on
# children is unmeasured (no licensed set of children's photos used): it errs toward stopping.
CHILD_MAX = 0.5
FAKE_MAX = 0.8
# people(): a face at or above this P(child) is boxed as a child's (pixelated in exports): unsure counts as a child.
# Measured on 1,350 age-labelled faces (scripts/eval_children.py, UTKFace, 2026-12-05): under 13, 183 of 185 boxed at
# any threshold; 13-17, 67% at 0.35, 78% at 0.25, 84% at 0.15; adults boxed 0.6%, 1.3%, 3%. 0.25 takes ten more
# minors for eight more blurred adults (an adult blurred can be the subject, in an exhibit).
CHILD_BOX = 0.25
PROMPTS = ["a photo of a person", "a photo of a child", "a photo of a baby", "a drawing or cartoon",
           "a photo of a dog or cat or other animal"]
CHILD, FAKE = [1, 2], [3, 4]
# Apparent age: one linear layer on the CLIP vector the child check already computes (scripts/train_age.py; off by
# 5.4 years on average on 1,349 held-out UTKFace faces). For age().
BANDS = [("child", 0, 12), ("teens-20s", 13, 29), ("30s-40s", 30, 49), ("50s-60s", 50, 69), ("70+", 70, 200)]
AGE_GAP = 25  # years older than on paper that is "decades older": wrong for 2 of 1,098 faces of the age on paper
AGE_FITS = 10  # years either side that still fit: 83% of faces of the age on paper, 1% of faces 30 years older
# Where the five landmarks sit in a 112 px ArcFace crop (eye, eye, nose, mouth corner, mouth corner).
ARCFACE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]],
                   np.float32)


class FaceUnavailable(RuntimeError):
    pass


def download() -> list[str]:
    """Fetch both models once, pinned (the only network call here). ~261 MB."""
    from huggingface_hub import hf_hub_download
    return [hf_hub_download(repo, f, revision=rev) for repo, rev, f in (DETECTOR, EMBEDDER)]


def _compare(references: list, images: list) -> list[dict]:
    """Each image against the reference photos (best of them), in order:
    [{image, faces_found, match: "yes"|"no"|"unclear", score, why, quality, model}].
    score is the cosine similarity, or None when the faces weren't compared."""
    found = _faces(list(references) + list(images))
    refs, cands = found[:len(references)], found[len(references):]
    _gate(f for f in found if f.get("crop") is not None and not f["why"])
    vectors = _embed([f for f in found if f.get("aligned") is not None and not f["why"]])  # never a gated face
    usable = [vectors[id(f)] for f in refs if id(f) in vectors]
    if not usable:
        problems = "; ".join(f"{Path(str(f['image'])).name}: {f['why']}" for f in refs) or "none given"
        return [_result(f, "unclear", None, f"no usable reference photo ({problems})") for f in cands]
    return [_judge(f, vectors, usable, "your reference photo") for f in cands]


def _judge(f: dict, vectors: dict, usable, ref: str) -> dict:
    """One candidate face against the reference vectors (the best of them): yes / no / unclear, with why."""
    if id(f) not in vectors:
        return _result(f, "unclear", None, f["why"])
    s = round(float(np.max(np.asarray(usable) @ vectors[id(f)])), 3)
    one = len(usable) == 1  # one known picture: people change too much across years for it to rule anyone out
    r = (_result(f, "yes", s, f"{'the same face as' if s >= SURE_ONE else 'a similar face to'} {ref} ({s:.2f})") if s >= YES else
         _result(f, "unclear", s, f"one known picture isn't enough to say it's someone else ({s:.2f})") if s < NO and one else
         _result(f, "no", s, f"a different face from {ref} ({s:.2f})") if s < NO else
         _result(f, "unclear", s, f"too close to call ({s:.2f})"))
    if r["match"] != "unclear":  # the same margin and weights as check(): strong only past SURE_ONE
        r["strong"] = r["match"] == "no" or s >= SURE_ONE
        r["weight"] = weight({"for": r["match"] == "yes", "strong": r["strong"]})
    return r


# --- per case: opt-in, reference photos, stored results -------------------------------------------

def gate(case) -> tuple[bool, str]:
    """Always allowed. shortcut: kept only because app.py's /api/face/gate and scan.py still call it; delete with them."""
    return True, "allowed"


def enable(case, basis: str = ""):
    """Turn face comparison back on for this case (it is on by default). `basis` is an optional note."""
    case.db.execute("insert or replace into meta values ('face_basis', ?)", ((basis or "").strip() or "on",))
    case.audit("face comparison on", {})


def disable(case):
    case.db.execute("insert or replace into meta values ('face_basis', 'off')")
    case.audit("face comparison off", {})


def basis(case) -> str | None:
    """Truthy while face comparison is on for this case (the default), None once disable() turned it off."""
    v = case.meta("face_basis")
    return None if v == "off" else (v or "on")


def add_reference(case, path) -> str:
    """Keep an investigator-supplied reference photo as case evidence (the picture, never a face
    template), so the app's evidence route can show it beside each account. Returns its SHA-256."""
    sha, evidence = case._store(Path(path), Path(path).suffix.lstrip(".").lower() or "img")
    refs = json.loads(case.meta("face_references") or "[]")
    case.db.execute("insert or replace into meta values ('face_references', ?)",
                    (json.dumps(refs + [evidence] if evidence not in refs else refs),))
    case.audit("reference photo added", {"sha256": sha})
    return sha


def remove_reference(case, sha: str):
    refs = [r for r in json.loads(case.meta("face_references") or "[]") if sha not in r]
    case.db.execute("insert or replace into meta values ('face_references', ?)", (json.dumps(refs),))
    case.audit("reference photo removed", {"sha256": sha})


def references(case) -> list[Path]:
    """The case's reference photos, as files in its evidence folder."""
    return [case.dir / r for r in json.loads(case.meta("face_references") or "[]")]


def verify(case, image_path, url: str | None = None) -> dict:
    """One image (a profile photo, a post picture, a reverse-image-search or face-search hit)
    against the case's reference photos: {result, score, quality, reason, ...}, stored."""
    return verify_all(case, [(url, image_path)])[0]


def verify_all(case, items: list[tuple[str | None, object]]) -> list[dict]:
    """verify() for many (url, image path) pairs with one load of each model."""
    if not basis(case):
        raise PermissionError("face comparison is off for this case")
    refs = subject_photos(case)
    if not refs:
        raise ValueError("this case has no reference photo")
    _table(case)
    out = []
    for (url, path), r in zip(items, _compare(refs, [p for _, p in items])):
        r.update(url=url, result=r["match"], reason=r["why"])
        sha = hashlib.sha256(Path(path).read_bytes()).hexdigest() if Path(str(path)).is_file() else None
        case.db.execute("insert into face_checks values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (now(), url, Path(str(path)).name, sha, r["match"], r["score"], r["why"],
                         json.dumps(r["quality"]), MODEL))
        out.append(r)
    case.audit("face comparison", {"images": len(items), "references": len(refs), "model": MODEL,
                                   "results": {m: sum(r["match"] == m for r in out) for m in ("yes", "no", "unclear")}})
    return out


def subject_photos(case) -> list[Path]:
    """What the subject looks like, for people(): the investigator's reference photos, then the profile photos of
    accounts confirmed as theirs."""
    from .match import norm_url
    from .search import avatar_url
    out = references(case)
    from .search import theirs
    him = theirs(case)  # hers and the ones the search set itself
    stored = {r["url"]: r["evidence"] for r in case.rows("select url, evidence from avatars")}
    for f in case.rows("select url, attrs from findings"):
        a = avatar_url(json.loads(f["attrs"] or "{}")) if norm_url(f["url"] or "") in him else None
        if a in stored and case.dir / stored[a] not in out:
            out.append(case.dir / stored[a])
    return out


def people(references: list, images: list, compare: bool = True) -> list[dict]:
    """For each picture: {who, children, faces}. children: [x, y, w, h] boxes, as fractions of the picture, of the
    faces judged a child's (CHILD_BOX: unsure counts as a child), so a report can pixelate just those faces; a
    child's face is never embedded or compared. who, only with `compare` (the caller checks the case's face switch
    and gate first): "him" when a face matches a reference photo, "other" when every comparable face is clearly
    someone else, "unknown" otherwise (no face, no usable reference, too small or turned to tell). One-to-one
    only: these pictures against these references, nothing kept."""
    cv2 = _cv2()
    det = cv2.FaceDetectorYN.create(_path(DETECTOR), "", (320, 320), DETECT_MIN, 0.3, 50)
    out, found = [], []
    for image in images:
        o = {"who": "unknown", "children": [], "faces": 0}
        out.append(o)
        try:
            rgb = _open(image)
        except OSError:
            continue
        for x in _detect(cv2, det, rgb):
            aligned, q = _align(cv2, rgb, x)
            h, w = rgb.shape[:2]
            found.append({"of": o, "box": [round(float(v), 4) for v in (x[0] / w, x[1] / h, x[2] / w, x[3] / h)],
                          "aligned": aligned, "quality": q, "crop": _loose(rgb, x[:4]), "why": None})
            o["faces"] += 1
    del det
    _gate(found)  # P(child) and P(not a real face) per face
    for f in found:
        if f["quality"].get("child", 0) >= CHILD_BOX:
            f["of"]["children"].append(f["box"])
    adults = [f for f in found if not f["why"] and f["quality"].get("child", 0) < CHILD_BOX]
    if not compare or not adults or not references:
        return out
    refs = [f for f in _faces(list(references)) if f.get("aligned") is not None and not f["why"]]
    _gate(refs)
    vectors = _embed([f for f in refs if not f["why"]] + adults)
    usable = [vectors[id(f)] for f in refs if id(f) in vectors]
    if usable:
        best = {}
        for f in adults:
            best.setdefault(id(f["of"]), (f["of"], []))[1].append(max(float(np.dot(vectors[id(f)], r)) for r in usable))
        for o, scores in best.values():
            o["who"] = "him" if max(scores) >= YES else "other" if max(scores) < NO else "unknown"
    return out


# --- the subject's face, learned from the posts of the accounts confirmed as theirs ----------------------------------

GALLERY_POSTS = 300  # newest posts looked at
GALLERY_FIRST = 60  # ...the newest of them first: when one face already leads clearly there, the rest aren't opened
GALLERY_ENOUGH = 15  # posts with the same face, and half of those showing a face, that settle it early
FRAMES_PER_VIDEO = 2  # stills taken from a video when its saved thumbnail shows no clear face
LINK = 0.40  # cosine at which two faces are one person when clustering: above YES, so two people don't chain into one
GALLERY_MIN_POSTS = 3  # the subject's face must be in at least this many posts...
GALLERY_SHARE = 0.25  # ...and in this share of the posts that show a clear adult face at all
GALLERY_KEEP = 8  # embeddings returned; 20 finds nobody more and doubles false matches (scripts/eval_face_gallery.py)
GALLERY_CLEAR = 8  # the clearest pictures of the face listed (one a post), for the Reel's "clear face" moments
NO_SURE = 0.9  # check(): the detector must be this sure of a face to call it someone else's (sunglasses, a mask or a hood lower it)
_GALLERIES = {}  # in this process only, until the case's media change: nothing about a face is written to disk


def gallery(case, accounts: list[str] | None = None, known: list | None = None) -> dict:
    """The subject's face, from their own posts: every clear adult face in the saved thumbnails and photos (a couple
    of frames of a video when those show none) of the confirmed accounts (or `accounts`) is embedded; the face that
    is in the most posts is the subject (their own account shows mostly their own face). The frames a scan kept of
    those posts' moments are looked at too. Children's faces and drawings are never used. The newest GALLERY_FIRST
    posts are looked at first, the rest only when no face leads. When no face is in enough of the posts (or none is
    collected yet) and there is no reference photo, the confirmed accounts' own profile photos stand in as `known`:
    face matching works from the moment an account is confirmed.

    `known`: pictures known to show the subject (paths or PIL images: a proven account's profile photo; by default
    the investigator's reference photos). With one, the subject is who it shows: it alone makes a gallery, and
    the posts only add that same face from other angles.

    {found, why, embeddings: [k, 512] unit vectors (the cluster's centre first) or None, crop: an evidence path of
    that face to show on screen or None, posts: posts the face is in, of: posts with a clear adult face, faces,
    known: known pictures used, clearest: [{post_id, media_id, t, file, clarity}] the pictures that show the face
    best (big, sharp, front-on), age: {looks, band, faces} or None (see age()), thin: True when it rests on fewer
    than GALLERY_MIN_POSTS faces (check() then only ever says "yes" or "unclear"), accounts: [url], seconds}. found is
    False, with why, when there is no known picture and no face is in enough posts to call it the subject."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from . import extension, posts as posts_, reel
    started = time.monotonic()
    from .search import theirs as _theirs
    from .match import norm_url as norm_url_
    mine_ = _theirs(case)
    auto = [f["url"] for f in case.rows("select url from findings where url is not null") if norm_url_(f["url"]) in mine_]
    given, accounts = accounts, list(accounts or dict.fromkeys(extension.confirmed(case) + [a for u in auto if (a := extension.account_of(u))]))
    theirs = {extension.where(a) for a in accounts}  # one comparable form: no www, lower-case path
    mine = [p for p in posts_.list_posts(case) if p.get("account_url") and extension.where(p["account_url"]) in theirs][:GALLERY_POSTS]
    # the confirmed accounts' own profile photos: only when their posts don't settle a face (a profile photo may show someone else)
    spare = subject_photos(case) if known is None and given is None and not references(case) else []
    known = references(case) if known is None else list(known)
    kept = {}  # the frames a scan kept of each post's moments (a video opened and deleted leaves only these)
    try:
        for r in case.rows("select post_id, file from hits where file is not null"):
            kept.setdefault(r["post_id"], set()).add(r["file"])
    except sqlite3.OperationalError:  # never scanned
        pass
    key = (str(case.dir), tuple(sorted(theirs)), sum(len(p["media"]) for p in mine), tuple(str(k) for k in known),
           sum(map(len, kept.values())))
    if key in _GALLERIES:
        return _GALLERIES[key]
    out = {"found": False, "why": "none of the confirmed accounts has saved posts", "embeddings": None, "crop": None,
           "posts": 0, "of": 0, "faces": 0, "known": 0, "age": None, "accounts": accounts, "seconds": 0.0, "case": case.name, "pic": None}
    cv2, mine_only = _cv2(), threading.local()
    refs = []  # the one clear adult face in each known picture: a group picture can't say which face is theirs
    if known:
        det = cv2.FaceDetectorYN.create(_path(DETECTOR), "", (320, 320), DETECT_MIN, 0.3, 50)
        for k in known:
            try:
                fs = _every(cv2, det, _open(k))
            except OSError:
                continue
            refs += [f | {"post": None} for f in fs if len(fs) == 1 and not f["why"]]
        del det
        _gate(refs)
        refs = [f for f in refs if not f["why"] and f["quality"].get("child", 0) < CHILD_BOX]
    R = np.stack([v[id(f)] for f in refs]) if refs and (v := _embed(refs)) else np.zeros((0, 512), np.float32)
    out["known"] = len(refs)

    def look(p) -> list[dict]:  # the clear faces in one post
        det = getattr(mine_only, "det", None)
        if det is None:  # a detector per worker: one can't be shared between threads
            det = mine_only.det = cv2.FaceDetectorYN.create(_path(DETECTOR), "", (320, 320), DETECT_MIN, 0.3, 50)

        def faces(files):  # files: (picture, the media it is or comes from, seconds into that video or None)
            got = []
            for f, media, at in files:
                try:
                    im = Image.open(f)
                    im.draft("RGB", (480, 480))  # a big JPEG is read at a half or a quarter: plenty for a face
                    rgb = _open(im)
                except OSError:
                    continue
                got += [x | {"post": p["id"], "at": (f, media, at)} for x in _every(cv2, det, rgb) if not x["why"]]  # big, sure, frontal enough
            return got
        videos = [(case.dir / m["file"], m.get("duration") or 4, m["id"]) for m in p["media"] if m["kind"] == "video"]
        cover = p["media"][0]["id"] if p["media"] else None
        got = faces(([(case.dir / t, cover, None)] if (t := (p.get("extra") or {}).get("thumbnail")) else [])
                    + [(case.dir / m["file"], m["id"], None) for m in p["media"] if m["kind"] != "video"]
                    + [(case.dir / k, cover, None) for k in sorted(kept.get(p["id"], set()) - {m["file"] for m in p["media"]} - {t})])
        return got or faces((f, media, t) for path, d, media in videos for i in range(FRAMES_PER_VIDEO)
                            if (f := reel.still(path, t := d * (i + 1) / (FRAMES_PER_VIDEO + 1),
                                                case.dir / "frames" / f"{path.stem}_{int(t * 10):06d}.jpg", 640)))

    found, E, lead = [], np.zeros((0, 512), np.float32), None
    for part in (mine[:GALLERY_FIRST], mine[GALLERY_FIRST:]):
        with ThreadPoolExecutor(reel.WORKERS) as pool:
            new = [f for fs in pool.map(look, part) for f in fs]
        _gate(new)
        new = [f for f in new if not f["why"] and f["quality"].get("child", 0) < CHILD_BOX]  # never a child's face
        if not new:
            continue
        vectors = _embed(new)
        found, E = found + new, np.vstack([E] + [vectors[id(f)] for f in new])
        if len(R):  # the subject is who the known pictures show
            members = np.flatnonzero((E @ R.T).max(axis=1) >= LINK)
            centre = np.vstack([R, E[members]]).mean(axis=0)
        else:  # ...or the face in the most posts
            near = E @ E.T >= LINK
            seed = max(range(len(found)), key=lambda i: len({found[j]["post"] for j in np.flatnonzero(near[i])}))
            centre = E[near[seed]].mean(axis=0)
        centre /= np.linalg.norm(centre)
        sims = E @ centre
        if not len(R):
            members = np.flatnonzero(sims >= LINK)
        lead = (centre, sims, members)
        out |= {"faces": len(found), "of": len({f["post"] for f in found}), "posts": len({found[i]["post"] for i in members})}
        if len(R) or (out["posts"] >= GALLERY_ENOUGH and out["posts"] >= out["of"] / 2):
            break
    out["seconds"] = round(time.monotonic() - started, 1)

    def none(why: str | None) -> dict:  # no face of theirs in the posts: their profile photo, when a confirmed account has one
        got = gallery(case, given, spare) if spare else {}
        if not got.get("found"):
            return out | ({"why": why} if why else {})
        photos = lambda t: (t.replace("pictures known to be them", "profile photos on accounts marked as theirs")  # noqa: E731
                            .replace("picture known to be them", "profile photo on an account marked as theirs")
                            .replace("their known picture", "the profile photo on an account marked as theirs"))
        _GALLERIES[key] = got = got | {"why": photos(got["why"]), "whose": photos(got["whose"])}
        return got
    if not len(R):
        if not found:
            return none("no clear adult face in the saved posts" if mine else None)
        if out["posts"] < GALLERY_MIN_POSTS or out["posts"] < GALLERY_SHARE * out["of"]:
            return none(f"no one face is in enough of the posts (the most common is in {out['posts']} of {out['of']})")
    centre, sims, members = lead or (R.mean(axis=0) / np.linalg.norm(R.mean(axis=0)), np.zeros(0), np.zeros(0, int))
    best = _best(found, members, sims, max(GALLERY_KEEP - 1 - len(R), 0), {p["id"]: (p.get("posted_at") or "")[:10] for p in mine})
    buf = __import__("io").BytesIO()
    (refs[0] if refs else found[best[0]])["crop"].convert("RGB").save(buf, "JPEG", quality=90)
    in_posts = f"the same face is in {out['posts']} of the {out['of']} posts that show a face"
    pictures = f"{len(refs)} picture{'s' if len(refs) > 1 else ''} known to be them"
    out |= {"found": True, "why": in_posts if not refs else f"from {pictures}" + (f"; {in_posts}" if out["posts"] else ""),
            "whose": (f"the face in {out['posts']} of their own posts" if not refs else "their known picture"
                      + (f" and {out['posts']} of their own posts" if out["posts"] else "")),
            "embeddings": np.vstack([centre, R, E[best]]).astype(np.float32), "crop": case._store(buf.getvalue(), "jpg")[1],
            "age": _age(refs + [found[i] for i in members]), "thin": len(refs) + len(members) < GALLERY_MIN_POSTS,
            "clearest": _clearest(case, [found[i] for i in members]),
            "seconds": round(time.monotonic() - started, 1)}
    # the face itself, for the app to show beside a tie: the crop, with the post it came from (none for a known picture)
    of = [] if refs else case.rows("select source, url, posted_at from posts where id = ?", found[best[0]]["post"])
    out["pic"] = {"src": _src(case.name, out["crop"]), "site": of[0]["source"] if of else None,
                  "date": (of[0]["posted_at"] or "")[:10] or None if of else None, "url": of[0]["url"] if of else None}
    case.audit("subject's face learned", {"accounts": accounts, "posts": out["posts"], "of": out["of"], "known": len(refs)})
    _GALLERIES.clear()  # one case's face in memory at a time
    _GALLERIES[key] = out
    return out


def _src(case_name: str | None, picture) -> str | None:
    """Where the app can load this picture: the evidence route, for a file saved as the case's evidence."""
    if not case_name or not isinstance(picture, (str, Path)) or Path(picture).parent.name != "evidence":
        return None
    return f"/evidence/{case_name}/{Path(picture).name}"


def _pics(gal: dict, url, picture) -> dict:
    """{"pics": [this account's picture, the subject's face]} for a face tie when the app can load both, else {}."""
    src = _src(gal.get("case"), picture)
    if not src or not (gal.get("pic") or {}).get("src"):
        return {}
    from .collect import NAMES, platform_of
    return {"pics": [{"src": src, "site": NAMES.get(platform_of(str(url or "")) or ""), "date": None, "url": url}, gal["pic"]]}


def _clarity(f) -> float:
    """How well a face shows: big, sharp, front-on, the detector sure (0-1)."""
    q = f["quality"]
    return min(q["face_px"], 256) / 256 * max(0.0, 1 - abs(q["yaw"]) / MAX_YAW) * min(q["sharpness"], 400) / 400 * q["detector"]


GALLERY_PICK = "best"  # "best": the clearest faces of the subject, one a post, across days
# find and use all the best ones from confirmed accts"); "centre": the faces nearest the cluster's centre (before)


def _best(found: list[dict], members, sims, n: int, day: dict) -> np.ndarray:
    """The subject's n reference faces from their cluster. "best": clearest first, one a post, a new day before a day
    already used, so the set covers angles and light; never a face far from the centre (a look-alike in the cluster)."""
    if GALLERY_PICK != "best" or not len(members):
        return members[np.argsort(-sims[members])][:n]
    close = [i for i in members if sims[i] >= YES]  # well inside the cluster
    ranked = sorted(close or list(members), key=lambda i: -_clarity(found[i]) * (0.5 + 0.5 * float(sims[i])))
    out, posts, days = [], set(), set()
    for fresh in (True, False):  # first one a day, then fill
        for i in ranked:
            p, d = found[i]["post"], day.get(found[i]["post"])
            if len(out) < n and i not in out and p not in posts and (not fresh or d not in days):
                out.append(i)
                posts.add(p)
                days.add(d)
    return np.array(out, int)


def _clearest(case, faces: list[dict]) -> list[dict]:
    """The pictures that show the face best, one a post: big, sharp, front-on, the detector sure."""
    clarity = _clarity
    out, posts = [], set()
    for f in sorted(faces, key=clarity, reverse=True):
        if f["post"] not in posts and len(out) < GALLERY_CLEAR:
            posts.add(f["post"])
            file, media, at = f["at"]
            out.append({"post_id": f["post"], "media_id": media, "t": at, "file": Path(file).relative_to(case.dir).as_posix(),
                        "clarity": round(clarity(f), 3)})
    return out


def check(gal: dict, items: list[tuple[str | None, object]], to: str | None = None, born: str | None = None) -> list[dict]:
    """Does each picture (url, image path) show the gallery's face? In order:
    [{url, match: "yes"|"no"|"unclear", score, why, faces_found, quality, tie}]. "yes" when a face in the picture is
    the gallery's (a group picture counts); "no" only for one clear, uncovered face that isn't, and never from a
    thin gallery (one known picture: people change too much across years for one picture to rule an account out);
    "unclear" when there is no clear face (none, small, turned, a child, a drawing), several faces and none of
    them the subject's, a face partly hidden, or a score in between. tie is what the matcher takes, {kind: "face", for, strong, text, to, url}, or None for "unclear"; `to`
    is the account the face was learned from (the gallery's first by default). born: the subject's date of birth
    (YYYY-MM-DD): each row also gets `age`, what age() says of the picture's clearest face against it (its `tie` is
    against, strong, only when the face reads decades older), at no extra cost: the faces were already read."""
    def row(url, match, score, why, faces=(), q=None):
        sure = (score or 0) >= SURE_ONE  # one picture: strong only past the margin
        # one picture never counts against: people use someone else's face, a pet or a logo as their profile picture
        #; only several posts showing someone else do (others())
        tie = None if match != "yes" else {
            "kind": "face", "for": match == "yes", "strong": sure, "to": to or (gal["accounts"] or [None])[0], "url": url,
            "text": f"shows {why.rsplit(' (', 1)[0]}", "matched": int(match == "yes"), "looked": 1, "whose": whose, "score": score}
        if tie:
            tie["weight"] = weight(tie)
        return {"url": url, "match": match, "score": score, "why": why, "faces_found": len(faces), "quality": q or {}, "tie": tie}
    whose = gal.get("whose") or f"the face in {gal.get('posts', 0)} of their own posts"
    if not gal.get("found"):
        return [row(u, "unclear", None, gal.get("why") or "the person's face isn't known yet") for u, _ in items]
    cv2 = _cv2()
    det = cv2.FaceDetectorYN.create(_path(DETECTOR), "", (320, 320), DETECT_MIN, 0.3, 50)
    per = []
    for _, image in items:
        try:
            per.append(_every(cv2, det, _open(image)))
        except OSError:
            per.append(None)
    del det
    _gate(f for fs in per for f in fs or [] if not f["why"])
    vectors = _embed([f for fs in per for f in fs or [] if not f["why"]])  # never a gated face
    out = []
    for (url, _), fs in zip(items, per):
        scored = sorted(((round(float(np.max(gal["embeddings"] @ vectors[id(f)])), 3), f) for f in fs or [] if id(f) in vectors),
                        key=lambda x: -x[0])
        if not scored:
            why = ("couldn't open the image" if fs is None else "no face found: not comparable" if not fs else fs[0]["why"] if len(fs) == 1
                   else f"{len(fs)} faces, none clear enough to compare")
            out.append(row(url, "unclear", None, why, fs or (), fs[0]["quality"] if fs else None))
            continue
        s, f = scored[0]
        out.append(row(url, "yes", s, f"{'the same' if s >= SURE_ONE else 'a similar'} face {'as' if s >= SURE_ONE else 'to'} {whose} ({s:.2f})",
                       fs, f["quality"]) if s >= YES else
                   row(url, "unclear", s, f"{len(fs)} faces, none clearly theirs ({s:.2f})", fs, f["quality"]) if len(fs) > 1 else
                   row(url, "unclear", s, f"face partly hidden: can't say it's someone else ({s:.2f})", fs, f["quality"])
                   if s < NO and f["quality"]["detector"] < NO_SURE else
                   row(url, "unclear", s, f"one known picture isn't enough to say it's someone else ({s:.2f})", fs, f["quality"])
                   if s < NO and gal.get("thin") else
                   row(url, "no", s, f"a different face from {whose} ({s:.2f})", fs, f["quality"]) if s < NO else
                   row(url, "unclear", s, f"too close to call ({s:.2f})", fs, f["quality"]))
    for (url, image), r in zip(items, out):
        if r["tie"]:  # the two pictures, for the app to show side by side: this one, then the subject's face
            r["tie"] |= _pics(gal, url, image)
        elif r["match"] == "no":  # no tie of its own, but others() may build one from several such posts
            r["pics"] = _pics(gal, url, image).get("pics")
        if born:
            r["age"] = age(_age([{"quality": r["quality"]}]) if r["score"] is not None else None, born, url)
    return out


def match(case, items: list[tuple], picture=None, whose: str | None = None) -> dict[str, dict | None]:
    """Candidates' pictures [(account url, picture path[, post url])] against the subject's face: {url: face tie, or None when it
    can't say}. By default the face is the one the case knows: every confirmed account's own posts, their profile
    pictures when the posts don't settle it, and any reference photo (an upload, a fitting LinkedIn or record photo
    saved with add_reference). With `picture`, that one picture instead (match_reference). Several pictures of one url
    (its covers) are judged together (others()); one picture by check()'s margin. Children's faces are never compared,
    and the confirmed accounts themselves are left out."""
    if picture is not None:
        return match_reference(case, picture, whose or "their known picture", items)
    from . import extension
    mine = {extension.where(a) for a in extension.confirmed(case)}
    items = [x for x in items if extension.where(x[0]) not in mine]
    gal = gallery(case)
    return _ties(case, gal, items) if gal.get("found") else {x[0]: None for x in items}


def _ties(case, gal: dict, items) -> dict[str, dict | None]:
    """items: (account url, picture) or (account url, picture, the post's url); several of one account are its posts."""
    by: dict[str, list] = {}
    for url, pic, *post in items:
        mine = by.setdefault(url, [])
        mine.append((post[0] if post and post[0] else f"{url}#{len(mine) + 1}", pic))
    out = {u: (got.get("tie")) for u, got in others(case, gal, items={u: v for u, v in by.items() if len(v) > 1}).items()}
    for t in out.values():
        if t and "#" in str(t.get("url")) and t["url"].split("#")[0] in by:
            t["url"] = t["url"].split("#")[0]  # no post url was given: the tie points at the account
    singles = [(u, v[0][1]) for u, v in by.items() if len(v) == 1]
    for (url, _), r in zip(singles, check(gal, singles) if singles else []):
        out[url] = r["tie"]
    return out


def match_reference(case, picture, whose: str, items: list[tuple[str, object]]) -> dict[str, dict | None]:
    """One known picture of the subject from somewhere else (a LinkedIn profile that fits on name and a second tie, the
    Google account behind their email) against candidates' pictures: {url: face tie, or None when it can't say}. The
    tie's text names the picture (`whose`, e.g. "the LinkedIn photo of Jane Roe in Tampa"), with check()'s margin and
    weights; one known picture never rules an account out, and children's faces are never compared. Several
    pictures for one url (its covers) are judged together, as others() does."""
    gal = gallery(case, accounts=[f"reference:{whose}"], known=[picture])
    if not gal.get("found"):
        return {x[0]: None for x in items}
    return _ties(case, gal | {"whose": whose}, items)  # the cached gallery stays as it was


OTHERS_POSTS = 12  # newest posts of another possible account looked at
AGAINST_POSTS = 3  # posts with one clear, different face (and none with the subject's) that say an account shows someone else


def others(case, gal: dict | None = None, items: dict[str, list[tuple[str | None, object]]] | None = None) -> dict[str, dict]:
    """The subject's face (gallery(), or `gal`) against the posts of the other possible accounts: those with saved
    posts that aren't confirmed (a preview, a capture, an "unsure" account that was collected), or `items`
    {account url: [(post url, picture)]} for pictures in hand. Thumbnails and photos of the newest OTHERS_POSTS posts.

    {account url: {match: "yes"|"no"|"unclear", posts: posts that show the face, different: posts with one clear
    different face, of: posts with a clear face, looked: posts looked at, best: {url, score} or None, why, tie}}.
    "yes" when the face is in any of them (a strong tie for, with the post to open); "no" when it is in none and
    AGAINST_POSTS or more each show one clear, uncovered, different face (never from a thin gallery); else
    "unclear" with tie None. tie: {kind: "face", for, strong: True, text, to, url}."""
    from . import extension, posts as posts_
    gal = gal or gallery(case)
    if not gal.get("found"):
        return {}
    if items is None:
        theirs, items = {extension.where(a) for a in gal["accounts"]} | {extension.where(a) for a in extension.confirmed(case)}, {}
        for p in posts_.list_posts(case):  # newest first
            a = p.get("account_url")
            if not a or extension.where(a) in theirs or len(items.setdefault(a, [])) >= OTHERS_POSTS:
                continue
            pictures = ([case.dir / t] if (t := (p.get("extra") or {}).get("thumbnail")) else []) + \
                [case.dir / m["file"] for m in p["media"] if m["kind"] != "video"]
            items[a] += [(p["url"], f) for f in pictures[:3]]
    flat = [(account, url, picture) for account, pictures in items.items() for url, picture in pictures]
    rows = check(gal, [(url, picture) for _, url, picture in flat]) if flat else []
    out = {}
    for account in items:
        mine = [r for (a, _, _), r in zip(flat, rows) if a == account]
        yes = sorted((r for r in mine if r["match"] == "yes"), key=lambda r: -r["score"])
        shown, different = {r["url"] for r in yes}, {r["url"] for r in mine if r["match"] == "no"} - {r["url"] for r in yes}
        looked, of = len({r["url"] for r in mine}), len({r["url"] for r in mine if r["score"] is not None})
        whose = gal.get("whose") or "the person's face"
        tie = lambda fits, text, url, of, strong=True, n=0: {"kind": "face", "for": fits, "strong": strong, "text": text,  # noqa: E731
                                                            "to": (gal["accounts"] or [None])[0], "url": url, "matched": n,
                                                            "looked": looked, "whose": whose, "score": of.get("score"),
                                                            "weight": WEIGHTS["against"] if not fits else WEIGHTS["strong" if strong else "weak"]} | \
            {k: v for k, v in (of.get("tie") or {"pics": of.get("pics")}).items() if k == "pics" and v}
        o = {"match": "unclear", "posts": len(shown), "different": len(different), "of": of, "looked": looked,
             "best": {"url": yes[0]["url"], "score": yes[0]["score"]} if yes else None,
             "why": "no clear face in the posts looked at" if not of else
                    f"{len(different)} of the {looked} posts looked at show one clear, different face: too few to rule the account out"
                    if different else "no post looked at shows the face clearly enough to say", "tie": None}
        if yes:
            # strong with a margin: one post at SURE_ONE or two at SURE_MANY; else "a similar face", a weak tie
            sure = yes[0]["score"] >= SURE_ONE or len({r["url"] for r in yes if r["score"] >= SURE_MANY}) >= 2
            said = "the same face as" if sure else "a similar face to"
            o |= {"match": "yes", "why": f"{said} {whose} is in {len(shown)} of the {looked} posts looked at",
                  "tie": tie(True, f"{len(shown)} of {looked} posts on this account show{'s' * (len(shown) == 1)} {said} {whose}",
                             yes[0]["url"], yes[0], sure, len(shown))}
            for pic in (o["tie"].get("pics") or [])[:1]:  # this account's post: its date, for the caption under the picture
                when = case.rows("select posted_at from posts where url = ?", pic["url"])
                pic["date"] = (when[0]["posted_at"] or "")[:10] or None if when else None
        elif len(different) >= AGAINST_POSTS:
            o |= {"match": "no", "why": f"{len(different)} of the {looked} posts looked at show one clear face, and it is a different one",
                  "tie": tie(False, f"{len(different)} of {looked} posts on this account show a different face from {whose}", account,
                             next(r for r in mine if r["match"] == "no"), True, len(different))}
        out[account] = o
    return out


def _age(faces: list[dict]) -> dict | None:
    """The apparent age of one person from several of their faces: {looks: years, band, faces}."""
    seen = [f["quality"]["age"] for f in faces if f["quality"].get("age") is not None]
    if not seen:
        return None
    looks = round(float(np.mean(seen)))
    return {"looks": looks, "band": next(name for name, lo, hi in BANDS if looks <= hi), "faces": len(seen)}


def age(pictures, born: str | None, url: str | None = None, on: str | None = None) -> dict:
    """Does the main face on an account look the age the date of birth gives? `pictures`: the account's profile
    picture and a few post thumbnails (paths or PIL images), or a read already made (gallery()["age"]).
    The main face is the one in the most of the pictures; children's faces and drawings are never read.

    {looks: apparent age in years or None, band: "child"|"teens-20s"|"30s-40s"|"50s-60s"|"70+"|None, faces,
    years: their age today (or on `on`, YYYY-MM-DD), fits: True|False|None, why, tie}. Only the clear cases count:
    fits is False, with a strong tie against, when the face reads AGE_GAP years or more older than the date of
    birth (a picture can be old, never from the future, so "younger" says nothing); True, a weak tie for, within
    AGE_FITS years; None otherwise. tie: {kind: "age", for, strong, text, to: None, url} or None."""
    from datetime import date
    read = pictures if isinstance(pictures, dict) or pictures is None else None
    if read is None and pictures:
        cv2 = _cv2()
        det = cv2.FaceDetectorYN.create(_path(DETECTOR), "", (320, 320), DETECT_MIN, 0.3, 50)
        faces = []
        for image in pictures:
            try:
                faces += [f for f in _every(cv2, det, _open(image)) if not f["why"]]
            except OSError:
                continue
        del det
        _gate(faces)
        faces = [f for f in faces if not f["why"]]  # adults' real faces only
        if faces:
            vectors = _embed(faces)
            E = np.stack([vectors[id(f)] for f in faces])
            near = E @ E.T >= LINK
            read = _age([faces[j] for j in np.flatnonzero(near[int(near.sum(axis=1).argmax())])])
    out = {"looks": None, "band": None, "faces": 0, "years": None, "fits": None, "why": "no clear adult face to read", "tie": None} | (read or {})
    try:
        b, d = date.fromisoformat(born), date.fromisoformat(on) if on else date.today()
    except (TypeError, ValueError):
        return out | {"why": "no date of birth to compare with"}
    out["years"] = years = d.year - b.year - ((d.month, d.day) < (b.month, b.day))
    if not read:
        return out
    tie = lambda fits, text: {"kind": "age", "for": fits, "strong": not fits, "text": text, "to": None, "url": url}  # noqa: E731
    why = f"looks about {read['looks']}, {years} by their date of birth"
    if read["looks"] - years >= AGE_GAP:
        return out | {"fits": False, "why": why, "tie": tie(False, "Looks decades older than their date of birth")}
    if abs(read["looks"] - years) <= AGE_FITS and read["band"] != "child":
        return out | {"fits": True, "why": why, "tie": tie(True, "Looks about the age their date of birth gives")}
    return out | {"why": why + ": not clear enough to say"}


def results(case) -> dict[str, dict]:
    """profile URL -> its latest stored result, for search.build() and /person."""
    _table(case)
    return {r["url"]: {**r, "quality": json.loads(r["quality"])}
            for r in case.rows("select * from face_checks where url is not null order by ts, rowid")}


def reason(result: dict) -> tuple[float, str, str] | None:
    """match.score `extra` evidence for one stored result: (bits, "face", why). One capped reason,
    and match.py never lets it count as the second identifier."""
    from . import learning
    if result["match"] == "unclear":
        return 0.0, "face", f"couldn't compare faces: {result['why']}"
    bits = learning.face_bits(result["score"], result["quality"])
    which = "the same face as" if result["match"] == "yes" else "a different face from"
    return bits, "face", f"profile photo shows {which} your reference photo · {result['score']:.2f}"


def _table(case):
    case.db.execute("create table if not exists face_checks (ts text, url text, image text, sha256 text, "
                    "match text, score real, why text, quality text, model text)")


# --- the pipeline ----------------------------------------------------------------------------------

def crop(image):
    """The one clear face in a picture, head and shoulders (a PIL image), or None: no face, or two faces of a similar
    size (it can't say which one). A face under BACKGROUND x the largest is ignored, such as the faint small "ghost"
    portrait on a driver licence. For intake: a licence or ID photo made into a reference photo (add_reference)."""
    return _faces([image])[0].get("crop")


def _faces(images: list) -> list[dict]:
    """Detect, count and align. Each image -> {image, faces_found, quality, why, crop?, aligned?}."""
    cv2 = _cv2()
    det = cv2.FaceDetectorYN.create(_path(DETECTOR), "", (320, 320), DETECT_MIN, 0.3, 50)
    out = []
    for image in images:
        f = {"image": image, "faces_found": 0, "quality": {}, "why": None}
        out.append(f)
        try:
            rgb = _open(image)
        except OSError:
            f["why"] = "couldn't open the image"
            continue
        faces = _detect(cv2, det, rgb)
        big = max((x[2] for x in faces), default=0)
        faces = [x for x in faces if x[2] >= BACKGROUND * big]
        f["faces_found"] = len(faces)
        if not faces:
            f["why"] = "no face found"
            continue
        if len(faces) > 1:
            f["why"] = f"{len(faces)} faces: can't tell which one is the account's"  # no bystander is embedded
            continue
        x = faces[0]
        f["aligned"], q = _align(cv2, rgb, x)
        q["faces"] = len(faces)
        f["quality"] = q
        f["why"] = quality_why(q)
        f["crop"] = _loose(rgb, x[:4])
    del det
    return out


def _every(cv2, det, rgb: np.ndarray) -> list[dict]:
    """Every face in a picture that isn't someone in the background: [{aligned, quality, crop, why}]."""
    faces = _detect(cv2, det, rgb)
    big = max((x[2] for x in faces), default=0)
    out = []
    for x in faces:
        if x[2] >= BACKGROUND * big:
            aligned, q = _align(cv2, rgb, x)
            out.append({"aligned": aligned, "quality": q, "crop": _loose(rgb, x[:4]), "why": quality_why(q)})
    return out


def _align(cv2, rgb: np.ndarray, x) -> tuple[np.ndarray, dict]:
    """One detected face as a 112 px ArcFace crop, with its quality numbers."""
    lm = x[4:14].reshape(5, 2).astype(np.float32)
    eye = lm[1] - lm[0]
    ratio = (lm[2, 0] - lm[:2, 0].mean()) / max(float(np.hypot(*eye)), 1.0)
    bgr = np.ascontiguousarray(rgb[:, :, ::-1])
    m, _ = cv2.estimateAffinePartial2D(lm, ARCFACE, method=cv2.LMEDS)
    aligned = cv2.warpAffine(bgr, m, (112, 112), borderValue=0)
    return aligned, {"face_px": round(float(x[2])), "detector": round(float(x[14]), 3),
                     "yaw": round(math.degrees(math.atan(ratio / 0.55))),  # nose offset, ~0.55 eye widths deep
                     "sharpness": round(float(cv2.Laplacian(cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()), 1)}


def quality_why(q: dict) -> str | None:
    """Why a single detected face can't be compared, from its quality numbers; None = it can."""
    return (f"face too small ({q['face_px']} px)" if q["face_px"] < MIN_FACE else
            f"not sure it's a face (detector {q['detector']:.2f})" if q["detector"] < SURE else
            f"face turned away (about {abs(q['yaw'])}°)" if abs(q["yaw"]) > MAX_YAW else
            f"face too blurred (sharpness {q['sharpness']:.0f})" if q["sharpness"] < MIN_SHARP else
            "may be a child: not compared" if q.get("child", 0) >= CHILD_MAX else
            "doesn't look like a real face (a drawing or an animal)" if q.get("not_real", 0) >= FAKE_MAX else None)


def _gate(faces):
    """CLIP on each face that passed the quality gate: a probable child or a drawing or animal is not compared."""
    faces = list(faces)
    if not faces:
        return
    rows, vectors = similar.labels([f["crop"] for f in faces], PROMPTS, vectors=True)
    head = _age_head()
    for f, row, v in zip(faces, rows, vectors):
        f["quality"].update(child=round(float(row[CHILD].sum()), 2), not_real=round(float(row[FAKE].sum()), 2))
        if head:
            f["quality"]["age"] = round(float(v @ head[0] + head[1]))  # apparent age in years
        f["why"] = quality_why(f["quality"])


def _age_head(cache={}) -> tuple | None:  # noqa: B006  loaded once
    if "head" not in cache:
        file = Path(__file__).with_name("age_head.npz")
        z = np.load(file) if file.exists() else None
        cache["head"] = (z["w"], float(z["b"])) if z is not None and str(z["model"]) == similar.MODEL else None
    return cache["head"]


def _embed(faces: list[dict]) -> dict[int, np.ndarray]:
    """AuraFace embeddings, unit length, keyed by id() of the face; the model is dropped after."""
    if not faces:
        return {}
    cv2 = _cv2()
    net = cv2.dnn.readNetFromONNX(_path(EMBEDDER))
    out = {}
    for i in range(0, len(faces), 16):
        batch = faces[i:i + 16]
        net.setInput(cv2.dnn.blobFromImages([f["aligned"] for f in batch], 1 / 127.5, (112, 112),
                                            (127.5, 127.5, 127.5), swapRB=True))
        for f, v in zip(batch, net.forward()):
            out[id(f)] = v / np.linalg.norm(v)
    del net
    return out


def _detect(cv2, det, rgb: np.ndarray) -> list[np.ndarray]:
    """YuNet finds faces ~10-300 px across: look at the picture at 640 px, then 320 px for close-ups.
    Rows are in the original image's pixels."""
    h, w = rgb.shape[:2]
    for side in (640, 320):
        s = min(1.0, side / max(h, w))
        small = cv2.resize(rgb[:, :, ::-1], (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)
        det.setInputSize((small.shape[1], small.shape[0]))
        _, found = det.detect(small)
        if found is not None and len(found):
            found = found.copy()
            found[:, :14] /= s
            return list(found)
    return []


def _loose(rgb: np.ndarray, box) -> Image.Image:
    """The face with some head and shoulders around it, for CLIP's look at age and realness."""
    x, y, w, h = box
    cx, cy, r = x + w / 2, y + h / 2, max(w, h) * 0.9
    return Image.fromarray(rgb).crop((int(cx - r), int(cy - r), int(cx + r), int(cy + r)))


def _open(image) -> np.ndarray:
    im = image if isinstance(image, Image.Image) else Image.open(image)
    im = ImageOps.exif_transpose(im) or im
    return np.asarray(similar._rgb(im))


def _result(f: dict, match: str, score, why: str) -> dict:
    return {"image": f["image"] if isinstance(f["image"], (str, Path)) else None, "faces_found": f["faces_found"],
            "match": match, "score": score, "why": why, "quality": f["quality"], "model": MODEL}


def _path(model) -> str:
    from huggingface_hub import try_to_load_from_cache
    p = try_to_load_from_cache(model[0], model[2], revision=model[1])
    if not isinstance(p, str):
        raise FaceUnavailable("face models not downloaded: run face.download() (261 MB, once)")
    return p


def _cv2():
    try:
        import cv2
    except ImportError:
        raise FaceUnavailable("face comparison needs OpenCV: uv sync --extra face") from None
    return cv2
