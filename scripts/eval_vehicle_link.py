"""The same vehicle across two accounts.

    python scripts/eval_vehicle_link.py <case-a> <case-b> [--out DIR] [--kind motorcycle]

Every saved photo and video keyframe of both cases is scored by the image-text model (hunt/reel.py) for the vehicle
kind; the likeliest pictures are asked of the describer (the helpers in HUNT_VLM_HOST) for the vehicle's box, type,
colour, marks and plate; then every pair across the two cases is compared on the crops (image model) and the best are
asked of the describer as one yes/no: "the same vehicle?". Prints counts only; side-by-side crops of the linked pairs go
to --out. Describe-only wording: "A <colour> <type> appears in posts on both accounts".
"""
import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hunt import posts, reel, vlm  # noqa: E402
from hunt.case import Case  # noqa: E402

LOOK = 60  # likeliest pictures per case asked of the describer
SAME_P = 0.85  # the describer's P(yes) for "the same vehicle", as the action check (vlm.SURE_ACTION)
CROP_SIM = 0.50  # crops' image-model cosine below which a pair isn't asked about: the same bike from the rider's seat and from the side is ~0.6
def pictures(case, folder: Path) -> list[dict]:
    """[{post_url, account, file, t}] every photo and each video's keyframes (as JPEGs in folder)."""
    out = []
    for p in posts.list_posts(case):
        for m in p["media"]:
            f = Path(case.dir) / (m["file"] or "")
            if not m["file"] or not f.is_file():
                continue
            if m["kind"] == "image":
                out.append({"post_url": p["url"], "account": p["account_url"], "file": str(f), "t": None, "text": p["text"]})
            elif m["kind"] == "video":
                for t, _ in reel.frames(str(f), m.get("duration")):
                    jpg = folder / f"{m['id']}_{t:.1f}.jpg"
                    if not jpg.exists():
                        subprocess.run([reel.ffmpeg(), "-v", "error", "-ss", f"{t:.2f}", "-i", str(f), "-frames:v", "1", "-y", str(jpg)])
                    if jpg.exists():
                        out.append({"post_url": p["url"], "account": p["account_url"], "file": str(jpg), "t": t, "text": p["text"]})
    return out


async def video_frames(urls: list[str], out: Path) -> list[dict]:
    from hunt import public
    folder, gate, pics = out / "videos", asyncio.Semaphore(4), []
    folder.mkdir(exist_ok=True)

    async def one(u):
        vid = u.rstrip("/").rsplit("/", 1)[-1]
        f = folder / f"{vid}.mp4"
        if not f.exists():
            async with gate:
                await public._run("tiktok", public._ytdlp("-f", "worst[ext=mp4]/worst", "-o", str(f), u))
        if not f.exists():
            return []
        got = []
        for t, _ in await asyncio.to_thread(reel.frames, str(f)):
            jpg = out / "frames" / f"tt_{vid}_{t:.1f}.jpg"
            if not jpg.exists():
                subprocess.run([reel.ffmpeg(), "-v", "error", "-ss", f"{t:.2f}", "-i", str(f), "-frames:v", "1", "-y", str(jpg)])
            if jpg.exists():
                got.append({"post_url": u, "account": None, "file": str(jpg), "t": t})
        return got
    for got in await asyncio.gather(*(one(u) for u in urls)):
        pics += got
    return pics


def scored(emb, pics: list[dict], kind: str) -> np.ndarray:
    E = emb.images(np.stack([np.asarray(ImageOps.exif_transpose(Image.open(p["file"])).convert("RGB").resize((emb.side, emb.side)))
                             for p in pics]))
    T = emb.text([f"a photo of a {kind}", *reel.NOTHING, "a photo of a car", "a photo of a bicycle"])
    s = E @ T.T
    return s[:, 0] - s[:, 1:].max(axis=1)


async def look(p: dict, kind: str) -> dict | None:
    """The describer's vehicle in one picture (vlm.vehicle), its crop, and the model words: a badge on the crop
    (extract.image_text, fine), the describer's make and model, the post's caption."""
    from hunt import similar
    seen = await vlm.vehicle(p["file"])
    if not seen or similar.vehicle_kind(seen["type"]) != similar.vehicle_kind(kind):
        return None
    im = ImageOps.exif_transpose(Image.open(p["file"])).convert("RGB")
    w, h = im.size
    x0, y0, x1, y1 = seen["box"]
    box = (int(x0 * w / 1000), int(y0 * h / 1000), int(x1 * w / 1000), int(y1 * h / 1000))
    crop = im.crop(box)
    ocr = similar._ocr()
    badge = [f["value"]["text"] for f in (await asyncio.to_thread(ocr, crop, 0.5, True) if ocr else [])]
    words = list(dict.fromkeys(similar.vehicle_words_in(seen["make_model"]) + similar.vehicle_words_in(*badge, badge=True)
                               + similar.vehicle_words_in(p.get("text") or "")))
    return p | seen | {"crop": crop, "crop_box": box, "badge": badge, "words": words}


def pair_shot(a: dict, b: dict, path: Path):
    side = 480
    ca, cb = (ImageOps.contain(x["crop"], (side, side)) for x in (a, b))
    sheet = Image.new("RGB", (2 * side + 30, side + 20), "black")
    sheet.paste(ca, (10, 10))
    sheet.paste(cb, (side + 20, 10))
    sheet.save(path, quality=90)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a"), ap.add_argument("b")
    ap.add_argument("--out", default="vehicle_link")
    ap.add_argument("--kind", default="motorcycle")
    ap.add_argument("--covers", help="a TikTok profile url: its post covers (live, logged out) when case b holds no files")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--videos", action="store_true", help="with --covers: also every video's keyframes")
    args = ap.parse_args()
    out = Path(args.out)
    (out / "frames").mkdir(parents=True, exist_ok=True)
    cases = [Case.open(args.a), Case.open(args.b)]
    emb = reel.Embedder()
    found = []
    for c in cases:
        pics = pictures(c, out / "frames")
        if not pics and args.covers and c is cases[1]:
            from hunt import collect
            covers = await collect.covers_of(args.covers, out / "covers", n=args.n)
            pics = [{"post_url": u, "account": args.covers, "file": str(f), "t": None} for u, f in covers]
            if args.videos:  # each video at low resolution (TikTok's own exits budget), then its keyframes
                pics += await video_frames([u for u, _ in covers], out)
        s = scored(emb, pics, args.kind) if pics else np.zeros(0)
        top = [pics[i] for i in np.argsort(-s)[:LOOK]]  # the describer decides: the image model's margin only orders
        seen = [x for x in await asyncio.gather(*(look(p, args.kind) for p in top)) if x]
        for n, x in enumerate(seen, 1):
            x["crop"].save(out / f"seen-{len(found)}-{n}.jpg", quality=88)
        print(json.dumps({"case": Path(c.dir).name + (" (TikTok covers)" if pics and pics[0]["file"].find("covers") >= 0 else ""), "pictures": len(pics),
                          "model_likely": int((s > 0).sum()), "asked": len(top), "vehicle_seen": len(seen),
                          "posts_with_it": len({x["post_url"] for x in seen}), "plates_read": sum(bool(x["plate"].strip()) for x in seen)}))
        found.append(seen)
    a, b = found
    if not a or not b:
        print(json.dumps({"linked": 0, "why": "seen on one side only"}))
        return
    Ea = emb.images(np.stack([np.asarray(x["crop"].resize((emb.side, emb.side))) for x in a]))
    Eb = emb.images(np.stack([np.asarray(x["crop"].resize((emb.side, emb.side))) for x in b]))
    sims = Ea @ Eb.T
    pairs = sorted(((float(sims[i, j]), i, j) for i in range(len(a)) for j in range(len(b)) if sims[i, j] >= CROP_SIM), reverse=True)[:12]
    same = {}
    for sim, i, j in pairs:
        p = await vlm._yes([_b64(a[i]["crop"]), _b64(b[j]["crop"])],
                           "The first and second pictures each show a vehicle. Is it the same vehicle (same type, model, "
                           "colours and visible marks)?")
        same[(i, j)] = p or 0.0
    from hunt import similar
    tie = similar.vehicle_tie(a, b, same)
    loose = [(i, j) for i in range(len(a)) for j in range(len(b))
             if similar.vehicle_kind(a[i]["type"]) and similar.vehicle_kind(a[i]["type"]) == similar.vehicle_kind(b[j]["type"])
             and similar.colour_group(a[i]["colour"]) and similar.colour_group(a[i]["colour"]) == similar.colour_group(b[j]["colour"])]
    sure = [k for k, p in same.items() if p >= SAME_P]
    shown = sorted(set(sure) | set(loose), key=lambda k: -same.get(k, 0))[:4]
    for n, (i, j) in enumerate(shown, 1):
        pair_shot(a[i], b[j], out / f"{n}-same-{args.kind}.jpg")
    json.dump([{k: v for k, v in x.items() if k != "crop"} for x in a + b], open(out / "seen.json", "w"), default=str)
    print(json.dumps({"pairs_asked": len(pairs), "same_yes": len(sure), "loose_pairs": len(loose),
                      "posts_a": len({a[i]["post_url"] for i, _ in loose + sure}), "posts_b": len({b[j]["post_url"] for _, j in loose + sure}),
                      "tie": {k: tie[k] for k in ("tier", "weight", "quote")} if tie else None,
                      "with_model_words": [sum(bool(x["words"]) for x in side) for side in (a, b)],
                      "kinds": sorted({f"{similar.colour_group(x['colour'])} {similar.vehicle_kind(x['type'])}" for x in a + b})}))

def _b64(im) -> str:
    import base64
    import io
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode()


if __name__ == "__main__":
    asyncio.run(main())
