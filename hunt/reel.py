"""The footage index: one embedding per photo and per kept video frame, plus the captions, saved beside case.db
(reel.npz). Built once; after that every look-for item and anything typed ("ladder", "jet ski", "mowing") is a
similarity lookup over it: instant, no rescan.

    frames(path, seconds)   a video's keyframes as (t, RGB array), near-duplicates dropped; nothing else is decoded
    picture(path)           a photo the same way
    Embedder                the image-text model on the graphics card (CUDA, Apple's, else the CPU), fp16, big batches
    Index(case)             the saved rows: add(), save() as it goes (a crash resumes), sims(text vectors)
    build(case, ...)        index what isn't indexed yet, most promising first
    search(case, "ladder")  ranked moments for anything typed
    moments(...)            rows over a threshold -> photos and stretches of video, best first
"""

import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import photo, similar

# SigLIP 2 so400m: zero-shot ImageNet 84.1 against CLIP ViT-L/14's 75.5 (arXiv 2502.14786); on Hunt's labelled set
# see the project notes. Any CLIP-style model on Hugging Face works: the index remembers which one made it.
MODEL = os.environ.get("HUNT_REEL_MODEL", "google/siglip2-so400m-patch16-384")
FILE = "reel.npz"
BATCH = 32  # pictures through the model at once: half of 64 costs no speed (decoding is the limit) and leaves the card's memory to the describer
SPARSE_S = 4.0  # a video with fewer distinct keyframes than one per this many seconds is decoded in full
MAX_FRAMES = 600  # per video: one a second for ten minutes, spread thinner over anything longer
MERGE_S = 6  # frames this close in time are one moment
WORKERS = 6  # ffmpeg processes decoding at once
KINDS = ("frame", "photo", "caption", "speech")
FRAME, PHOTO, CAPTION, SPEECH = range(4)
PTS = re.compile(rb"pts_time:([\d.]+)")


def ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def frames(path, seconds: float | None = None, side: int = 384, gpu: bool = False,
           keyframes: bool = True) -> list[tuple[float, np.ndarray]]:
    """(t, side x side RGB) frames of a video, at most one a second, squashed square as the model reads pictures,
    near-duplicates of the previous kept frame dropped. keyframes: the decoder is told to skip everything but
    keyframes, so an H.264 or HEVC video costs a fraction of a full decode (VP9 in WebM ignores the flag and is
    decoded in full: measured). A video whose keyframes are rarer than one per SPARSE_S seconds is read again in full."""
    rate = f"fps={min(1.0, MAX_FRAMES / seconds) if seconds else 1:.4f}:round=up,"  # up: the last second is kept
    kept = _distinct(_decode(path, side, ["-skip_frame", "nokey"] if keyframes else [], rate, gpu))
    if keyframes and (not kept or (seconds and len(kept) < min(seconds, MAX_FRAMES) / SPARSE_S)):
        kept = _distinct(_decode(path, side, [], rate, gpu))
    return kept


def _distinct(shots):
    kept, last = [], None
    for t, a in shots:
        h = photo.dhash(Image.fromarray(a))
        if last is None or not photo.same_image(h, last):
            kept.append((t, a))
            last = h
    return kept


def _decode(path, side: int, before: list[str], filters: str, gpu: bool) -> list[tuple[float, np.ndarray]]:
    """ffmpeg -> raw RGB frames on a pipe (no JPEG round trip); showinfo gives each frame's time."""
    cmd = [ffmpeg(), "-hide_banner", "-nostats", "-loglevel", "info", *(["-hwaccel", "cuda"] if gpu else []), *before,
           "-i", str(path), "-an", "-sn", "-vf", f"{filters}scale={side}:{side},showinfo", "-fps_mode", "passthrough",
           "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    done = subprocess.run(cmd, capture_output=True, timeout=900)
    times = [float(m) for m in PTS.findall(done.stderr)]
    n = min(len(times), len(done.stdout) // (side * side * 3))
    if done.returncode and not n and gpu:  # a codec the card can't decode: the CPU can
        return _decode(path, side, before, filters, False)
    a = np.frombuffer(done.stdout, np.uint8, n * side * side * 3).reshape(n, side, side, 3)
    return [(times[i], a[i]) for i in range(n)]


def picture(path, side: int = 384) -> np.ndarray | None:
    """A photo as the model reads it (upright, transparency on white, squashed square); None if it can't be opened."""
    try:
        with Image.open(path) as im:
            im = similar._rgb(ImageOps.exif_transpose(im) or im)
            return np.asarray(im.resize((side, side), Image.Resampling.BICUBIC))
    except (OSError, ValueError):
        return None


def still(path, t: float, out: Path, side: int = 960) -> Path | None:
    """One full frame at t seconds as a JPEG (the picture a moment is shown and kept by), made once; None if the
    video has no frame there (t at or past its end)."""
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", f"{max(t, 0):.2f}", "-i", str(path), "-frames:v", "1",
                        "-vf", f"scale='min({side},iw)':-2", "-q:v", "3", str(out)], capture_output=True, timeout=120)
    return out if out.exists() and out.stat().st_size else None


CLIP_S, CLIP_SIDE = 10, 540  # a kept moment: at most this many seconds, its short side at most this many pixels


def clip(path, t0: float, t1: float, out: Path) -> Path | None:
    """The stretch t0-t1 (at most CLIP_S) as a small MP4 with its sound: what the app loops while she reviews, kept
    when the video itself is not. None when the file has no picture there."""
    out.parent.mkdir(parents=True, exist_ok=True)
    fit = f"scale='if(gt(iw,ih),-2,min({CLIP_SIDE},iw))':'if(gt(iw,ih),min({CLIP_SIDE},ih),-2)'"
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", f"{max(t0, 0):.2f}", "-i", str(path), "-t", f"{min(max(t1 - t0, 1), CLIP_S):.2f}",
                    "-map", "0:v:0", "-map", "0:a:0?", "-vf", fit, "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(out)],
                   capture_output=True, timeout=120)
    return out if out.exists() and out.stat().st_size else None


def sharpness(file) -> float:
    """How sharp a picture is (the variance of its Laplacian at 320 px across): motion blur and missed focus score low."""
    im = Image.open(file).convert("L")
    g = np.asarray(im.resize((320, max(8, round(320 * im.height / im.width)))), np.float32)
    return float((4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]).var())


def clearest(path, t: float, out: Path, side: int = 960, span: float = 0.6) -> Path | None:
    """The clearest full frame of the moment at t: the sharpest of five within `span` seconds, the one at t unless
    another is plainly sharper (the best-scoring frame is often mid-motion). A JPEG at `out`, made once: the picture
    a moment is kept by, the screenshot she would have taken. None if the video has no frame there."""
    if out.exists() and out.stat().st_size:
        return out
    shots = [(f, dt) for dt in (0, -span / 2, span / 2, -span, span)
             if (f := still(path, max(t + dt, 0), out.with_name(f"{out.stem}_{dt:+.1f}{out.suffix}"), side))]
    if not shots:
        return None
    best = max(shots, key=lambda x: sharpness(x[0]) * (1 if x[1] == 0 else 0.85))[0]
    best.replace(out)
    for f, _ in shots:
        f.unlink(missing_ok=True)
    return out


def stills(path, t0: float, t1: float, n: int, folder: Path, side: int = 640) -> list[tuple[float, Path]]:
    """Up to n frames spread over a moment (padded a second each side), for the describer: the only full decode there is."""
    a, b = max(t0 - 1, 0), t1 + 1
    times = [round(a + (b - a) * i / (n - 1), 1) for i in range(n)] if n > 1 else [round((a + b) / 2, 1)]
    shots = [(t, still(path, t, folder / f"{Path(path).stem}_{int(t * 10):06d}_{side}.jpg", side)) for t in times]
    return [(t, f) for t, f in shots if f]


# Silero VAD (MIT, 2.2 MB, CPU): is anyone speaking? A video with no speech (music, a dance, silence) never goes to
# whisper, the slowest step on a shared card. Pinned revision and file; fetched once like the face models.
VAD = ("onnx-community/silero-vad", "e71cae966052b992a7eca6b17738916ce0eca4ec", "onnx/model.onnx")
SPEECH_S = 1.0  # seconds of speech a video needs before it is transcribed
_vad = [None]


def _vad_session():
    if _vad[0] is None:
        try:
            import onnxruntime
            from huggingface_hub import hf_hub_download
            _vad[0] = onnxruntime.InferenceSession(hf_hub_download(VAD[0], VAD[2], revision=VAD[1]), providers=["CPUExecutionProvider"])
        except Exception:  # noqa: BLE001  offline or missing: every loud video is transcribed, as before
            _vad[0] = False
    return _vad[0]


def speech_seconds(pcm: np.ndarray) -> float | None:
    """Seconds of speech in 16 kHz mono int16 sound (Silero's chance of speech over 0.5 per 32 ms); None when the
    detector can't be had."""
    s = _vad_session()
    if not s:
        return None
    x, state, ctx, speech = pcm.astype(np.float32) / 32768, np.zeros((2, 1, 128), np.float32), np.zeros(64, np.float32), 0
    for i in range(0, len(x) - 511, 512):
        chunk = np.concatenate([ctx, x[i:i + 512]])  # v5 reads each 512-sample chunk with the 64 samples before it
        out, state = s.run(None, {"input": chunk[None], "state": state, "sr": np.array(16000, np.int64)})
        speech += float(out[0][0]) > 0.5
        ctx = chunk[-64:]
    return speech * 512 / 16000


def voice(path, limit_s: int = 600) -> bytes | None:
    """The video's sound as a 16 kHz mono WAV if someone speaks in it (SPEECH_S of speech by Silero VAD; without the
    detector, 2 s louder than -40 dBFS) in the first limit_s seconds, else None: no speech, no whisper."""
    done = subprocess.run([ffmpeg(), "-v", "error", "-i", str(path), "-vn", "-t", str(limit_s), "-ac", "1", "-ar", "16000",
                           "-f", "s16le", "-"], capture_output=True, timeout=300)
    pcm = np.frombuffer(done.stdout[:len(done.stdout) // 2 * 2], np.int16)
    if len(pcm) < 16000:
        return None
    halves = pcm[:len(pcm) // 8000 * 8000].reshape(-1, 8000).astype(np.float32)  # half-second windows
    if (np.sqrt((halves ** 2).mean(axis=1)) > 32768 * 10 ** (-40 / 20)).sum() < 4:
        return None
    if (said := speech_seconds(pcm)) is not None and said < SPEECH_S:
        return None
    import io
    import wave
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


class Embedder:
    """One image-text model from the local Hugging Face cache (never downloads), half precision on a graphics card."""

    def __init__(self, name: str = MODEL, device: str | None = None):
        import torch
        from transformers import AutoModel, AutoProcessor
        self.torch, self.name = torch, name
        self.device, self.dtype = (device, torch.float32) if device == "cpu" else similar.device()
        try:
            self.model = AutoModel.from_pretrained(name, local_files_only=True, dtype=self.dtype).to(self.device).eval()
            self.proc = AutoProcessor.from_pretrained(name, local_files_only=True)
        except OSError as e:
            raise RuntimeError(f"This computer can't review pictures yet: the picture model ({name}) isn't downloaded. "
                               "The posts and text checks saved so far are kept.") from e
        ip = self.proc.image_processor
        self.side = (getattr(ip, "crop_size", None) or ip.size)["height"]
        shape = lambda v: torch.tensor(v, device=self.device, dtype=self.dtype).view(1, 3, 1, 1)
        self.mean, self.std = shape(ip.image_mean), shape(ip.image_std)
        self.siglip = "siglip" in name.lower()

    def images(self, pictures: np.ndarray) -> np.ndarray:
        """Unit vectors for [n, side, side, 3] uint8 pictures."""
        rows = []
        for i in range(0, len(pictures), BATCH):
            with self.torch.no_grad():
                x = self.torch.from_numpy(np.ascontiguousarray(pictures[i:i + BATCH])).to(self.device)
                x = (x.permute(0, 3, 1, 2).to(self.dtype) / 255 - self.mean) / self.std
                rows.append(self._unit(self.model.get_image_features(pixel_values=x)))
        similar.free(self.device)  # the working memory of the batches goes back to the card: the describer and whisper share it
        return np.concatenate(rows) if rows else np.zeros((0, self.width), np.float32)

    def text(self, texts: list[str]) -> np.ndarray:
        rows = []
        for i in range(0, len(texts), BATCH):
            chunk = [t.lower() for t in texts[i:i + BATCH]] if self.siglip else texts[i:i + BATCH]
            pad = {"padding": "max_length", "max_length": 64} if self.siglip else {"padding": True}  # SigLIP was trained padded
            with self.torch.no_grad():
                inputs = self.proc(text=chunk, return_tensors="pt", truncation=True, **pad).to(self.device)
                rows.append(self._unit(self.model.get_text_features(**inputs)))
        return np.concatenate(rows) if rows else np.zeros((0, self.width), np.float32)

    @property
    def width(self) -> int:
        c = self.model.config
        return getattr(c, "projection_dim", None) or c.vision_config.hidden_size

    def _unit(self, out) -> np.ndarray:
        v = (out if self.torch.is_tensor(out) else out.pooler_output).float()  # transformers 5: an output object
        return (v / v.norm(dim=-1, keepdim=True)).cpu().numpy()

    def close(self):
        del self.model
        similar.free(self.device)


class Index:
    """The case's rows: emb [n, d] unit vectors (float16 on disk), media and post ids, t (seconds; -1 for a photo or
    text), kind (KINDS), and `done`, the media ids fully indexed. Saved whole and atomically, so a crash loses at
    most the last few seconds of work."""

    def __init__(self, case, model: str = MODEL, keep: bool = True):
        self.path, self.model = Path(case.dir) / FILE if keep else None, model  # keep=False: a throwaway index, never saved
        self.emb, self.media, self.post, self.t, self.kind, self.done = [], [], [], [], [], set()
        self._saved = time.monotonic()
        if not keep:
            return
        try:
            with np.load(self.path) as z:
                if str(z["model"]) == model:  # another model's vectors can't be compared: start again
                    self.emb, self.media, self.post = [z["emb"].astype(np.float32)], list(z["media"]), list(z["post"])
                    self.t, self.kind, self.done = list(z["t"]), list(z["kind"]), set(z["done"].tolist())
        except (OSError, KeyError, ValueError):
            pass

    def __len__(self):
        return len(self.media)

    def add(self, emb: np.ndarray, media: int, post: int, times, kind: int):
        if len(emb):
            self.emb.append(np.asarray(emb, np.float32))
            self.media += [media] * len(emb)
            self.post += [post] * len(emb)
            self.t += list(times)
            self.kind += [kind] * len(emb)

    def matrix(self) -> np.ndarray:
        if len(self.emb) != 1:
            self.emb = [np.concatenate(self.emb)] if self.emb else []
        return self.emb[0] if self.emb else np.zeros((0, 1), np.float32)

    def save(self, every: float = 0):
        """Write the index; with `every`, only if that many seconds passed since the last write."""
        if self.path is None or (every and time.monotonic() - self._saved < every):
            return
        tmp = self.path.with_suffix(".tmp.npz")
        np.savez(tmp, emb=self.matrix().astype(np.float16), media=np.array(self.media, np.int32),
                 post=np.array(self.post, np.int32), t=np.array(self.t, np.float32), kind=np.array(self.kind, np.uint8),
                 done=np.array(sorted(self.done), np.int32), model=np.array(self.model))
        for attempt in range(40):  # Windows won't replace a file someone is reading (the Reel, mid-scan): they are done in a moment
            try:
                os.replace(tmp, self.path)
                break
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(0.05)
        self._saved = time.monotonic()

    def rows(self) -> dict:
        return {"media": np.array(self.media, np.int32), "post": np.array(self.post, np.int32),
                "t": np.array(self.t, np.float32), "kind": np.array(self.kind, np.uint8)}


def build(case, media: list[tuple[dict, dict]], embedder: Embedder, index: Index, on_chunk=None, wait=None,
          gpu_decode: bool = False) -> dict:
    """Index these (post, media) pairs, in the order given, skipping what the index has. Videos decode in WORKERS
    ffmpeg processes while the card embeds; on_chunk(media ids) is called after each embedded batch of media, so
    the caller can show progress; wait() is called between media and may block (paused, or the card is busy).
    Returns counts and seconds."""
    todo = [(p, m) for p, m in media if m["id"] not in index.done]
    stats = {"media": len(todo), "frames": 0, "decode_s": 0.0, "embed_s": 0.0, "failed": 0}
    lock = threading.Lock()

    def load(pm):
        p, m = pm
        t = time.monotonic()
        path = Path(case.dir) / m["file"]
        try:
            if m["kind"] == "video":
                shots = frames(path, m.get("duration"), embedder.side, gpu_decode)
            else:
                a = picture(path, embedder.side)
                shots = [] if a is None else [(-1.0, a)]
        except (OSError, subprocess.SubprocessError):
            shots = []
        with lock:
            stats["decode_s"] += time.monotonic() - t
        return p, m, shots

    with ThreadPoolExecutor(WORKERS) as pool:
        batch, held = [], 0
        for p, m, shots in pool.map(load, todo):
            if wait:
                wait()
            stats["failed"] += not shots
            batch.append((p, m, shots))
            held += len(shots)
            if held >= BATCH:
                _flush(batch, embedder, index, stats, on_chunk)
                batch, held = [], 0
        _flush(batch, embedder, index, stats, on_chunk)
    index.save()
    return stats


def _flush(batch, embedder, index, stats, on_chunk):
    if not batch:
        return
    t = time.monotonic()
    flat = [a for _, _, shots in batch for _, a in shots]
    emb = embedder.images(np.stack(flat)) if flat else np.zeros((0, 1), np.float32)
    i = 0
    for p, m, shots in batch:
        index.add(emb[i:i + len(shots)], m["id"], p["id"], [t_ for t_, _ in shots], FRAME if m["kind"] == "video" else PHOTO)
        index.done.add(m["id"])
        i += len(shots)
    stats["frames"] += len(flat)
    stats["embed_s"] += time.monotonic() - t
    index.save(every=20)
    if on_chunk:
        on_chunk([m["id"] for _, m, _ in batch])


def captions(case, posts: list[dict], embedder: Embedder, index: Index):
    """One text row per post caption not indexed yet (the text tower: words and pictures share one space)."""
    have = {p for p, k in zip(index.post, index.kind) if k == CAPTION}
    new = [p for p in posts if (p.get("text") or "").strip() and p["id"] not in have]
    for p, v in zip(new, embedder.text([p["text"][:300] for p in new])):
        index.add(v[None], 0, p["id"], [-1.0], CAPTION)


def moments(scores: np.ndarray, rows: dict, least: float, top: int | None = None) -> list[dict]:
    """Rows scoring at least `least` -> [{media_id, post_id, kind, t, t0, t1, score, frames}], best first. A photo or
    a caption is one moment; a video's frames within MERGE_S of each other are one stretch, shown by its best frame."""
    out = []
    order = np.flatnonzero(scores >= least)
    order = order[np.lexsort((rows["t"][order], rows["media"][order], rows["post"][order]))]
    for i in order:
        kind, t, s = KINDS[rows["kind"][i]], float(rows["t"][i]), float(scores[i])
        last = out[-1] if out else None
        if kind == "frame" and last and last["kind"] == "frame" and last["media_id"] == rows["media"][i] \
                and t - last["t1"] <= MERGE_S:
            last["t1"], last["frames"] = t, last["frames"] + 1
            if s > last["score"]:
                last["score"], last["t"] = s, t
        else:
            out.append({"media_id": int(rows["media"][i]) or None, "post_id": int(rows["post"][i]), "kind": kind,
                        "t": t if kind == "frame" else None, "t0": t if kind == "frame" else None,
                        "t1": t if kind == "frame" else None, "score": s, "frames": 1})
    out.sort(key=lambda m: -m["score"])
    return out[:top] if top else out


# --- anything typed: the text tower alone, on the CPU, kept for the process --------------------------------------------

_TEXT, _TEXT_LOCK = {}, threading.Lock()
NOTHING = ["a photo", "a picture of something", "a person", "a video frame"]  # what any picture looks like


def known(case, text: str, model: str = MODEL) -> bool:
    """Are these words' vector already in the case?"""
    case.db.execute("create table if not exists clip_cache (key text primary key, emb blob)")
    return bool(case.rows("select 1 from clip_cache where key = ?", f"{model}:text@{text}"))


def text_vectors(case, texts: list[str], model: str = MODEL, embedder: Embedder | None = None) -> np.ndarray:
    """Unit vectors for words, remembered in the case (clip_cache) so a repeated question loads no model at all.
    New words use `embedder` if a scan has one loaded, else the model on the CPU, loaded once per process:
    a typed search never waits for, or takes memory from, the graphics card."""
    key = lambda t: f"{model}:text@{t}"
    case.db.execute("create table if not exists clip_cache (key text primary key, emb blob)")
    have = {}
    for i in range(0, len(texts), 500):
        chunk = [key(t) for t in texts[i:i + 500]]
        for r in case.rows(f"select key, emb from clip_cache where key in ({','.join('?' * len(chunk))})", *chunk):
            have[r["key"]] = np.frombuffer(r["emb"], np.float16).astype(np.float32)
    new = [t for t in dict.fromkeys(texts) if key(t) not in have]
    if new:
        with _TEXT_LOCK:
            e = embedder or _TEXT.get(model) or _TEXT.setdefault(model, Embedder(model, device="cpu"))
            vecs = e.text(new)
        case.db.executemany("insert or replace into clip_cache values (?, ?)",
                            [(key(t), v.astype(np.float16).tobytes()) for t, v in zip(new, vecs)])
        have |= {key(t): v for t, v in zip(new, vecs)}
    return np.stack([have[key(t)] for t in texts])


def search(case, q: str, top: int = 60, index: Index | None = None) -> list[dict]:
    """Moments that look or read like `q`, best first. The score is how much more a row looks like q than like any
    picture at all (0 = no more than a random photo), so one cut-off works across questions."""
    index = index or Index(case)
    if not len(index) or not q.strip():
        return []
    q = q.strip()
    phrased = q if " " in q and len(q) > 20 else f"a photo of {q}"
    v = text_vectors(case, [phrased, q, *NOTHING], index.model)
    sims = index.matrix() @ v.T
    rows = index.rows()
    words = rows["kind"] >= CAPTION  # captions are compared with the bare words, pictures with the phrased prompt
    score = np.where(words, sims[:, 1], sims[:, 0]) - sims[:, 2:].max(axis=1)
    return moments(score, rows, least=0.0, top=top)


# --- what a row shows: the trained head for Hunt's own categories, the words themselves for anything else ---------------

HEAD = Path(__file__).with_name("reel_head.npz")
TYPED_MIN = 0.03  # a typed item: how much more a picture must look like it than like any picture 


def head(model: str) -> dict | None:
    """The trained classifier for this picture model (scripts/train_reel.py), or None:
    {layers: [(W, b), ...], cats, any: (photo cut, video cut) on a picture's best category score}."""
    try:
        with np.load(HEAD) as z:
            if str(z["model"]) != model:
                return None
            n = sum(k.startswith("W") for k in z.files)
            return {"layers": [(z[f"W{i}"] * (float(z["scale"]) if i == 0 else 1), z[f"b{i}"]) for i in range(n)],
                    "cats": z["cats"].tolist(), "any": (float(z["any"][0]), float(z["any"][1]))}
    except OSError:
        return None


def apply(layers: list, E: np.ndarray, scale: float = 1.0) -> np.ndarray:
    """The head's probabilities [rows, categories]: linear layers with GELU between, then a sigmoid."""
    from scipy.special import erf, expit
    x = E * scale if scale != 1.0 else E
    for i, (W, b) in enumerate(layers):
        x = x @ W.T + b
        if i < len(layers) - 1:
            x = x * 0.5 * (1 + erf(x / np.sqrt(2)))
    return expit(x).astype(np.float32)


def judge(case, index: Index, items: dict[str, str], embedder: Embedder | None = None) -> tuple[np.ndarray, dict]:
    """How strongly each row shows each item: (scores [rows, items], {key: (photo cut, video cut)}). `items` maps a
    key to its words. One of Hunt's own categories is the head's probability, cut where the labelled set says a
    picture is worth a look (the scan then asks the describer about all of them: see scan.plan); anything else is
    the typed-search margin against TYPED_MIN. Text rows score 0: they are searched, not judged."""
    E, h = index.matrix(), head(index.model)
    out, cuts = np.zeros((len(index), len(items)), np.float32), {}
    pictures = np.array(index.kind) <= PHOTO if len(index) else np.zeros(0, bool)
    probs = None
    for j, (key, words) in enumerate(items.items()):
        if h and key in h["cats"]:
            k = h["cats"].index(key)
            probs = probs if probs is not None else apply(h["layers"], E)
            out[:, j] = probs[:, k]
            cuts[key] = h["any"]
        else:
            v = text_vectors(case, [f"a photo of {words}", *NOTHING], index.model, embedder)
            sims = E @ v.T
            out[:, j] = sims[:, 0] - sims[:, 1:].max(axis=1)
            cuts[key] = (TYPED_MIN, TYPED_MIN)
        out[~pictures, j] = 0
    return out, cuts
