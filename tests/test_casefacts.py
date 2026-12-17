"""Offline check of learning inside the case (hunt/casefacts.py). No model, no network; invented people only."""
import atexit
import os
import shutil
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)  # leave no temp case data behind
os.environ.pop("HUNT_CHAT_HOST", None)

from hunt import casefacts  # noqa: E402

assert casefacts.selftest()
print("casefacts ok")
