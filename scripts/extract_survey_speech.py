"""COUNTS ONLY: extract.transcripts over every transcript the footage scan kept (post_extra), all cases. Never a value."""
import json
import sqlite3
import time
from collections import Counter
from pathlib import Path

from hunt import extract

HOME = Path(r"C:\Hunt\home")
videos, posts, kinds, cats, first, secs, words, langs = 0, 0, Counter(), Counter(), Counter(), [], 0, Counter()
for case in sorted((HOME / "cases").iterdir()):
    if not (case / "case.db").exists():
        continue
    db = sqlite3.connect(f"file:{case / 'case.db'}?mode=ro", uri=True)
    if not db.execute("select name from sqlite_master where name='post_extra'").fetchone():
        continue
    for (extra,) in db.execute("select extra from post_extra"):
        e = json.loads(extra or "{}")
        if not e.get("transcript_times"):
            continue
        posts += 1
        videos += len(e["transcript_times"])
        langs.update(str(v) for v in (e.get("transcript_lang") or {}).values())
        words += sum(len(str(t).split()) for lines in e["transcript_times"].values() for _, t in lines)
        t0 = time.monotonic()
        fs = extract.transcripts(e)
        secs.append(time.monotonic() - t0)
        kinds.update(f["kind"] for f in fs)
        cats.update(f["value"]["category"] for f in fs if f["kind"] == "activity")
        first.update(str(f["value"]["first_person"]) for f in fs if f["kind"] == "activity")
    db.close()
print(f"posts with transcripts {posts}, videos {videos}, words {words}, languages {dict(langs)}")
print("facts by kind:", dict(kinds.most_common()))
print("activity categories:", dict(cats.most_common()), "first person:", dict(first))
if secs:
    print(f"seconds a post: median {sorted(secs)[len(secs) // 2]:.3f}, max {max(secs):.3f}")
