"""Photo place clues: leads, chain drop, fact shape (hunt/placeclues.py selftest, no network, no model)."""
import os

os.environ.setdefault("HUNT_OFFLINE", "1")
from hunt import placeclues  # noqa: E402

placeclues._selftest()
