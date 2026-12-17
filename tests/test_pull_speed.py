"""Offline check for the pull's quick parts: hedged() takes the first good answer (a second try after HEDGE_S when the
first is slow), and the front page waits for the profile's grid instead of fixed pauses."""

import asyncio
import os
import tempfile
import time

os.environ["HUNT_HOME"] = tempfile.mkdtemp()

from hunt import postshot  # noqa: E402
from hunt.api2 import pull  # noqa: E402

calls = []


async def slow_then_fast():  # the first read takes 3 s, the second 0.2 s
    calls.append(time.monotonic())
    await asyncio.sleep(3.0 if len(calls) == 1 else 0.2)
    return {"image": f"https://p16.example/{len(calls)}.jpg"}

s = time.monotonic()
r = asyncio.run(pull.hedged(slow_then_fast, after=0.5))
assert r == {"image": "https://p16.example/2.jpg"} and time.monotonic() - s < 1.2 and len(calls) == 2, (r, time.monotonic() - s)
calls.clear()


async def fast():
    calls.append(1)
    return {"image": "x"}
assert asyncio.run(pull.hedged(fast, after=0.5)) == {"image": "x"} and len(calls) == 1  # a quick answer: one read only


async def empty():
    await asyncio.sleep(0.05)
    return {}
assert asyncio.run(pull.hedged(empty, good=lambda a: bool(a.get("image")), after=0.01)) is None
assert postshot.TOP_READY["tiktok"][0] == "[data-e2e=followers-count]"
print("ok")

# the shot is checked where the counts are: white text on black counts as drawn, an all-dark box doesn't
import io  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
_im = Image.new("RGB", (400, 200), "black")
ImageDraw.Draw(_im).text((210, 20), "330.7K Followers", fill="white")
_b = io.BytesIO()
_im.save(_b, "PNG")
assert postshot._bright(_b.getvalue(), {"x": 200, "y": 10, "width": 150, "height": 30})
assert not postshot._bright(_b.getvalue(), {"x": 10, "y": 100, "width": 150, "height": 30})
print("ok")
