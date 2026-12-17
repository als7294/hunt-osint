#!/usr/bin/env python3
"""A made-up account the size of a real one: 100 posts, captions, slide text on a third, 6 comments each, a transcript
on a fifth, photo text on a quarter. Times from_posts and leads; counts model calls (llm._ask patched to count)."""
import json, random, time, cProfile, pstats, sys
from hunt import extract
from hunt.extract import model as llm
calls = {"n": 0}
orig = llm._ask
def counting(*a, **k):
    calls["n"] += 1
    return orig(*a, **k)
llm._ask = counting
random.seed(7)
C = json.load(open("fixtures/extract/profile/captions.json"))
caps = [p["text"] for c in C["dev"] + C["heldout"] for p in c["posts"]] + ["Coffee first", "Beach day with the fam", "New haircut who dis",
        "Happy birthday to my sister @lena.v!", "Back in Tampa for the weekend", "Throwback to Joplin, Missouri 2019"]
comm = ["Love you son!", "So proud of you bro", "Happy birthday!!", "Where is this?", "miss you in Ocala", "🔥🔥", "hbd cuz",
        "Looking good", "Text me at 407-555-0142", "see you Sunday"]
lines = [[1.0, "Me and my brother Jake took the bike out."], [4.0, "We ride every Sunday at Lake Eola."], [8.0, "Back to work Monday at the warehouse."]]
posts = []
for i in range(100):
    d = f"2026-{1 + i % 12:02d}-{1 + i % 27:02d}"
    x = {}
    if i % 3 == 0: x["slide_text"] = ["SUNDAY FUNDAY", "Bookings: zed [at] zedrides [dot] com", f"#{i}"]
    if i % 5 == 0: x["transcript_times"] = {f"m{i}": lines}
    if i % 4 == 0: x["facts"] = [{"kind": "text_in_image", "value": {"text": "QRT 58K", "role": "plate", "state": "Florida"}, "quote": "QRT 58K"}]
    posts.append({"url": f"https://ig.example/p/{i}", "posted_at": d, "text": random.choice(caps), "extra": x,
                  "visible_comments": [{"author": f"User {j}", "handle": f"user{j}", "text": random.choice(comm), "posted_at": d} for j in range(6)]})
t0 = time.monotonic(); fs = extract.from_posts(posts, {"handles": ["zed"]}); t1 = time.monotonic(); L = extract.leads(fs); t2 = time.monotonic()
print(f"from_posts {t1 - t0:.2f} s, {len(fs)} facts; leads {t2 - t1:.3f} s, {len(L)} leads; model calls {calls['n']}")
if "--profile" in sys.argv:
    cProfile.run("extract.from_posts(posts, {'handles': ['zed']})", "/tmp/extract_timing.prof")
    pstats.Stats("/tmp/extract_timing.prof").sort_stats("cumulative").print_stats(14)
