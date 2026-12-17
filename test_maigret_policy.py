"""Importing Hunt's maigret source leaves the process's asyncio loop policy alone. maigret.checking sets a selector
policy at import on Windows, which stops Playwright launching its browser; here Windows is simulated on any machine."""
import asyncio
import importlib
import sys


class Marker(asyncio.DefaultEventLoopPolicy):
    pass


class Selector(asyncio.DefaultEventLoopPolicy):  # stands in for WindowsSelectorEventLoopPolicy off Windows
    pass


from hunt.sources import maigret  # noqa: E402  everything it needs loads now, with the real platform

for name in [m for m in sys.modules if m == "maigret" or m.startswith("maigret.") or m == "hunt.sources.maigret"]:
    sys.modules.pop(name)  # so maigret's import-time code runs again inside this check
real_platform, had = sys.platform, hasattr(asyncio, "WindowsSelectorEventLoopPolicy")
sys.platform = "win32"
if not had:
    asyncio.WindowsSelectorEventLoopPolicy = Selector
mine = Marker()
asyncio.set_event_loop_policy(mine)
try:
    importlib.import_module("hunt.sources.maigret")
finally:
    sys.platform = real_platform
    if not had:
        del asyncio.WindowsSelectorEventLoopPolicy
assert asyncio.get_event_loop_policy() is mine, asyncio.get_event_loop_policy()
print("ok")
