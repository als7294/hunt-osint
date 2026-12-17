"""Train the head: a small classifier on the picture model's frozen embeddings that says, per category, whether a
photo or frame shows it. Trained on public action pictures (C:\\Hunt\\cache\\train: Kinetics-700 frames, Stanford-40,
Places365, Open Images, COCO, and hard negatives: memes, screenshots, posters, game footage, old photos, people
sitting) plus the dev split of Hunt's labelled set; thresholds come from dev predictions made by models that never
saw that item (5 folds); the test split is only ever scored.

    python scripts/train_reel.py embed          # the training folder -> train/emb-<model>.npz (once per model)
    python scripts/train_reel.py fit            # train, print dev/test precision and recall, write hunt/reel_head.npz
"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hunt import reel  # noqa: E402
from hunt.case import HOME  # noqa: E402
from scripts.eval_reel import CATS, DIR, items, slug, truth  # noqa: E402

TRAIN = HOME / "cache" / "train"
HEAD = Path(__file__).resolve().parent.parent / "hunt" / "reel_head.npz"
# A training class names what it was collected for, not everything in the picture: a deadlift is "lifting" and
# "sport", and nobody checked whether it is also "physical activity". Inside these groups an unnamed category is
# left out of the loss instead of being taught as a no.
UNSURE = [{"activity", "lifting", "sport", "other_job", "walks"}, {"travel", "walks"}, {"driving", "other_job", "travel"},
          {"injury", "walks"}]
ANY_MARGIN = 0.5


def embed(model: str):
    classes = json.loads((TRAIN / "classes.json").read_text(encoding="utf-8"))
    e = reel.Embedder(model)
    files = [(k, f) for k, c in enumerate(classes) for f in sorted((TRAIN / c["folder"]).glob("*.jpg"))]
    t, rows, which = time.monotonic(), [], []
    with ThreadPoolExecutor(8) as pool:
        for i in range(0, len(files), 512):
            chunk = files[i:i + 512]
            pics = list(pool.map(lambda kf: reel.picture(kf[1], e.side), chunk))
            ok = [j for j, a in enumerate(pics) if a is not None]
            rows.append(e.images(np.stack([pics[j] for j in ok])))
            which += [chunk[j][0] for j in ok]
            print(f"\r{i + len(chunk)}/{len(files)}", end="", flush=True)
    out = TRAIN / f"emb-{slug(model)}.npz"
    np.savez(out, emb=np.concatenate(rows).astype(np.float16), cls=np.array(which, np.int32))
    print(f"\n{len(which)} pictures in {time.monotonic() - t:.0f} s -> {out}")
    e.close()


def data(model: str):
    """X, Y (1/0), M (1 = counts in the loss), weight, and for Hunt's own rows the item id and split."""
    classes = json.loads((TRAIN / "classes.json").read_text(encoding="utf-8"))
    z = np.load(TRAIN / f"emb-{slug(model)}.npz")
    Y = np.zeros((len(z["cls"]), len(CATS)), np.float32)
    M = np.ones_like(Y)
    for k, c in enumerate(classes):
        rows, named = z["cls"] == k, set(c["hunt_labels"])
        for j, cat in enumerate(CATS):
            if cat in named:
                Y[rows, j] = 1
            elif any(cat in g and named & g for g in UNSURE):
                M[rows, j] = 0
    e = np.load(DIR / f"emb-{slug(model)}.npz")
    by_id = {i["id"]: i for i in items()}
    Ye, Me = np.zeros((len(e["ids"]), len(CATS)), np.float32), np.ones((len(e["ids"]), len(CATS)), np.float32)
    for r, (iid, t) in enumerate(zip(e["ids"].tolist(), e["t"].tolist())):
        item = by_id[iid]
        for j, cat in enumerate(CATS):
            if cat in truth(item):
                inside = item["kind"] != "video" or any(a - 2 <= t <= b + 2 for a, b in item.get("ranges", {}).get(cat, []))
                Ye[r, j], Me[r, j] = inside, inside  # a labelled video's other frames: not known either way
    split = np.array([by_id[i]["split"] for i in e["ids"].tolist()])
    return (z["emb"].astype(np.float32), Y, M), (e["emb"].astype(np.float32), Ye, Me, e["ids"], split)


def train(X, Y, M, w, decay: float, hidden: int = 0, epochs: int = 400):
    """Returns the fitted weights as numpy: [(W, b)] for a linear head, [(W1, b1), (W2, b2)] with a hidden layer."""
    import torch
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    torch.manual_seed(0)
    X, Y, M, w = (torch.tensor(a, device=dev) for a in (X, Y, M, w))
    net = torch.nn.Sequential(torch.nn.Linear(X.shape[1], Y.shape[1])) if not hidden else torch.nn.Sequential(
        torch.nn.Linear(X.shape[1], hidden), torch.nn.GELU(), torch.nn.Dropout(0.3), torch.nn.Linear(hidden, Y.shape[1]))
    net.to(dev)
    pos = ((1 - Y) * M).sum(0) / (Y * M).sum(0).clamp(min=1)
    loss_fn = torch.nn.BCEWithLogitsLoss(reduction="none", pos_weight=pos.clamp(max=8))
    opt = torch.optim.AdamW(net.parameters(), lr=2e-3 if hidden else 2e-2, weight_decay=decay)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, epochs)
    for _ in range(epochs):
        net.train()
        opt.zero_grad()
        ((loss_fn(net(X * SCALE), Y) * M).sum(1) * w).sum().div((M.sum(1) * w).sum()).backward()
        opt.step()
        sched.step()
    return [(m.weight.detach().cpu().numpy(), m.bias.detach().cpu().numpy()) for m in net if hasattr(m, "weight")]


SCALE = 8.0  # unit vectors are tiny numbers per dimension: scaled up so the first steps move the answer


def mean_ap(scores: np.ndarray, ids: np.ndarray, rows: np.ndarray) -> float:
    """Mean over categories of average precision, per item (best row), on the given rows."""
    from scripts.eval_reel import per_item
    best, by_id, aps = per_item(scores[rows], ids[rows]), {i["id"]: i for i in items()}, []
    for k, c in enumerate(CATS):
        ranked = sorted(best, key=lambda i: -best[i][k])
        hits, total, n = 0, 0.0, sum(c in truth(by_id[i]) for i in ranked)
        for r, i in enumerate(ranked, 1):
            if c in truth(by_id[i]):
                hits += 1
                total += hits / r
        if n:
            aps.append(total / n)
    return float(np.mean(aps))


def fit(model: str):
    from scripts.eval_reel import per_item
    (X, Y, M), (Xe, Ye, Me, ids, split) = data(model)
    dev = split == "dev"
    dev_items = sorted(set(ids[dev].tolist()))
    fold = {i: k % 5 for k, i in enumerate(dev_items)}
    folds = np.array([fold.get(i, -1) for i in ids.tolist()])
    both = lambda keep, w: (np.concatenate([X, Xe[keep]]), np.concatenate([Y, Ye[keep]]), np.concatenate([M, Me[keep]]),
                            np.concatenate([np.ones(len(X), np.float32), np.full(keep.sum(), w, np.float32)]))
    tried = []
    for hidden, decay, weight in ((0, 0.01, 8.0), (0, 0.01, 30.0), (512, 0.1, 8.0), (512, 0.1, 30.0), (1024, 0.3, 30.0),
                                  (512, 0.1, 0.0)):
        oof = np.zeros((len(ids), len(CATS)), np.float32)
        for k in range(5):
            layers = train(*both(dev & (folds != k), weight), decay, hidden)
            oof[dev & (folds == k)] = reel.apply(layers, Xe[dev & (folds == k)], SCALE)
        layers = train(*both(dev, weight), decay, hidden)
        scores = np.where(dev[:, None], oof, reel.apply(layers, Xe, SCALE))
        name = f"head {'mlp' + str(hidden) if hidden else 'linear'} wd={decay} dev x{weight:g}"
        ap = mean_ap(scores, ids, dev)
        print(f"{name}: mean AP dev (unseen folds) {ap:.3f}, test {mean_ap(scores, ids, ~dev):.3f}")
        tried.append((ap, name, layers, scores))
    # Chosen on dev only: the simplest shape within 0.01 of the best (differences that small are noise on 140 items)
    _, name, layers, scores = next(t for t in tried if t[0] >= max(t[0] for t in tried) - 0.01)
    np.savez(DIR / f"head-scores-{slug(model)}.npz", ids=ids, scores=scores)
    # The cut the scan uses: is this picture's best category score at least half the weakest labelled dev item's
    # (scored by a model that never saw it)? Per-category cuts need more labelled videos than there are.
    best, by_id = per_item(scores, ids), {i["id"]: i for i in items()}
    cut = {kind: ANY_MARGIN * min(best[i].max() for i in dev_items if by_id[i]["kind"] == kind and truth(by_id[i]))
           for kind in ("photo", "video")}
    print(f"cut on the best category score: photo {cut['photo']:.4f}, video {cut['video']:.4f}")
    np.savez(HEAD, cats=np.array(CATS), model=np.array(model), scale=np.float32(SCALE),
             any=np.array([cut["photo"], cut["video"]], np.float32),
             **{f"{n}{i}": a for i, (W, b) in enumerate(layers) for n, a in (("W", W.astype(np.float32)), ("b", b.astype(np.float32)))})
    print(f"kept: {name} -> {HEAD}")


if __name__ == "__main__":
    model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else reel.MODEL
    {"embed": embed, "fit": fit}[sys.argv[1]](model)
