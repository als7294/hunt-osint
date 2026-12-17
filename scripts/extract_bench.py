"""Tokens, field accuracy and time per page, before and after hunt/extract, on the fictional fixtures (fixtures/extract/truth.json).

    python scripts/extract_bench.py                    # readers only (offline)
    python scripts/extract_bench.py --photos [--fine]  # text in photos: plates, signs, business names
    HUNT_CHAT_HOST=http://127.0.0.1:18090 python scripts/extract_bench.py --model [page.html …]   # + the model, both ways

Before = what Hunt has today for a page: the raw page folded to text the way detective.text_at does (tags removed, script
and style text kept), read by Hunt's existing rules (profile.rules, socid's known(), and intake's parsers for documents);
with --model, the model reading the first 8,000 characters of that text (intake's MAX_TEXT), the way intake sends a sheet.
After = extract.parse (readers), and with --model extract.read (readers, then the model only for what's missing).
Tokens are Qwen's own count from the PC's server when it answers (/upstream/<model>/tokenize), else characters / 4.
"""

import asyncio
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="extract-bench-")  # its cache and throwaway case, never her real Hunt folder
__import__("atexit").register(__import__("shutil").rmtree, os.environ["HUNT_HOME"], True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hunt import detective, extract, intake, profile, vlm  # noqa: E402
from hunt.extract import docs, llm  # noqa: E402
from hunt.sources import _page  # noqa: E402

DIR = Path(__file__).resolve().parents[1] / "fixtures" / "extract"
TRUTH = json.loads((DIR / "truth.json").read_text())
BEFORE_CHARS = 8000
_tok_ok = None


def tokens(text: str) -> int:
    """Qwen's count from the PC's server (exact), else len/4 (and say so in the output)."""
    global _tok_ok
    if vlm.CHAT_HOST and _tok_ok is not False:
        import httpx
        try:
            r = httpx.post(f"{vlm.CHAT_HOST}/upstream/{detective.AUTO_MODELS[0]}/tokenize", json={"content": text}, timeout=60)
            n = len(r.json()["tokens"])
            _tok_ok = True
            return n
        except Exception:  # noqa: BLE001
            _tok_ok = False
    return len(text) // 4


def norm(v) -> str:
    if isinstance(v, dict):
        v = " ".join(str(v.get(k) or "") for k in ("name", "address", "posted_at", "value") if v.get(k)) or json.dumps(v)
    return " ".join(re.sub(r"[^\w@.+-]+", " ", str(v).lower()).split())


def score(facts: list[tuple[str, object]], truth: dict) -> tuple[int, int, int]:
    """(found, asked, wrong): one point per scalar field and per list item; `wrong` counts scalar fields whose first value
    (the one the board shows) isn't the page's (a relative's age read as the subject's)."""
    found = asked = wrong = 0
    for kind, want in truth.items():
        if kind in ("url", "type", "place"):
            continue
        got = [norm(v) for k, v in facts if k == kind]
        for item in want if isinstance(want, list) else [want]:
            asked += 1
            w = norm(item)
            found += any(w == g or (len(w) > 3 and w in g) for g in got)
        if not isinstance(want, list) and got:  # the first value is the one the board shows
            wrong += not (norm(want) == got[0] or norm(want) in got[0])
    return found, asked, wrong


def score_places(page: dict, want: list[str]) -> tuple[int, int, int]:
    """(found, asked, wrong role): each 'City|role' the page states, against its place facts."""
    got = [(str(p["city"] or "").lower(), p["role"]) for p in page.get("places") or []]
    found = sum((c.lower(), r) in got for c, r in (w.split("|") for w in want))
    wrong_role = sum((c.lower(), r) not in got and any(g[0] == c.lower() for g in got) for c, r in (w.split("|") for w in want))
    return found, len(want), wrong_role


def score_people(listings: list[dict], want: list[dict]) -> tuple[int, int, int]:
    """A results page: each expected person's fields scored against the listing with their name."""
    found = asked = wrong = 0
    for w in want:
        got = next((l for l in listings if norm(l.get("name")) == norm(w["name"])), None)
        facts = [(k, v) for k, vs in (got or {}).items() if k != "name" for v in (vs if isinstance(vs, list) else [vs]) if v]
        f, a, x = score(facts + ([("name", got["name"])] if got else []), w)
        found, asked, wrong = found + f, asked + a, wrong + x
    return found, asked, wrong


def before_people(html: str, want: list[dict]) -> list[dict]:
    """Today's reader for a results page: peoplesearch.parse, on a throwaway case for the first person's name."""
    from hunt import peoplesearch
    from hunt.case import Case
    from hunt.seed import Seed
    c = Case.create("bench (fictional)", "extract bench")
    c.add_seeds([Seed("name", want[0]["name"])], typed=True)
    return [{"name": p["name"], "age": p["age"], "home": p["places"], "phone": p["phones"], "email": p["emails"]}
            for p in peoplesearch.parse(html, c)]


def after_people(page: dict) -> list[dict]:
    return [{"name": p.get("name"), "age": p.get("age"), "home": p.get("home"), "birth": p.get("birth"),
             "relative": p.get("relative_names") or []} for p in page.get("people") or []]


def before_rules(data: bytes, name: str, folded: str) -> list[tuple[str, object]]:
    """Today's deterministic readers on the page."""
    out = []
    if name.endswith((".pdf", ".jpg")):
        if name.endswith(".jpg"):
            return []  # today: no OCR on the host PC; a picture goes to the vision model only
        text = intake.strip_ssn(docs.load(data, name)["text"])
        r = intake.parse_tlo(text) if intake.is_tlo(text) else intake.parse(text)
        out += [("name", r.get("name")), ("birth", r.get("dob")), ("case_number", r.get("claim_no"))]
        out += [("phone", p) for p in r.get("phones") or []] + [("email", e) for e in r.get("emails") or []]
        out += [("address", a["address"] if isinstance(a, dict) else a) for a in r.get("addresses") or [r.get("address")] if a]
        out += [("relative", p["name"]) for p in (r.get("relatives") or r.get("people") or [])]
        out += [("employer", e["name"]) for e in r.get("employers") or []]
        return [(k, v) for k, v in out if v]
    r = profile.rules(folded)
    out += [("email", e) for e in r["emails"]] + [("phone", p) for p in r["phones"]]
    if r["age"]:
        out.append(("age", r["age"]))
    if r["birth_date"] or r["birth_year"]:
        out.append(("birth", r["birth_date"] or r["birth_year"]))
    html = docs.load(data, name).get("html") or ""
    k = _page.known(html)
    for a, kind in (("fullname", "name"), ("name", "name"), ("username", "handle"), ("follower_count", "followers"),
                    ("following_count", "following"), ("bio", "bio"), ("is_verified", "verified"), ("is_private", "private")):
        if k.get(a) is not None:
            out.append((kind, k[a]))
    return out


async def before_model(folded: str, truth: dict) -> list[tuple[str, object]]:
    kinds = [k for k in truth if k not in ("url", "type") and k in llm.FIELDS]
    found, _ = await llm.fill(folded[:BEFORE_CHARS], kinds)
    return [(f["kind"], f["value"]) for f in found]


async def main(use_model: bool):
    rows = []
    for name, truth in TRUTH.items():
        if name == "_" or ONLY and Path(name).name not in ONLY:
            continue
        path = (DIR / name).resolve()
        data = path.read_bytes()
        loaded = docs.load(data, path.name)
        raw_text = loaded.get("html") or loaded.get("text") or ""
        folded = detective._fold(raw_text) if loaded.get("html") else raw_text
        t0 = time.monotonic()
        page = extract.parse(data, url=truth.get("url", ""), name=path.name)
        secs = time.monotonic() - t0
        brief = extract.brief(page)
        if "people" in truth:  # a results page: several people, each scored on their own listing
            b = score_people(before_people(raw_text, truth["people"]), truth["people"])
            a = score_people(after_people(page), truth["people"])
        else:
            b = score(before_rules(data, path.name, folded), truth)
            a = score([(f["kind"], f["value"]) for f in page["facts"]], truth)
        row = {"page": path.name, "type": page["type"], "type_ok": page["type"] == truth["type"], "raw_tokens": tokens(raw_text),
               "before_tokens": tokens(folded[:BEFORE_CHARS]) if use_model else tokens(folded),
               "after_tokens": tokens(brief), "seconds": round(secs, 3), "before": b, "after": a}
        if use_model:
            bm = score(await before_model(folded, truth), truth)
            t1 = time.monotonic()
            pm = await extract.read(data, url=truth.get("url", ""), name=path.name, cache=False)
            row.update(before_model=bm, after_model=score([(f["kind"], f["value"]) for f in pm["facts"]], truth),
                       model_seconds=round(time.monotonic() - t1, 1), model_sent_chars=(pm.get("model") or {}).get("sent_chars", 0),
                       model_asked=(pm.get("model") or {}).get("asked", []))
        if truth.get("place"):
            row["places"] = score_places(page, truth["place"])
        rows.append(row)
        print(json.dumps(row), flush=True)
    tot = lambda k, i: sum(r[k][i] for r in rows if k in r)
    print(f"\ntokens: {'Qwen tokenizer' if _tok_ok else 'chars/4 estimate'}")
    print(f"raw page tokens {sum(r['raw_tokens'] for r in rows):,}; what a model gets before {sum(r['before_tokens'] for r in rows):,};"
          f" after {sum(r['after_tokens'] for r in rows):,}")
    for k in ("before", "after", "before_model", "after_model"):
        if any(k in r for r in rows):
            print(f"{k:13} fields found {tot(k, 0)}/{tot(k, 1)} ({tot(k, 0) / tot(k, 1):.0%}), wrong values {tot(k, 2)}")
    pl = [r["places"] for r in rows if "places" in r]
    if pl:
        print(f"places        found {sum(p[0] for p in pl)}/{sum(p[1] for p in pl)} ({sum(p[0] for p in pl) / sum(p[1] for p in pl):.0%}),"
              f" city found but under another role {sum(p[2] for p in pl)}")
    print(f"page type right {sum(r['type_ok'] for r in rows)}/{len(rows)}; readers' time per page "
          f"median {sorted(r['seconds'] for r in rows)[len(rows) // 2]:.3f} s, max {max(r['seconds'] for r in rows):.3f} s")


def photos():
    """Text in photos (fixtures/extract/photos/truth.json): read rate and role per expected text, and seconds a picture."""
    d = DIR / "photos"
    truth = json.loads((d / "truth.json").read_text())
    key = lambda t: re.sub(r"[^A-Z0-9]", "", t.upper())
    by_role, secs, partial = {}, [], {}
    for name, want in truth.items():
        t0 = time.monotonic()
        got = [f["value"] for f in extract.image_text((d / name).read_bytes(), fine="--fine" in sys.argv)]
        secs.append(time.monotonic() - t0)
        for w in want:
            hit = next((g for g in got if key(w["text"]) == key(g["text"]) or key(w["text"]) in key(g["text"])), None)
            part = None if hit else next((g for g in got if len(key(g["text"])) >= 5 and key(g["text"]) in key(w["text"])), None)
            if part:  # the visible part of a covered plate: what's there, not a miss
                partial[w["role"]] = partial.get(w["role"], 0) + 1
            r = by_role.setdefault(w["role"], [0, 0, 0, 0])  # read, role right, asked, plate state right
            r[2] += 1
            r[0] += bool(hit)
            r[1] += bool(hit and hit["role"] == w["role"])
            r[3] += bool(hit and w.get("state") and hit.get("state") == w["state"])
            print(json.dumps({"photo": name, "want": w["text"], "read": hit and hit["text"], "role": hit and hit["role"],
                              "state": hit and hit.get("state")}))
    for role, (read, right, asked, st) in sorted(by_role.items()):
        print(f"{role:14} read {read}/{asked}, role right {right}/{asked}" + (f", state right {st}/{asked}" if role == "plate" else "")
              + (f", partly read {partial[role]}" if partial.get(role) else ""))
    print(f"seconds a picture (first includes loading OCR): {', '.join(f'{x:.2f}' for x in secs)}")


RECHECK = [  # (page, url, what changes between two looks, the kinds a recheck must report); an empty set: dressing only
    ("instagram.html", "https://www.instagram.com/dorian.lifts/",
     [("1,204 Followers", "1,310 Followers"), ("Tulsa 📍 Movers", "Boise 📍 Movers")], {"followers", "bio"}),
    ("people_search.html", "https://peoplefinder.example/dv",
     [("<li>4410 E Example St, Tulsa, OK 74135</li>", "<li>88 New Example Rd, Boise, ID 83702</li>"),
      ("<li>Roland Vell, Age 64</li>", "")], {"address", "relative"}),
    ("linkedin.html", "https://www.linkedin.com/in/dorianvell",
     [('"addressLocality":"Tulsa, Oklahoma"', '"addressLocality":"Boise, Idaho"'),
      ("<li>Crew Lead - Example Moving Co. - 2019 - Present</li>", "<li>Dispatcher - Boise Example Freight - 2026 - Present</li>"
                                                                   "<li>Crew Lead - Example Moving Co. - 2019 - 2026</li>")],
     {"home", "employer"}),
    ("heldout2/fps_detail.html", "https://fastpeople.example/dv", [("<div><a href='/918-555-0199'>(918) 555-0199</a> Landline</div>",
                                                                    "<div><a href='/918-555-0199'>(918) 555-0199</a> Landline</div>"
                                                                    "<div><a href='/208-555-0110'>(208) 555-0110</a> Wireless</div>")], {"phone"}),
    ("obituary.html", "https://obits.example/h", [("Story number", "Popular story"), ("flag_", "exp_")], set()),
    ("news.html", "https://tribune.example/a", [("you may have missed", "trending now"), ("Obituaries in City", "Deaths in City")], set()),
    ("people_search.html", "https://peoplefinder.example/dv", [("is not a consumer reporting agency", "is not a CRA"), ("Accept all", "OK")], set()),
    ("instagram.html", "https://www.instagram.com/dorian.lifts/", [('"v": "xxxx', '"v": "yyyy'), ("gap:", "column-gap:")], set()),
]


def recheck():
    """Two looks at a page: the changes a recheck must report found, and changes reported where only dressing moved."""
    found = asked = false = 0
    for name, url, edits, want in RECHECK:
        html = (DIR / name).read_text()
        later = html
        for a, b in edits:
            assert a in later, (name, a)
            later = later.replace(a, b)
        d = extract.diff(extract.parse(html, url=url), extract.parse(later, url=url))
        kinds = {c["kind"] for c in d["changed"]} | {f["kind"] for f in d["added"] + d["removed"]}
        kinds = {k for k in kinds if k in extract.WATCH}
        lines = extract.changes_text(d, "2026-12-05")
        found, asked = found + len(want & kinds), asked + len(want)
        false += 0 if want else len(lines)
        print(json.dumps({"page": name, "want": sorted(want), "reported": sorted(kinds), "lines": len(lines)}))
    print(f"recheck: changes found {found}/{asked}; lines reported where only the page's dressing changed: {false}")


def family():
    """Obituaries and people-search pages as family facts, on made-up pages (fixtures/extract/family): each relative's
    name, relation, spouse in parentheses, town and whether they died before; the deceased's town as a hometown; the
    funeral home and the service date; a people-search page's relatives, associates and addresses with their years."""
    d = DIR / "family"
    obits, people = json.loads((d / "obits.json").read_text()), json.loads((d / "people.json").read_text())
    low = lambda x: (x or "").lower() or None
    for split in ("dev", "heldout"):
        got = n = 0
        for o in obits[split]:
            html = f"<html><head><title>Obituary</title></head><body><article><p>{o['text'].replace(chr(10), '</p><p>')}</p></article></body></html>"
            fs = extract.parse(html.encode(), url="https://obits.example/x", name="o.html")["facts"]
            rel = [f["value"] for f in fs if f["kind"] == "relative" and isinstance(f["value"], dict)]
            for name, relation, spouse, city, dead in o["truth"]["relatives"]:
                n += 1
                got += any(low(r.get("name")) == low(name) and low(r.get("relation")) == low(relation) and low(r.get("spouse")) == low(spouse)
                           and low(r.get("city")) == low(city) and bool(r.get("deceased")) == dead for r in rel)
            t = o["truth"]
            n += 3
            got += any(f["kind"] == "place" and f["value"].get("city") == t["home"] and f["value"].get("when") == "hometown" for f in fs)
            got += any(f["kind"] == "funeral_home" and f["value"].get("name") == t["funeral"] for f in fs)
            got += any(f["kind"] == "funeral_home" and f["value"].get("date") == t["service"] for f in fs)
        pg = pn = 0
        for p in people[split]:
            fs = extract.parse(p["html"].encode(), url="https://people.example/x", name="p.html")["facts"]
            names = lambda k: {low(f["value"].get("name")) for f in fs if f["kind"] == k and isinstance(f["value"], dict)}
            for k, want in (("relative", p["truth"]["relatives"]), ("associate", p["truth"]["associates"])):
                pn += len(want)
                pg += sum(low(w) in names(k) for w in want)
            addr = [f["value"] for f in fs if f["kind"] == "address" and isinstance(f["value"], dict)]
            for city, a, b in p["truth"]["addresses"]:
                pn += 1
                pg += any(low(x.get("city")) == low(city) and str(x.get("from") or "")[:4] == a and (str(x.get("to") or "")[:4] or None) == b for x in addr)
        print(f"{split:8} obituaries {got}/{n}   people-search {pg}/{pn}")


def life():
    """Vehicles and routines from an account's posts (captions, slide text, check-ins, plates read in its photos), on
    made-up accounts (fixtures/extract/profile/captions.json). Truth fields that are null aren't checked; "extra" counts
    vehicle facts naming a make or model the truth doesn't have."""
    cases = json.loads((DIR / "profile" / "captions.json").read_text())
    eq = lambda a, b: str(a or "").lower() == str(b or "").lower()
    for split in ("dev", "heldout"):
        sc = {"before": [0, 0, 0], "after": [0, 0, 0]}
        for c in cases[split]:
            t = c["truth"]
            before = [f for p in c["posts"] for f in extract.parse(f"<html><body><p>{p['text']}</p></body></html>".encode(),
                                                                   url=p["url"], name="p.html")["facts"] if f["kind"] == "vehicle"]
            after = extract.vehicles(c["posts"]) if hasattr(extract, "vehicles") else []
            rout = extract.routines(c["posts"]) if hasattr(extract, "routines") else []
            for k, vs, rs in (("before", before, []), ("after", after, rout)):
                vv = [f["value"] for f in vs if isinstance(f["value"], dict)]
                for typ, make, model, year, colour, event, date in t["vehicles"]:
                    sc[k][1] += 1
                    sc[k][0] += any(all(x is None or eq(v.get(key), x) for key, x in (("type", typ), ("make", make), ("model", model),
                                    ("year", year), ("colour", colour), ("event", event))) and eq(v.get("date"), date) for v in vv)
                for plate, state in t["plates"]:
                    sc[k][1] += 1
                    sc[k][0] += any(eq(v.get("plate"), plate) and eq(v.get("state"), state) for v in vv)
                known = {(str(m).lower(), str(mo).lower()) for _, m, mo, *_ in t["vehicles"]}
                sc[k][2] += sum(1 for v in vv if v.get("make") and (str(v.get("make")).lower(), str(v.get("model")).lower()) not in known
                                and (str(v.get("make")).lower(), "none") not in known)
                for what, day, time_, place in t["routines"]:
                    sc[k][1] += 1
                    sc[k][0] += any((what.lower() in str(r.get("what")).lower() or str(r.get("what")).lower() in what.lower())
                                    and (day is None or day in (r.get("days") or [])) and (time_ is None or eq(r.get("time"), time_))
                                    and (place is None or eq(r.get("place"), place)) for r in (f["value"] for f in rs))
        for k, (g, n, x) in sc.items():
            print(f"{split:8} {k:6} {g}/{n} found, {x} extra vehicles")


def _cv_pdf(text: str, path: Path):
    """A made-up CV as a real PDF (a text layer, one line per line), so the PDF reader is what's scored."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=letter)
    y = 740
    for ln in text.split("\n"):
        c.setFont("Helvetica-Bold" if ln.isupper() or y == 740 else "Helvetica", 11)
        c.drawString(60, y, ln)
        y -= 16
    c.save()


def contact():
    """Contact facts with provenance on made-up pages, and résumés as PDFs (fixtures/extract/contact): emails (plain and
    disguised), phones with their region, accounts per platform, personal domains, each `mine` (the page's own owner
    states it) or not; a CV's name, email, phone, employers and schools with their years. "found" counts the value;
    "mine right" also needs the mine flag; "false mine" counts contacts called mine that aren't the owner's."""
    d = DIR / "contact"
    pages, cvs = json.loads((d / "pages.json").read_text()), json.loads((d / "cvs.json").read_text())
    low = lambda x: str(x or "").lower()
    for split in ("dev", "heldout"):
        found = right = n = false_mine = 0
        for pg in pages[split]:
            fs = extract.parse(pg["html"].encode(), url=pg["url"], name="p.html")["facts"]
            val = lambda f: f"{f['value']['platform']}:{f['value']['handle']}" if f["kind"] == "account" else f["value"]
            have = {(f["kind"], low(val(f))): f for f in fs if f["kind"] in ("email", "phone", "account", "domain")}
            want = set()
            for kind, items in (("email", pg["truth"]["emails"]), ("phone", pg["truth"]["phones"]), ("account", pg["truth"]["accounts"]),
                                ("domain", pg["truth"]["domains"])):
                for it in items:
                    n += 1
                    f = have.get((kind, low(it[0])))
                    want.add((kind, low(it[0]))) if it[1] else None
                    found += bool(f)
                    right += bool(f) and f.get("mine") is it[1] and (kind != "phone" or f.get("region") == it[2])
            false_mine += sum(1 for k, f in have.items() if f.get("mine") is True and k not in want)
        cf = cn = 0
        for i, cv in enumerate(cvs[split]):
            pdf = d / f"cv_{split}_{i + 1}.pdf"
            if not pdf.exists():
                _cv_pdf(cv["text"], pdf)
            fs = extract.parse(pdf.read_bytes(), name=pdf.name)["facts"]
            t = cv["truth"]
            checks = [any(f["kind"] == "name" and f["value"] == t["name"] for f in fs),
                      any(f["kind"] == "email" and low(f["value"]) == low(t["email"]) and f.get("mine") for f in fs),
                      any(f["kind"] == "phone" and f["value"] == t["phone"] and f.get("mine") for f in fs)]
            for org, a, b in t["employers"]:
                checks.append(any(f["kind"] == "employer" and f["value"] == org and f.get("from") == a and f.get("to") == b for f in fs))
            for nm, a, b in t["schools"]:
                checks.append(any(f["kind"] == "school" and isinstance(f["value"], dict) and f["value"].get("name") == nm
                                  and f["value"].get("from") == a and f["value"].get("to") == b for f in fs))
            cf, cn = cf + sum(checks), cn + len(checks)
        print(f"{split:8} pages: found {found}/{n}, mine right {right}/{n}, false mine {false_mine}   CVs (PDF): {cf}/{cn}")


def kin():
    """Family in comment threads written the way people write (fixtures/extract/comments/kin.json): precision and recall
    of (commenter, what they are to the subject), the slang and "possible" flags, and a big account's fans kept out."""
    K = json.loads((DIR / "comments" / "kin.json").read_text())
    tp = fp = fn = flags = 0
    for key in [k for k in ("normal", "big", "heldout") if k in K and (k == "heldout") == ("--heldout" in sys.argv)]:
        t = K[key]
        fs = extract.comments(t["thread"], t["post"], K["subject"], **({"size": t["size"]} if "size" in t else {}))
        got = {}
        for f in fs:
            if f["kind"] == "relative":
                got[(f["value"].get("handle"), f["value"]["relation"])] = f["value"]
        want = {(h, r): (sl, po) for h, r, sl, po in t["truth"]}
        tp += len(set(got) & set(want))
        fp += len(set(got) - set(want))
        fn += len(set(want) - set(got))
        flags += sum(bool(got[k].get("slang")) == want[k][0] and bool(got[k].get("possible")) == want[k][1] for k in set(got) & set(want))
        for k in sorted(set(got) - set(want)):
            print("  extra", key, k)
        for k in sorted(set(want) - set(got)):
            print("  missed", key, k)
    print(f"kin: precision {tp}/{tp + fp}, recall {tp}/{tp + fn}, slang and possible flags right {flags}/{tp}")


REL = {"mom": "mother", "mama": "mother", "mum": "mother", "dad": "father", "papa": "father", "twins": "child", "twin": "child",
       "son": "child", "daughter": "child", "kid": "child", "kids": "child", "children": "child", "little brother": "brother",
       "younger brother": "brother", "older sister": "sister", "big sister": "sister", "parents": "parent"}


def _story_match(t: list, f: dict) -> bool:
    k, v = f["kind"], f["value"]
    low = lambda x: re.sub(r"[^a-z0-9 ]", "", str(x or "").lower().replace("’", "'").replace("'", ""))
    if t[0] != k:
        return False
    if k == "place":
        return low(v.get("city")) == low(t[1]) and (v.get("when") == t[2] or t[2] == "past" and v.get("when") == "unknown")
    if k == "school":
        return low(t[1]) in low(v.get("name")) or low(v.get("name")) in low(t[1])
    if k == "degree":
        return low(t[1]) in low(" ".join(str(x) for x in v.values()))
    if k == "employer":
        return (low(t[1]) in low(v) or low(v) in low(t[1])) and bool(f.get("current")) == t[2]
    if k == "job_title":
        return low(t[1]) in low(v)
    if k == "relative":
        r = low(v.get("relation"))
        return REL.get(r, r) == t[1] and (t[2] is None or low(t[2]) == low(v.get("name")))
    if k == "age":
        return v == t[1]
    if k == "birthday":
        return (v.get("month"), v.get("day")) == (t[1], t[2])
    if k == "vehicle":
        return low(t[1]) in low(v.get("model")) or low(t[1]) in low(f.get("quote"))
    if k == "pet":
        return low(v.get("name")) == low(t[1]) and (low(t[2]) in low(v.get("species")) or t[2] == "dog" and "retriever" in low(v.get("species")))
    if k == "milestone":
        return low(t[1]) in low(v.get("what")) or low(t[1]) in low(f.get("quote"))
    return False


def story():
    """A creator's life story from their own videos, read by the model (fixtures/extract/story/creators.json): every fact
    about themself found (recall), every fact given that is one of them (precision), and the time against creator mode's
    150 s. Needs HUNT_CHAT_HOST (the PC's model server)."""
    C = json.loads((DIR / "story" / "creators.json").read_text())
    hit = total = right = given = 0
    secs = calls = 0
    for c in C["creators"]:
        fs, st = asyncio.run(extract.life_story(c["posts"], cache=False))
        secs, calls = secs + st["seconds"], calls + st["calls"]
        given += len(fs)
        used = set()
        for f in fs:
            m = next((i for i, t in enumerate(c["truth"]) if _story_match(t, f)), None)
            if m is None:
                print(f"  not in truth ({c['handle']}): {f['kind']} {f['value']} «{(f.get('quote') or '')[:70]}»")
            else:
                right += 1
                used.add(m)
        for i, t in enumerate(c["truth"]):
            if i not in used:
                print(f"  missed ({c['handle']}): {t}")
        hit, total = hit + len(used), total + len(c["truth"])
        print(f"{c['handle']}: {st}")
    print(f"story: recall {hit}/{total}, precision {right}/{given}, model {secs:.0f} s over {calls} calls")


def wall():
    """the investigator's usual claimants (fixtures/extract/story/wall.json): small accounts' Facebook text posts and Instagram
    captions, and posts family and friends wrote on their page. Recall and precision as story(), plus: every truth item
    in `by` must come from someone else's post (written_by), and nothing from someone else's post may say the writer's
    own life. Needs HUNT_CHAT_HOST."""
    W = json.loads((DIR / "story" / "wall.json").read_text())
    hit = total = right = given = by_ok = by_total = 0
    secs = calls = 0
    for c in W["people"]:
        fs, st = asyncio.run(extract.life_story(c["posts"], cache=False, subject=c["subject"]))
        secs, calls = secs + st["seconds"], calls + st["calls"]
        given += len(fs)
        used = {}
        for f in fs:
            m = next((i for i, t in enumerate(c["truth"]) if _story_match(t, f)), None)
            if m is None:
                print(f"  not in truth ({c['handle']}): {f['kind']} {f['value']} by {f.get('written_by') or 'them'} «{(f.get('quote') or '')[:70]}»")
            else:
                right += 1
                used.setdefault(m, []).append(f)
        for i, t in enumerate(c["truth"]):
            if i not in used:
                print(f"  missed ({c['handle']}): {t}")
        for t in c.get("by") or []:
            i = c["truth"].index(t)
            by_total += 1
            if any(f.get("written_by") for f in used.get(i, [])):
                by_ok += 1
            else:
                print(f"  not from someone else's post ({c['handle']}): {t}")
        hit, total = hit + len(used), total + len(c["truth"])
        print(f"{c['handle']}: {st}")
    print(f"wall: recall {hit}/{total}, precision {right}/{given}, others' posts read as theirs {by_ok}/{by_total}, "
          f"model {secs:.0f} s over {calls} calls")


ONLY = [a for a in sys.argv[1:] if not a.startswith("--")]  # page names to run (the model takes minutes a page on a shared PC)

if __name__ == "__main__":
    wall() if "--wall" in sys.argv else story() if "--story" in sys.argv else kin() if "--kin" in sys.argv else contact() if "--contact" in sys.argv else life() if "--life" in sys.argv else family() if "--family" in sys.argv else photos() if "--photos" in sys.argv else recheck() if "--recheck" in sys.argv else asyncio.run(main("--model" in sys.argv))
