"""Self-check for the free Threads reader (hunt/sources/threads.py) on a made-up logged-out page: the profile from the
link-preview tags, the latest posts from the embedded JSON, and nothing for a page that names no such account. Offline.
Run: python test_threads.py"""

import atexit
import json
import os
import shutil
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)  # the Mac's disk is small: leave nothing behind

from hunt.sources import SOURCES, threads  # noqa: E402

posts = {"data": {"thread_items": [{"post": {"code": "AbC1", "taken_at": 1767225600, "user": {"username": "dana.example"},
                                             "caption": {"text": "Garden bed done"}}},
                                    {"post": {"code": "XyZ9", "taken_at": 1767312000, "user": {"username": "someone.else"},
                                              "caption": {"text": "not hers"}}}]}}
PAGE = ('<html><head><meta property="og:title" content="Dana Example (&#064;dana.example) &#x2022; Threads, Say more">'
        '<meta property="og:description" content="1.2K Followers &#x2022; 34 Threads &#x2022; Tile and stone, Brandon. See the latest conversations with &#064;dana.example.">'
        '<meta property="og:image" content="https://cdn.example/p.jpg"></head><body>'
        f'<script type="application/json" data-sjs>{json.dumps(posts)}</script><a href="/login">Log in</a></body></html>')

p = threads.profile(PAGE, "dana.example")
assert p["fullname"] == "Dana Example" and p["username"] == "dana.example", p
assert p["followers"] == 1200 and p["posts_count"] == 34 and p["bio"] == "Tile and stone, Brandon", p
assert p["image"] == "https://cdn.example/p.jpg" and p["last_post"] == "2026-01-01", p
assert [x["url"] for x in p["recent_posts"]] == ["https://www.threads.com/@dana.example/post/AbC1"], "only the account's own posts"
assert p["recent_posts"][0]["text"] == "Garden bed done" and p["recent_posts"][0]["posted_at"].startswith("2026-01-01")
assert threads.profile(PAGE, "someone.else") is None, "a page names one account"
assert threads.profile("<html><title>Threads</title></html>", "nobody") is None, "a bare shell is no account"
assert threads.number("12.8", "M") == 12_800_000 and threads.number("171", "") == 171
assert threads in SOURCES
print("ok")
