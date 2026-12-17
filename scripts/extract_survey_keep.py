"""What extract gathers from the host's real cases, as COUNTS ONLY (never a name, value, url or quote):
1. the keep() cache (pages the service has read since keep() was hooked in), 2. every case's posts through
from_posts and leads. Reads C:\\Hunt\\home read-only; HUNT_HOME points at a throwaway folder so nothing is written."""
import os, tempfile
os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="extract-survey-")
import json, sqlite3, time
from collections import Counter
from pathlib import Path
from hunt import extract, posts as postsmod

HOME = Path(r"C:\Hunt\home")
print("== 1. keep() cache")
cache = HOME / "extract"
pages = sorted((cache / "pages").glob("*.json")) if (cache / "pages").exists() else []
print(f"pages cached {len(pages)}; urls {len(list((cache / 'urls').glob('*'))) if (cache / 'urls').exists() else 0}")
types, kinds, about, mine, when, lk, readers = Counter(), Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
for p in pages:
    try:
        pg = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        types["unreadable"] += 1
        continue
    types[pg.get("type")] += 1
    readers[pg.get("reader")] += 1
    for f in pg.get("facts") or []:
        kinds[f["kind"]] += 1
        about[f.get("about")] += 1
        if f["kind"] in ("email", "phone", "account", "domain"):
            mine[(f["kind"], f.get("mine"))] += 1
        if f["kind"] == "place" and isinstance(f.get("value"), dict):
            when[f["value"].get("when")] += 1
    for l in extract.leads(pg.get("facts") or []):
        lk[l["kind"]] += 1
print("page types", dict(types)); print("reader versions", dict(readers))
print("fact kinds", dict(kinds.most_common(30))); print("about", dict(about))
print("contacts by mine", {f"{k}:{m}": n for (k, m), n in mine.items()}); print("place when", dict(when))
print("dig leads by kind", dict(lk))

print("\n== 2. every case's posts through from_posts + leads")
tot, fk, lk2, secs, accounts, errs = 0, Counter(), Counter(), [], 0, Counter()
for case in sorted((HOME / "cases").iterdir()):
    db = case / "case.db"
    if not db.exists():
        continue
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        extra = {r["post_id"]: json.loads(r["extra"]) for r in c.execute("select post_id, extra from post_extra")}
        com = {}
        for r in c.execute(f"select post_id, {', '.join(postsmod.COMMENT_KEYS)} from comments"):
            com.setdefault(r["post_id"], []).append({k: r[k] for k in postsmod.COMMENT_KEYS})
        by_acct = {}
        for r in c.execute("select id, account_url, url, posted_at, text from posts"):
            by_acct.setdefault(r["account_url"], []).append({"url": r["url"], "posted_at": r["posted_at"], "text": r["text"],
                                                              "extra": extra.get(r["id"]), "visible_comments": com.get(r["id"], [])})
        c.close()
    except sqlite3.Error as e:
        errs[type(e).__name__] += 1
        continue
    for acct, ps in by_acct.items():
        accounts += 1
        tot += len(ps)
        t0 = time.monotonic()
        try:
            fs = extract.from_posts(ps)
            ls = extract.leads(fs)
        except Exception as e:  # noqa: BLE001
            errs[type(e).__name__] += 1
            continue
        secs.append((len(ps), time.monotonic() - t0))
        fk.update(f["kind"] for f in fs)
        lk2.update(l["kind"] for l in ls)
print(f"accounts {accounts}, posts {tot}, errors {dict(errs)}")
print("facts by kind", dict(fk.most_common(30))); print("dig leads by kind", dict(lk2))
if secs:
    s = sorted(t for _, t in secs)
    big = max(secs)
    print(f"seconds an account: median {s[len(s) // 2]:.3f}, max {s[-1]:.3f}; biggest account {big[0]} posts in {big[1]:.2f} s")
