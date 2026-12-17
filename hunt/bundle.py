"""The evidence bundle: every evidence file in a case under a readable name, with a hash manifest.

    <case>-evidence-<UTC time>.zip
      exhibits/       each evidence file, e.g. 2024-03-28_tiktok_kestrel_vane88_3fa9c2d1.mp4
      manifest.csv    what each exhibit is, how it was collected, where it came from, when, its original
                      name, the capture record (viewed as, audience, tool versions), whether it is evidence
                      or a lead from the automatic scan, and the SHA-256 it was saved under
      SHA256SUMS      the same hashes in the standard format: `shasum -a 256 -c SHA256SUMS`
      audit-log.csv   the case log (searches, decisions, imports, exports), oldest first
      notes.csv       the investigator's notes, corrections included (the report cites them as N-<id>)
      README.txt      the case, its purpose, how to check the bundle, and how the evidence was collected
                      (for a certification under FRE 902(13) and (14); automation-legal.md, Appendix A)

Files are re-hashed as they are written. One that no longer matches the hash it was saved under is
still included, flagged in the manifest and README, and fails the shasum check: that is the point.
The bundle's own SHA-256 goes in the audit log, so a hand-over can be tied to this case.
"""

import csv
import hashlib
import io
import json
import os
import re
import textwrap
import zipfile
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

from . import inbox, notes
from .case import EVIDENCE_NAME, _sha256

COLUMNS = ("exhibit", "sha256", "bytes", "hash_ok", "role", "collected", "what", "source", "url", "account", "posted_at",
           "saved_at", "viewed_as", "audience", "tool_version", "original_name", "copy_sha256", "note")
READ, CAPTURED, ADDED = "read from a public page", "captured while the investigator viewed it", "added by the investigator"  # the ways in
FRAME = "a still taken from a video in this case"  # not a way in: a lead derived from a file already there
RECORD = ("viewed_as", "audience", "tool_version")  # the capture record (legal.md K5), as Hunt Capture sends it
WITHHELD = "(withheld: kept in the case)"
UNNAMED = {"not known", "logged in (account not named in Hunt)"}  # viewed_as values that don't say which account
README = """Evidence bundle for case "{label}" ({slug})
Purpose on record: {purpose}
Made {made} UTC from {count} evidence files.

  exhibits/       every evidence file, under a readable name
  manifest.csv    what each exhibit is, where it came from, and the SHA-256 it was saved under
  SHA256SUMS      the same hashes, in the standard format
  audit-log.csv   the case log: every search, decision, import and export, with UTC times
  notes.csv       the investigator's notes; a correction replaces a note but never removes it

To check that every exhibit is unchanged, in this folder:
  macOS:    shasum -a 256 -c SHA256SUMS
  Linux:    sha256sum -c SHA256SUMS
  Windows:  Get-FileHash -Algorithm SHA256 exhibits\\<file>   (compare with manifest.csv)
"""
# "How the evidence was collected" (automation-legal.md Appendix A), built from what this case really holds, so
# every sentence stays true (compliance-audit.md Q5). Plain text: no {} fields.
WAYS = {
    READ: ("Read from a public web page or public API, without signing in to anything. The software sent the request "
           "itself and kept what the server returned. {ua} For some pages it also took a screenshot in a browser that "
           "was not signed in."),
    CAPTURED: ("Captured while the investigator viewed a platform herself in the software's browser, {signed}. A browser "
               "extension copied what her browser had already received: a screenshot of the visible page, "
               "the page as loaded (an MHTML archive), or, when she pressed Record, the tab's picture and sound as she "
               "played a video. {steps} A capture shows what that account was shown at that moment."),
    ADDED: ("Added by the investigator from her own files. The audit log records the original file name and any "
            "address the file carried."),
}
NO_STEPS = "It made no request to the platform and did not load, scroll, click, expand or open anything."
GUIDED = ("In guided mode, each press of Next scrolled one screen or opened the next listed item, which can make the "
          "platform load more; each such step is in audit-log.csv as \"guided step\". Beyond those steps it made no "
          "request to the platform, and loaded, clicked, expanded and opened nothing.")
# Only what the manifest really records may be claimed (automation-legal.md, Appendix A)
FULL_RECORD = ("For each captured file, manifest.csv records the page address, the capture time, the account it was "
               "viewed from, the audience the platform showed (for example Public or Friends), and the versions of "
               "Hunt and Hunt Capture. ")
PART_RECORD = ("For each captured file, manifest.csv records the page address and the capture time. The account it "
               "was viewed from, the audience the platform showed and the tool versions are filled in only where "
               "Hunt Capture recorded them: {missing} of {total} captured files lack them. ")


def describe(case) -> dict[str, dict]:
    """SHA-256 → what the case's records say about that evidence file. Later records refine earlier ones:
    an investigator's import says more than the page a file was first seen on."""
    out, tables = {}, {r["name"] for r in case.rows("select name from sqlite_master where type = 'table'")}

    def add(file, **info):
        if file and EVIDENCE_NAME.match(Path(file).name):
            out.setdefault(Path(file).name.split(".")[0], {}).update({k: v for k, v in info.items() if v})

    for r in case.rows("select evidence, site, url, fetched_at from findings where evidence is not null"):
        add(r["evidence"], what=f"{r['site']} page source, as fetched", source=r["site"], url=r["url"],
            saved_at=r["fetched_at"], parts=(r["site"], "page"), collected=READ)
    for r in case.rows("select c.evidence, c.kind, c.ts, f.site, f.url from captures c join findings f on f.id = c.finding_id"):
        add(r["evidence"], what=f"{r['site']} profile, {r['kind']}", source=r["site"], url=r["url"], saved_at=r["ts"],
            parts=(r["site"], r["kind"]), collected=READ)
    for r in case.rows("select evidence, url, ts from avatars"):
        add(r["evidence"], what="profile photo", url=r["url"], saved_at=r["ts"], parts=("profile-photo",), collected=READ)
    for r in case.rows("select evidence, name, ts from photos"):
        add(r["evidence"], what="photo added for geolocation", original_name=r["name"], saved_at=r["ts"],
            parts=("photo",), collected=ADDED)
    if {"posts", "media"} <= tables:
        extra = {r["post_id"]: json.loads(r["extra"]) for r in case.rows("select post_id, extra from post_extra")} \
            if "post_extra" in tables else {}
        for r in case.rows("select m.file, m.kind, p.id, p.source, p.url, p.account_url, p.posted_at, p.origin, "
                           "p.fetched_at from media m join posts p on p.id = m.post_id"):
            handle = inbox.from_url(r["account_url"])["handle"] if r["account_url"] else None
            # a post from the retired paid path (origin 'vendor', old test cases only) claims no way in rather than a wrong one
            x, how = extra.get(r["id"], {}), {"fetched": READ, "captured": CAPTURED, "vendor": ""}.get(r["origin"], ADDED)
            add(r["file"], what=f"{r['kind']} {'from a ' + r['source'] + ' post' if r['origin'] != 'added' else 'added'}",
                source=r["source"], url=r["url"], account=r["account_url"], posted_at=r["posted_at"],
                saved_at=x.get("viewed_at") or r["fetched_at"], parts=(r["source"], handle, r["kind"]), collected=how,
                **_record(x))
    if {"posts", "media", "hits"} <= tables and "file" in {c[1] for c in case.db.execute("pragma table_info(hits)")}:  # a stub hits table holds no stills
        for r in case.rows("select h.file, h.t0, h.t1, p.source, p.url, p.account_url, p.posted_at from hits h "
                           "join media m on m.id = h.media_id join posts p on p.id = h.post_id where m.kind = 'video'"):
            at = f", {r['t0']:.0f}–{r['t1']:.0f} s" if r["t0"] is not None and r["t1"] is not None else ""
            add(r["file"], what=f"still from a video{at}, marked for review: a lead, not evidence; the video "
                                "is the evidence", source=r["source"], url=r["url"], account=r["account_url"], posted_at=r["posted_at"],
                parts=(r["source"], "frame"), role="lead", collected=FRAME)
    for action, detail, ts in case.db.execute("select action, detail, ts from audit where action in ('capture view', "
                                              "'capture page', 'capture recording') order by rowid"):
        d = json.loads(detail)
        kind = {"capture view": "screenshot", "capture page": "page archive", "capture recording": "recording"}[action]
        add(d.get("file"), what=f"{d.get('platform') or 'page'} {kind}, captured while the investigator viewed it", url=d.get("url"),
            source=d.get("platform"), saved_at=d.get("viewed_at") or ts, collected=CAPTURED, **_record(d))
    for action, detail, ts in case.db.execute("select action, detail, ts from audit where action in "
                                              "('file added', 'inbox import') order by rowid"):
        d = json.loads(detail)
        if action == "file added":  # posts.add_files: the original name (and the HEIC kept beside its JPEG)
            # app uploads arrive renamed 0.jpg, 1.mp4… (app.add_media): not a name the investigator gave
            name = None if re.fullmatch(r"\d+\.\w+", d["name"]) else d["name"]
            out.setdefault(d["sha256"], {}).update({k: v for k, v in {"original_name": name, "saved_at": ts,
                                                                        "collected": ADDED}.items() if v})
        elif d.get("result") == "added":
            out.setdefault(d["sha256"], {}).update({k: v for k, v in {
                "exhibit": d["exhibit"], "original_name": d["name"], "source": d["platform"], "url": d["url"],
                "posted_at": d["posted_at"], "saved_at": ts, "collected": ADDED,
                "what": "file the investigator saved"}.items() if v})
    return out


def make(case, out_dir: Path) -> dict:
    """Write the bundle into `out_dir`. {path, sha256, exhibits, changed: [exhibit]}."""
    from . import report
    info, made = describe(case), datetime.now(UTC)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{case.name}-evidence-{made:%Y%m%d-%H%M%S}Z.zip"
    files = sorted(f for f in (case.dir / "evidence").iterdir() if EVIDENCE_NAME.match(f.name))
    rows, used = [], set()
    part = path.with_suffix(".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as z:  # media are compressed already
        for f in files:
            sha, ext = f.name.split(".")
            d = info.get(sha, {})
            ext = _image_ext(f) if ext == "img" else ext
            name = d.get("exhibit") or _exhibit(sha, ext, (d.get("posted_at") or "")[:10] or report.local_day(d.get("saved_at")),
                                                *d.get("parts", ()))
            name = name if name not in used else f"{sha}.{ext}"
            used.add(name)
            h = hashlib.sha256()
            entry = zipfile.ZipInfo.from_file(f, f"exhibits/{name}")  # dated when it was saved into the case
            with open(f, "rb") as src, z.open(entry, "w", force_zip64=True) as dst:
                while chunk := src.read(1 << 20):
                    h.update(chunk)
                    dst.write(chunk)
            rows.append({**{k: d.get(k, "") for k in COLUMNS}, "exhibit": name, "sha256": sha, "bytes": f.stat().st_size,
                         "hash_ok": "yes" if h.hexdigest() == sha else "NO: changed since saved",
                         "role": d.get("role", "evidence")})
        changed = [r["exhibit"] for r in rows if r["hash_ok"] != "yes"]
        details = case.details()
        readme = README.format(label=details["label"], slug=case.name, purpose=details["purpose"],
                               version=version("hunt-osint"), made=f"{made:%Y-%m-%d %H:%M:%S}", count=len(rows))
        readme += _collected(case, rows)
        if changed:
            readme += f"\nWARNING: {len(changed)} files no longer match the hash they were saved under:\n  " + \
                      "\n  ".join(changed) + "\n"
        text = {"manifest.csv": _csv(COLUMNS, rows), "README.txt": readme,
                "SHA256SUMS": "".join(f"{r['sha256']}  exhibits/{r['exhibit']}\n" for r in rows),
                "audit-log.csv": _csv(("id", "ts", "action", "detail"), _shareable_log(case)),
                "notes.csv": _csv(("cite", "ts", "about", "ref", "text", "replaces", "replaced_by"),
                                  [{**n, "replaces": n["replaces"] and f"N-{n['replaces']}",
                                    "replaced_by": n["replaced_by"] and f"N-{n['replaced_by']}"}
                                   for n in notes.list_notes(case)])}
        for name, body in text.items():
            z.writestr(name, body, zipfile.ZIP_DEFLATED)
    os.replace(part, path)
    sha = _sha256(path)
    case.audit("evidence exported", {"file": path.name, "sha256": sha, "exhibits": len(rows), "changed": changed})
    return {"path": str(path), "sha256": sha, "exhibits": len(rows), "changed": changed}


def _shareable_log(case) -> list[dict]:
    """The audit log as handed over. Who the investigator marked in a photo ('Dan', 'my son') is withheld: a
    label can name a child or another third party, and a minor check can miss one (compliance-audit.md Q1). The
    label stays in the case; the row, its time and its media id stay in the log, so the chain is unbroken."""
    rows = case.rows("select rowid as id, ts, action, detail from audit order by rowid")
    for r in rows:
        if r["action"] == "person marked in photo":
            r["detail"] = json.dumps(json.loads(r["detail"]) | {"label": WITHHELD})
    return rows


def _record(d: dict) -> dict:
    """The capture record fields Hunt Capture sent, if any ."""
    tool = " · ".join(f"{name} {d[k]}" for name, k in (("Hunt", "hunt_version"), ("Hunt Capture", "capture_version"))
                      if d.get(k))
    return {"viewed_as": d.get("viewed_as"), "audience": d.get("audience"), "tool_version": tool}


def _collected(case, rows: list[dict]) -> str:
    """The README's account of how each file entered the case, true to this case: the ways actually used, signed
    in or out as the manifest shows, guided steps only if any were taken, leads reviewed or still to review."""
    used = [w for w in WAYS if w in {READ, CAPTURED, ADDED} or any(r["collected"] == w for r in rows)]
    captured = [r for r in rows if r["collected"] == CAPTURED]
    signed = ("signed in to her own account or signed out, as manifest.csv's \"viewed_as\" column shows"
              if any(r["viewed_as"] == "logged out" for r in captured) else "signed in to her own account")
    guided = bool(case.rows("select 1 from audit where action = 'guided step' limit 1"))
    ways = "\n".join(line for i, w in enumerate(used, 1) for line in _wrap(
        f"  {i}. " + WAYS[w].format(ua=_ua_sentence(), signed=signed, steps=GUIDED if guided else NO_STEPS), "     "))
    tables = {r["name"] for r in case.rows("select name from sqlite_master where type = 'table'")}
    unreviewed = "hits" in tables and case.rows("select 1 from hits where status = 'new' limit 1")
    leads = ("Matches the software found in the posts are leads for the investigator to review" if unreviewed else
             "Matches the software found in the posts are leads the investigator reviewed")
    frames = (" Stills the software saved from a video are marked \"lead\" in manifest.csv's \"role\" column; the video "
              "itself is the evidence." if any(r["collected"] == FRAME for r in rows) else "")
    count = ("two", "three", "four", "five")[len(used) - 2]
    return "\n".join([
        "", "How the evidence was collected", "",
        *_wrap(f"The evidence was collected with Hunt {version('hunt-osint')}, software that runs on the investigator's own computer. Each file in exhibits/ entered the case "
               f"in one of {count} ways, shown in manifest.csv's \"collected\" column:"), "", ways, "",
        *_wrap("When a file entered the case, the software computed its SHA-256 hash and stored the file under that hash. "
               "SHA256SUMS lists those hashes, and the commands above check every exhibit against them. A file that no "
               "longer matches is marked in manifest.csv and fails the check."), "",
        *_wrap(_record_sentence(rows) + "audit-log.csv lists every search, capture, import and export in order. Times "
               "are UTC, from the investigator's computer clock; they are not independently time-stamped."), "",
        *_wrap("This bundle shows what each page displayed when it was collected, and that the files are unchanged "
               "since. It does not by itself show who runs an account or wrote a post: the report sets out that "
               f"attribution separately. {leads}, not evidence on their own.{frames}"), "",
        *_wrap("A qualified person can certify this process under Federal Rules of Evidence 902(13) (a record generated "
               "by a process that produces an accurate result) and 902(14) (data copied from a file and identified by "
               "its hash)."), ""])


def _ua_sentence() -> str:
    """Which requests name Hunt in their User-Agent, from what the code sets (compliance-audit.md Q5, CA4)."""
    from . import capture  # here: it imports Playwright
    others = ["the email-registration checks send each check's own, often a browser's"]
    if "Hunt" not in (getattr(capture, "UA", None) or ""):
        others.append("the screenshots present a headless Chromium's")
    return "Its requests carry a User-Agent naming Hunt, except that " + "; and ".join(others) + "."


def _wrap(text: str, indent: str = "") -> list[str]:
    return textwrap.wrap(text, 100, subsequent_indent=indent, break_on_hyphens=False)


def _record_sentence(rows: list[dict]) -> str:
    captured = [r for r in rows if r["collected"] == CAPTURED]
    if not captured:
        return ""
    missing = sum(not all(r[k] for k in RECORD) or r["viewed_as"] in UNNAMED for r in captured)
    return FULL_RECORD if not missing else PART_RECORD.format(missing=missing, total=len(captured))


def _exhibit(sha: str, ext: str, *parts) -> str:
    words = [re.sub(r"[^\w.-]+", "-", str(p)).strip("-").lower() for p in parts if p]
    return "_".join([w for w in words if w] + [sha[:8]]) + "." + ext


def _image_ext(path: Path) -> str:
    """Profile photos are stored as .img; a recipient needs the real type to open them."""
    try:
        with Image.open(path) as im:
            return {"JPEG": "jpg", "PNG": "png", "GIF": "gif", "WEBP": "webp"}.get(im.format, "img")
    except OSError:
        return "img"


def _csv(columns, rows) -> str:
    """A CSV that's safe to open in a spreadsheet: a cell starting = + - @ is quoted with ', not run."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, columns, extrasaction="ignore")
    w.writeheader()
    w.writerows({k: "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
                 for k, v in r.items()} for r in rows)
    return buf.getvalue()


# --- the download: one zip with the report on top and every saved file ----------------------------------------

DOWNLOAD_README = """{title}: {label}
Exported {made} UTC.

  Report.pdf        the report
  Exhibits/         the report's exhibits, numbered as in the report (Exhibit 3 = 03_...)
  Media/            every file saved in the case, one folder per account (platform_handle)
  manifest.csv      what each file is, where it came from, when, and its SHA-256
  SHA256SUMS        the same hashes, in the standard format
  search-log.csv    every search: source, what was searched, when, result
  audit-log.csv     the case log: searches, decisions, captures and exports, UTC times
  notes.csv         the investigator's notes

To check every file is unchanged, in this folder:
  Windows:  certutil -hashfile "Media\\<folder>\\<file>" SHA256   (compare with manifest.csv)
  macOS:    shasum -a 256 -c SHA256SUMS
"""


VIDEO_EXT = {".mp4", ".mov", ".webm", ".m4v", ".mkv", ".avi"}


KEPT_NOTE = ("the original is kept unchanged in Hunt's case folder on the PC and can be exported by turning off "
             "\"Blur children's faces in reports\" in Settings")
CHILDREN_README = """
Children's faces: where a child's face was found, the picture here is a copy with the face pixelated (manifest.csv
lists the original's SHA-256 and the copy's, in "copy_sha256"); a video gets the faces pixelated in every frame, or is
left out when that couldn't be done. In both cases {kept}.
"""


def entry_time(f: Path) -> tuple:
    return datetime.fromtimestamp(f.stat().st_mtime).timetuple()[:6]


def _children(case, rep: dict | None) -> tuple[dict, dict]:
    """With "blur children's faces in reports" on: {evidence file name: child-face boxes ([] = blur it whole)} and the
    videos a child's face was found in, each with where the scan saw it ({name: [(seconds, boxes)]}). Off: nothing, and
    the zip carries the originals."""
    from . import report
    if not ((rep or {}).get("pixelate_children", report.settings()["pixelate_children"])):
        return {}, {}
    boxes, videos = {}, {}
    if case.rows("select 1 from sqlite_master where name = 'hit_extra'"):
        for h in case.rows("select h.file, h.blur, h.media_id, h.t0, x.extra from hits h left join hit_extra x on x.hit_id = h.id "
                           "where h.blur = 1 or json_array_length(json_extract(x.extra, '$.children')) > 0"):
            kids = (json.loads(h["extra"] or "{}")).get("children") or []
            if h["file"]:
                boxes[Path(h["file"]).name] = kids
            v = case.rows("select file from media where id = ? and kind = 'video'", h["media_id"]) if h["media_id"] else []
            if v and v[0]["file"]:
                videos.setdefault(Path(v[0]["file"]).name, []).append((h["t0"] or 0.0, kids))
    for x in (rep or {}).get("exhibits", []):
        if x.get("file") and x.get("blurred") and not x.get("hidden"):
            boxes[Path(x["file"]).name] = x.get("children") or []
    return boxes, videos


SAMPLE_EVERY = 0.5  # seconds between the frames looked at for children's faces; each box covers the frames around it


def blur_video(src: Path, seen: list | None = None, people=None) -> bytes | None:
    """The video with every child's face pixelated, frame by frame, the sound kept: frames every SAMPLE_EVERY s are
    looked at (face.people: a face at or above CHILD_BOX counts as a child's), plus where the scan saw one (`seen`:
    [(seconds, boxes)]), and each box is pixelated from a step before to a step after, so a moving face stays covered. None when ffmpeg or the face models aren't here:
    the video is then left out, never put in unblurred. Runs on the machine that makes the zip; the original is untouched."""
    import subprocess
    import tempfile
    from PIL import Image
    from . import report
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        people = people or __import__("hunt.face", fromlist=["people"]).people
        reader = imageio_ffmpeg.read_frames(str(src))
        meta = reader.__next__()
        (w, h), fps = meta["size"], float(meta.get("fps") or 25)
        step = max(1, round(fps * SAMPLE_EVERY))
        with tempfile.TemporaryDirectory() as tmp:
            stills = []
            for i, raw in enumerate(reader):  # pass 1: the frames to look at
                if i % step == 0:
                    f = Path(tmp) / f"{i}.jpg"
                    Image.frombytes("RGB", (w, h), raw).save(f, quality=90)
                    stills.append((i, f))
            found = people([], [f for _, f in stills], compare=False)
            boxes = {i: r["children"] for (i, _), r in zip(stills, found) if r.get("children")}
            for t, bs in seen or []:  # the scan's own frame: its boxes on the nearest sample
                k = round(float(t or 0) * fps / step) * step
                boxes[k] = boxes.get(k, []) + [b for b in bs or [] if b]
            boxes = {k: v for k, v in boxes.items() if v}
            if not boxes:
                return None  # a child was flagged but no face could be placed: left out, never shown unblurred
            silent = Path(tmp) / "v.mp4"
            writer = imageio_ffmpeg.write_frames(str(silent), (w, h), fps=fps, codec="libx264", quality=8,
                                                 macro_block_size=1, ffmpeg_log_level="error")
            writer.send(None)
            for i, raw in enumerate(imageio_ffmpeg.read_frames(str(src))):  # pass 2: pixelate around each sample
                if i == 0:
                    continue  # the meta
                n = i - 1
                near = [b for k in (n - n % step, n - n % step + step) if abs(k - n) <= step for b in boxes.get(k, [])]
                if near:
                    raw = report.pixelate(Image.frombytes("RGB", (w, h), raw), near).tobytes()
                writer.send(raw)
            writer.close()
            out = Path(tmp) / "out.mp4"
            subprocess.run([exe, "-v", "error", "-i", str(silent), "-i", str(src), "-map", "0:v", "-map", "1:a?", "-c", "copy",
                            "-shortest", "-y", str(out)], capture_output=True, timeout=600, check=True)
            return out.read_bytes()
    except Exception:  # noqa: BLE001  no ffmpeg or no face models here: left out with a note
        return None


def _pixelated(data: bytes, boxes: list, ext: str) -> bytes | None:
    """The picture with the children's faces pixelated (blurred whole with no boxes), in its own format so names stay."""
    from . import report
    got = report._hide_children(data, boxes or None, not boxes)
    if not got or ext.lower() not in ("png", "webp"):
        return got and got[0]
    out = io.BytesIO()
    Image.open(io.BytesIO(got[0])).save(out, ext.upper())
    return out.getvalue()


def exhibit_path(no: int, name: str) -> str:
    """Where Exhibit `no` sits in the download: Exhibits/03_<readable name>."""
    return f"Exhibits/{no:02d}_{name}"


def _folder(d: dict) -> str:
    """Media/<platform>_<handle>: the account a file came from, else its platform, else the case's own files."""
    handle = next((h for u in (d.get("account"), d.get("url")) if u and (h := inbox.from_url(u).get("handle"))), None)
    profile = d.get("account") or (d.get("url") if d.get("url") and not inbox.from_url(d["url"]).get("post_id") else None)
    if not handle and profile and urlsplit(profile).path.strip("/") and "." not in urlsplit(profile).path.rsplit("/", 1)[-1]:  # a site inbox doesn't know: the profile's last part
        handle = urlsplit(profile).path.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
    words = [re.sub(r"[^\w.-]+", "-", str(p)).strip("-").lower() for p in (d.get("source"), handle) if p]
    return "_".join(w for w in words if w) or "case-files"


def download(case, out_dir: Path, pdf: bytes | None, rep: dict | None, only_exhibits: bool = False) -> dict:
    """The one zip the investigator hands in: Report.pdf, Exhibits/, Media/<platform_handle>/ with every evidence file under its
    readable name, manifest.csv, SHA256SUMS, search-log.csv, audit-log.csv, notes.csv, README.txt. Written into
    `out_dir`. {path, sha256, files, exhibits, changed, seconds}."""
    from . import report
    t0, info, made = datetime.now(UTC), describe(case), datetime.now(UTC)
    out_dir.mkdir(parents=True, exist_ok=True)
    path, n = out_dir / f"{case.name}-{made:%Y%m%d-%H%M%S}Z.zip", 1
    while path.exists():  # two downloads in the same second keep both
        n += 1
        path = out_dir / f"{case.name}-{made:%Y%m%d-%H%M%S}Z-{n}.zip"
    part = path.with_suffix(".part")
    files = sorted(f for f in (case.dir / "evidence").iterdir() if EVIDENCE_NAME.match(f.name))
    exhibits = [x for x in (rep or {}).get("exhibits", []) if x.get("file") and x.get("zip_name")]
    rows, used = [], set()
    kids, kid_videos = _children(case, rep)
    if only_exhibits:  # an update: just the new posts' files
        wanted = {Path(x["file"]).name for x in (rep or {}).get("exhibits", []) if x.get("file")}
        files = [f for f in files if f.name in wanted]
    keep_videos = ((rep or {}).get("videos") or {}).get("preserve", True)  # her "Preserve videos" choice; photos always go in
    if not keep_videos:
        files = [f for f in files if f.suffix.lower() not in VIDEO_EXT]
    with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as z:  # media are compressed already
        if pdf:
            z.writestr("Report.pdf", pdf)
        shot = {Path(x["file"]).name: x for x in exhibits}  # an exhibit's screenshot: named and filed like its post
        for f in files:
            sha, ext = f.name.split(".")
            d = info.get(sha, {})
            if not d.get("exhibit") and not d.get("parts") and (x := shot.get(f.name)):
                d = {**d, "source": x.get("platform"), "account": x.get("account") or x.get("url"),
                     "exhibit": x["zip_name"].rsplit("/", 1)[-1].split("_", 1)[-1]}
            ext = _image_ext(f) if ext == "img" else ext
            name = d.get("exhibit") or _exhibit(sha, ext, (d.get("posted_at") or "")[:10] or report.local_day(d.get("saved_at")),
                                                *d.get("parts", ()))
            name = name if name not in used else f"{sha}.{ext}"  # the same rule as make() and report.exhibit_files
            used.add(name)
            where = f"Media/{_folder(d)}/{name}"
            h, more = hashlib.sha256(), {}
            if f.name in kid_videos or (f.name in kids and f.suffix.lower() in VIDEO_EXT):  # every frame looked at, faces pixelated
                h.update(f.read_bytes())
                copy = blur_video(f, kid_videos.get(f.name))
                if copy is None:
                    more = {"note": f"left out: a child's face was found in this video and it couldn't be blurred here; {KEPT_NOTE}",
                            "withheld": True}
                else:
                    z.writestr(zipfile.ZipInfo(where, entry_time(f)), copy)
                    more = {"copy_sha256": hashlib.sha256(copy).hexdigest(),
                            "note": f"a copy with children's faces pixelated in every frame; {KEPT_NOTE}"}
            elif f.name in kids:
                data = f.read_bytes()
                h.update(data)
                copy = _pixelated(data, kids[f.name], ext)
                if copy is None:  # a picture Pillow can't read: left out rather than shown unpixelated
                    more = {"note": f"left out: a child's face was found and this file couldn't be pixelated; {KEPT_NOTE}", "withheld": True}
                else:
                    z.writestr(zipfile.ZipInfo(where, entry_time(f)), copy)
                    more = {"copy_sha256": hashlib.sha256(copy).hexdigest(),
                            "note": f"a copy with children's faces pixelated; {KEPT_NOTE}"}
            else:
                entry = zipfile.ZipInfo.from_file(f, where)
                with open(f, "rb") as src, z.open(entry, "w", force_zip64=True) as dst:
                    while chunk := src.read(1 << 20):
                        h.update(chunk)
                        dst.write(chunk)
            rows.append({**{k: d.get(k, "") for k in COLUMNS}, "exhibit": where, "sha256": sha, "bytes": f.stat().st_size,
                         "hash_ok": "yes" if h.hexdigest() == sha else "NO: changed since saved",
                         "role": d.get("role", "evidence"), **more})
        for x in exhibits:
            src = case.dir / "evidence" / Path(x["file"]).name
            if src.is_file() and src.name in kids:  # the exhibit's own picture, pixelated like its Media copy
                if (copy := _pixelated(src.read_bytes(), kids[src.name], src.suffix.lstrip("."))) is not None:
                    z.writestr(zipfile.ZipInfo(x["zip_name"], entry_time(src)), copy)
            elif src.is_file():
                z.write(src, x["zip_name"])
        changed = [r["exhibit"] for r in rows if r["hash_ok"] != "yes"]
        details = case.details()
        readme = DOWNLOAD_README.format(title=((rep or {}).get("header") or {}).get("title") or "Case download",
                                        label=details["label"], version=version("hunt-osint"),
                                        made=f"{made:%Y-%m-%d %H:%M:%S}")
        if any(r.get("note") for r in rows):
            readme += CHILDREN_README.format(kept=KEPT_NOTE)
        if changed:
            readme += f"\nWARNING: {len(changed)} files no longer match the hash they were saved under:\n  " + "\n  ".join(changed) + "\n"
        runs = case.rows("select rowid as id, ts, source, seed_kind, seed, status, checked, found, note from runs order by rowid") \
            if case.rows("select 1 from sqlite_master where name = 'runs'") else []
        text = {"README.txt": readme, "manifest.csv": _csv(COLUMNS, rows),
                "SHA256SUMS": "".join(f"{r.get('copy_sha256') or r['sha256']}  {r['exhibit']}\n" for r in rows if not r.get("withheld")),
                "search-log.csv": _csv(("id", "ts", "source", "seed_kind", "seed", "status", "checked", "found", "note"), runs),
                "audit-log.csv": _csv(("id", "ts", "action", "detail"), _shareable_log(case)),
                "notes.csv": _csv(("cite", "ts", "about", "ref", "text", "replaces", "replaced_by"),
                                  [{**n, "replaces": n["replaces"] and f"N-{n['replaces']}",
                                    "replaced_by": n["replaced_by"] and f"N-{n['replaced_by']}"} for n in notes.list_notes(case)])}
        for name, body in text.items():
            z.writestr(name, body, zipfile.ZIP_DEFLATED)
    os.replace(part, path)
    sha = _sha256(path)
    case.audit("download made", {"file": path.name, "sha256": sha, "files": len(rows), "report": bool(pdf), "changed": changed})
    return {"path": str(path), "sha256": sha, "files": len(rows), "exhibits": len(exhibits), "changed": changed,
            "seconds": round((datetime.now(UTC) - t0).total_seconds(), 2)}
