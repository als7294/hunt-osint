"""How many face vectors should the subject's face set keep (face.GALLERY_KEEP)?

A match is the best score against any vector in the set, so a bigger set finds the person in more photos and also
gives a look-alike more chances. This measures both on LFW (the set eval_face.py already fetched into
HOME/cache/face-eval): for each person with enough photos, a face set of k of their photos, then their other photos
(same person) and one photo each of other people (strangers) as probes, clean and as 160 px thumbnails. The face set
here is k random photos; Hunt's keeps the k nearest the face's centre, so these numbers are if anything harsh.

    uv run --extra face python scripts/eval_face_gallery.py [--fresh]
"""

import json
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eval_face import DIR, LFW, run, thumb  # noqa: E402

from hunt import face  # noqa: E402

SIZES = (1, 4, 8, 12, 20)
MIN_PHOTOS, PROBES, STRANGERS = 24, 20, 1500  # photos a person needs; their probes kept; one photo each of this many others


def vectors(fresh: bool) -> dict:
    cache = DIR / "gallery.npz"
    if cache.exists() and not fresh:
        z = np.load(cache, allow_pickle=True)
        return z["data"].item()
    people = sorted(d for d in LFW.iterdir() if d.is_dir() and len(list(d.glob("*.jpg"))) >= MIN_PHOTOS)
    rnd = random.Random(7)
    mine = {d.name: sorted(d.glob("*.jpg"))[:max(SIZES) + PROBES] for d in people}
    others = sorted(d for d in LFW.iterdir() if d.is_dir() and d not in people)
    strangers = [sorted(d.glob("*.jpg"))[0] for d in rnd.sample(others, min(STRANGERS, len(others)))]
    paths = [p for ps in mine.values() for p in ps] + strangers
    small = thumb(160)
    out = {"clean": {}, "160 px thumbnail": {}}
    for cond, ims in (("clean", paths), ("160 px thumbnail", [small(Image.open(p).convert("RGB"), None, rnd) for p in paths])):
        print(f"{cond}: {len(ims)} photos...", file=sys.stderr)
        for p, o in zip(paths, run(ims)):
            if o["v"] is not None:
                out[cond][str(p)] = o["v"]
    data = {"people": {k: [str(p) for p in v] for k, v in mine.items()}, "strangers": [str(p) for p in strangers], "v": out}
    np.savez(cache, data=np.array(data, dtype=object))
    return data


def measure(data: dict) -> list[dict]:
    rows = []
    clean = data["v"]["clean"]
    for cond, vs in data["v"].items():
        S = np.array([vs[p] for p in data["strangers"] if p in vs])
        for k in SIZES:
            g_yes = g_no = g_n = s_yes = s_open = s_n = 0
            for who, ps in data["people"].items():
                ref = [clean[p] for p in ps if p in clean][:k]  # the face set is built from clean, kept pictures
                if len(ref) < k:
                    continue
                G = np.array(ref)
                probes = [vs[p] for p in ps[max(SIZES):] if p in vs][:PROBES]  # never a photo that is in any face set
                best = (np.array(probes) @ G.T).max(axis=1) if probes else np.zeros(0)
                g_yes += int((best >= face.YES).sum()); g_no += int((best < face.NO).sum()); g_n += len(best)
                sb = (S @ G.T).max(axis=1)
                s_yes += int((sb >= face.YES).sum()); s_open += int((sb >= face.NO).sum()); s_n += len(sb)
            rows.append({"cond": cond, "k": k, "same_yes": g_yes / g_n, "same_no": g_no / g_n, "same_n": g_n,
                         "stranger_yes": s_yes / s_n, "stranger_not_cleared": s_open / s_n, "stranger_n": s_n})
    return rows


def selftest():
    """The counting on made-up vectors: one person whose photos all point one way, strangers at right angles."""
    e = np.eye(4)
    ps = [f"a{i}" for i in range(max(SIZES) + 2)]
    data = {"people": {"a": ps}, "strangers": ["s1", "s2"], "v": {"clean": {**{p: e[0] for p in ps}, "s1": e[1], "s2": e[2]}}}
    for r in measure(data):
        assert (r["same_yes"], r["same_no"], r["same_n"], r["stranger_yes"], r["stranger_n"]) == (1.0, 0.0, 2, 0.0, 2), r
    print("ok")


def main():
    if "selftest" in sys.argv:
        return selftest()
    data = vectors("--fresh" in sys.argv)
    rows = measure(data)
    print(f"{len(data['people'])} people with {MIN_PHOTOS}+ photos, {len(data['strangers'])} strangers; YES {face.YES}, NO {face.NO}\n")
    print("| photos | k | same person: yes | same person: no (missed) | stranger: yes (false match) | stranger: not cleared |")
    print("|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['cond']} | {r['k']} | {r['same_yes']:.1%} | {r['same_no']:.1%} | {r['stranger_yes']:.2%} | {r['stranger_not_cleared']:.1%} |")
    (DIR / "gallery-results.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
