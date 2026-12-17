"""Other accounts using the same profile picture: a reverse image search of one chosen account's public profile photo on
Google Lens, Bing and TinEye (PicImageSearch, MIT) and Yandex (the strongest free same-face engine, lead's call 2026-12-05:
read here, logged out, through the exits budget). Each social profile it returns becomes a candidate with a 'photo'
clue: "same profile photo as <account>, found by <engine>". Yandex, Google Lens and Bing also show pictures that only
look alike (another person, the same face in another photo): their results get the clue only when the hit's own
picture is the same image as the profile photo (dHash, photo.same_image); a look-alike is kept as a possible account
with no tie. TinEye lists only copies of the image itself, so its hits keep the clue as they come. Every engine is
asked through the shared exits budget (sites google_lens, bing, tineye, yandex).

Only the picture's public web address is sent to the engines, never a file: no client-supplied picture and no case file
leaves the machine. Results are cached per picture (the SHA-256 of its bytes) in HUNT_HOME/photosearch/, so the same
photo is never searched twice, in any case. Without PicImageSearch installed nothing is sent and run() says so.

Run on its own: python -m hunt.photosearch selftest
"""

import asyncio
import hashlib
import html as htmlmod
import json
import os
import re
from pathlib import Path
from urllib.parse import urlencode

import httpx

ENGINES = ("Google Lens", "Bing", "TinEye", "Yandex")


def _cache_dir() -> Path:
    from .case import HOME
    d = Path(HOME) / "photosearch"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _links(obj, depth: int = 0, seen=None) -> list[dict]:
    """Every result item under a PicImageSearch response that carries a url (and maybe a title), however deep."""
    seen = seen if seen is not None else set()
    if depth > 4 or id(obj) in seen or obj is None or isinstance(obj, (str, bytes, int, float, bool)):
        return []
    seen.add(id(obj))
    out = []
    url = getattr(obj, "url", None) if not isinstance(obj, dict) else obj.get("url")
    if isinstance(url, str) and url.startswith("http"):
        get = (lambda k: obj.get(k)) if isinstance(obj, dict) else (lambda k: getattr(obj, k, None))
        title = get("title")
        image = next((v for k in ("thumbnail", "image_url") if isinstance(v := get(k), str) and v), "")
        out.append({"url": url, "title": title if isinstance(title, str) else None, "image": image})
    items = obj if isinstance(obj, (list, tuple)) else obj.values() if isinstance(obj, dict) else \
        [v for k, v in vars(obj).items() if not k.startswith("_") and k not in ("origin", "raw_json")] if hasattr(obj, "__dict__") else []
    for v in items:
        out += _links(v, depth + 1, seen)
    return out


YANDEX = "https://yandex.com/images/search"
YANDEX_MOST = 20  # results whose picture is compared (one small thumbnail read each)
CAPTCHA = re.compile(r"showcaptcha|SmartCaptcha|captcha-page", re.I)


def yandex_items(page: str) -> list[dict]:
    """The "sites" of a Yandex reverse image results page: [{url, title, domain, image}], image being the picture that
    page shows (its thumbnail on Yandex, else the original). Read from the page's data-state JSON (CbirSites)."""
    out = []
    for raw in re.findall(r'data-state="([^"]*)"', page):
        try:
            state = json.loads(htmlmod.unescape(raw))
        except ValueError:
            continue
        for s in (state.get("sites") or []) if isinstance(state, dict) else []:
            if isinstance(s, dict) and str(s.get("url") or "").startswith("http"):
                img = (s.get("thumb") or {}).get("url") or (s.get("originalImage") or {}).get("url") or ""
                out.append({"url": s["url"], "title": s.get("title"), "domain": s.get("domain"),
                            "image": ("https:" + img) if img.startswith("//") else img})
    return out


async def _get(url: str, site: str = "yandex") -> httpx.Response:
    """One logged-out read through the shared exits budget for `site`; a bot page or a 429 rests that exit."""
    from . import exits
    from .sources import _api

    async def go(e):
        async with httpx.AsyncClient(timeout=20, proxy=e.proxy, follow_redirects=True, headers={"User-Agent": _api.UA}) as c:
            r = await c.get(url)
        if r.status_code == 429 or CAPTCHA.search(str(r.url)) or (r.headers.get("content-type", "").startswith("text") and CAPTCHA.search(r.text[:5000])):
            raise exits.Blocked(f"{site}: bot check")
        return r
    return await exits.arun(site, go)


async def _yandex(url: str, data: bytes, get=None) -> list[dict]:
    """Yandex's pages showing the picture at `url` (sent by address only), each marked same: True when its own picture
    is the same image (dHash), False when it only looks alike or can't be read."""
    import io
    from PIL import Image
    from . import photo
    get = get or _get
    items = yandex_items((await get(f"{YANDEX}?{urlencode({'rpt': 'imageview', 'url': url, 'cbir_page': 'sites'})}")).text)
    return await mark_same(items, data, lambda u: get(u))


async def mark_same(items: list[dict], data: bytes, get) -> list[dict]:
    """Each hit marked same: True when its own picture (thumbnail address or inline data:) is the same image as the
    picture searched (dHash), False when it only looks alike or can't be read. Only the hits that are accounts (a
    platform's profile) are read, at most YANDEX_MOST: the rest never become candidates."""
    import base64
    import io
    from PIL import Image
    from . import extension, photo
    ours = photo.dhash(Image.open(io.BytesIO(data)))
    read = 0
    for it in items:
        it["same"] = False
        img = it.get("image") or ""
        if not img or not it.get("url") or not extension.platform(it["url"]) or read >= YANDEX_MOST:
            continue
        try:
            if img.startswith("data:image"):
                raw = base64.b64decode(img.split(",", 1)[1])
            else:
                read += 1
                raw = (await get(img)).content
            it["same"] = photo.same_image(ours, photo.dhash(Image.open(io.BytesIO(raw))))
        except Exception:  # noqa: BLE001  an unreadable thumbnail is no match
            pass
    return items


async def _engines(url: str, data: bytes = b"") -> dict[str, list[dict]]:
    """{engine: [{url, title, same?}]} for the picture at `url` (sent by address only)."""
    from . import exits
    out = {}
    try:
        from PicImageSearch import Bing, GoogleLens, Network, Tineye  # noqa: I001  installed separately (MIT)
    except ImportError:
        Bing = None  # Yandex is read here, without it
    for name, site, kind in ((("Google Lens", "google_lens", "GoogleLens"), ("Bing", "bing", "Bing"), ("TinEye", "tineye", "Tineye"))
                             if Bing else ()):
        async def go(e, kind=kind):
            async with Network(proxies=e.proxy) as client:
                return _links(await {"GoogleLens": GoogleLens, "Bing": Bing, "Tineye": Tineye}[kind](client=client).search(url=url))
        try:
            out[name] = await exits.arun(site, go)
            if name != "TinEye":  # TinEye lists copies of the image itself; the others look-alikes too
                out[name] = await mark_same(out[name], data, lambda u, site=site: _get(u, site))
        except Exception as e:  # one engine down never stops the others
            out[name] = [{"error": f"{type(e).__name__}"}]
    try:
        out["Yandex"] = await _yandex(url, data)
    except Exception as e:  # noqa: BLE001  blocked, paused or down: the others still count
        out["Yandex"] = [{"error": f"{type(e).__name__}"}]
    return out


async def search(url: str, fetch=None) -> dict:
    """The picture's results, from the cache when this picture (by its bytes' hash) was searched before.
    {sha256, cached, engines: {engine: [{url, title}]}}"""
    if fetch is None:
        async def fetch(u):
            async with httpx.AsyncClient(timeout=20, follow_redirects=True) as c:
                r = await c.get(u)
                r.raise_for_status()
                return r.content
    data = await fetch(url)
    sha = hashlib.sha256(data).hexdigest()
    path = _cache_dir() / f"{sha}.json"
    if path.is_file():
        return {**json.loads(path.read_text()), "cached": True}
    found = {"sha256": sha, "engines": await _engines(url, data)}
    path.write_text(json.dumps(found))
    return {**found, "cached": False}


async def run(case, account_url: str, emit=lambda e: None, fetch=None) -> dict:
    """Search one account's public profile photo; add each social profile found elsewhere as a candidate with a 'photo'
    clue. {photo, searched, cached, candidates: [url], skipped}"""
    from . import extension, match, search as searchmod
    from .seed import Finding, Seed
    key = match.norm_url(account_url)
    rows = [r for r in case.rows("select attrs, url from findings") if match.norm_url(r["url"] or "") == key]
    photo = next((u for r in rows if (u := searchmod.avatar_url(json.loads(r["attrs"] or "{}")))), None)
    if not photo:
        return {"photo": None, "searched": False, "cached": False, "candidates": [], "skipped": "no public profile photo saved for it"}
    emit({"type": "log", "message": "Searching the profile photo on Google Lens, Bing, TinEye and Yandex"})
    got = await search(photo, fetch)
    have = {match.norm_url(r["url"] or "") for r in case.rows("select url from findings")}
    added = []
    for engine, items in got["engines"].items():
        for it in items:
            u, site = it.get("url"), extension.platform(it.get("url"))
            if not u or not site or match.norm_url(u) == key:
                continue
            clue = {"type": "photo", "url": account_url, "quote": f"Same profile photo as {account_url}, found by {engine}"}
            if it.get("same") is False:  # a picture that only looks alike is a possible account, never a photo tie
                if match.norm_url(u) not in have:
                    case.add_finding(Finding("photo search", Seed("url", account_url), site, u, {"found_by": engine}))
                    have.add(match.norm_url(u))
                added.append(u)
                continue
            if match.norm_url(u) in have:
                from . import detective
                detective.add_clue(case, u, clue)
            else:
                case.add_finding(Finding("photo search", Seed("url", account_url), site, u, {"clues": [clue], "found_by": engine}))
                have.add(match.norm_url(u))
            added.append(u)
    for engine, items in got["engines"].items():  # describe only: what each engine showed
        if (y := [it for it in items if it.get("url") and "same" in it]):
            same = sum(bool(it["same"]) for it in y)
            emit({"type": "log", "message": f"{engine} lists {len(y)} page{'s' * (len(y) != 1)} showing a picture like it; {same} "
                                            f"show{'s' * (same == 1)} the same picture"})
    case.audit("photo search", {"account": account_url, "photo_sha256": got["sha256"], "cached": got["cached"],
                                "results": {k: len(v) for k, v in got["engines"].items()}, "candidates": len(added)})
    return {"photo": photo, "searched": True, "cached": got["cached"], "candidates": list(dict.fromkeys(added)), "skipped": None}


def selftest() -> None:
    """A stand-in engine returns one Instagram profile and a news page for a profile photo: the profile becomes a
    candidate with a 'photo' clue, the news page doesn't, and a second run reads the cache."""
    import shutil
    import tempfile
    os.environ["HUNT_HOME"] = home = tempfile.mkdtemp()
    try:
        from .case import Case
        from .seed import Finding, Seed
        c = Case.create("Photo search selftest", "fictional")
        c.add_finding(Finding("test", Seed("username", "x"), "TikTok", "https://www.tiktok.com/@example_one",
                              {"image": "https://cdn.example/pic/one.jpg"}))
        calls = []

        async def engines(url, data=b""):
            calls.append(url)
            return {"Google Lens": [{"url": "https://www.instagram.com/example_two/", "title": "Example"},
                                    {"url": "https://news.example/story", "title": "News"}], "Bing": [], "TinEye": [], "Yandex": []}

        async def fetch(u):
            return b"fake picture bytes"
        global _engines
        real, _engines = _engines, engines
        try:
            r = asyncio.run(run(c, "https://www.tiktok.com/@example_one", fetch=fetch))
            again = asyncio.run(run(c, "https://www.tiktok.com/@example_one", fetch=fetch))
        finally:
            _engines = real
        assert r["candidates"] == ["https://www.instagram.com/example_two/"] and not r["cached"] and again["cached"], (r, again)
        assert calls == ["https://cdn.example/pic/one.jpg"], calls  # sent by address, once
        new = [x for x in c.rows("select site, url, attrs from findings") if x["site"] == "Instagram"]
        assert len(new) == 1 and json.loads(new[0]["attrs"])["clues"][0]["type"] == "photo", new
        print("ok")
    finally:
        shutil.rmtree(home, True)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["selftest"]:
        selftest()
