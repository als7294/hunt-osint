"""The demo case's profile captures: Instagram, TikTok and Bluesky profile pages for the fictional Dorian Vell,
laid out like each site's own web page and screenshotted in headless Chromium, from the stock photos in fixtures/demo.

    uv run python scripts/demo_profiles.py           write fixtures/demo/profile-{instagram,tiktok,bluesky}.png
"""

import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

OUT = Path(__file__).resolve().parent.parent / "fixtures" / "demo"
SIZE = {"width": 1100, "height": 760}
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
PICS = ["moving-day.jpg", "gym.jpg", "hike.jpg", "coffee.jpg", "van-loading-frame.jpg", "moving-day.jpg"]


def pic(name: str) -> str:
    return (OUT / name).as_uri()


def icon(path: str, size: int = 24) -> str:  # an outline icon in the sites' own style
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{path}</svg>')


HOME = '<path d="M3 10.5 12 3l9 7.5V21a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>'
SEARCH = '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>'
COMPASS = '<circle cx="12" cy="12" r="9"/><path d="m15.5 8.5-2 5-5 2 2-5z"/>'
REELS = '<rect x="3" y="3" width="18" height="18" rx="4"/><path d="M3 8h18M8 3l3 5M14 3l3 5M10 12v5l4.5-2.5z"/>'
SEND = '<path d="M22 3 11 13M22 3l-7 18-4-8-8-4z"/>'
HEART = '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8z"/>'
PLUS = '<rect x="3" y="3" width="18" height="18" rx="5"/><path d="M12 8v8M8 12h8"/>'
MENU = '<path d="M4 6h16M4 12h16M4 18h16"/>'
GRID = '<rect x="3" y="3" width="18" height="18"/><path d="M9 3v18M15 3v18M3 9h18M3 15h18"/>'
TAG = '<path d="M20 12 12 20l-9-9V4h7z"/><circle cx="7.5" cy="7.5" r="1.5"/>'
PLAY = '<path d="m7 4 13 8-13 8z"/>'

INSTAGRAM = f"""<html><body style="margin:0;font-family:{FONT};background:#fff;color:#000">
<div style="display:flex">
 <nav style="width:72px;height:760px;border-right:1px solid #dbdbdb;display:flex;flex-direction:column;align-items:center;gap:30px;padding-top:30px;box-sizing:border-box">
  {icon('<rect x="3" y="3" width="18" height="18" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.5" cy="6.5" r=".6" fill="currentColor"/>', 26)}
  <div style="height:8px"></div>{icon(HOME)}{icon(SEARCH)}{icon(COMPASS)}{icon(REELS)}{icon(SEND)}{icon(HEART)}{icon(PLUS)}
  <img src="{pic('avatar.png')}" style="width:26px;height:26px;border-radius:50%;object-fit:cover">
  <div style="margin-top:auto;margin-bottom:26px">{icon(MENU)}</div>
 </nav>
 <main style="flex:1;max-width:935px;margin:0 auto;padding:34px 20px 0">
  <header style="display:flex;align-items:center;gap:90px;padding-left:60px;margin-bottom:40px">
   <img src="{pic('avatar.png')}" style="width:150px;height:150px;border-radius:50%;object-fit:cover">
   <section style="font-size:14px">
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:18px">
     <span style="font-size:20px">dorianvell</span>
     <span style="background:#0095f6;color:#fff;font-weight:600;padding:7px 16px;border-radius:8px;margin-left:12px">Follow</span>
     <span style="background:#efefef;font-weight:600;padding:7px 16px;border-radius:8px">Message</span>
     <span style="font-size:22px;letter-spacing:1px;margin-left:4px">···</span>
    </div>
    <div style="display:flex;gap:40px;font-size:16px;margin-bottom:18px">
     <span><b>86</b> posts</span><span><b>1,284</b> followers</span><span><b>402</b> following</span></div>
    <div style="font-weight:600">Dorian Vell</div>
    <div style="color:#737373">Moving company</div>
    <div>Vell Moving &amp; Hauling 🚚<br>Mesa · Phoenix · Tempe<br>Free quotes, DM us</div>
    <div style="color:#00376b;font-weight:600;margin-top:2px">🔗 vellmoving.example</div>
   </section>
  </header>
  <div style="display:flex;gap:44px;padding-left:40px;margin-bottom:44px;font-size:12px;font-weight:600;text-align:center">
   {''.join(f'<div><div style="width:77px;height:77px;border-radius:50%;border:1px solid #dbdbdb;padding:3px;box-sizing:border-box"><img src="{pic(p)}" style="width:100%;height:100%;border-radius:50%;object-fit:cover"></div><div style="margin-top:8px">{t}</div></div>' for p, t in (("moving-day.jpg", "Jobs"), ("hike.jpg", "Trails"), ("gym.jpg", "Gym")))}
  </div>
  <div style="border-top:1px solid #dbdbdb;display:flex;justify-content:center;gap:60px;font-size:12px;font-weight:600;letter-spacing:1px;color:#737373">
   <span style="border-top:1px solid #000;color:#000;padding:16px 0;margin-top:-1px;display:flex;gap:6px;align-items:center">{icon(GRID, 12)} POSTS</span>
   <span style="padding:16px 0;display:flex;gap:6px;align-items:center">{icon(REELS, 12)} REELS</span>
   <span style="padding:16px 0;display:flex;gap:6px;align-items:center">{icon(TAG, 12)} TAGGED</span>
  </div>
  <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:4px">
   {''.join(f'<div style="aspect-ratio:4/5;background:url({pic(p)}) center/cover"></div>' for p in PICS)}
  </div>
 </main>
</div></body></html>"""

TIKTOK = f"""<html><body style="margin:0;font-family:{FONT};background:#fff;color:#161823">
<div style="display:flex">
 <nav style="width:240px;height:760px;padding:22px 16px;box-sizing:border-box;font-size:18px;font-weight:700">
  <div style="border:1px solid #e3e3e4;border-radius:92px;padding:10px 16px;color:#8a8b91;font-weight:400;font-size:15px;display:flex;gap:8px;align-items:center;margin-bottom:22px">{icon(SEARCH, 18)} Search</div>
  {''.join(f'<div style="display:flex;gap:14px;align-items:center;padding:11px 8px{";color:#fe2c55" if t == "Profile" else ""}">{icon(p)} {t}</div>' for p, t in ((HOME, "For You"), (COMPASS, "Explore"), ('<circle cx="9" cy="8" r="4"/><path d="M2 21a7 7 0 0 1 14 0M17 11l2 2 4-4"/>', "Following"), (SEND, "Messages"), (PLUS, "Upload"), ('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>', "Profile")))}
 </nav>
 <main style="flex:1;padding:32px 24px 0">
  <header style="display:flex;gap:28px;align-items:center;margin-bottom:22px">
   <img src="{pic('avatar.png')}" style="width:212px;height:212px;border-radius:50%;object-fit:cover">
   <section>
    <div style="display:flex;align-items:baseline;gap:12px"><span style="font-size:26px;font-weight:700">dorianvell</span><span style="font-size:17px;font-weight:600">Dorian Vell</span></div>
    <div style="display:flex;gap:8px;margin:16px 0;font-size:16px;font-weight:600">
     <span style="background:#fe2c55;color:#fff;padding:9px 36px;border-radius:6px">Follow</span>
     <span style="background:#f1f1f2;padding:9px 22px;border-radius:6px">Message</span></div>
    <div style="display:flex;gap:22px;font-size:16px;color:#73747b"><span><b style="color:#161823">402</b> Following</span><span><b style="color:#161823">1,284</b> Followers</span><span><b style="color:#161823">9,870</b> Likes</span></div>
    <div style="margin-top:12px;font-size:16px">moving day vlogs 📦 Mesa, AZ</div>
   </section>
  </header>
  <div style="display:flex;gap:0;border-bottom:1px solid #e3e3e4;font-size:17px;font-weight:600;color:#73747b;margin-bottom:16px">
   <span style="padding:10px 40px;color:#161823;border-bottom:2px solid #161823">Videos</span><span style="padding:10px 40px">Reposts</span><span style="padding:10px 40px">Liked</span></div>
  <div style="display:grid;grid-template-columns:repeat(5,1fr);gap:12px">
   {''.join(f'<div style="aspect-ratio:3/4;border-radius:6px;background:url({pic(p)}) center/cover;position:relative"><span style="position:absolute;left:8px;bottom:6px;color:#fff;font-size:15px;font-weight:600;display:flex;gap:4px;align-items:center;text-shadow:0 1px 2px #0008">{icon(PLAY, 14)} {v}</span></div>' for p, v in zip(PICS[:5] + PICS[:5][::-1], ("12.4K", "3,208", "861", "1,402", "27.9K", "644", "2,115", "9,730", "512", "4,086")))}
  </div>
 </main>
</div></body></html>"""

BLUESKY = f"""<html><body style="margin:0;font-family:{FONT};background:#fff;color:#0b0f14">
<div style="display:flex;justify-content:center">
 <nav style="width:220px;padding:28px 20px;font-size:18px;display:flex;flex-direction:column;gap:22px;color:#0b0f14">
  <svg width="36" height="32" viewBox="0 0 600 530"><path fill="#1083fe" d="M136 44c68 52 141 156 164 212 23-56 96-160 164-212 49-36 128-64 128 25 0 18-10 149-16 170-21 74-96 92-163 81 117 20 147 86 83 152-122 125-175-31-189-72-3-7-4-11-7-11-3 0-4 4-7 11-14 41-67 197-189 72-64-66-34-132 83-152-67 11-142-7-163-81C10 218 0 87 0 69c0-89 79-61 128-25z"/></svg>
  {''.join(f'<div style="display:flex;gap:14px;align-items:center{";font-weight:700" if t == "Profile" else ""}">{icon(p)} {t}</div>' for p, t in ((HOME, "Home"), (SEARCH, "Explore"), (HEART, "Notifications"), (SEND, "Chat"), ('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>', "Profile")))}
  <span style="background:#1083fe;color:#fff;font-weight:600;border-radius:999px;padding:11px 0;text-align:center;font-size:16px;margin-top:8px">New Post</span>
 </nav>
 <main style="width:600px;border-left:1px solid #e5e7eb;border-right:1px solid #e5e7eb;min-height:760px">
  <div style="height:150px;background:url({pic('hike.jpg')}) center 40%/cover"></div>
  <div style="padding:0 16px;position:relative">
   <img src="{pic('avatar.png')}" style="width:90px;height:90px;border-radius:50%;border:3px solid #fff;object-fit:cover;position:absolute;top:-48px">
   <div style="display:flex;justify-content:flex-end;padding-top:12px"><span style="background:#1083fe;color:#fff;font-weight:600;border-radius:999px;padding:8px 18px;font-size:14px">+ Follow</span></div>
   <div style="font-size:28px;font-weight:800;margin-top:14px">Dorian Vell</div>
   <div style="color:#6f869f;font-size:15px">@dorianvell.bsky.social</div>
   <div style="font-size:15px;margin:10px 0;color:#6f869f"><b style="color:#0b0f14">1.2K</b> followers &nbsp; <b style="color:#0b0f14">402</b> following &nbsp; <b style="color:#0b0f14">86</b> posts</div>
   <div style="font-size:15px">Mover. Lifting heavy things since 2009.</div>
  </div>
  <div style="display:flex;border-bottom:1px solid #e5e7eb;margin-top:14px;font-size:15px;font-weight:600;color:#6f869f">
   <span style="padding:12px 18px;color:#0b0f14;border-bottom:3px solid #1083fe">Posts</span><span style="padding:12px 18px">Replies</span><span style="padding:12px 18px">Media</span><span style="padding:12px 18px">Videos</span></div>
  <article style="display:flex;gap:10px;padding:12px 16px;border-bottom:1px solid #e5e7eb">
   <img src="{pic('avatar.png')}" style="width:42px;height:42px;border-radius:50%;object-fit:cover">
   <div style="flex:1;font-size:15px"><b>Dorian Vell</b> <span style="color:#6f869f">@dorianvell.bsky.social · May 2</span>
    <div style="margin:4px 0 8px">Back at it. New deadlift PR.</div>
    <div style="height:250px;border-radius:12px;background:url({pic('gym.jpg')}) center/cover"></div>
    <div style="display:flex;gap:56px;color:#6f869f;margin-top:10px;font-size:14px"><span>💬 4</span><span>🔁 1</span><span>♡ 37</span></div></div>
  </article>
 </main>
</div></body></html>"""


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport=SIZE)
        for site, html in (("instagram", INSTAGRAM), ("tiktok", TIKTOK), ("bluesky", BLUESKY)):
            tmp = OUT / f".{site}.html"
            tmp.write_text(html)  # beside the pictures, so file:// urls load
            await page.goto(tmp.as_uri())
            await page.wait_for_load_state("networkidle")
            await page.locator("main").screenshot(path=str(OUT / f"profile-{site}.png"))  # the profile only, as a report exhibit shows it
            tmp.unlink()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
