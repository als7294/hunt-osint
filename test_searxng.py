"""Hunt's SearXNG health line: registered for health() and never run as a search source."""
import asyncio
import os

os.environ.setdefault("HUNT_OFFLINE", "1")
from hunt import sources  # noqa: E402
from hunt.sources import searxng  # noqa: E402

assert searxng in sources.SOURCES or any(s.NAME == "searxng" for s in sources.SOURCES)
assert searxng.HEALTH.endswith("/healthz") and not searxng.KINDS
assert asyncio.run(searxng.search(None))[:2] == ([], 0)
print("ok")
