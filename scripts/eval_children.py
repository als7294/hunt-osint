"""Are children's faces found, so exports can blur them? face.people over an age-labelled face set (UTKFace layout:
<age>_<anything>.jpg; the PC keeps one at C:\\Hunt\\cache\\age-eval). Counts only.

  missed: a child's picture with no face boxed as a child's (it would go out unblurred: the number that matters)
          split into "no face found at all" and "found, judged an adult"
  false:  an adult's picture with a face boxed as a child's (blurred for nothing: harmless, but noisy)

    python scripts/eval_children.py <folder> [--pad N]   (N: pixels of border added around each crop, default 60)
"""

import sys
import tempfile
from collections import Counter
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hunt import face  # noqa: E402

BANDS = [("0-5", 0, 5), ("6-12", 6, 12), ("13-17", 13, 17), ("18+", 18, 200)]


def main(folder: Path, pad: int = 60):
    files = sorted(folder.glob("*.jpg"))
    tmp = Path(tempfile.mkdtemp())
    padded = []  # a tight face crop is padded, as a face sits in a real photo (the detector wants some context)
    for f in files:
        im = Image.open(f).convert("RGB")
        canvas = Image.new("RGB", (im.width + 2 * pad, im.height + 2 * pad), (128, 128, 128))
        canvas.paste(im, (pad, pad))
        canvas.save(tmp / f.name, quality=90)
        padded.append(tmp / f.name)
    for t in THRESHOLDS:
        face.CHILD_BOX = t
        print(f"P(child) at or above {t}:")
        report(files, face.people([], padded, compare=False))


THRESHOLDS = [float(x) for x in sys.argv[sys.argv.index("--at") + 1].split(",")] if "--at" in sys.argv else [face.CHILD_BOX]


def report(files, got):
    rows = Counter()
    for f, r in zip(files, got):
        age = int(f.name.split("_")[0])
        band = next(b for b, lo, hi in BANDS if lo <= age <= hi)
        rows[(band, "boxed" if r["children"] else "no face" if not r["faces"] else "adult")] += 1
    for band, *_ in BANDS:
        n = sum(v for (b, _), v in rows.items() if b == band)
        print(f"{band:>6}: {n:>5} pictures; boxed as a child {rows[(band, 'boxed')]:>4} ({rows[(band, 'boxed')] / max(n, 1):.0%}), "
              f"judged an adult {rows[(band, 'adult')]:>4}, no face found {rows[(band, 'no face')]:>4}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[sys.argv.index("--pad") + 1]) if "--pad" in sys.argv else 60)
