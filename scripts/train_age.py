"""Fit the apparent-age head hunt/face.py uses: one linear layer on the CLIP vector of a face crop, the same vector
the child check already computes. Trained and measured on a public age-labelled face set (UTKFace), files named
<age>_<anything>.jpg, with separate folders for fitting and testing.

    python scripts/train_age.py <train folder> <test folder>     # prints the errors, writes hunt/age_head.npz
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hunt import face, similar  # noqa: E402


def vectors(folder: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(CLIP vectors, true ages, stopped by the child/drawing check) of the folder's pictures with one clear face."""
    cache = folder / "vectors.npz"
    if cache.exists():
        z = np.load(cache)
        return z["v"], z["age"], z["stopped"]
    cv2 = face._cv2()
    det = cv2.FaceDetectorYN.create(face._path(face.DETECTOR), "", (320, 320), face.DETECT_MIN, 0.3, 50)
    faces = []
    for p in sorted(folder.glob("*.jpg")):
        fs = face._every(cv2, det, face._open(p))
        if len(fs) == 1 and not fs[0]["why"]:
            faces.append(fs[0] | {"true": int(p.name[:3])})
    v = similar.embed([f["crop"] for f in faces])
    face._gate(faces)
    out = v, np.array([f["true"] for f in faces]), np.array([bool(f["why"]) for f in faces])
    np.savez(cache, v=out[0], age=out[1], stopped=out[2])
    return out


def ridge(X, y, lam):
    A = np.hstack([X, np.ones((len(X), 1))])
    w = np.linalg.solve(A.T @ A + lam * np.eye(A.shape[1]), A.T @ y)
    return w[:-1], w[-1]


def main(train: Path, test: Path):
    X, y, _ = vectors(train)
    Xt, yt, stopped = vectors(test)
    rnd = np.random.default_rng(7).permutation(len(X))
    dev, fit = rnd[:len(X) // 7], rnd[len(X) // 7:]
    best = min((1e-3, 1e-2, 1e-1, 1.0), key=lambda lam: np.abs(X[dev] @ (m := ridge(X[fit], y[fit], lam))[0] + m[1] - y[dev]).mean())
    w, b = ridge(X, y, best)
    est = Xt @ w + b
    print(f"fitted on {len(X)} faces (ridge {best}); tested on {len(Xt)}: off by {np.abs(est - yt).mean():.1f} years on average")
    for lo in range(0, 90, 10):
        m = (yt >= lo) & (yt < lo + 10 if lo < 80 else yt >= 80)
        print(f"  true {lo:2}{'+' if lo == 80 else 's'}: n {m.sum():3}  read {est[m].mean():5.1f}  off by {np.abs(est - yt)[m].mean():4.1f}")
    seen = ~stopped  # what age() reads: faces the child check lets through
    e = (est - yt)[seen]
    print(f"faces the child check lets through: {seen.sum()} (it stops {int((stopped & (yt >= 13)).sum())} aged 13 or more)")
    for gap in (15, 20, 25, 30):
        print(f"  'decades older' at +{gap} years: wrong for a face of the age on paper {np.mean(e >= gap):.4f} ({int((e >= gap).sum())} of {len(e)}); "
              f"said for a face really 30 years older {np.mean(e >= gap - 30):.3f}, 40 years older {np.mean(e >= gap - 40):.3f}")
    for slack in (8, 10, 12):
        print(f"  'fits' within {slack} years: said for a face of the age on paper {np.mean(np.abs(e) <= slack):.3f}; for one 30 years older {np.mean(np.abs(e + 30) <= slack):.3f}")
    np.savez(Path(face.__file__).with_name("age_head.npz"), w=w.astype(np.float32), b=np.float32(b), model=similar.MODEL)
    print("wrote hunt/age_head.npz")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
