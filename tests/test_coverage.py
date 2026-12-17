"""Offline check of coverage: which source was asked about which seed, and what is left."""
from hunt import coverage

coverage.selftest()

# records owed per place: a second place added later (learned from a chosen account, or her answer) is owed its own sites
import atexit, os, shutil, tempfile  # noqa: E401,E402
os.environ["HUNT_HOME"] = tempfile.mkdtemp()
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)
import json  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402
c = Case.create("Coverage places")
c.add_seeds([Seed("name", "Kestrel Vane"), Seed("location", "Gainesville, FL")], typed=True)
one = coverage.records_owed(c)
assert len(one) == 1 and one[0]["state"] == "FL" and one[0]["sites"] > 0 and one[0]["searched"] == 0, one
c.db.execute("insert or replace into meta values ('records_searched', ?)", (json.dumps([{"url": one[0]["owed"][0]["url"]}]),))
c.add_seeds([Seed("location", "Tampa, FL")], sources={"Tampa, FL": "https://instagram.example/kestrel.vane/"})  # learned
two = coverage.records_owed(c)
assert len(two) == 2 and two[0]["searched"] == 1 and two[1]["searched"] <= 1 and two[1]["owed_n"] > 0, two
assert coverage.summary(c)["records"] == two
print("ok records owed:", [(x["state"], x["county"], x["sites"], x["owed_n"]) for x in two])
