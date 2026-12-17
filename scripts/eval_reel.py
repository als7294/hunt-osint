"""Measure the footage index on the labelled set (scripts/eval_scan.py collected it): how fast frames decode and
embed, and how well each picture model and the trained head tell the categories apart.

    python scripts/eval_reel.py speed                     # frames/s decoded (CPU and NVDEC), pictures/s embedded
    python scripts/eval_reel.py embed --model NAME        # embed the whole set once -> cache/scan-eval2/emb-*.npz
    python scripts/eval_reel.py zeroshot --model NAME     # prompts only: precision at recall >= 0.9, dev-tuned, on test

Run on the PC with .venv\\Scripts\\python.exe and PYTHONUTF8=1, HUNT_HOME=C:\\Hunt.
"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hunt import reel, scan  # noqa: E402
from scripts.eval_scan import CATS, DIR, IRRELEVANT, MANIFEST  # noqa: E402


def items() -> list[dict]:
    local = {i["id"]: i for i in json.loads((DIR / "items.json").read_text(encoding="utf-8"))}
    return [m | {"file": local[m["id"]]["file"], "caption": local[m["id"]]["caption"]}
            for m in json.loads(MANIFEST.read_text(encoding="utf-8")) if m["id"] in local]


def truth(item) -> set:
    return set() if item["tag"] in IRRELEVANT else set(item["labels"])


def slug(model: str) -> str:
    return model.split("/")[-1] + ("-fps1" if "--fps1" in sys.argv else "")


def speed():
    vids = [i for i in items() if i["kind"] == "video"]
    minutes = sum(i["duration"] for i in vids) / 60
    print(f"{len(vids)} videos, {minutes:.1f} minutes")
    modes = {"keyframes, CPU": lambda p, d: reel._decode(p, 384, ["-skip_frame", "nokey"], "", False),
             "keyframes, NVDEC": lambda p, d: reel._decode(p, 384, ["-skip_frame", "nokey"], "", True),
             "1 fps, CPU": lambda p, d: reel._decode(p, 384, [], "fps=1,", False),
             "1 fps, NVDEC": lambda p, d: reel._decode(p, 384, [], "fps=1,", True),
             "2 fps, NVDEC": lambda p, d: reel._decode(p, 384, [], "fps=2,", True),
             "reel.frames, keyframes (1 fps where sparse), distinct": lambda p, d: reel.frames(p, d, 384),
             "reel.frames, 1 fps, distinct": lambda p, d: reel.frames(p, d, 384, keyframes=False)}
    for name, fn in modes.items():
        for workers in (1, reel.WORKERS):
            t = time.monotonic()
            with ThreadPoolExecutor(workers) as pool:
                n = sum(len(s) for s in pool.map(lambda i: fn(DIR / i["file"], i["duration"]), vids))
            s = time.monotonic() - t
            print(f"  {name:58s} x{workers}: {n:5d} frames in {s:5.1f} s = {n / s:6.0f} frames/s, "
                  f"{s / minutes:5.2f} s per minute of video")
    import torch
    for model in sys.argv[2:] or [scan.CLIP_MODEL, reel.MODEL]:
        t = time.monotonic()
        e = reel.Embedder(model)
        load = time.monotonic() - t
        fake = np.random.randint(0, 255, (512, e.side, e.side, 3), np.uint8)
        e.images(fake[:64])  # warm up
        torch.cuda.synchronize() if e.device == "cuda" else None
        t = time.monotonic()
        e.images(fake)
        s = time.monotonic() - t
        mem = torch.cuda.max_memory_allocated() / 2 ** 30 if e.device == "cuda" else 0
        print(f"  {model}: load {load:.1f} s, {len(fake) / s:.0f} pictures/s at batch {reel.BATCH} ({e.side} px, {e.device}, "
              f"peak {mem:.1f} GB)")
        e.close()


def scale(videos: int, photos: int):
    """Index a case-sized pile: the labelled videos and photos, repeated until there are this many (each repeat is
    decoded and embedded again, as a different video would be). Prints the time, with the model's load included."""
    import tempfile
    import types
    its = items()
    vids, pics = [i for i in its if i["kind"] == "video"], [i for i in its if i["kind"] == "photo"]
    media = [({"id": n}, {"id": n, "kind": "video", "file": str(DIR / vids[n % len(vids)]["file"]),
                         "duration": vids[n % len(vids)]["duration"]}) for n in range(1, videos + 1)]
    media += [({"id": n}, {"id": n, "kind": "photo", "file": str(DIR / pics[n % len(pics)]["file"])})
              for n in range(videos + 1, videos + photos + 1)]
    minutes = sum(m["duration"] for _, m in media if m["kind"] == "video") / 60
    case = types.SimpleNamespace(dir=_scratch())
    t = time.monotonic()
    e = reel.Embedder()
    index = reel.Index(case)
    stats = reel.build(case, media, e, index)
    e.close()
    s = time.monotonic() - t
    print(f"{videos} videos ({minutes:.0f} minutes of footage) + {photos} photos: indexed in {s:.0f} s ({s / 60:.1f} min): "
          f"{stats['frames']} frames kept, decode {stats['decode_s']:.0f} s across {reel.WORKERS} workers, "
          f"embed {stats['embed_s']:.0f} s, index file {(case.dir / reel.FILE).stat().st_size / 1e6:.0f} MB")
    t = time.monotonic()
    again = reel.Index(case)
    scores, _ = reel.judge(None, again, {c: c for c in CATS})
    print(f"reopen the index and score every row for all {len(CATS)} categories: {time.monotonic() - t:.2f} s ({len(again)} rows)")


def _scratch() -> Path:
    """A temp folder that is removed when the run ends: nothing is left on the disk."""
    import atexit
    import shutil
    folder = Path(tempfile.mkdtemp())
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    return folder


def embed(model: str, keyframes: bool = "--fps1" not in sys.argv):
    """Every labelled photo and every kept video frame -> emb-<model>.npz (row -> item id, time)."""
    e = reel.Embedder(model)
    t = time.monotonic()
    ids, times, pics = [], [], []
    with ThreadPoolExecutor(reel.WORKERS) as pool:
        def load(i):
            if i["kind"] == "video":
                return i, reel.frames(DIR / i["file"], i["duration"], e.side, keyframes=keyframes)
            a = reel.picture(DIR / i["file"], e.side)
            return i, [] if a is None else [(-1.0, a)]
        for i, shots in pool.map(load, items()):
            ids += [i["id"]] * len(shots)
            times += [t_ for t_, _ in shots]
            pics += [a for _, a in shots]
    decode = time.monotonic() - t
    t = time.monotonic()
    emb = e.images(np.stack(pics))
    took = time.monotonic() - t
    prompts = [p for c in CATS for p in scan.CATEGORIES[c]["prompts"]] + scan.NEGATIVES
    out = DIR / f"emb-{slug(model)}.npz"
    np.savez(out, emb=emb.astype(np.float16), ids=np.array(ids), t=np.array(times, np.float32), text=e.text(prompts),
             scale=float(e.model.logit_scale.exp()))
    print(f"{model}: {len(ids)} rows; decode {decode:.1f} s, embed {took:.1f} s ({len(ids) / took:.0f}/s) -> {out}")
    e.close()


def per_item(scores: np.ndarray, ids: np.ndarray) -> dict:
    """{item id: best score per category over its rows}."""
    return {i: scores[ids == i].max(axis=0) for i in dict.fromkeys(ids.tolist())}


def report(best: dict, title: str, kinds=("photo", "video")) -> tuple[dict, dict]:
    """Thresholds per category picked on dev for the best precision with recall >= 0.9; printed for dev and test.
    Returns ({(kind, split): (precision, recall)}, {kind: {category: threshold}})."""
    its = [i for i in items() if i["id"] in best]
    out, cuts = {}, {}
    for kind in kinds:
        cut = cuts[kind] = {}
        for k, c in enumerate(CATS):
            dev = [(best[i["id"]][k], c in truth(i)) for i in its if i["split"] == "dev" and i["kind"] == kind]
            pos = sorted(s for s, y in dev if y)
            cut[c] = pos[int(len(pos) * 0.1)] if pos else 1e9  # keeps >= 90% of dev positives
        for split in ("dev", "test"):
            tp = fp = fn = neg = negf = 0
            cats = {}
            for i in (i for i in its if i["split"] == split and i["kind"] == kind):
                said = {c for k, c in enumerate(CATS) if best[i["id"]][k] >= cut[c]}
                tr = truth(i)
                tp, fp, fn = tp + len(said & tr), fp + len(said - tr), fn + len(tr - said)
                neg, negf = neg + (not tr), negf + (not tr and bool(said))
                for c in CATS:
                    r = cats.setdefault(c, [0, 0, 0])
                    r[0] += c in said and c in tr
                    r[1] += c in said and c not in tr
                    r[2] += c not in said and c in tr
            p, r = tp / max(tp + fp, 1), tp / max(tp + fn, 1)
            out[(kind, split)] = (round(p, 2), round(r, 2))
            line = " ".join(f"{c}={a / max(a + b, 1):.2f}/{a / max(a + d, 1):.2f}" for c, (a, b, d) in cats.items())
            print(f"{title:28s} {kind:5s} {split:4s} precision {p:.2f} recall {r:.2f}  negatives flagged {negf}/{neg}  {line}")
    return out, cuts


def zeroshot(model: str):
    z = np.load(DIR / f"emb-{slug(model)}.npz")
    sims = z["emb"].astype(np.float32) @ z["text"].T
    n_neg = len(scan.NEGATIVES)
    cols, k = [], 0
    for c in CATS:  # each category's share against the shared negatives, as scan._shares does
        n = len(scan.CATEGORIES[c]["prompts"])
        own, neg = sims[:, k:k + n], sims[:, -n_neg:]
        k += n
        ex = np.exp(float(z["scale"]) * (np.concatenate([own, neg], axis=1) - np.concatenate([own, neg], axis=1).max(axis=1, keepdims=True)))
        cols.append(ex[:, :n].sum(axis=1) / ex.sum(axis=1))
    report(per_item(np.stack(cols, axis=1), z["ids"]), f"zero-shot {slug(model)[:16]}")


async def describe_all(label: str):
    """Ask the describer about every labelled photo (all eight questions at once) and every 6-second stretch of
    every labelled video, once; saved to describe-<label>.json so any filter in front of it can be tried offline.
    HUNT_VLM_HOST / HUNT_VLM pick the model. Prints calls per minute."""
    import asyncio
    import tempfile
    from hunt import vlm
    out_file = DIR / f"describe-{label}.json"
    out = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {}
    questions = {c: scan.CATEGORIES[c]["question"] for c in CATS}
    tmp, slots, t0 = _scratch(), asyncio.Semaphore(4), time.monotonic()
    jobs = []
    for i in items():
        if i["kind"] == "photo":
            jobs.append((i["id"], None, None))
        else:
            jobs += [(i["id"], float(a), float(min(a + 6, i["duration"]))) for a in range(0, int(i["duration"]), 6)]
    jobs = [j for j in jobs if f"{j[0]}@{j[1]}" not in out]
    by_id = {i["id"]: i for i in items()}

    async def one(iid, a, b):
        async with slots:
            path = DIR / by_id[iid]["file"]
            if a is None:
                frames, times = [str(path)], None
            else:
                shots = await asyncio.to_thread(reel.stills, path, a + 1, b - 1, 4, tmp)
                frames, times = [str(f) for _, f in shots], [t for t, _ in shots]
                if not frames:
                    return
            t = time.monotonic()
            answer = await vlm.describe(frames, questions, "", times)
            out[f"{iid}@{a}"] = answer | {"t0": a, "t1": b, "s": round(time.monotonic() - t, 2)}
    await asyncio.gather(*(one(*j) for j in jobs))
    took = time.monotonic() - t0
    out_file.write_text(json.dumps(out, indent=1), encoding="utf-8")
    if jobs:
        print(f"{label}: {len(jobs)} calls in {took:.0f} s = {60 * len(jobs) / took:.0f} calls/min with 4 at once; "
              f"median {sorted(v['s'] for v in out.values())[len(out) // 2]} s each; empty answers {sum(not v.get('shows') for v in out.values())}")


def described(label: str, gate: dict | None = None, strict: bool = True) -> dict:
    """{item id: 0/1 per category} from saved describer answers. gate: {item id: scores per category} with cuts
    applied by the caller (only asked-about categories count); strict: only "yes" counts, else "unclear" too."""
    out = {}
    for key, a in json.loads((DIR / f"describe-{label}.json").read_text(encoding="utf-8")).items():
        iid = key.split("@")[0]
        row = out.setdefault(iid, np.zeros(len(CATS), np.float32))
        if not a.get("shows") or a.get("image") != "photo":
            continue
        for k, c in enumerate(CATS):
            said = a["answers"].get(c)
            ok = said == "yes" or (not strict and said == "unclear" and "yes" not in a["answers"].values())
            if ok and not (a.get("people") == "none" and c in scan.SEEN_ON_A_PERSON):
                row[k] = max(row[k], 1.0)
    return out


SPECIFIC = ("lifting", "sport", "walks", "other_job")  # "physical activity" gives way to a more specific yes


def combine(model: str, label: str):
    """The pipeline as it will run, from saved pieces: the head's scores gate which photos and stretches the
    describer is asked about (and for which categories); its yes decides. Prints each variant and the calls needed."""
    z = np.load(DIR / f"head-scores-{slug(model)}.npz")
    e = np.load(DIR / f"emb-{slug(model)}.npz")
    ids, t, scores = z["ids"], e["t"], z["scores"]
    by_id = {i["id"]: i for i in items()}
    said = json.loads((DIR / f"describe-{label}.json").read_text(encoding="utf-8"))
    best = per_item(scores, ids)

    def cuts(how):
        out = {}
        for kind in ("photo", "video"):
            for k, c in enumerate(CATS):
                pos = sorted(best[i["id"]][k] for i in items() if i["split"] == "dev" and i["kind"] == kind
                             and c in truth(i) and i["id"] in best)
                out[kind, c] = 0.0 if how == "none" or not pos else pos[0] * 0.8 if how == "all" else pos[int(len(pos) * 0.1)]
        return out

    def any_cut(kind, margin):
        """The cut on a picture's best category score: the lowest of dev's labelled items, times a safety margin."""
        pos = sorted(best[i["id"]].max() for i in items() if i["split"] == "dev" and i["kind"] == kind and truth(i)
                     and i["id"] in best)
        return pos[0] * margin if pos else 0.0

    for how, keep in (("none", 0), ("none", 0.9), ("none", 0.5), ("none", 0.25)):
        for giveway in (False,):
            cut, out, calls = cuts(how), {}, {"photo": 0, "video": 0}
            gate = {kind: any_cut(kind, keep) if keep else 0.0 for kind in calls}
            for key, a in said.items():
                iid = key.split("@")[0]
                item = by_id[iid]
                row = out.setdefault(iid, np.zeros(len(CATS), np.float32))
                rows = ids == iid
                if item["kind"] == "video":
                    rows &= (t >= a["t0"] - 1) & (t <= a["t1"] + 1)
                top = scores[rows].max(axis=0) if rows.any() else np.zeros(len(CATS))
                asked = [c for k, c in enumerate(CATS) if top[k] >= cut[item["kind"], c]] if top.max() >= gate[item["kind"]] else []
                calls[item["kind"]] += bool(asked)
                if not asked or not a.get("shows") or a.get("image") != "photo":
                    continue
                yes = {c for c in asked if a["answers"].get(c) == "yes"
                       and not (a.get("people") == "none" and c in scan.SEEN_ON_A_PERSON)}
                for c in yes:
                    row[CATS.index(c)] = 1
            n = {kind: sum(by_id[k.split("@")[0]]["kind"] == kind for k in said) for kind in calls}
            how = f"any x{keep:g} (photo >= {gate['photo']:.3f}, video >= {gate['video']:.3f})" if keep else how
            print(f"--- gate: {how}; describer calls photos {calls['photo']}/{n['photo']}, "
                  f"video stretches {calls['video']}/{n['video']}")
            fixed(out, f"gate {how}{' +giveway' if giveway else ''}")


def fixed(best: dict, title: str):
    """Precision and recall of yes/no answers as they are (no threshold to pick)."""
    for kind in ("photo", "video"):
        for split in ("dev", "test"):
            tp = fp = fn = neg = negf = 0
            cats = {c: [0, 0, 0] for c in CATS}
            for i in (i for i in items() if i["split"] == split and i["kind"] == kind and i["id"] in best):
                said, tr = {c for k, c in enumerate(CATS) if best[i["id"]][k] > 0}, truth(i)
                tp, fp, fn = tp + len(said & tr), fp + len(said - tr), fn + len(tr - said)
                neg, negf = neg + (not tr), negf + (not tr and bool(said))
                for c in CATS:
                    cats[c][0] += c in said and c in tr
                    cats[c][1] += c in said and c not in tr
                    cats[c][2] += c not in said and c in tr
            line = " ".join(f"{c}={a / max(a + b, 1):.2f}/{a / max(a + d, 1):.2f}" for c, (a, b, d) in cats.items())
            print(f"{title:28s} {kind:5s} {split:4s} precision {tp / max(tp + fp, 1):.2f} recall {tp / max(tp + fn, 1):.2f}  "
                  f"negatives flagged {negf}/{neg}  {line}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "speed"
    model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else reel.MODEL
    label = sys.argv[sys.argv.index("--label") + 1] if "--label" in sys.argv else "describer"
    if cmd == "scale":
        scale(int(sys.argv[2]), int(sys.argv[3]))
    elif cmd == "combine":
        combine(model, label)
    elif cmd == "describe":
        import asyncio
        asyncio.run(describe_all(label))
        fixed(described(label), f"describer {label}, yes only")
        fixed(described(label, strict=False), f"describer {label}, +unclear")
    else:
        {"speed": speed, "embed": lambda: embed(model), "zeroshot": lambda: zeroshot(model)}[cmd]()
