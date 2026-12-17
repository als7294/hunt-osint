"""Hunt's own web search (a self-hosted SearXNG on the host PC, scripts/searxng_hunt.py): a health line only.

websearch.py asks it first for every web query (rank's file). This module searches nothing itself (no seed kinds); it
is here so Hunt's status shows whether the instance answers. On the Mac it isn't running, so the line says unreachable
and websearch.py falls back to ddgs.
"""

import os

NAME = "searxng"
PLUG = True  # joins the source list through sources._plugged(), for health() only
KINDS: set = set()  # no seed kind: never run by search, only probed
HEALTH = os.environ.get("HUNT_SEARXNG", "http://127.0.0.1:8888") + "/healthz"


async def search(seed):
    return [], 0, "Hunt's own SearXNG is used through websearch.py, not as a source"
