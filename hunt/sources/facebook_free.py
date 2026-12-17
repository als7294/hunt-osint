"""Facebook, free and logged out: a username → does facebook.com/<username> exist, and what does its page show?

Through the interface session's hunt/fbfree.read (one logged-out page GET with a browser's Sec-Fetch headers), which
Facebook answers where a plain logged-out check gets HTTP 400. Nothing signed in: the subject sees nothing. Until
hunt/fbfree.py is in this checkout, it says so and finds nothing.
"""

import re

from ..seed import Finding

NAME = "facebook-free"
KINDS = {"username"}
HEALTH_NOTE = "facebook.com/<username> read logged out through hunt/fbfree.py"
HANDLE = re.compile(r"[A-Za-z0-9.]{5,50}")  # Facebook usernames: letters, digits and dots, five or more


async def search(seed):
    h = seed.value.lstrip("@")
    if not HANDLE.fullmatch(h):
        return [], 0, f"'{h}' can't be a Facebook username"
    try:
        from .. import fbfree
    except ImportError:
        return [], 0, "the free Facebook reader (hunt/fbfree.py) isn't installed here"
    url = f"https://www.facebook.com/{h}"
    try:
        attrs = await fbfree.read(url)
    except Exception as e:  # Facebook walled or changed: this handle only
        return [], 0, f"Facebook didn't answer for {h}: {type(e).__name__}"
    if not attrs:
        return [], 1, f"no public Facebook profile at facebook.com/{h}"
    return [Finding(NAME, seed, "Facebook", url, attrs)], 1, f"a public Facebook profile at facebook.com/{h}"
