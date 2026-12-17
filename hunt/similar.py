"""Same profile picture? Survives crops, padding, resizing and recompression, where photo.dhash
only links exact re-posts. And, at the end, crossposts(): the same post on two accounts.

Two checks, both on the whole image (no face detection, no face recognition):
  1. CLIP ViT-L/14 embeddings: cosine >= CLIP_MIN. Tolerant, but CLIP compares content, so two
     different studio portraits or two empty-road snapshots score as high as a re-crop.
  2. Pixel alignment: the centre of one picture, searched over scale and position in the other
     (normalised cross-correlation of contrast-normalised edges, after trimming solid padding):
     >= ALIGN_MIN. Only the same photograph lines up edge for edge. A picture under MIN_SIDE pixels
     after trimming has too little in it to tell, so it never matches.
Thresholds are picked for precision on scripts/eval_similar.py: a false link means the wrong
person. CLIP runs on this machine from the local Hugging Face cache (never downloads), fp16 on
Apple's GPU, and is unloaded after each call so it never sits beside another model.
"""

import gc
import re
from contextlib import contextmanager
from itertools import combinations
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops
from scipy.ndimage import gaussian_filter
from scipy.signal import fftconvolve

MODEL = "openai/clip-vit-large-patch14"
BATCH = 8
# Measured by scripts/eval_similar.py : CLIP_MIN keeps ~90% of
# same-picture pairs for the pixel check; ALIGN_MIN is the hardest different pair on the tuning
# half (0.766, two ISS photos of Earth's limb) plus 0.02. Held out: 0 false links in 196,245
# different-picture pairs, 66% of same-picture pairs found (CLIP alone at zero false links: 8%).
CLIP_MIN = 0.75
ALIGN_MIN = 0.79
SIDE = 128  # pixel check resolution (long side); 96 and 160 measured worse
CORE = 0.9  # share of the picture used as the template
EDGE_SIGMA = 3.0  # high-pass: drops the sky-over-road layout that different snapshots share
CONTRAST_SIGMA = 8.0  # local contrast normalisation: one strong horizon can't outvote the texture
MIN_SIDE = 40  # px after trimming; smaller pictures matched different ones by chance
FRACS = np.geomspace(0.5, 1.0, 12)  # one picture may show 50-100% of the other's width


def same_photo(img_a, img_b) -> tuple[bool, float]:
    """(same picture?, CLIP similarity). Loads CLIP for this one pair; use matches() for many."""
    a, b = _rgb(img_a), _rgb(img_b)
    s = cosine(*embed([a, b]))
    return s >= CLIP_MIN and aligned(a, b) >= ALIGN_MIN, round(s, 3)


def matches(images: dict) -> dict[frozenset, float]:
    """Pairs of keys whose images are the same picture: {frozenset({key_a, key_b}): CLIP similarity}.
    `images` maps any key (a profile URL) to a PIL image or a path. CLIP loads once for all of them."""
    keys = list(images)
    pics = [_rgb(images[k]) for k in keys]
    e = embed(pics)
    return {frozenset((keys[i], keys[j])): round(s, 3) for i, j in combinations(range(len(keys)), 2)
            if (s := cosine(e[i], e[j])) >= CLIP_MIN and aligned(pics[i], pics[j]) >= ALIGN_MIN}


def embed(images: list) -> np.ndarray:
    """Unit-length CLIP image embeddings, one row per image (a PIL image or a path)."""
    with _clip() as (torch, model, proc, device, dtype):
        return _images(torch, model, proc, device, dtype, images)


def labels(images: list, prompts: list[str], vectors: bool = False):
    """Zero-shot CLIP: one row per image of probabilities over `prompts` (CLIP's logit scale 100); with `vectors`,
    (those rows, the images' unit-length embeddings) from the one pass."""
    with _clip() as (torch, model, proc, device, dtype):
        v = _images(torch, model, proc, device, dtype, images)
        with torch.no_grad():
            out = model.get_text_features(**proc(text=prompts, return_tensors="pt", padding=True).to(device))
            t = (out if torch.is_tensor(out) else out.pooler_output).float()
        t = (t / t.norm(dim=-1, keepdim=True)).cpu().numpy()
    z = 100 * v @ t.T
    z = np.exp(z - z.max(axis=1, keepdims=True))
    z = z / z.sum(axis=1, keepdims=True)
    return (z, v) if vectors else z


def device():
    """(device, dtype) for a model: the NVIDIA GPU, else Apple's, else the CPU; half precision on a GPU."""
    import torch
    d = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    return d, (torch.float32 if d == "cpu" else torch.float16)


def free(device: str) -> None:
    """Give a dropped model's GPU memory back now."""
    import torch
    gc.collect()
    if device == "cuda":
        torch.cuda.empty_cache()
    elif device == "mps":
        torch.mps.empty_cache()


@contextmanager
def _clip():
    """CLIP ViT-L/14 from the local cache, fp16 on the GPU, unloaded on the way out."""
    import torch
    from transformers import CLIPModel, CLIPProcessor

    dev, dtype = device()
    model = CLIPModel.from_pretrained(MODEL, local_files_only=True, dtype=dtype).to(dev).eval()
    try:
        yield torch, model, CLIPProcessor.from_pretrained(MODEL, local_files_only=True), dev, dtype
    finally:
        del model
        free(dev)


def _images(torch, model, proc, device, dtype, images) -> np.ndarray:
    rows = []
    for i in range(0, len(images), BATCH):
        with torch.no_grad():
            px = proc(images=[_rgb(im) for im in images[i:i + BATCH]], return_tensors="pt")["pixel_values"]
            out = model.get_image_features(pixel_values=px.to(device, dtype))
            v = (out if torch.is_tensor(out) else out.pooler_output).float()  # transformers 5: output object
        rows.append((v / v.norm(dim=-1, keepdim=True)).cpu().numpy())
    return np.concatenate(rows) if rows else np.zeros((0, 768), np.float32)


# --- the same post on two accounts --------------------------------------------------------------------------------------

# Set on a real account's 193 videos : unrelated photos reach 0.745 at most and never line up (0.56)
SAME_PICTURE = 0.97  # cosine of two pictures' embeddings (hunt/reel.py's model) at which they are one picture
NEAR_PICTURE = 0.80  # ...at which they may be (a shrunken or cropped cover): decided by whether they line up (ALIGN_MIN) or the caption is the same
CAPTION_MIN = 25  # characters of a caption, without tags, mentions and links, worth comparing
CAPTION_SAME = 90  # rapidfuzz ratio at which two captions are the same words
CAPTION_STRONG = 60  # characters at which the same caption alone is near proof


def caption_words(text: str | None) -> str:
    """A caption as compared: lower case, no links, #tags or @mentions (creators change those per platform)."""
    import re
    return " ".join(re.sub(r"https?://\S+|[#@][\w.]+", " ", (text or "").lower()).split())


def crossposts(case, items: list[dict], accounts: list[str] | None = None, embedder=None) -> list[dict]:
    """Posts of a candidate account that are the same post as one saved from the case's confirmed accounts (or
    `accounts`): creators put one clip on TikTok, Reels and Shorts, and one match is near proof of one person.

    items: [{url, image: a thumbnail or media file (path or PIL image) or None, caption: text or None}].
    A picture matches when its embedding is the same as a saved photo's or video frame's (SAME_PICTURE), or close
    (NEAR_PICTURE) and the two line up edge for edge or carry the same caption; a caption matches when it is the
    same words (CAPTION_SAME) and long enough to mean something. Returns, for the items that match only:
    [{url, post: the confirmed account's post, account, t: seconds into its video or None, picture: cosine or None,
      lines_up: -1..1 or None, caption: ratio or None, same: "picture"|"caption"|"both",
      tie: {kind: "post", for: True, strong, text, to: the confirmed account, url: the candidate's post}}]."""
    from rapidfuzz import fuzz, process
    from . import extension, posts as posts_, reel
    theirs = {extension.where(a) for a in (accounts or extension.confirmed(case))}
    mine = {p["id"]: p for p in posts_.list_posts(case) if p.get("account_url") and extension.where(p["account_url"]) in theirs}
    if not mine or not items:
        return []
    index = reel.Index(case)
    media = {m["id"]: m for p in mine.values() for m in p["media"]}
    pictures = [(i, a) for i, it in enumerate(items) if it.get("image") is not None
                and (a := _picture(it["image"])) is not None]
    best = {}
    if pictures:
        e = embedder or reel.Embedder(index.model)
        try:
            reel.build(case, [(p, m) for p in mine.values() for m in p["media"]], e, index)  # only what isn't indexed yet
            Q = e.images(np.stack([np.asarray(a.resize((e.side, e.side), Image.Resampling.BICUBIC)) for _, a in pictures]))
        finally:
            if embedder is None:
                e.close()
        rows = index.rows()
        keep = np.flatnonzero(np.isin(rows["post"], list(mine)) & (rows["kind"] <= reel.PHOTO))
        if len(keep):
            sims = Q @ index.matrix()[keep].T
            for (i, a), row in zip(pictures, sims):
                j = int(row.argmax())
                r, cos = keep[j], float(row[j])
                if cos < NEAR_PICTURE:
                    continue
                m, t = media[int(rows["media"][r])], float(rows["t"][r])
                path = case.dir / m["file"]
                shot = path if m["kind"] != "video" else reel.still(path, t, case.dir / "frames" / f"{path.stem}_{int(t * 10):06d}.jpg", 640)
                best[i] = {"post": int(rows["post"][r]), "t": t if m["kind"] == "video" else None, "picture": round(cos, 3),
                           "lines_up": round(aligned(a, _rgb(shot)), 2) if shot else None}
    said = {pid: c for pid, p in mine.items() if len(c := caption_words(p["text"])) >= CAPTION_MIN}
    out = []
    for i, it in enumerate(items):
        pic, cap = best.get(i), None
        words = caption_words(it.get("caption"))
        if len(words) >= CAPTION_MIN and said:
            if pic and pic["post"] in said and (r := fuzz.ratio(words, said[pic["post"]])) >= CAPTION_SAME:
                cap = (pic["post"], r)
            elif hit := process.extractOne(words, said, scorer=fuzz.ratio, score_cutoff=CAPTION_SAME):
                cap = (hit[2], hit[1])
        same_picture = bool(pic) and (pic["picture"] >= SAME_PICTURE or (pic["lines_up"] or -1) >= ALIGN_MIN
                                      or bool(cap and cap[0] == pic["post"]))
        if not same_picture and not cap:
            continue
        post = mine[pic["post"] if same_picture else cap[0]]
        both = same_picture and bool(cap) and cap[0] == post["id"]
        what = "the same picture and caption" if both else "the same picture" if same_picture else "the same caption"
        out.append({"url": it.get("url"), "post": post["url"], "account": post["account_url"],
                    "t": pic["t"] if same_picture else None, "picture": pic["picture"] if same_picture else None,
                    "lines_up": pic["lines_up"] if same_picture else None, "caption": round(cap[1]) if cap else None,
                    "same": "both" if both else "picture" if same_picture else "caption",
                    "tie": {"kind": "post", "for": True, "strong": same_picture or len(words) >= CAPTION_STRONG,
                            "text": f"{what} was posted on both accounts ({post['url']})", "to": post["account_url"],
                            "url": it.get("url")}})
    return out


# --- the same picture or video posted on two of the case's accounts -----------------------------------------------------
# Cheap first: a perceptual hash of every saved thumbnail, photo and video keyframe (no model), kept in the case; only
# the few near-matches are then lined up edge for edge (aligned()), which settles crops and resizes.

HASH = 16  # the hash is HASH x HASH bits: which of two neighbouring cells of the picture is brighter
SHAPES = (9 / 16, 4 / 5, 1.0, 16 / 9, 1.91)  # width / height the platforms crop to: a picture is hashed whole and cut to each
HASH_NEAR = 56  # bits of 256 that differ at most for two pictures to be lined up; set with HASH_SAME on real posts 
HASH_SAME = 14  # ...and at most for a copy that was only resized or saved again: the same picture without lining up
FLAT = 10.0  # brightness spread under which a picture is too plain to compare (a black frame, a blank card)
PLAIN = 48  # set bits (or unset) under which a hash says too little: a line of text on black hashes like any other 
RECURRING = 3  # posts of one account that share a frame before it counts as their intro or end card, and is left out
VERIFY = 8  # near-matches lined up per pair of accounts, closest first
DEEP = 40  # pictures of an account that matched nothing by hash and are looked up among the other's indexed video frames
HASHES = "hashes.npz"
FRAME, PHOTO, COVER = 0, 1, 2  # where a hashed picture comes from: a video keyframe, a photo, a post's saved thumbnail


def _bits(gray: np.ndarray) -> np.ndarray:
    g = np.asarray(Image.fromarray(gray).resize((HASH + 1, HASH), Image.Resampling.BILINEAR), np.int16)
    return (g[:, 1:] > g[:, :-1]).reshape(-1)


def _shapes(gray: np.ndarray) -> list[tuple[int, np.ndarray]]:
    """(shape index, hash) of a grey picture: whole, under the shape nearest its own, and its centre cut to each
    other shape, so a square crop of a tall video's frame still meets the square picture it became."""
    h, w = gray.shape
    if min(h, w) < 24 or gray.std() < FLAT:
        return []
    own = int(np.argmin([abs(np.log(w / h / r)) for r in SHAPES]))
    out = [(own, _bits(gray))]
    for k, r in enumerate(SHAPES):
        if k != own:
            cut = gray[:, (w - round(h * r)) // 2:][:, :round(h * r)] if r < w / h else gray[(h - round(w / r)) // 2:][:round(w / r)]
            if min(cut.shape) >= 24 and cut.std() >= FLAT:
                out.append((k, _bits(cut)))
    return out


def _grey(file) -> np.ndarray | None:
    """A photo or thumbnail as a small grey picture, solid padding cut off."""
    try:
        with Image.open(file) as im:
            im.draft("L", (320, 320))
            im = _trim(_rgb(im)).convert("L")
    except (OSError, ValueError):
        return None
    im.thumbnail((160, 160))
    return np.asarray(im)


def _keyframes(path, seconds: float | None) -> list[tuple[float, np.ndarray]]:
    """(t, small grey picture) for a video's keyframes, at most one a second, in its own shape: one ffmpeg pass,
    like reel.frames but 128 px and unsquashed (the frame is padded to a square on the pipe, the padding cut here)."""
    import subprocess
    from . import reel
    side = 128
    rate = f"fps={min(1.0, reel.MAX_FRAMES / seconds) if seconds else 1:.4f}:round=up,"
    for before in (["-skip_frame", "nokey"], []):  # a video with too few keyframes is read again in full
        done = subprocess.run([reel.ffmpeg(), "-hide_banner", "-nostats", "-loglevel", "info", *before, "-i", str(path), "-an", "-sn",
                               "-vf", f"{rate}scale={side}:{side}:force_original_aspect_ratio=decrease,"
                                      f"pad={side}:{side}:(ow-iw)/2:(oh-ih)/2,showinfo",
                               "-fps_mode", "passthrough", "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True, timeout=900)
        times = [float(m) for m in reel.PTS.findall(done.stderr)]
        n = min(len(times), len(done.stdout) // (side * side))
        if n and not (before and seconds and n < min(seconds, reel.MAX_FRAMES) / reel.SPARSE_S):
            break
    if not n:
        return []
    a = np.frombuffer(done.stdout, np.uint8, n * side * side).reshape(n, side, side)
    lit = a.max(axis=0) > 24  # the frame inside its padding
    ys, xs = np.flatnonzero(lit.any(axis=1)), np.flatnonzero(lit.any(axis=0))
    if not len(ys) or not len(xs):
        return []
    return [(times[i], a[i, ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]) for i in range(n)]


def hashes(case, posts_: list[dict]) -> dict:
    """The perceptual hashes of these posts' pictures: {post, media, t, src, shape: [n], bits: [n, HASH*HASH] bool}, one row a
    picture and shape. Kept in the case (HASHES) and only made for media not hashed yet: a few seconds for a hundred videos."""
    from concurrent.futures import ThreadPoolExecutor
    from . import reel
    file = case.dir / HASHES
    cols = ("post", "media", "t", "src", "shape")
    have = {k: [] for k in (*cols, "bits")} | {"done": set()}
    if file.exists():
        try:
            with np.load(file) as z:
                have = {k: list(z[k]) for k in cols} | {"bits": list(np.unpackbits(z["bits"], axis=1).astype(bool)), "done": set(z["done"].tolist())}
        except (OSError, ValueError, KeyError):
            pass  # unreadable: made again

    def one(p):  # (post id, media id or 0, t or -1, src, shape, bits) for everything of the post not hashed yet
        rows, keys = [], []
        cover = (p.get("extra") or {}).get("thumbnail")
        if cover and -p["id"] not in have["done"]:  # a post's cover is kept under minus its id
            keys.append(-p["id"])
            if (g := _grey(case.dir / cover)) is not None:
                rows += [(p["id"], 0, -1.0, COVER, k, b) for k, b in _shapes(g)]
        for m in p["media"]:
            if m["id"] in have["done"] or m["kind"] == "screenshot":
                continue
            keys.append(m["id"])
            if m["kind"] == "video":
                rows += [(p["id"], m["id"], t, FRAME, k, b) for t, g in _keyframes(case.dir / m["file"], m.get("duration")) for k, b in _shapes(g)]
            elif (g := _grey(case.dir / m["file"])) is not None:
                rows += [(p["id"], m["id"], -1.0, PHOTO, k, b) for k, b in _shapes(g)]
        return rows, keys
    with ThreadPoolExecutor(reel.WORKERS) as pool:
        made = list(pool.map(one, posts_))
    if any(keys for _, keys in made):
        for rows, keys in made:
            have["done"].update(keys)
            for row in rows:
                for k, v in zip((*cols, "bits"), row):
                    have[k].append(v)
        tmp = file.with_suffix(".tmp.npz")
        np.savez(tmp, post=np.array(have["post"], np.int32), media=np.array(have["media"], np.int32), t=np.array(have["t"], np.float32),
                 src=np.array(have["src"], np.uint8), shape=np.array(have["shape"], np.uint8), done=np.array(sorted(have["done"]), np.int64),
                 bits=np.packbits(np.array(have["bits"], bool).reshape(-1, HASH * HASH), axis=1))
        tmp.replace(file)
    wanted = np.isin(np.array(have["post"], np.int32), [p["id"] for p in posts_])
    return {k: np.array(have[k])[wanted] for k in cols} | {"bits": np.array(have["bits"], bool).reshape(-1, HASH * HASH)[wanted]}


def _apart(X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    """Bits that differ between every row of X and every row of Y."""
    x, y = X.astype(np.float32), Y.astype(np.float32)
    return x @ (1 - y).T + (1 - x) @ y.T


def same_posts(case, accounts: list[str] | None = None, deep: bool = True) -> list[dict]:
    """The same picture or video posted on two of the case's accounts (every account with saved posts, confirmed or
    not, or `accounts`): the same frame, saved again, resized or cropped, with or without the same caption.

    Two steps. The hash (no model) finds the same cover, photo or keyframe. A cover taken from another moment of a
    video has no hash to meet, so with `deep`, where one account's videos are in the footage index, up to DEEP of the
    other's pictures that matched nothing are looked up among those frames (crossposts(): the picture model, then
    the same edge-for-edge line-up).

    One entry for each pair of accounts that share a post, the closest match first:
    [{accounts: [a, b], posts: [url, url], dates: [YYYY-MM-DD | None, ...], platforms: [...], what: "photo" | "video" |
      "picture", count: posts that match in all, matches: [[url, url, bits apart or None, lines_up], ...] every one of
      them, differ: hash bits apart (None for a match found in the index), lines_up: -1..1 or None, caption: True when the captions are the same words too, ties: {account: {kind: "post", for: True, strong: True, text, to: the other
      account, url: this account's post}}}]. The text says what was posted and when, nothing about whose it is.
    A frame that recurs in RECURRING or more posts of one account (an intro, an end card) and plain pictures are left out."""
    from datetime import date
    from rapidfuzz import fuzz
    from . import extension, posts as posts_, reel
    only = {extension.where(a) for a in accounts} if accounts else None
    by, name = {}, {}
    for p in posts_.list_posts(case):
        a = p.get("account_url")
        if a and (only is None or extension.where(a) in only):
            by.setdefault(extension.where(a), []).append(p)
            name.setdefault(extension.where(a), a)
    if len(by) < 2:
        return []
    post = {p["id"]: p for ps in by.values() for p in ps}
    h = hashes(case, list(post.values()))
    whose = np.array([extension.where(post[int(i)]["account_url"]) for i in h["post"]])
    on = h["bits"].sum(1)
    keep = (on >= PLAIN) & (on <= HASH * HASH - PLAIN)  # an end card, a title on black: nearly every such picture is "the same"
    for a in by:  # their intro or end card: the same frame in several of their own posts says nothing about another account
        mine = np.flatnonzero((whose == a) & (h["src"] == FRAME))
        if len(mine):
            near = _apart(h["bits"][mine], h["bits"][mine]) <= HASH_SAME
            in_posts = np.array([len(set(h["post"][mine[row]].tolist())) for row in near])
            keep[mine[in_posts >= RECURRING]] = False

    def picture(i):  # the picture behind a hash row, for lining up
        p, src = post[int(h["post"][i])], int(h["src"][i])
        if src == COVER:
            return case.dir / p["extra"]["thumbnail"]
        m = next(m for m in p["media"] if m["id"] == int(h["media"][i]))
        path, t = case.dir / m["file"], float(h["t"][i])
        return path if src == PHOTO else reel.still(path, t, case.dir / "frames" / f"{path.stem}_{int(t * 10):06d}.jpg", 640)

    def frames_of(a) -> list[dict]:  # with deep: the posts of an account whose videos are in the footage index
        return [p for p in by[a] if any(m["kind"] == "video" and m["id"] in index.done for m in p["media"])]

    def looked_up(a, b, matched: set) -> list[tuple]:
        """Pictures of b that matched nothing, found among a's indexed video frames: (post a, post b, None, lines_up)."""
        def shown(p):  # the picture a post is known by: its cover, else its first photo
            cover = (p.get("extra") or {}).get("thumbnail")
            return [case.dir / cover] if cover else [case.dir / m["file"] for m in p["media"] if m["kind"] not in ("video", "screenshot")][:1]
        items = [{"url": str(p["id"]), "image": f, "caption": None} for p in by[b] if p["id"] not in matched for f in shown(p)][:DEEP]
        ids = {p["url"]: p["id"] for p in by[a]}
        return [(ids[m["post"]], int(m["url"]), None, m["lines_up"], None, None) for m in (crossposts(case, items, accounts=[name[a]]) if items else [])
                if m["picture"] is not None and m["post"] in ids]

    def seen(q, row=None) -> dict:
        """A post's picture for the app to show beside the tie, {src, site, date, url}: the picture that matched when
        it is known (a video's frame through the reel's frame route), else its cover or first photo."""
        p, src = post[q], None
        if row is not None and int(h["src"][row]) == FRAME:
            src = f"/api/cases/{case.name}/reel/frame?media={int(h['media'][row])}&t={float(h['t'][row]):.1f}"
        else:
            cover = (p.get("extra") or {}).get("thumbnail")
            file = picture(row) if row is not None else case.dir / cover if cover else \
                next((case.dir / m["file"] for m in p["media"] if m["kind"] not in ("video", "screenshot")), None)
            video = next((m for m in p["media"] if m["kind"] == "video"), None)
            src = f"/evidence/{case.name}/{Path(file).name}" if file else video and f"/api/cases/{case.name}/reel/frame?media={video['id']}&t=0.0"
        return {"src": src, "site": p["source"], "date": (p["posted_at"] or "")[:10] or None, "url": p["url"]}

    said = lambda d: f"{date.fromisoformat(d):%B} {date.fromisoformat(d).day}, {d[:4]}" if d else "date not shown"  # noqa: E731
    index = reel.Index(case) if deep else None
    out, names = [], sorted(by)
    for x, a in enumerate(names):
        for b in names[x + 1:]:
            ia, ib = np.flatnonzero((whose == a) & keep), np.flatnonzero((whose == b) & keep)
            near = {}  # (post a, post b) -> (bits apart, row a, row b): the closest pictures of each pair of posts
            for k in range(len(SHAPES)):
                ka, kb = ia[h["shape"][ia] == k], ib[h["shape"][ib] == k]
                if len(ka) and len(kb):
                    d = _apart(h["bits"][ka], h["bits"][kb])
                    for r, c in zip(*np.nonzero(d <= HASH_NEAR)):
                        key = (int(h["post"][ka[r]]), int(h["post"][kb[c]]))
                        if key not in near or d[r, c] < near[key][0]:
                            near[key] = (int(d[r, c]), int(ka[r]), int(kb[c]))
            found = []
            for (pa, pb), (d, ra, rb) in sorted(near.items(), key=lambda kv: kv[1][0])[:VERIFY]:
                lines = None
                if d > HASH_SAME:  # not plainly a saved-again copy: do they line up edge for edge?
                    fa, fb = picture(ra), picture(rb)
                    lines = round(aligned(_rgb(fa), _rgb(fb)), 2) if fa and fb else None
                    if lines is None or lines < ALIGN_MIN:
                        continue
                found.append((pa, pb, d, lines, ra, rb))
            if deep and len(index):
                if frames_of(a):
                    found += looked_up(a, b, {f[1] for f in found})
                if frames_of(b):
                    found += [(qa, qb, d, lines, None, None) for qb, qa, d, lines, _, _ in looked_up(b, a, {f[0] for f in found})]
            if not found:
                continue
            pa, pb, d, lines, ra, rb = found[0]
            pics = {a: seen(pa, ra), b: seen(pb, rb)}
            kinds = {"video" if any(m["kind"] == "video" for m in post[q]["media"]) else "photo" for q in (pa, pb)}
            what = kinds.pop() if len(kinds) == 1 else "picture"
            words = [caption_words(post[q]["text"]) for q in (pa, pb)]
            same_words = min(map(len, words)) >= CAPTION_MIN and fuzz.ratio(*words) >= CAPTION_SAME
            sides = sorted((((post[q]["posted_at"] or "")[:10] or None, post[q]["source"], post[q]["url"], acct)
                            for q, acct in ((pa, a), (pb, b))), key=lambda side: side[0] or "9")  # the earlier post first, undated last
            text = (f"The same {what} was posted on both accounts{', with the same caption' if same_words else ''} "
                    f"({'; '.join(f'{plat}, {said(day)}' for day, plat, _, _ in sides)})")
            if len(found) > 1:
                text += f". {len(found)} posts match in all"
            out.append({"accounts": [name[a], name[b]], "posts": [post[pa]["url"], post[pb]["url"]],
                        "dates": [(post[q]["posted_at"] or "")[:10] or None for q in (pa, pb)], "platforms": [post[pa]["source"], post[pb]["source"]],
                        "what": what, "count": len(found), "differ": d, "lines_up": lines, "caption": same_words,
                        "matches": [[post[qa]["url"], post[qb]["url"], dd, ll] for qa, qb, dd, ll, _, _ in found],
                        # pics: this account's picture, then the other's, for the app to show side by side
                        "ties": {name[this]: {"kind": "post", "for": True, "strong": True, "text": text, "to": name[other], "url": post[q]["url"],
                                              "pics": [pics[this], pics[other]]}
                                 for this, other, q in ((a, b, pa), (b, a, pb))}})
    return sorted(out, key=lambda r: HASH * HASH if r["differ"] is None else r["differ"])


# --- the case's vehicles in posts ------------------------------------------------------------------------------------

# What a picture of some other vehicle looks like: the target must beat these, not just "a car"
OTHER_VEHICLES = [
    "Toyota Camry", "Toyota Corolla", "Toyota RAV4", "Toyota Tacoma", "Toyota Tundra", "Toyota Highlander", "Toyota Prius",
    "Toyota Sienna", "Toyota 4Runner", "Honda Civic", "Honda Accord", "Honda CR-V", "Honda Pilot", "Honda Odyssey",
    "Ford F-150", "Ford Explorer", "Ford Escape", "Ford Mustang", "Ford Focus", "Ford Transit van", "Ford Ranger",
    "Ford Fusion", "Ford Edge", "Chevrolet Silverado", "Chevrolet Equinox", "Chevrolet Malibu", "Chevrolet Tahoe",
    "Chevrolet Camaro", "Chevrolet Impala", "Chevrolet Cruze", "Chevrolet Suburban", "GMC Sierra", "GMC Yukon",
    "Ram 1500 pickup", "Dodge Charger", "Dodge Challenger", "Dodge Grand Caravan", "Dodge Durango", "Jeep Wrangler",
    "Jeep Grand Cherokee", "Jeep Cherokee", "Chrysler 300", "Chrysler Pacifica", "Nissan Altima", "Nissan Sentra",
    "Nissan Rogue", "Nissan Frontier", "Nissan Maxima", "Hyundai Elantra", "Hyundai Sonata", "Hyundai Tucson",
    "Hyundai Santa Fe", "Kia Optima", "Kia Soul", "Kia Sorento", "Kia Forte", "Subaru Outback", "Subaru Forester",
    "Subaru Impreza", "Mazda 3", "Mazda CX-5", "Volkswagen Jetta", "Volkswagen Passat", "Volkswagen Tiguan",
    "BMW 3 Series", "BMW 5 Series", "BMW X5", "Mercedes-Benz C-Class", "Mercedes-Benz E-Class",
    "Mercedes-Benz Sprinter van", "Audi A4", "Audi Q5", "Lexus RX", "Lexus ES", "Acura MDX", "Infiniti G35",
    "Cadillac Escalade", "Buick Enclave", "Lincoln Navigator", "Tesla Model 3", "Tesla Model Y", "Tesla Model S",
    "Volvo XC90", "Mini Cooper", "Porsche 911", "Harley-Davidson motorcycle", "sport motorcycle", "school bus",
    "semi truck", "box truck", "golf cart", "bicycle"]
COLOURS = {"white": "white", "black": "black", "silver": "silver or gray", "gray": "silver or gray", "grey": "silver or gray",
           "red": "red", "maroon": "red", "burgundy": "red", "blue": "blue", "green": "green", "yellow": "yellow",
           "orange": "orange", "brown": "brown or tan", "tan": "brown or tan", "beige": "brown or tan", "gold": "brown or tan"}
VEHICLE_MIN = 0.05  # the make and model's margin over what any picture looks like; set with VEHICLE_P on Stanford Cars 
VEHICLE_P = 0.5  # its share against OTHER_VEHICLES at which the picture shows that make and model
COLOUR_NOT = 0.6  # another colour's share at which the picture's vehicle is plainly not the registered colour
VEHICLE_STRONG = 3  # posts with the vehicle at which the tie is strong: one sighting of a common car is only a lead


def vehicle_words(v: dict) -> str:
    """"silver Ford F-150" from a vehicle the case lists ({year, make, model, colour}; any may be None)."""
    return " ".join(str(v[k]).strip() for k in ("colour", "make", "model") if v.get(k))


def of_case(case) -> list[dict]:
    """The vehicles the case lists (the TLO intake's): [] when it lists none."""
    from . import intake
    try:
        return [v for v in intake.subject_file(case).get("vehicles") or [] if v.get("make") and v.get("model")]
    except AttributeError:  # an intake from before vehicles were kept
        return []


def shows_vehicle(E: np.ndarray, v: dict, text) -> np.ndarray:
    """For each picture vector in E (hunt/reel.py's model): how surely it shows this make and model, 0 when it
    doesn't (not a vehicle, another vehicle, plainly another colour), else its share against OTHER_VEHICLES.
    `text(list of str)` gives the words' unit vectors."""
    from . import reel
    make, model = str(v["make"]).strip(), str(v["model"]).strip()
    mine = lambda o: o.lower().split()[0] == make.lower().split()[0] and model.lower().split()[0] in o.lower()  # noqa: E731
    others = [o for o in OTHER_VEHICLES if not mine(o)]
    T = text([f"a photo of a {make} {model}", *(f"a photo of a {o}" for o in others), *reel.NOTHING])
    sims = E @ T.T
    cars, nothing = sims[:, :1 + len(others)], sims[:, 1 + len(others):]
    z = np.exp(100 * (cars - cars.max(axis=1, keepdims=True)))
    p = z[:, 0] / z.sum(axis=1)
    ok = (cars[:, 0] - nothing.max(axis=1) >= VEHICLE_MIN) & (p >= VEHICLE_P)
    group = COLOURS.get(str(v.get("colour") or "").lower().strip())
    if group and ok.any():
        groups = sorted(set(COLOURS.values()))
        c = E[ok] @ text([f"a photo of a {g} vehicle" for g in groups]).T
        c = np.exp(100 * (c - c.max(axis=1, keepdims=True)))
        c /= c.sum(axis=1, keepdims=True)
        wrong = (c.argmax(axis=1) != groups.index(group)) & (c.max(axis=1) >= COLOUR_NOT)
        ok[np.flatnonzero(ok)[wrong]] = False
    return np.where(ok, p, 0.0).astype(np.float32)


def vehicles(case, vehicles: list[dict] | None = None, items: list[dict] | None = None,
             accounts: list[str] | None = None, embedder=None) -> list[dict]:
    """The case's vehicles (or `vehicles`: [{year, make, model, colour}]) in the saved posts of the confirmed
    accounts (or `accounts`), or, with `items` ([{url, image}], a candidate account's post pictures), in those.
    One entry per vehicle, seen or not: [{vehicle: "silver Ford F-150", posts: posts it is in, of: posts looked at,
    moments: [{url, post_id, media_id, t, score}] best first, tie}]. tie is None when it isn't seen, else
    {kind: "vehicle", for: True, strong: in VEHICLE_STRONG posts or more, text, to: None, url: the best post}."""
    from . import extension, posts as posts_, reel
    wanted = of_case(case) if vehicles is None else [v for v in vehicles if v.get("make") and v.get("model")]
    if not wanted:
        return []
    index = reel.Index(case)
    if items is not None:
        pictures = [(it, a) for it in items if it.get("image") is not None and (a := _picture(it["image"])) is not None]
        e = embedder or (reel.Embedder(index.model) if pictures else None)
        try:
            E = e.images(np.stack([np.asarray(a.resize((e.side, e.side), Image.Resampling.BICUBIC)) for _, a in pictures])) \
                if pictures else np.zeros((0, 1), np.float32)
        finally:
            if embedder is None and e:
                e.close()
        where = [{"url": it.get("url"), "post_id": None, "media_id": None, "t": None} for it, _ in pictures]
    else:
        theirs = {extension.where(a) for a in (accounts or extension.confirmed(case))}
        mine = {p["id"]: p for p in posts_.list_posts(case) if p.get("account_url") and extension.where(p["account_url"]) in theirs}
        todo = [(p, m) for p in mine.values() for m in p["media"] if m["id"] not in index.done]
        if todo:  # only what isn't indexed yet
            e = embedder or reel.Embedder(index.model)
            try:
                reel.build(case, todo, e, index)
            finally:
                if embedder is None:
                    e.close()
        rows = index.rows()
        keep = np.flatnonzero(np.isin(rows["post"], list(mine)) & (rows["kind"] <= reel.PHOTO)) if len(index) else np.zeros(0, int)
        E = index.matrix()[keep] if len(keep) else np.zeros((0, 1), np.float32)
        where = [{"url": mine[int(rows["post"][r])]["url"], "post_id": int(rows["post"][r]), "media_id": int(rows["media"][r]),
                  "t": float(rows["t"][r]) if rows["kind"][r] == reel.FRAME else None} for r in keep]
    text = lambda words: reel.text_vectors(case, words, index.model, embedder)  # noqa: E731
    out = []
    for v in wanted:
        score = shows_vehicle(E, v, text) if len(where) else np.zeros(0)
        best = {}  # one moment per post: its surest picture
        for i in np.flatnonzero(score > 0):
            if where[i]["url"] not in best or score[i] > best[where[i]["url"]]["score"]:
                best[where[i]["url"]] = where[i] | {"score": round(float(score[i]), 3)}
        moments = sorted(best.values(), key=lambda m: -m["score"])
        words, n = vehicle_words(v), len(moments)
        out.append({"vehicle": words, "posts": n, "of": len({w["url"] for w in where}), "moments": moments,
                    "tie": {"kind": "vehicle", "for": True, "strong": n >= VEHICLE_STRONG, "to": None, "url": moments[0]["url"],
                            "text": f"A {words} like the one registered to them, in {n} post{'s' if n > 1 else ''}"} if n else None})
    return out


def _picture(im) -> Image.Image | None:
    try:
        return _rgb(im)
    except (OSError, ValueError):
        return None


def cosine(a, b) -> float:
    return float(np.dot(np.asarray(a, np.float32), np.asarray(b, np.float32)))


def aligned(a: Image.Image, b: Image.Image) -> float:
    """How well the two pictures line up edge for edge at the best scale and offset (-1 to 1),
    either way round, after trimming solid padding; -1 if either is too small to tell."""
    a, b = _trim(a), _trim(b)
    if min(*a.size, *b.size) < MIN_SIDE:
        return -1.0
    return max(_find(a, b), _find(b, a))


def _find(x: Image.Image, y: Image.Image) -> float:
    """Best normalised cross-correlation of x's centre inside y, if x shows FRACS of y's width."""
    s = SIDE / max(y.size)
    Y = _edges(y, round(y.width * s), round(y.height * s))
    c = np.pad(Y.cumsum(0).cumsum(1), ((1, 0), (1, 0)))  # integral images: window sums in O(1)
    c2 = np.pad((Y * Y).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    best = -1.0
    for f in FRACS:
        w = f * Y.shape[1] if x.width / x.height >= y.width / y.height else f * Y.shape[0] * x.width / x.height
        X = _edges(x, round(w), round(w * x.height / x.width))
        th, tw = int(X.shape[0] * CORE), int(X.shape[1] * CORE)
        if th < 8 or tw < 8 or th > Y.shape[0] or tw > Y.shape[1]:
            continue
        T = X[(X.shape[0] - th) // 2:][:th, (X.shape[1] - tw) // 2:][:, :tw]
        T = T - T.mean()
        tt = (T * T).sum()
        if tt < 1e-6:
            continue
        box = lambda c: c[th:, tw:] - c[:-th, tw:] - c[th:, :-tw] + c[:-th, :-tw]
        var = np.maximum(box(c2) - box(c) ** 2 / T.size, 1e-6)
        best = max(best, float((fftconvolve(Y, T[::-1, ::-1], "valid") / np.sqrt(var * tt)).max()))
    return best


def _edges(im: Image.Image, w: int, h: int) -> np.ndarray:
    g = np.asarray(im.convert("L").resize((max(w, 1), max(h, 1)), Image.Resampling.BILINEAR), np.float64)
    e = g - gaussian_filter(g, EDGE_SIGMA)
    return e / (np.sqrt(gaussian_filter(e * e, CONTRAST_SIGMA)) + 4.0)  # +4 grey levels: flat areas stay flat


def _trim(im: Image.Image) -> Image.Image:
    """Cut solid padding off (the corners' colour, with room for JPEG noise)."""
    corners = [im.getpixel(p) for p in ((0, 0), (im.width - 1, 0), (0, im.height - 1), (im.width - 1, im.height - 1))]
    bg = max(set(corners), key=corners.count)
    box = ImageChops.difference(im, Image.new("RGB", im.size, bg)).convert("L").point(lambda v: 255 if v > 24 else 0).getbbox()
    return im.crop(box) if box and (box[2] - box[0]) * (box[3] - box[1]) > 0.2 * im.width * im.height else im


def _rgb(im) -> Image.Image:
    """RGB with transparency flattened onto white, so a logo with and without its alpha matches."""
    if isinstance(im, (str, Path)):
        with Image.open(im) as f:
            return _rgb(f.copy())
    im = im.convert("RGBA")
    return Image.alpha_composite(Image.new("RGBA", im.size, "white"), im).convert("RGB")


# --- one vehicle on two accounts: a clue that grows with how sure the match is ---------------------------------------
# the owner, 2026-12-05: "u can be not super strict with vehicle description even black motorcycle would be enough to start
# on since this is just one of many clue factors". A loose match (same kind, same colour) is a small weight; the
# describer's "the same vehicle" (two crops, P >= 0.85) more; the same plate read on both, most.
KINDS = [("motorcycle", r"motor ?cycle|motorbike|sport ?bike|dirt ?bike|scooter|moped|\bbike\b"), ("bicycle", r"bicycle|\bbmx\b"),
         ("pickup truck", r"pick-?up|\btruck\b"), ("van", r"\bvan\b|minivan"), ("SUV", r"\bsuv\b|crossover|jeep"),
         ("car", r"\bcar\b|sedan|coupe|hatchback|convertible|wagon")]


def vehicle_kind(text: str) -> str | None:
    t = (text or "").lower()
    return next((k for k, pat in KINDS if re.search(pat, t)), None)


def colour_group(text: str) -> str | None:
    words = re.findall(r"[a-z]+", (text or "").lower())
    return next((COLOURS[w] for w in words if w in COLOURS), None)


def _plate(p: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (p or "").upper())


def _same_word(u: str, v: str) -> bool:
    """One model word on both: equal, or one letter apart for 4+ letters (a badge read as "nnja" is "ninja")."""
    if u == v:
        return True
    if min(len(u), len(v)) < 4 or abs(len(u) - len(v)) > 1:
        return False
    prev = list(range(len(v) + 1))
    for i, cu in enumerate(u, 1):
        cur = [i]
        for j, cv in enumerate(v, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (cu != cv)))
        prev = cur
    return prev[-1] <= 1


def vehicle_tie(a: list[dict], b: list[dict], same: dict | None = None) -> dict | None:
    """The best tie between vehicles seen on two accounts, or None. a, b: sightings [{post_url, type, colour, plate,
    crop_box, t, words (model words: vehicle_words_in)}] (the describer's); same: {(i, j): P} from the two-crop "same vehicle?" check. The clue
    {type: "vehicle", tier: loose|same|plate, weight (bits), url, quote, pictures: [{url, box, t}, ...]} says only what
    the pictures show ("A black motorcycle appears in posts on both accounts")."""
    from . import match
    bits = {"loose": match.bits(0.3, 0.1), "model": match.bits(0.45, 0.05), "same": match.bits(0.6, 0.02),
            "plate": match.bits(0.9, 0.001)}
    best = None
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            kind = vehicle_kind(x.get("type"))
            if not kind or kind != vehicle_kind(y.get("type")):
                continue
            cx, cy = colour_group(x.get("colour")), colour_group(y.get("colour"))
            shared = sorted({v for u in x.get("words") or () for v in y.get("words") or () if _same_word(u, v)})
            tier = "plate" if _plate(x.get("plate")) and len(_plate(x.get("plate"))) >= 4 and _plate(x.get("plate")) == _plate(y.get("plate")) \
                else "same" if (same or {}).get((i, j), 0) >= 0.85 \
                else "model" if cx and cx == cy and shared else "loose" if cx and cx == cy else None
            if tier and (not best or bits[tier] > best["weight"]):
                what = f"{'an' if (cx or kind)[0] in 'aeiou' else 'a'} {cx + ' ' if cx else ''}{kind}"
                best = {"type": "vehicle", "tier": tier, "weight": round(bits[tier], 2), "url": x.get("post_url"),
                        "quote": f"{what[0].upper()}{what[1:]} appears in posts on both accounts"
                                 + (" with the same plate" if tier == "plate" else
                                    f", with “{shared[0].capitalize()}” on it or its post on both" if tier == "model" else ""),
                        "pictures": [{"url": z.get("post_url"), "media_id": z.get("media_id"), "box": z.get("crop_box"), "t": z.get("t")}
                                     for z in (x, y)]}
    return best


# Model words: a badge read off the crop ("Ninja"), the describer's make and model, and a make or model named in the
# post's caption or speech. "same model" (between loose and same) needs one on both sides.
MAKES = {w for v in OTHER_VEHICLES for w in re.findall(r"[a-z0-9-]+", v.lower())} | {
    "kawasaki", "ninja", "yamaha", "honda", "suzuki", "ducati", "ktm", "harley", "davidson", "triumph", "aprilia", "indian",
    "gsxr", "gsx-r", "cbr", "zx6r", "zx-6r", "zx10r", "r1", "r3", "r6", "r7", "mt-07", "mt-09", "mt07", "mt09", "duke",
    "panigale", "monster", "hayabusa", "grom", "rebel", "vespa", "polaris", "can-am", "jeep", "wrangler", "silverado",
    "tacoma", "tundra", "ram", "bronco", "mustang", "camaro", "corvette", "charger", "challenger", "civic", "accord",
    "corolla", "camry", "prius", "tesla", "rav4", "cr-v", "f-150", "f150", "sierra", "4runner", "miata", "wrx", "sti"}
NOT_MODEL = {"photo", "truck", "van", "motorcycle", "series", "class", "sport", "model", "bus", "semi", "box", "golf", "cart",
             "school", "bicycle", "tiktok", "instagram", "reels", "the", "and", "for", "with", "new", "my", "cars", "car",
             "motor", "s", "x", "3", "5", "a4", "q5", "es", "rx", "c-class", "e-class", "sprinter", "cooper", "mini"}


def vehicle_words_in(*texts: str, badge: bool = False) -> list[str]:
    """Model words in these texts: a known make or model; with badge (text read off the vehicle itself) any word of 3+
    letters that isn't a watermark or a common word."""
    out = []
    for t in texts:
        for w in re.findall(r"[a-z0-9][a-z0-9-]*", re.sub(r"@[\w.]+", " ", (t or "").lower())):  # a watermark's @handle never
            if w in NOT_MODEL or w.isdigit():
                continue
            if w in MAKES or badge and len(w) >= 3 and w.isalpha():
                out.append(w)
    return list(dict.fromkeys(out))


# --- live: each account's vehicles, and the tie to the accounts she chose ---------------------------------------------
VEHICLE_LOOK = 12  # pictures per account asked of the describer: the image model's likeliest vehicles
VEHICLE_AT_ONCE = 6  # describer calls at once, across accounts (two helpers, a few slots each)
VEHICLE_TEXTS = ["a photo of a car", "a photo of a motorcycle", "a photo of a pickup truck", "a photo of an SUV", "a photo of a van"]
VEHICLE_SEEN = "create table if not exists vehicle_seen (media_id int, t real, account_url text, data text, primary key (media_id, t))"


def _ocr():
    try:
        from .extract import image_text
        return image_text
    except ImportError:
        return None


def named(post: dict) -> list[str]:
    """Make and model words the post says (caption, slide text, speech): extract.vehicles' facts when the extract
    session's reader is here ("my new R6"), else the known makes and models in those words."""
    x = post.get("extra") or {}
    try:
        from .extract import vehicles as read
        return vehicle_words_in(*(" ".join(str(f["value"].get(k) or "") for k in ("make", "model"))
                                  for f in read([post]) if isinstance(f.get("value"), dict)), badge=True)
    except ImportError:
        return vehicle_words_in(post.get("text") or "", *(x.get("slide_text") or []), *(x.get("transcripts") or {}).values())


async def vehicle_sightings(case, account_url: str, index=None, embedder=None, gate=None) -> list[dict]:
    """The vehicles in an account's saved pictures and video frames: the VEHICLE_LOOK likeliest by the image model
    (hunt/reel.py's index of the case) asked of the describer (vlm.vehicle), the crop read for a badge
    (extract.image_text, fine) and the post's caption and speech for a make or model. Kept per picture in
    vehicle_seen, so each is asked once. [{post_url, media_id, t, type, colour, make_model, marks, plate, crop_box,
    words}]."""
    import asyncio
    import json
    from . import posts as posts_, reel, vlm
    case.db.execute(VEHICLE_SEEN)
    mine = {p["id"]: p for p in posts_.list_posts(case) if p.get("account_url") == account_url}
    index = index or reel.Index(case)
    pictures = {reel.KINDS.index(k) for k in ("photo", "frame") if k in reel.KINDS}
    rows = [i for i, pid in enumerate(index.post) if pid in mine and int(index.kind[i]) in pictures]
    if not rows:
        return []
    E = index.matrix()[rows]
    T = reel.text_vectors(case, VEHICLE_TEXTS + reel.NOTHING, index.model, embedder)
    S = E @ T.T
    margin = S[:, :len(VEHICLE_TEXTS)].max(axis=1) - S[:, len(VEHICLE_TEXTS):].max(axis=1)
    top = [rows[k] for k in np.argsort(-margin)[:VEHICLE_LOOK] if margin[k] > 0]
    ocr = _ocr()
    media = {m["id"]: m for p in mine.values() for m in p["media"]}
    gate = gate or asyncio.Semaphore(VEHICLE_AT_ONCE)

    async def one(i):
        mid, t, post = int(index.media[i]), float(index.t[i]), mine[index.post[i]]
        had = case.rows("select data from vehicle_seen where media_id = ? and t = ?", mid, t)
        if had:
            got = json.loads(had[0]["data"])
        else:
            m = media.get(mid)
            path = case.dir / m["file"] if m and m.get("file") else None
            if path and m["kind"] == "video":
                path = await asyncio.to_thread(reel.clearest, path, t, case.dir / "frames" / f"vehicle_{mid}_{int(t * 10):06d}.jpg")
            got = None
            if path and Path(path).is_file():
                async with gate:  # the describer's calls side by side: the helpers serve several at once
                    seen = await vlm.vehicle(str(path))
                if seen:
                    im = Image.open(path).convert("RGB")
                    w, h = im.size
                    x0, y0, x1, y1 = seen["box"]
                    box = [int(x0 * w / 1000), int(y0 * h / 1000), int(x1 * w / 1000), int(y1 * h / 1000)]
                    badge = [f["value"]["text"] for f in (await asyncio.to_thread(ocr, im.crop(box), 0.5, True) if ocr else [])]
                    got = {k: v for k, v in seen.items() if k != "box"} | {
                        "crop_box": box, "badge": badge[:8],
                        "words": vehicle_words_in(seen["make_model"]) + vehicle_words_in(*badge, badge=True) + named(post)}
                    got["words"] = list(dict.fromkeys(got["words"]))
            case.db.execute("insert or replace into vehicle_seen values (?, ?, ?, ?)", (mid, t, account_url, json.dumps(got)))
            case.db.commit()
        return got and got | {"post_url": post["url"], "media_id": mid, "t": t if t >= 0 else None}
    return [x for x in await asyncio.gather(*(one(i) for i in top)) if x]


async def vehicle_clues(case, emit=lambda e: None) -> list[dict]:
    """The same vehicle on an account she chose ("That's them") and on another possible account: a `vehicle` clue on
    the other (vehicle_tie: loose, same model, same vehicle, same plate), with both pictures for the side-by-side; and
    a vehicle the subject file lists, seen on any account (tier "registered"). Returns the clues added."""
    import asyncio
    from . import match, reel
    from .detective import add_clue
    from . import posts as posts_
    case.db.executescript(posts_.SCHEMA + posts_.EXTRA)  # a case with no posts saved yet has no posts table
    him = {u for u, d in case.decisions().items() if d["decision"] == "him"}
    accounts = sorted({r["account_url"] for r in case.rows("select distinct account_url from posts where account_url is not null")})
    if not accounts:
        return []
    index, gate = reel.Index(case), asyncio.Semaphore(VEHICLE_AT_ONCE)  # one gate for every account's describer calls
    seen = dict(zip(accounts, await asyncio.gather(*(vehicle_sightings(case, u, index, gate=gate) for u in accounts)))) if him else {}
    added = []
    if of_case(case):  # the subject file's own vehicles, on any account: "a silver Ford F-150 like the one registered to them"
        for u in accounts:
            for v in await asyncio.to_thread(vehicles, case, None, None, [u]):
                if (t := v.get("tie")) and add_clue(case, u, clue := {
                        "type": "vehicle", "tier": "registered", "weight": round(match.bits(0.6, 0.02) if t["strong"] else match.bits(0.4, 0.1), 2),
                        "url": t["url"], "quote": t["text"], "pictures": [{"url": m["url"], "media_id": m["media_id"], "box": None, "t": m["t"]}
                                                                          for m in v["moments"][:2]]}):
                    added.append(clue | {"account": u})
    for a in (u for u in accounts if match.norm_url(u) in him and seen[u]):
        for b in (u for u in accounts if match.norm_url(u) not in him and seen[u]):
            tie = vehicle_tie(seen[a], seen[b])
            if tie and add_clue(case, b, tie):
                added.append(tie | {"account": b})
                emit({"type": "log", "message": tie["quote"]})  # what the pictures show; no grade on her feed
    return added
