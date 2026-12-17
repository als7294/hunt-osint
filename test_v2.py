"""Self-check for the new frontend's skeleton . Run: uv run python test_v2.py"""

import os
import atexit
import shutil
import tempfile
import warnings

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)  # the Mac's disk is small: leave nothing behind
warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import api2, app as server  # noqa: E402

BASE = "http://127.0.0.1:8127"
c = TestClient(server.make_app("t", 8127), base_url=BASE, follow_redirects=False).__enter__()
assert isinstance(api2.routes(), list)
assert c.get("/v2/").status_code == 403, "the new frontend needs the sign-in too"
c.get("/login?t=t")
page = c.get("/v2/")
assert page.status_code == 200 and "main.js" in page.text and "default-src 'self'" in page.headers["content-security-policy"]
for f in ("main.js", "core.js", "shell.js", "tokens.css", "screens/who.js", "screens/check.js", "screens/case.js", "screens/settings.js", "api.js", "state.js", "manifest.webmanifest", "sw.js", "whatsnew.json", "icons/app-192.png", "icons/app-512.png", "icons/app-maskable-512.png"):
    assert c.get(f"/v2/{f}").status_code == 200, f
assert c.get("/").status_code == 200, "the current app stays where it is"
# every module parses (a stray // inside a one-line handler once cut a screen off); needs node, skipped without it
import shutil, subprocess  # noqa: E402
from pathlib import Path  # noqa: E402
if node := shutil.which("node"):
    for f in sorted(Path("hunt/static/v2").rglob("*.js")):
        r = subprocess.run([node, "--experimental-default-type=module", "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, f"{f}: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else r.returncode}"
    # "N accounts to check" counts every account still waiting on her, not the 6 cards shown: each "That's them" takes one off
    count = """const { shortlist } = await import(process.argv[1]);
for (const n of [6, 7, 12]) {
  const p = [{ key: 'other', name: 'Other', status: 'found', candidates: Array.from({ length: n }, (_, i) => ({ url: `https://s${i}.example/x`, platform: 'other', handle: 'x', name: 'X', score: 0.5 - i / 100, confirmed: null })) }];
  const left = () => (w => w.set.filter(c => c.confirmed == null).length + w.top.length)(shortlist(p, 'X', Infinity));
  const before = left(); p[0].candidates[0].confirmed = true;
  if (left() !== before - 1) { console.error(`${n}: ${before} then ${left()}`); process.exit(1); }
}"""
    r = subprocess.run([node, "--input-type=module", "-e", count, str(Path("hunt/static/v2/state.js").resolve())], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
print("ok")
