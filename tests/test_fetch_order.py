"""Self-check: a fetch report opens with the profile's front page, then the posts newest first, back to the date she
gave. Offline: made-up account, a stand-in for the browser shot. Run: uv run python test_fetch_order.py"""
import asyncio
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
os.environ["HUNT_OFFLINE"] = "1"

from hunt import exhibit, posts as _posts, report, scan, search  # noqa: E402
from hunt.app import confirm_url  # noqa: E402
from hunt.case import Case  # noqa: E402

TT, SINCE = "https://www.tiktok.com/@maya.builds", "2023-03-05"
case = Case.create("@maya.builds", "", kind="insurance", tool="person")
case.db.execute("insert or replace into meta values ('media_since', ?)", (SINCE,))
confirm_url(case, TT)
report.set_keep_account(case, TT, True, SINCE)
case.db.executescript(_posts.SCHEMA + _posts.EXTRA)
for i, day in enumerate(["2023-03-01", "2023-03-05", "2025-06-01", "2026-12-02"], 1):  # the first is before her date
    case.db.execute("insert into posts (source, account_url, url, posted_at, text) values ('tiktok', ?, ?, ?, ?)",
                    (TT, f"{TT}/video/{i}", day, f"post {i}"))
case.db.commit()

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
asked = []


async def shot(url, site):  # stands in for postshot.shoot(top=True): no browser, no live page
    asked.append((url, site))
    return {"png": PNG}


assert asyncio.run(exhibit.profile_fronts(case, shoot=shot)) == 1 and asked == [(TT, "tiktok")], asked
assert asyncio.run(exhibit.profile_fronts(case, shoot=shot)) == 0 and len(asked) == 1  # one per account, never twice

rep = report.compose(case, search.build(case), _posts.list_posts(case), scan.hits(case), case.verify())
ex = rep["exhibits"]
assert ex[0]["kind"] == "account screenshot" and ex[0]["no"] == 1 and ex[0]["url"] == TT, ex[0]
days = [(x.get("posted_at") or "")[:10] for x in ex[1:]]
assert days == ["2026-12-02", "2025-06-01", "2023-03-05"], days  # newest first, nothing before her date
print("ok")

# An account whose newest post is before her date: the front page only, nothing more from that
# profile; on Instagram also that newest post, with its date. The synopsis says "prior to the date of loss".
IG, OLD = "https://www.instagram.com/maya.penn/", "https://www.tiktok.com/@maya.old"
for u in (IG, OLD):
    confirm_url(case, u)
    report.set_keep_account(case, u, True, SINCE)
for u, src, days in ((IG, "instagram", ["2022-11-15", "2023-02-20"]), (OLD, "tiktok", ["2022-08-01"])):
    for i, day in enumerate(days, 1):
        case.db.execute("insert into posts (source, account_url, url, posted_at, text) values (?, ?, ?, ?, ?)",
                        (src, u, f"{u.rstrip('/')}/p/{i}", day, f"old {i}"))
case.db.commit()
assert asyncio.run(exhibit.profile_fronts(case, shoot=shot)) == 2
rep = report.compose(case, search.build(case), _posts.list_posts(case), scan.hits(case), case.verify())
by = {}
for x in rep["exhibits"]:
    by.setdefault(report.norm_url(x.get("account") or x.get("url") or ""), []).append((x["kind"], (x.get("posted_at") or "")[:10]))
assert by[report.norm_url(IG)] == [("account screenshot", ""), ("post", "2023-02-20")], by  # her newest post only, with its date
assert by[report.norm_url(OLD)] == [("account screenshot", "")], by  # not Instagram: the front page and nothing more
assert len(by[report.norm_url(TT)]) == 4, by  # the account with posts since her date is untouched
vs = {report.norm_url(p["url"]): p["last_vs_loss"] for p in rep["profiles"]}
assert vs[report.norm_url(IG)] == vs[report.norm_url(OLD)] == "prior to the date of loss" and vs[report.norm_url(TT)] == "after the date of loss", vs

# Every post exhibit shows the full date inside the picture: where the page hides the year, a bar under the capture
from PIL import Image  # noqa: E402
import io  # noqa: E402
buf = io.BytesIO()
Image.new("RGB", (900, 600), (40, 90, 160)).save(buf, "PNG")  # stands in for a post's screenshot
barred = exhibit.date_bar(buf.getvalue(), "Posted Monday, February 20, 2023 (no time shown)")
a, b = Image.open(io.BytesIO(buf.getvalue())), Image.open(io.BytesIO(barred))
assert b.width == a.width and b.height > a.height and b.crop((0, 0, a.width, a.height)).tobytes() == a.convert("RGB").tobytes()  # the capture itself is untouched
assert not exhibit.shows_year({"date_shown": "November 15"}) and exhibit.shows_year({"date_tip": "Saturday, November 15, 2026 at 9:00 PM"})
print("ok: before the date of loss, date bar")

# collect flags the one post it keeps from before her date (post_extra last_before_start): never a still to tick, and the
# fetch screen is told when that account was last updated
from hunt.api2 import pull  # noqa: E402
old_ig = case.rows("select id from posts where url like ? and posted_at = '2023-02-20'", f"{IG.rstrip('/')}%")[0]["id"]
case.db.execute("insert or replace into post_extra values (?, ?)", (old_ig, '{"last_before_start": true}'))
case.db.commit()
assert all(s["posted_at"][:10] >= SINCE for s in pull.stills(case)) and len(pull.stills(case)) == 3, pull.stills(case)
lb = pull.last_before(case)
assert lb == {report.norm_url(IG): "2023-02-20", report.norm_url(OLD): "2022-08-01"}, lb  # not the account with posts since
rep = report.compose(case, search.build(case), _posts.list_posts(case), scan.hits(case), case.verify())
assert [(x["kind"], (x.get("posted_at") or "")[:10]) for x in rep["exhibits"] if report.norm_url(x.get("account") or x.get("url") or "") == report.norm_url(IG)] \
    == [("account screenshot", ""), ("post", "2023-02-20")]
print("ok: last_before_start")
