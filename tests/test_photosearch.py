"""Offline check for Yandex in hunt/photosearch.py: a saved results page (fixtures/yandex/sites.html, made-up accounts)
is read into its sites; a site whose picture is the same image gets the 'photo' clue, one that only looks alike is a
possible account with no tie, a news page is no account; and the result line describes what was shown."""

import asyncio
import io
import json
import os
import tempfile
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-photosearch-")

from PIL import Image, ImageDraw  # noqa: E402

from hunt import photosearch  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

PAGE = (Path(__file__).parent.parent / "fixtures" / "yandex" / "sites.html").read_text()
items = photosearch.yandex_items(PAGE)
assert [i["url"] for i in items] == ["https://www.instagram.com/orlavex.builds/", "https://www.tiktok.com/@orla_v_photo",
                                     "https://news.example/spring-market"], items
assert items[0]["image"] == "https://avatars.mds.yandex.net/i?id=same-1", items[0]


def png(draw, size=(320, 320)) -> bytes:
    im = Image.new("RGB", size, "white")
    draw(ImageDraw.Draw(im))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


ours = png(lambda d: (d.rectangle((40, 40, 200, 280), fill="navy"), d.ellipse((180, 60, 300, 180), fill="orange")))
same_small = Image.open(io.BytesIO(ours)).resize((150, 150))
_b = io.BytesIO()
same_small.convert("RGB").save(_b, "JPEG", quality=70)  # the same picture, smaller and recompressed, as Yandex shows it
alike = png(lambda d: (d.ellipse((20, 20, 300, 300), fill="navy"), d.rectangle((200, 0, 320, 120), fill="orange")))


class R:
    def __init__(self, text="", content=b""):
        self.text, self.content = text, content


asked = []


async def get(url):
    asked.append(url)
    if url.startswith(photosearch.YANDEX):
        return R(text=PAGE)
    return R(content={"same-1": _b.getvalue(), "alike-2": alike}.get(url.rsplit("=", 1)[-1], b"not a picture"))


got = asyncio.run(photosearch._yandex("https://cdn.example/pic/one.jpg", ours, get))
assert [i["same"] for i in got] == [True, False, False], got
assert "rpt=imageview" in asked[0] and "url=https%3A%2F%2Fcdn.example%2Fpic%2Fone.jpg" in asked[0], asked  # by address only

c = Case.create("Yandex fixture", "fictional")
c.add_finding(Finding("test", Seed("username", "x"), "TikTok", "https://www.tiktok.com/@orla_main", {"image": "https://cdn.example/pic/one.jpg"}))
real = photosearch._engines


async def engines(url, data=b""):
    return {"Yandex": await photosearch._yandex(url, data, get)}


async def fetch(u):
    return ours

logs = []
photosearch._engines = engines
try:
    r = asyncio.run(photosearch.run(c, "https://www.tiktok.com/@orla_main", logs.append, fetch=fetch))
finally:
    photosearch._engines = real
assert set(r["candidates"]) == {"https://www.instagram.com/orlavex.builds/", "https://www.tiktok.com/@orla_v_photo"}, r
by = {x["url"]: json.loads(x["attrs"]) for x in c.rows("select url, attrs from findings")}
assert by["https://www.instagram.com/orlavex.builds/"]["clues"][0]["type"] == "photo"
assert "found by Yandex" in by["https://www.instagram.com/orlavex.builds/"]["clues"][0]["quote"]
assert not by["https://www.tiktok.com/@orla_v_photo"].get("clues"), by["https://www.tiktok.com/@orla_v_photo"]  # look-alike: no tie
assert any(e.get("message") == "Yandex lists 3 pages showing a picture like it; 1 shows the same picture" for e in logs), logs

# Google Lens and Bing, as PicImageSearch hands them back (fixtures shaped like its GoogleLensItem / BingItem): each hit's
# thumbnail decides; Lens gives some inline (data:), Bing by address. TinEye's copies keep the clue as they come.
import base64  # noqa: E402
import sys  # noqa: E402
import types  # noqa: E402


class Item:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class Resp:
    def __init__(self, raw):
        self.raw, self.origin = raw, "<html>"


_inline = "data:image/png;base64," + base64.b64encode(ours).decode()
LENS = Resp([Item(url="https://www.instagram.com/orla.lens/", title="Orla", thumbnail=_inline, site_name="Instagram"),
             Item(url="https://www.facebook.com/someone.alike", title="Someone", thumbnail="https://encrypted-tbn0.gstatic.example/images?q=alike-2")])
BING = Resp([Item(url="https://www.tiktok.com/@orla.bing", title="Orla", thumbnail="https://tse1.mm.bing.example/th?id=same-1",
                  image_url="https://p16.example/x.jpg"),
             Item(url="https://www.x.com/other_person", title="Other", thumbnail="https://tse1.mm.bing.example/th?id=alike-2", image_url="")])
TINEYE = Resp([Item(url="https://www.youtube.com/@orla_pins", title="Pin", thumbnail="https://img.tineye.example/alike-2")])


class Network:
    def __init__(self, proxies=None, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def engine(resp):
    class E:
        def __init__(self, client=None):
            pass

        async def search(self, url=None, **kw):
            return resp
    return E


fake = types.ModuleType("PicImageSearch")
fake.Network, fake.GoogleLens, fake.Bing, fake.Tineye = Network, engine(LENS), engine(BING), engine(TINEYE)
_had = sys.modules.get("PicImageSearch")
sys.modules["PicImageSearch"] = fake
real_get, real_y = photosearch._get, photosearch._yandex
sites = []


async def fake_get(url, site="yandex"):
    sites.append(site)
    return await get(url)


async def no_yandex(url, data, get=None):
    return []
photosearch._get, photosearch._yandex = fake_get, no_yandex
try:
    eng = asyncio.run(photosearch._engines("https://cdn.example/pic/one.jpg", ours))
finally:
    photosearch._get, photosearch._yandex = real_get, real_y
    if _had:
        sys.modules["PicImageSearch"] = _had
    else:
        del sys.modules["PicImageSearch"]
assert [(i["url"].split("/")[3], i["same"]) for i in eng["Google Lens"]] == [("orla.lens", True), ("someone.alike", False)], eng
assert [(i["url"].split("/")[3], i["same"]) for i in eng["Bing"]] == [("@orla.bing", True), ("other_person", False)], eng
assert "same" not in eng["TinEye"][0], eng["TinEye"]
assert sites == ["google_lens", "bing", "bing"], sites  # each thumbnail through its engine's own budget; inline ones read nothing

c2 = Case.create("Lens and Bing fixture", "fictional")
c2.add_finding(Finding("test", Seed("username", "x"), "TikTok", "https://www.tiktok.com/@orla_main", {"image": "https://cdn.example/pic/two.jpg"}))


async def engines2(url, data=b""):
    return eng

logs2 = []
photosearch._engines = engines2
try:
    asyncio.run(photosearch.run(c2, "https://www.tiktok.com/@orla_main", logs2.append, fetch=lambda u: asyncio.sleep(0, b"other bytes")))
finally:
    photosearch._engines = real
by2 = {x["url"]: json.loads(x["attrs"]) for x in c2.rows("select url, attrs from findings")}
for u in ("https://www.instagram.com/orla.lens/", "https://www.tiktok.com/@orla.bing", "https://www.youtube.com/@orla_pins"):
    assert by2[u]["clues"][0]["type"] == "photo", (u, by2[u])
for u in ("https://www.facebook.com/someone.alike", "https://www.x.com/other_person"):
    assert u in by2 and not by2[u].get("clues"), (u, by2.get(u))
assert {e["message"] for e in logs2 if "lists" in e.get("message", "")} == {
    "Google Lens lists 2 pages showing a picture like it; 1 shows the same picture",
    "Bing lists 2 pages showing a picture like it; 1 shows the same picture"}, logs2
print("ok")
