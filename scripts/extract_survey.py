"""extract's readers over the host's saved pages: findings' saved pages and internet-mining mention pages, in every
case under C:\\Hunt\\home\\cases. Prints COUNTS ONLY: never a name, value, url or quote. Reads nothing live; writes nothing
(extract.parse caches nothing). Run through scripts/pc-run.ps1."""
import json
import sqlite3
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from hunt import extract

HOME = Path(r"C:\Hunt\home")
pages, errors, skipped = [], Counter(), 0
for case in sorted((HOME / "cases").iterdir()):
    if not (case / "case.db").exists():
        continue
    files = []
    try:
        db = sqlite3.connect(f"file:{case / 'case.db'}?mode=ro", uri=True)
        files += [(u, e) for u, e in db.execute("select url, evidence from findings where evidence is not null")]
        db.close()
    except sqlite3.Error:
        errors["case db"] += 1
    m = case / "mentions.json"
    if m.exists():
        try:
            for x in json.loads(m.read_text(encoding="utf-8")).get("mentions", []):
                if (x.get("saved") or {}).get("html"):
                    files.append((x.get("url") or "", x["saved"]["html"]))
        except (ValueError, OSError):
            errors["mentions.json"] += 1
    for url, ev in files:
        p = case / ev
        if not p.exists() or p.suffix.lower() not in (".html", ".htm", ".mhtml", ".mht", ".pdf", ".txt"):
            skipped += 1
            continue
        data = p.read_bytes()
        t0 = time.monotonic()
        try:
            pg = extract.parse(data, url=url or "", name=p.name)
        except Exception as e:  # noqa: BLE001
            errors[type(e).__name__] += 1
            continue
        pages.append({"type": pg["type"], "site": (pg.get("site") or "?") if pg["type"] in ("profile", "post") else "-",
                      "kinds": sorted({f["kind"] for f in pg["facts"]}), "facts": len(pg["facts"]), "missing": pg["missing"],
                      "raw": len(data), "brief": pg["size"]["brief"], "text": pg["size"]["text"],
                      "secs": time.monotonic() - t0, "roles": sorted({f["value"]["role"] if isinstance(f["value"], dict) else "(old: no role)" for f in pg["facts"] if f["kind"] == "place"})})

print(f"pages read {len(pages)}, skipped {skipped} (not a page or missing), errors {dict(errors)}")
by = defaultdict(list)
for p in pages:
    by[p["type"]].append(p)
for t, ps in sorted(by.items(), key=lambda x: -len(x[1])):
    kinds = Counter(k for p in ps for k in p["kinds"])
    miss = Counter(k for p in ps for k in p["missing"])
    print(f"\n{t}: {len(ps)} pages; sites {dict(Counter(p['site'] for p in ps).most_common(6))}")
    print(f"  raw tokens median {statistics.median(p['raw'] for p in ps) / 4:,.0f}; brief median {statistics.median(p['brief'] for p in ps) / 4:,.0f};"
          f" main text median {statistics.median(p['text'] for p in ps) / 4:,.0f}; facts median {statistics.median(p['facts'] for p in ps)};"
          f" pages with 0 facts {sum(p['facts'] == 0 for p in ps)}")
    print("  share of pages with each kind: " + ", ".join(f"{k} {n / len(ps):.0%}" for k, n in kinds.most_common(14)))
    print("  still missing (would go to the model): " + ", ".join(f"{k} {n}" for k, n in miss.most_common()))
    print("  place roles: " + ", ".join(f"{r} {n}" for r, n in Counter(r for p in ps for r in p["roles"]).most_common()))
secs = sorted(p["secs"] for p in pages)
if secs:
    print(f"\nseconds a page: median {secs[len(secs) // 2]:.3f}, p95 {secs[int(len(secs) * 0.95)]:.3f}, max {secs[-1]:.3f}")
