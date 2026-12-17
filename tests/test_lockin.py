"""Self-check for hunt/recordsmap/lockin.py (lock in an ID) and the ID readers' parsers. Offline; every person is made up."""

import os
from datetime import date
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)

from hunt.case import Case  # noqa: E402
from hunt.recordsmap import lockin, readers  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402
from hunt.sources import ids_boards, ids_bulk, ids_insurance, ids_national  # noqa: E402

ids_boards.selftest()
ids_national.selftest()
ids_insurance.selftest()
ids_bulk.selftest()
assert lockin.name_parts("QUILL, DORIAN A") == ("DORIAN", "A", "QUILL")
assert lockin.name_parts("Dorian A. Quill Jr") == ("DORIAN", "A", "QUILL")
assert lockin.long_date("2027-03-31") == "March 31, 2027"
assert "license" in readers.ANY_TYPES  # every state's free licence page goes to the source-finder

c = Case.create("lockin-test")
name = Seed("name", "Dorian A Quill")
c.add_seeds([name, Seed("location", "Ocala, FL"), Seed("dob", "1984-05-02")])


def add(url, **attrs):
    c.add_finding(Finding("licences", name, "Test board", url, attrs))


add("https://x/1", fullname="Dorian Quill", licence_number="111", location="Tampa, TX")  # name only, wrong state
assert lockin.lock_in(c) is None, "a name alone never locks"
add("https://x/2", fullname="QUILL, DORIAN B", licence_number="222", location="Ocala, FL")  # wrong middle initial
add("https://x/3", fullname="Dorian Quill", licence_number="333", location="Ocala, FL", year_of_birth="1990")  # wrong birth year
add("https://x/4", fullname="QUILL, DORIAN A", licence_number="RN444", location="Ocala, FL", licence="Registered nurse",
    issued="2019-03-02", expires="2027-03-31")
lock = lockin.lock_in(c)
assert lock and lock["identifier"] == "RN444" and lock["strength"] == "possible", lock  # an initial + town: possible
assert set(lock["agreed"]) == {"name", "middle initial", "town"}, lock["agreed"]
assert lock["quote"] == ("A public record (Test board) lists Dorian A Quill with licence number RN444 (Registered nurse) at "
                         "Ocala, FL, issued March 2, 2019, expires March 31, 2027."), lock["quote"]
assert "is " not in lock["quote"].replace("lists", "")  # describes, never says it is them
assert all(x["identifier"] != "333" for x in lockin.candidates(c)), "a birth year that disagrees is another person"
c.decide("https://x/4", "not him")
assert (lockin.lock_in(c) or {}).get("identifier") != "RN444", "her 'not him' takes the record out"

# rank's clue: an account repeating the record's employer
cl = lockin.clues({"business": "Example Marine", "location": "Ocala, FL", "url": "https://x/9", "site": "Board",
                   "address": None}, {"bio": "Captain at Example Marine"})
assert cl and cl[0]["type"] == "record_employer" and cl[0]["url"] == "https://x/9", cl
assert lockin.clues(None, {"bio": "x"}) == []
print("test_lockin ok")

# the case route the ui reads
import warnings  # noqa: E402
warnings.simplefilter("ignore")
from starlette.testclient import TestClient  # noqa: E402
from hunt import app as server  # noqa: E402
c.decide("https://x/4", "him")
tc = TestClient(server.make_app("t", 8128), base_url="http://127.0.0.1:8128", follow_redirects=False).__enter__()
tc.get("/login?t=t")
d = tc.get(f"/api/cases/{c.name}/id").json()
assert d["locked"]["identifier"] == "RN444" and "her own call" in d["locked"]["agreed"], d
assert isinstance(d["candidates"], list) and "needs_human" not in d, d  # no list of lookups for her
print("route ok")

# one pinning fact locks as "possible"; two namesakes tied on one site lock nothing
c2 = Case.create("lockin-test-2")
n2 = Seed("name", "Vell Dorian")
c2.add_seeds([n2, Seed("location", "Gainesville, FL")])
c2.add_finding(Finding("npi", n2, "NPI Registry", "https://x/a", {"fullname": "Vell Dorian", "npi": "1", "location": "Gainesville, FL"}))
l2 = lockin.lock_in(c2)
assert l2 and l2["strength"] == "possible" and l2["agreed"] == ["name", "town"], l2
c2.add_finding(Finding("npi", n2, "NPI Registry", "https://x/b", {"fullname": "Vell Dorian", "npi": "2", "location": "Gainesville, FL"}))
assert lockin.lock_in(c2)["identifier"] == "1", "a refresh that can't decide keeps the saved ID"
c5 = Case.create("lockin-test-5")
c5.add_seeds([n2, Seed("location", "Gainesville, FL")])
for u, i in (("https://x/c", "3"), ("https://x/d", "4")):
    c5.add_finding(Finding("npi", n2, "NPI Registry", u, {"fullname": "Vell Dorian", "npi": i, "location": "Gainesville, FL"}))
assert lockin.lock_in(c5) is None, "two namesakes in one town on one site"
print("ties ok")

p = tc.get(f"/api/cases/{c.name}/possible-id").json()
assert p["identifier"] == "RN444" and p["type"] == "Registered nurse" and p["state"] == "FL" and p["city"] == "Ocala" \
    and p["issued"] == "2019-03-02" and p["expires"] == "2027-03-31" and p["name"] == "QUILL, DORIAN A", p
import json as _json  # noqa: E402
assert _json.loads(c.meta("public_id"))["identifier"] == "RN444"
assert "town" in p["agreed"] and tc.get(f"/api/cases/{c5.name}/possible-id").json() == {}
print("possible-id ok")

# human checks: rare. A Georgia doctor found through NPI drops the Georgia medical board off her list.
c3 = Case.create("lockin-test-3")
n3 = Seed("name", "Vell Dorian")
c3.add_seeds([n3, Seed("location", "Macon, GA")])
before = [x["url"] for x in lockin.not_searched(c3)]
assert any("medicalboard.georgia" in u for u in before), before
c3.add_finding(Finding("npi", n3, "NPI Registry", "https://x/n", {"fullname": "Vell Dorian", "npi": "9", "location": "Macon, GA"}))
after = [x["url"] for x in lockin.not_searched(c3)]
assert not any("medicalboard.georgia" in u for u in after) and len(after) < len(before), (before, after)
print("not_searched ok", len(before), "→", len(after))

# boards whose whole roster Hunt reads without the check never reach her list
from hunt.recordsmap import entries  # noqa: E402
c4 = Case.create("lockin-test-4")
c4.add_seeds([Seed("name", "Vell Dorian"), Seed("location", "Austin, TX")])
assert not any("bon.texas.gov" in x["url"] for x in lockin.not_searched(c4)), "TX nursing is open data now"
assert lockin.human_free(next(e for e in entries() if "mbp.state.md.us/bpqapp" in e["url"]))
print("human-free ok")

# all through the run: her documents and her "him" calls feed the lock; it upgrades and never wipes
import json as _j  # noqa: E402
c6 = Case.create("lockin-test-6")
n6 = Seed("name", "Dorian Vell")
c6.add_seeds([n6])
c6.db.execute("insert or replace into meta values ('subject_file', ?)", (_j.dumps(
    {"name": "Dorian James Vell", "dob": "1988-05-14", "address": "4410 E Example St", "city": "Tampa", "state": "FL",
     "license": {"number": "V410-555-88-134-0", "state": "FL"}}),))
c6.add_finding(Finding("licences", n6, "Board", "https://x/e", {"fullname": "Dorian K Vell", "licence_number": "E1", "location": "Tampa, FL"}))
assert lockin.lock_in(c6) is None, "a different middle name than her card: ruled out"
c6.add_finding(Finding("licences", n6, "Board", "https://x/f", {"fullname": "Dorian J Vell", "licence_number": "F1", "location": "Tampa, FL"}))
l6 = lockin.lock_in(c6)
assert l6["identifier"] == "F1" and {"middle initial", "town"} <= set(l6["agreed"]), l6
c6.add_finding(Finding("ids_national", n6, "FINRA", "https://x/g", {"fullname": "Dorian James Vell", "crd": "77",
               "licence_number": "CRD 77", "address": "4410 E Example St", "location": "Tampa, FL"}))
l6b = lockin.lock_in(c6)
assert l6b["identifier"] == "77" and l6b["replaces"] == "F1" and "street address" in l6b["agreed"], l6b
c6.add_finding(Finding("github", n6, "GitHub", "https://x/acct", {"fullname": "Dorian Vell", "location": "Tampa, FL", "business": "Example Marine"}))
c6.decide("https://x/acct", "him")
c6.add_finding(Finding("licences", n6, "Board", "https://x/h", {"fullname": "Dorian Vell", "licence_number": "H1", "business": "Example Marine"}))
assert "employer" in next(x for x in lockin.candidates(c6) if x["identifier"] == "H1")["agreed"], "a confirmed account's employer counts"
kinds = {x["type"]: x["weight"] for x in lockin.doc_clues(c6, {"fullname": "Dorian J Vell", "dob": "1988-05-14",
         "address": "4410 E Example St"}, "https://x/acct2")}
assert kinds == {"doc_dob": 5, "doc_middle": 2, "doc_address": 5}, kinds
bad = {x["type"] for x in lockin.doc_clues(c6, {"fullname": "Dorian K Vell", "year_of_birth": "1970"}, "https://x/z")}
assert bad == {"doc_dob_conflict", "doc_middle_conflict"}, bad
assert lockin.doc_clues(c6, {"note": "V4105558813 40"}, "https://x/r")[0]["type"] == "doc_licence_number"
print("run-long lock ok")

# aliases from her documents (AKA, maiden name) count as the subject's name
c7 = Case.create("lockin-test-7")
n7 = Seed("name", "Rosa Marquez")
c7.add_seeds([n7, Seed("location", "Sacramento, CA")])
c7.db.execute("insert or replace into meta values ('subject_file', ?)", (_j.dumps({"name": "Rosa Elena Marquez", "aliases": ["Delgado", "Rosie Marquez"]}),))
c7.add_finding(Finding("licences", n7, "Board", "https://x/m", {"fullname": "Rosa E Delgado", "licence_number": "M1", "location": "Sacramento, CA"}))
assert lockin.lock_in(c7)["identifier"] == "M1", "a maiden name from her file matches"
print("aliases ok")

# her answer on the card is saved with the case
P = {"origin": "http://127.0.0.1:8128"}
c8 = Case.create("lockin-test-8")
n8 = Seed("name", "Vell Dorian")
c8.add_seeds([n8, Seed("location", "Gainesville, FL")])
c8.add_finding(Finding("npi", n8, "NPI Registry", "https://x/p1", {"fullname": "Vell Dorian", "npi": "11", "location": "Gainesville, FL"}))
c8.add_finding(Finding("licences", n8, "Board", "https://x/p2", {"fullname": "Vell Dorian", "licence_number": "L2", "location": "Gainesville, FL"}))
assert tc.get(f"/api/cases/{c8.name}/possible-id").json()["decision"] is None
k = tc.post(f"/api/cases/{c8.name}/possible-id", json={"decision": "keep"}, headers=P).json()
assert k["identifier"] == "11" and k["decision"] == "keep", k
n = tc.post(f"/api/cases/{c8.name}/possible-id", json={"decision": "not it"}, headers=P).json()
assert n["identifier"] == "L2" and n["decision"] is None, n
assert tc.post(f"/api/cases/{c8.name}/possible-id", json={"decision": "maybe"}, headers=P).status_code == 400
print("possible-id answer ok")

# mugshot coverage: every county the subject or a relative lived in
from hunt import recordsmap as _rm  # noqa: E402
c9 = Case.create("lockin-test-9")
c9.add_seeds([Seed("name", "Vell Dorian")])
c9.db.execute("insert or replace into meta values ('subject_file', ?)", (_j.dumps({"address": "1 Main St", "city": "Orlando", "state": "FL",
    "addresses": [{"address": "2 Elm St", "city": "Lakeland", "state": "FL"}],
    "relatives": [{"name": "Ana Dorian", "addresses": ["3 Oak Ave, Marietta, GA 30060"]}]}),))
cov = _rm.mugshot_coverage(c9)
assert set(cov) >= {"Orange County, FL", "Polk County, FL"} and all(v in ("searched", "free source", "no free source",
       "state law restricts booking photos", "no online roster") for v in cov.values()), cov
assert _j.loads(c9.meta("mugshot_coverage")) == cov
print("mugshot coverage ok", len(cov), "places")

# her calls are found whatever the url's case or trailing slash (decide() stores urls normalised)
c10 = Case.create("lockin-test-10")
c10.add_seeds([Seed("name", "Vell Dorian"), Seed("location", "Gainesville, FL")])
c10.add_finding(Finding("licences", Seed("name", "Vell Dorian"), "Board", "https://Records.example/Lic/ROC-1",
                        {"fullname": "Vell Dorian", "licence_number": "ROC-1", "location": "Gainesville, FL"}))
c10.decide("https://Records.example/Lic/ROC-1", "not him")
assert lockin.lock_in(c10) is None, "her not-him holds on a mixed-case url"
print("normalised decisions ok")

# first pass: name + age + Orlando: a record in Winter Park (same county) with the right birth year locks; then the
# voter roll and the radio licence at its address link to it
c11 = Case.create("lockin-test-11")
n11 = Seed("name", "Dorian Vell")
c11.add_seeds([n11, Seed("age", str(date.today().year - 2002)), Seed("location", "Orlando, FL")])
c11.add_finding(Finding("licences", n11, "Florida licence (DBPR)", "https://x/fl", {"fullname": "VELL, DORIAN K", "licence_number": "CGC1",
                "year_of_birth": "2002", "location": "Winter Park, FL", "address": "12 Lake Ave"}))
c11.add_finding(Finding("licences", n11, "Board", "https://x/old", {"fullname": "Dorian Vell", "licence_number": "X9", "year_of_birth": "1961", "location": "Tampa, FL"}))
c11.add_finding(Finding("voter", n11, "Florida voter roll", "https://x/v", {"fullname": "Dorian K Vell", "voter_id": "V1", "dob": "2002-04-01",
                "address": "12 Lake Ave", "location": "Winter Park, FL"}))
c11.add_finding(Finding("licences", n11, "FCC amateur", "https://x/fcc", {"fullname": "Dorian K Vell", "callsign": "KQ4X", "address": "12 Lake Ave Apt 2"}))
l11 = lockin.lock_in(c11)
assert l11 and l11["identifier"] in ("CGC1", "V1") and {"age", "county"} & set(l11["agreed"]), l11
links = lockin.same_person(c11)
assert set(links) == {"https://x/fl", "https://x/v", "https://x/fcc"}, links  # never the 1961 namesake
print("first pass ok", l11["identifier"], l11["agreed"], len(links), "linked")

# rank's hometown ("Ocala, Florida"): its town counts, never the word Florida
c12 = Case.create("lockin-test-12")
n12 = Seed("name", "Vell Dorian")
c12.add_seeds([n12, Seed("location", "Austin, TX")])
c12.db.execute("insert or replace into meta values ('hometown', ?)", (_j.dumps({"place": "Ocala, Florida", "read": "Ocala, FL"}),))
c12.add_finding(Finding("licences", n12, "Board", "https://x/h1", {"fullname": "Vell Dorian", "licence_number": "H1", "location": "Tampa, Florida"}))
assert lockin.lock_in(c12) is None, "a record in Florida isn't in the hometown"
c12.add_finding(Finding("licences", n12, "Board", "https://x/h2", {"fullname": "Vell Dorian", "licence_number": "H2", "location": "Ocala, FL"}))
assert lockin.lock_in(c12)["identifier"] == "H2"
print("hometown ok")

# rank's speed: one subject per build, the same clues, no reads per account
import time as _t  # noqa: E402
sub6 = lockin.subject(c6)
a6 = {"fullname": "Dorian J Vell", "dob": "1988-05-14", "address": "4410 E Example St"}
assert lockin.doc_clues(c6, a6, "u", subject=sub6) == lockin.doc_clues(c6, a6, "u")
t0 = _t.perf_counter()
for _ in range(1000):
    lockin.doc_clues(c6, a6, "u", subject=sub6)
assert _t.perf_counter() - t0 < 0.5, _t.perf_counter() - t0
print("doc_clues with one subject: 1,000 accounts in", round(_t.perf_counter() - t0, 3), "s")
