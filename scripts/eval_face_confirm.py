"""How well does a face confirm a possible account? Run on the machine that holds the cases: it prints counts and
scores only (no name, handle, url or face leaves it).

  own pictures: the subject's confirmed account's posts are split in two (alternate posts). The face is learned from
      one half (face.gallery over those posts only) and every picture of the other half is checked against it:
      a "yes" is a true match.
  look-alikes: the saved profile pictures of the other possible accounts in the look-alike cases (people with the
      same name: a search for the name finds them), checked against the same face: a "yes" is a false match. A few
      may be the subject's own accounts nobody confirmed, so this is the most it could be.

Each compared picture's cosine is kept, so a threshold can be read at any margin, and accounts with several pictures
are scored as "k of n" too.

    python scripts/eval_face_confirm.py [--home DIR] <subject case> [look-alike case ...]
"""

import json
import os
import random
import re
import shutil
import sys
from pathlib import Path

if "--home" in sys.argv:  # a scratch home (e.g. links to cases in the trash): before hunt.case reads HUNT_HOME
    i = sys.argv.index("--home")
    os.environ["HUNT_HOME"] = sys.argv.pop(i + 1)
    sys.argv.pop(i)

import numpy as np

from hunt import extension, face, posts  # noqa: E402
from hunt.case import Case  # noqa: E402


def pictures(case, ps) -> list:
    return [(p["url"], case.dir / t) for p in ps if (t := (p.get("extra") or {}).get("thumbnail")) and (case.dir / t).exists()]


def avatars(case) -> list:
    """The saved profile pictures of the accounts not marked "him" in that case (a confirmed one is the subject's)."""
    from hunt import search
    said = {u: d["decision"] for u, d in case.decisions().items()}
    theirs = {search.avatar_url(json.loads(f["attrs"] or "{}")) for f in case.rows("select url, attrs from findings")
              if said.get(f["url"]) == "him"}
    return [(r["url"], case.dir / r["evidence"]) for r in case.rows("select url, evidence from avatars where evidence is not null")
            if (case.dir / r["evidence"]).exists() and r["url"] not in theirs]


def scores(gal, items) -> list:
    return [(r["match"], r["score"]) for r in face.check(gal, items)] if items else []


def main(subject, lookalikes):
    case = Case.open(subject)
    him = extension.confirmed(case)
    mine = [p for p in posts.list_posts(case) if p.get("account_url") and extension.where(p["account_url"]) in {extension.where(a) for a in him}]
    learn, probe = mine[0::2], mine[1::2]
    real = posts.list_posts
    posts.list_posts = lambda c: learn if c is case else real(c)  # the face is learned from one half only
    try:
        gal = face.gallery(case, accounts=him, known=[])
    finally:
        posts.list_posts = real
    print(f"subject: {len(him)} confirmed account(s), {len(mine)} posts; face learned from {gal.get('posts')} of "
          f"{len(learn)} posts (found: {gal.get('found')})")
    if not gal.get("found"):
        return
    own = scores(gal, pictures(case, probe))
    others = []
    for name in lookalikes:
        c = Case.open(name)
        got = scores(gal, avatars(c))
        print(f"look-alike case {lookalikes.index(name) + 1}: {len(got)} pictures, at 0.35+: "
              f"{sum(1 for _, x in got if x is not None and x >= 0.35)}, at 0.45+: {sum(1 for _, x in got if x is not None and x >= 0.45)}")
        others += got
    own_s = [s for m, s in own if s is not None]
    oth_s = [s for m, s in others if s is not None]
    count = lambda rows: {m: sum(1 for x, _ in rows if x == m) for m in ("yes", "no", "unclear")}  # noqa: E731
    print(f"own pictures: {len(own)} looked at, {len(own_s)} with a face compared, face.check says {count(own)}")
    print(f"look-alike profile pictures: {len(others)} looked at, {len(oth_s)} compared, face.check says {count(others)}")
    for thr in (0.30, 0.35, 0.40, 0.45, 0.50, 0.55):
        print(f"  at {thr:.2f}: own {np.mean([s >= thr for s in own_s]):.0%} of compared pictures, "
              f"look-alikes {sum(s >= thr for s in oth_s)} of {len(oth_s)}")
    print(f"  highest look-alike {max(oth_s, default=float('nan')):.3f}; own median {np.median(own_s) if own_s else float('nan'):.3f}, "
          f"10th percentile {np.percentile(own_s, 10) if own_s else float('nan'):.3f}")
    # an account with several pictures: k of its n compared pictures at or above the threshold
    rnd = random.Random(7)
    for n in (3, 5):
        if len(own_s) >= n:
            draws = [rnd.sample(own_s, n) for _ in range(500)]
            for thr, k in ((0.35, 1), (0.35, 2), (0.40, 2)):
                print(f"  own account, {n} compared pictures, {k}+ at {thr:.2f}: {np.mean([sum(s >= thr for s in d) >= k for d in draws]):.0%}")
    print(json.dumps({"own": own_s, "lookalike": oth_s}))  # the scores alone, for picking a threshold


def accounts(subject, lookalikes, n=12):
    """Several pictures per account (face.others): the owner's held-out covers in groups of n, against the newest n covers
    of every look-alike TikTok account in the look-alike cases (read live, TikTok only, through the exits budget)."""
    import asyncio
    import tempfile
    from hunt import collect, match
    case = Case.open(subject)
    him = extension.confirmed(case)
    mine = [p for p in posts.list_posts(case) if p.get("account_url") and extension.where(p["account_url"]) in {extension.where(a) for a in him}]
    learn, probe = mine[0::2], mine[1::2]
    real = posts.list_posts
    posts.list_posts = lambda c: learn if c is case else real(c)
    try:
        gal = face.gallery(case, accounts=him, known=[])
    finally:
        posts.list_posts = real
    own = pictures(case, probe)
    groups = {f"own{i}": own[i:i + n] for i in range(0, len(own) - n + 1, n)}
    mine_h = {match.norm_url(u) for u in him}
    urls = sorted({re.sub(r"[?#].*", "", f["url"]).rstrip("/") for name in lookalikes for f in Case.open(name).rows("select url from findings")
                   if re.search(r"tiktok\.com/@[\w.-]+/?(?:[?#].*)?$", f["url"] or "")} - set())
    urls = [u for u in urls if match.norm_url(u) not in mine_h and not any(match.norm_url(u) == match.norm_url(h) for h in him)
            and not u.lower().endswith(tuple(h.rstrip("/").rsplit("/", 1)[-1].lower() for h in him))]
    tmp = Path(tempfile.mkdtemp())
    others = {}
    for i, u in enumerate(urls):
        got = asyncio.run(collect.covers_of(u, tmp / str(i), n))
        if got:
            others[u] = got
    res = face.others(case, gal, items={**groups, **others})
    shutil.rmtree(tmp, ignore_errors=True)
    tally = lambda keys: {"yes strong": sum(1 for k in keys if res[k]["match"] == "yes" and res[k]["tie"]["strong"]),  # noqa: E731
                          "yes weak": sum(1 for k in keys if res[k]["match"] == "yes" and not res[k]["tie"]["strong"]),
                          "no": sum(1 for k in keys if res[k]["match"] == "no"), "unclear": sum(1 for k in keys if res[k]["match"] == "unclear")}
    print(f"several pictures ({n} covers an account): own account groups {len(groups)}: {tally(groups)}")
    print(f"  look-alike TikTok accounts {len(others)} of {len(urls)} listed: {tally(others)}")
    print(f"  look-alikes' best scores: {sorted(round(r['best']['score'], 3) for k, r in res.items() if k in others and r['best'])[-5:]}")


def compare(subject, lookalikes, n=12):
    """The reference face three ways, on the same probes: the confirmed account's profile picture alone; its posts with
    the faces nearest the centre (the old pick); its posts with the clearest faces across days (best-N, the new pick).
    Probes: the held-out half of its posts one by one and in groups of n (account level), the look-alike cases'
    profile pictures one by one, and the look-alike TikTok accounts' newest n covers (read live, TikTok only)."""
    import asyncio
    import tempfile
    from hunt import collect, match, search
    case = Case.open(subject)
    him = extension.confirmed(case)
    mine = [p for p in posts.list_posts(case) if p.get("account_url") and extension.where(p["account_url"]) in {extension.where(a) for a in him}]
    learn, probe = mine[0::2], mine[1::2]
    handle = him[0].rstrip("/").rsplit("/", 1)[-1].lstrip("@").lower()
    img2acc = {search.avatar_url(json.loads(f["attrs"] or "{}")): f["url"] for f in case.rows("select url, attrs from findings")}
    theirs = [case.dir / r["evidence"] for r in case.rows("select url, evidence from avatars where evidence is not null")
              if handle in str(img2acc.get(r["url"], "")).lower()]
    print(f"his saved profile pictures: {len(theirs)}, with a comparable face: "
          f"{sum(1 for a in theirs if face.gallery(case, accounts=['reference:a'], known=[a]).get('found'))}")
    avatar = next((a for a in theirs if face.gallery(case, accounts=["reference:a"], known=[a]).get("found")), None)
    own = pictures(case, probe)
    groups = {f"own{i}": own[i:i + n] for i in range(0, len(own) - n + 1, n)}
    def not_his(c):  # each case's profile pictures, without his own account's (by the finding the picture belongs to)
        acc = {search.avatar_url(json.loads(f["attrs"] or "{}")): f["url"] for f in c.rows("select url, attrs from findings")}
        return [x for x in avatars(c) if handle not in str(acc.get(x[0], "")).lower()]
    lookalike_pics = [x for name in lookalikes for x in not_his(Case.open(name))]
    urls = sorted({re.sub(r"[?#].*", "", f["url"]).rstrip("/") for name in lookalikes for f in Case.open(name).rows("select url from findings")
                   if re.search(r"tiktok\.com/@[\w.-]+/?(?:[?#].*)?$", f["url"] or "") and handle not in f["url"].lower()})
    tmp = Path(tempfile.mkdtemp())
    covers = {u: got for i, u in enumerate(urls) if (got := asyncio.run(collect.covers_of(u, tmp / str(i), n)))}
    real = posts.list_posts
    galleries = {}
    face._GALLERIES.clear()
    galleries["avatar only"] = face.gallery(case, accounts=["reference:avatar"], known=[avatar]) if avatar else {"found": False}
    for pick in ("centre", "best"):
        face.GALLERY_PICK = pick
        face._GALLERIES.clear()
        posts.list_posts = lambda c: learn if c is case else real(c)
        try:
            galleries[f"posts, {pick}"] = face.gallery(case, accounts=him, known=[])
        finally:
            posts.list_posts = real
    print(f"probes: {len(own)} of his held-out pictures ({len(groups)} groups of {n}), {len(lookalike_pics)} look-alike profile "
          f"pictures, {len(covers)} look-alike TikTok accounts ({n} covers each); avatar found: {avatar is not None}")
    for name, gal in galleries.items():
        if not gal.get("found"):
            print(f"{name}: no face")
            continue
        o = [s for _, s in scores(gal, own) if s is not None]
        la = [s for _, s in scores(gal, lookalike_pics) if s is not None]
        res = face.others(case, gal, items={**groups, **covers})
        strong = lambda keys: sum(1 for k in keys if res.get(k, {}).get("match") == "yes" and res[k]["tie"]["strong"])  # noqa: E731
        anyyes = lambda keys: sum(1 for k in keys if res.get(k, {}).get("match") == "yes")  # noqa: E731
        print(f"{name}: one picture at {face.SURE_ONE}: own {np.mean([x >= face.SURE_ONE for x in o]):.0%} of {len(o)}, "
              f"look-alikes {sum(x >= face.SURE_ONE for x in la)} of {len(la)} (highest {max(la, default=0):.3f}); at {face.YES}: own "
              f"{np.mean([x >= face.YES for x in o]):.0%}, look-alikes {sum(x >= face.YES for x in la)}; accounts: own groups strong "
              f"{strong(groups)} of {len(groups)}, look-alike TikToks any yes {anyyes(covers)} of {len(covers)}")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    if sys.argv[1] == "--compare":
        compare(sys.argv[2], sys.argv[3:])
        sys.exit()
    if sys.argv[1] == "--accounts":
        accounts(sys.argv[2], sys.argv[3:])
    else:
        main(sys.argv[1], sys.argv[2:])
