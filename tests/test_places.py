"""Self-check for the case's places (hunt/api2/places.py): Street View at the geocoded spot, the county's aerial viewer
from the records map, a map link when the geocoder knows nothing. Offline: geo.named is replaced. Run: python test_places.py"""

import os
import atexit
import shutil
import tempfile
import warnings

os.environ["HUNT_HOME"] = tempfile.mkdtemp()  # before hunt.case reads it
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], True)  # the Mac's disk is small: leave nothing behind
warnings.filterwarnings("ignore", message="Using `httpx` with")
from starlette.testclient import TestClient  # noqa: E402

from hunt import app as server, intake  # noqa: E402
from hunt.api2 import places  # noqa: E402
from hunt.case import Case  # noqa: E402

KNOWN = {"1700 W Washington St, Phoenix, AZ 85007": [{"lat": 33.44812, "lon": -112.0978, "label": "1700, West Washington Street, Phoenix, Maricopa County, Arizona, 85007, United States"}]}
async def named(q, near=None, country=None):
    return KNOWN.get(q, [])
places.geo.named = named

k = Case.create("Places check (fictional)", "")
intake.save_subject_file(k, {"addresses": [{"address": "1700 W Washington St, Phoenix, AZ 85007", "state": "AZ", "from": "01/2020", "to": "12/2026"},
                                           {"address": "9 Nowhere Ln, Faketown, AZ 85000", "state": "AZ"}], "source": "test"})
c = TestClient(server.make_app("t", 8130), base_url="http://127.0.0.1:8130", follow_redirects=False).__enter__()
c.get("/login?t=t")
a, b = c.get(f"/api/cases/{k.name}/places").json()["addresses"]
assert a["county"] == "Maricopa" and a["street_view"].endswith("viewpoint=33.448120,-112.097800") and a["from"] == "01/2020", a
assert a["aerial"] and all(x["url"].startswith("https://") for x in a["aerial"]), a["aerial"]
assert b["street_view"] is None and b["aerial"] == [] and b["map"].startswith("https://www.google.com/maps/search/?api=1&query=9%20Nowhere"), b
# she opens a look at an address, then says what she saw: kept once with the time, her words replaceable, shown on the next read
assert a["viewed"] is None
H = {"Origin": "http://127.0.0.1:8130"}
v = c.post(f"/api/cases/{k.name}/places/viewed", json={"address": a["address"]}, headers=H).json()
assert v["address"] == a["address"] and v["opened_at"] and v["her_words"] == "", v
w = c.post(f"/api/cases/{k.name}/places/viewed", json={"address": a["address"], "her_words": " A one-storey house with a white truck in the drive. "}, headers=H).json()
assert w["opened_at"] == v["opened_at"] and w["her_words"] == "A one-storey house with a white truck in the drive.", w
again = c.get(f"/api/cases/{k.name}/places").json()["addresses"]
assert again[0]["viewed"] == w and again[1]["viewed"] is None, again
assert c.post(f"/api/cases/{k.name}/places/viewed", json={}, headers=H).status_code == 400
empty = Case.create("No report (fictional)", "")
assert c.get(f"/api/cases/{empty.name}/places").json() == {"addresses": []}
c.__exit__(None, None, None)
print("ok")
