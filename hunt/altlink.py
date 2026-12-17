"""Second accounts: does this account write like, and post at the same hours as, one she already chose?

Two comparisons over the posts Hunt already collected (no new reads, nothing leaves the machine):
  style  character 3-gram profiles, TF-IDF weighted over every account compared at once (so words everyone uses count
         for little and a person's own spellings, slang, emoji and punctuation habits count for much), cosine.
         The method of authorship attribution on short texts (Doppelgänger Finder, IEEE S&P 2014; the Wikipedia
         sockpuppet corpus; faststylometry), without their libraries.
  hours  each account's posts by hour of the day (UTC, spread to the neighbouring hours), cosine. One person's day
         has the same shape on both accounts; a namesake's sits elsewhere.

Each gives a clue for match.py, {type, weight, url, quote}, only when the account is the closest of all compared to
her chosen one and clears the bar measured in the project notes. A lead, never proof: two people can write
alike, and many share a time zone.

    clues = altlink.link({chosen_url: posts, other_url: posts, ...}, chosen=[chosen_url])
    # posts: [{"url", "text", "posted_at"}], Hunt's Post shape

Run on its own: python -m hunt.altlink selftest
"""

import math
import re
from collections import Counter
from datetime import datetime, timezone

N = 3
MIN_POSTS = 10  # fewer and an account's profile is noise
MIN_CHARS = 600  # of text, for style
STYLE_MIN = 0.20  # cosine a second account must reach: 33/40 same-person halves over it, 0/3,120 different 
HOURS_MIN = 0.95  # 17/40 same-person halves, 41/3,120 different: support only
WEIGHT = {"style": 1.5, "hours": 0.7}  # bits: below a name or a photo, above a search listing
URL = re.compile(r"https?://\S+|www\.\S+")


def _norm(text: str) -> str:
    return " ".join(URL.sub(" ", text or "").split())


def grams(texts: list[str]) -> Counter:
    out = Counter()
    for t in texts:
        t = f" {_norm(t)} "
        out.update(t[i:i + N] for i in range(len(t) - N + 1))
    return out


def _cos(a: dict, b: dict) -> float:
    dot = sum(v * b.get(k, 0.0) for k, v in a.items())
    na, nb = math.sqrt(sum(v * v for v in a.values())), math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def style(accounts: dict[str, list[str]]) -> dict[tuple[str, str], float]:
    """Cosine of TF-IDF character 3-gram profiles for every pair, IDF over all accounts given."""
    g = {k: grams(v) for k, v in accounts.items() if sum(len(_norm(t)) for t in v) >= MIN_CHARS}
    df = Counter(k for c in g.values() for k in c)
    n = len(g)
    vec = {a: {k: (1 + math.log(v)) * math.log((1 + n) / (1 + df[k])) for k, v in c.items()} for a, c in g.items()}
    keys = sorted(vec)
    return {(a, b): _cos(vec[a], vec[b]) for i, a in enumerate(keys) for b in keys[i + 1:]}


def _hour(ts) -> int | None:
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).hour if "T" in str(ts) or ":" in str(ts) else None


def day_shape(stamps: list) -> list[float] | None:
    hs = [h for h in map(_hour, stamps) if h is not None]
    if len(hs) < MIN_POSTS:
        return None
    c = Counter(hs)
    return [c[h] + 0.5 * (c[(h - 1) % 24] + c[(h + 1) % 24]) for h in range(24)]


def hours(accounts: dict[str, list]) -> dict[tuple[str, str], float]:
    s = {k: d for k, v in accounts.items() if (d := day_shape(v))}
    keys = sorted(s)
    return {(a, b): _cos(dict(enumerate(s[a])), dict(enumerate(s[b]))) for i, a in enumerate(keys) for b in keys[i + 1:]}


def _get(pairs: dict, a: str, b: str) -> float | None:
    return pairs.get((a, b), pairs.get((b, a)))


def link(posts: dict[str, list[dict]], chosen: list[str]) -> dict[str, list[dict]]:
    """{account url: [clues]} for accounts that write like, or post at the hours of, one of `chosen`: the closest of
    all compared to it, and over the bar. Accounts with too few posts are never compared."""
    posts = {u: [p for p in ps if p.get("text") or p.get("posted_at")] for u, ps in posts.items()}
    posts = {u: ps for u, ps in posts.items() if len(ps) >= MIN_POSTS}
    st = style({u: [p.get("text") or "" for p in ps] for u, ps in posts.items()})
    hr = hours({u: [p.get("posted_at") for p in ps] for u, ps in posts.items()})
    out: dict[str, list[dict]] = {}
    for c in chosen:
        if c not in posts:
            continue
        for kind, pairs, bar in (("style", st, STYLE_MIN), ("hours", hr, HOURS_MIN)):
            scores = {u: s for u in posts if u != c and (s := _get(pairs, c, u)) is not None}
            if not scores:
                continue
            best = max(scores, key=scores.get)
            if scores[best] < bar or best in chosen:
                continue
            quote = (f"Its posts' wording is the closest of {len(scores)} accounts compared to {c} "
                     f"(character pattern similarity {scores[best]:.2f})" if kind == "style" else
                     f"Its posts fall in the same hours of the day as {c}'s, the closest of {len(scores)} accounts "
                     f"compared (similarity {scores[best]:.2f})")
            out.setdefault(best, []).append({"type": kind, "weight": WEIGHT[kind], "url": c, "quote": quote})
    return out


def _selftest():
    import random
    rnd = random.Random(7)
    # made-up writers: each has habits (laugh, emoji, sign-off, spelling) and a waking day
    def writer(laugh, emo, tic, spell, start, n=40):
        words = "went to the gym today then grabbed food with friends and watched the game later tonight".split()
        out = []
        for i in range(n):
            body = " ".join(rnd.sample(words, 8))
            h = (start + rnd.randint(0, 6)) % 24
            out.append({"url": f"p{i}", "text": f"{body} {spell} {laugh} {emo} {tic}", "posted_at": f"2026-03-{1 + i % 28:02d}T{h:02d}:10:00Z"})
        return out
    a = writer("lmaooo", "💀💀", "-dq", "gonna", 14)
    b = writer("lmaooo", "💀💀", "-dq", "gonna", 14)  # the same person, second account
    c = writer("hahaha", "😂", "xx", "going to", 1)
    d = writer("lol", "🙏", "~", "gotta", 20)
    got = link({"https://x.com/a": a, "https://x.com/b": b, "https://x.com/c": c, "https://x.com/d": d}, ["https://x.com/a"])
    assert set(got) == {"https://x.com/b"}, got
    assert {k["type"] for k in got["https://x.com/b"]} == {"style", "hours"}, got
    assert all(k["url"] == "https://x.com/a" and k["weight"] > 0 for k in got["https://x.com/b"])
    assert link({"https://x.com/a": a[:5], "https://x.com/b": b[:5]}, ["https://x.com/a"]) == {}  # too few posts
    print("ok", got["https://x.com/b"][0]["quote"])


if __name__ == "__main__":
    _selftest()
