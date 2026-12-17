"""What saved pictures and documents still say about themselves, read with ExifTool (exiftool.org, GPL-3.0, run as a
separate command, never linked): GPS position, camera make, model and serial number, software, dates, author.

Big platforms strip this; personal sites, Flickr, forums and documents often keep it. Two uses:
- a camera serial number seen in photos from two different accounts is a strong tie: a 'camera' clue on each account;
- GPS goes into the report as a describe-only fact ("The photo's embedded data records GPS coordinates ...").

Results are kept per file hash in the case (meta 'exif'), so each file is read once. Without exiftool installed nothing
happens and scan() says so. Run on its own: python -m hunt.exif selftest
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

TAGS = ("GPSLatitude", "GPSLongitude", "GPSAltitude", "SerialNumber", "InternalSerialNumber", "BodySerialNumber",
        "CameraSerialNumber", "LensSerialNumber", "Make", "Model", "LensModel", "Software", "DateTimeOriginal", "CreateDate",
        "ModifyDate", "Artist", "Author", "Creator", "Producer", "OwnerName", "CameraOwnerName")
SERIALS = ("SerialNumber", "BodySerialNumber", "CameraSerialNumber", "InternalSerialNumber")
READABLE = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff", ".webp", ".pdf", ".dng", ".cr2", ".nef", ".arw", ".img"}


def exe() -> str | None:
    """exiftool: HUNT_EXIFTOOL, else on PATH, else C:\\Hunt\\tools\\exiftool.exe (the host PC)."""
    for c in (os.environ.get("HUNT_EXIFTOOL"), shutil.which("exiftool"), r"C:\Hunt\tools\exiftool.exe"):
        if c and Path(c).is_file():
            return c
    return None


def read(paths: list[Path]) -> dict[str, dict]:
    """{path: {tag: value}} for the tags above that the file carries (numbers as numbers, GPS in signed degrees)."""
    tool = exe()
    if not tool or not paths:
        return {}
    out = {}
    for i in range(0, len(paths), 200):
        chunk = [str(p) for p in paths[i:i + 200]]
        done = subprocess.run([tool, "-json", "-n", "-q", "-q", *[f"-{t}" for t in TAGS], *chunk], capture_output=True,
                              text=True, timeout=300)
        for row in json.loads(done.stdout or "[]"):
            fields = {k: v for k, v in row.items() if k in TAGS and v not in ("", None, 0, "0")}
            out[row["SourceFile"]] = fields
    return out


def _files(case) -> dict[str, dict]:
    """sha → {path, post_url, account_url, posted_at, source} for each saved picture or document."""
    info = {}
    for r in case.rows("select m.sha256 as sha, m.file, p.url as post_url, p.account_url, p.posted_at, p.source "
                       "from media m left join posts p on p.id = m.post_id") if case.rows(
                           "select 1 from sqlite_master where name = 'media'") else []:
        path = case.dir / "evidence" / Path(r["file"] or "").name
        if r["sha"] and path.suffix.lower() in READABLE and path.is_file():
            info[r["sha"]] = {**dict(r), "path": path}
    for f in (case.dir / "evidence").glob("*") if (case.dir / "evidence").is_dir() else []:
        sha = f.name.split(".")[0]
        if len(sha) == 64 and sha not in info and f.suffix.lower() in READABLE:
            info[sha] = {"sha": sha, "path": f, "post_url": None, "account_url": None, "posted_at": None, "source": None}
    return info


def scan(case) -> dict:
    """Read every saved file not read before; tie accounts that share a camera serial; list GPS facts.
    {read, carrying, serial_ties: [{serial, accounts}], gps: [{sha, lat, lon, post_url, posted_at, source}], missing}"""
    from . import detective, match
    if not exe():
        return {"read": 0, "carrying": 0, "serial_ties": [], "gps": [], "missing": "exiftool is not installed"}
    seen = json.loads(case.meta("exif") or "{}")
    files = _files(case)
    new = [d for sha, d in files.items() if sha not in seen]
    got = read([d["path"] for d in new])
    for d in new:
        seen[d["sha"]] = got.get(str(d["path"]), {})
    case.db.execute("insert or replace into meta values ('exif', ?)", (json.dumps(seen),))
    by_serial = {}
    for sha, tags in seen.items():
        serial = next((str(tags[k]).strip() for k in SERIALS if tags.get(k)), None)
        d = files.get(sha) or {}
        if serial and d.get("account_url"):
            by_serial.setdefault(serial, {}).setdefault(match.norm_url(d["account_url"]), d)
    ties = []
    for serial, accounts in by_serial.items():
        if len(accounts) < 2:
            continue
        ties.append({"serial": serial, "accounts": [d["account_url"] for d in accounts.values()]})
        for d in accounts.values():
            others = [o["source"] or o["account_url"] for o in accounts.values() if o is not d]
            detective.add_clue(case, d["account_url"], {
                "type": "camera", "weight": match.bits(0.95, 0.0005), "url": d.get("post_url") or d["account_url"],
                "quote": f"A photo on this account and one on {', '.join(others)} carry the same camera serial number "
                         f"(ending {serial[-4:]})", **({"date": d["posted_at"][:10]} if d.get("posted_at") else {})})
    gps = [{"sha": sha, "lat": round(float(t["GPSLatitude"]), 5), "lon": round(float(t["GPSLongitude"]), 5),
            **{k: (files.get(sha) or {}).get(k) for k in ("post_url", "posted_at", "source")}}
           for sha, t in seen.items() if t.get("GPSLatitude") is not None and t.get("GPSLongitude") is not None]
    case.db.execute("insert or replace into meta values ('exif_gps', ?)", (json.dumps(gps),))  # the report's GPS facts
    case.audit("exif read", {"new": len(new), "ties": len(ties), "gps": len(gps)})
    return {"read": len(new), "carrying": sum(1 for t in seen.values() if t), "serial_ties": ties, "gps": gps, "missing": None}


def gps_sentence(g: dict, long_date) -> str:
    """Describe only: where the file says it was, never that the subject was there."""
    where = f"A photo posted on {g['source']}" if g.get("source") else "A saved file"
    when = f" on {long_date(g['posted_at'])}" if g.get("posted_at") else ""
    return f"{where}{when} carries embedded GPS coordinates {g['lat']}, {g['lon']} in its file data."


def selftest() -> None:
    """Two accounts' photos with the same camera serial tie both; GPS becomes one describe-only fact. exiftool is
    stood in for, so this runs anywhere."""
    import tempfile
    os.environ["HUNT_HOME"] = home = tempfile.mkdtemp()
    try:
        from . import posts as postsmod
        from .case import Case
        from .seed import Finding, Seed
        c = Case.create("EXIF selftest", "fictional")
        c.db.executescript(postsmod.SCHEMA)
        (c.dir / "evidence").mkdir(parents=True, exist_ok=True)
        rows = [("a" * 64, "https://flickr.example/photos/one", "https://flickr.example/p/1", "Flickr"),
                ("b" * 64, "https://blog.example/", "https://blog.example/post/2", "Blog")]
        for i, (sha, acct, post, src) in enumerate(rows, 1):
            (c.dir / "evidence" / f"{sha}.jpg").write_bytes(b"\xff\xd8 fake")
            c.db.execute("insert into posts values (?, ?, ?, ?, ?, ?, ?, ?)", (i, src, acct, post, "2026-03-03T12:00:00+00:00", "", "fetched", ""))
            c.db.execute("insert into media values (null, ?, 'image', ?, ?, null, null)", (i, f"evidence/{sha}.jpg", sha))
            c.add_finding(Finding("test", Seed("username", "x"), src, acct, {}))
        global read, exe
        real = read, exe
        exe = lambda: "/bin/true"  # noqa: E731
        read = lambda paths: {str(p): ({"SerialNumber": "SN00012345", "Make": "Canon"} | (  # noqa: E731
            {"GPSLatitude": 28.538336, "GPSLongitude": -81.379234} if "a" * 8 in str(p) else {})) for p in paths}
        try:
            r = scan(c)
        finally:
            read, exe = real
        assert r["read"] == 2 and r["serial_ties"] and len(r["serial_ties"][0]["accounts"]) == 2, r
        clues = [k for f in c.rows("select attrs from findings") for k in json.loads(f["attrs"]).get("clues", [])]
        assert len(clues) == 2 and all(k["type"] == "camera" and "ending 2345" in k["quote"] for k in clues), clues
        assert r["gps"] == [{"sha": "a" * 64, "lat": 28.53834, "lon": -81.37923, "post_url": "https://flickr.example/p/1",
                             "posted_at": "2026-03-03T12:00:00+00:00", "source": "Flickr"}], r["gps"]
        line = gps_sentence(r["gps"][0], lambda ts: "March 3, 2026")
        assert line == "A photo posted on Flickr on March 3, 2026 carries embedded GPS coordinates 28.53834, -81.37923 in its file data."
        print("ok")
    finally:
        import shutil as _sh
        _sh.rmtree(home, True)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["selftest"]:
        selftest()
