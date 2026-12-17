"""Speed and outcome of lock-in on a case the size of the owner's self-test (made-up people only): name + age + Orlando, about
1,000 findings (261 licence rows of namesakes, 69 national rows, 680 accounts), one true record in the same county.
Prints the seconds lock_in and same_person take and what each record becomes.

    uv run python scripts/lockin_speed.py
"""

import os
import random
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-lockin-speed-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hunt.case import Case  # noqa: E402
from hunt.recordsmap import lockin  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402

rng = random.Random(3)
TOWNS = ["Tampa, FL", "Miami, FL", "Jacksonville, FL", "Ocala, FL", "Austin, TX", "Macon, GA", "Toledo, OH", "Mesa, AZ"]
born = date.today().year - 24
c = Case.create("speed")
name = Seed("name", "Dorian Vell")
c.add_seeds([name, Seed("age", "24"), Seed("location", "Orlando, FL")])
t0 = time.perf_counter()
for i in range(261):  # namesakes across the licence tables: other towns, other birth years, some with neither
    a = {"fullname": f"Dorian {rng.choice(['', 'A ', 'J ', 'M '])}Vell", "licence_number": f"L{i}", "location": rng.choice(TOWNS)}
    if rng.random() < .5:
        a["year_of_birth"] = str(rng.choice([y for y in range(1950, 2004) if abs(y - born) > 1]))
    c.add_finding(Finding("licences", name, "licence table", f"https://bench.example/lic/{i}", a))
for i in range(69):
    c.add_finding(Finding("ids_national", name, "FINRA", f"https://bench.example/nat/{i}",
                          {"fullname": "Dorian Vell", "crd": str(i), "location": rng.choice(TOWNS)}))
for i in range(680):  # accounts: no identifier, never a lock, but read on every pass
    c.add_finding(Finding("maigret", Seed("username", f"dv{i}"), "site", f"https://bench.example/acct/{i}",
                          {"fullname": "Dorian Vell", "bio": "hello"}))
true = {"fullname": "VELL, DORIAN K", "licence_number": "CGC1", "year_of_birth": str(born), "location": "Winter Park, FL",
        "address": "12 Lake Ave"}
c.add_finding(Finding("licences", name, "Florida licence (DBPR)", "https://bench.example/true", true))
c.add_finding(Finding("voter", name, "Florida voter roll", "https://bench.example/voter",
                      {"fullname": "Dorian K Vell", "voter_id": "V1", "dob": f"{born}-04-01", "address": "12 Lake Ave",
                       "location": "Winter Park, FL"}))
c.add_finding(Finding("licences", name, "FCC amateur", "https://bench.example/fcc",
                      {"fullname": "Dorian K Vell", "callsign": "KQ4X", "address": "12 Lake Ave Apt 2"}))
n = len(c.rows("select id from findings"))
print(f"{n} findings written in {time.perf_counter() - t0:.1f} s")

t = time.perf_counter()
lock = lockin.lock_in(c)
t_lock = time.perf_counter() - t
t = time.perf_counter()
links = lockin.same_person(c)
t_link = time.perf_counter() - t
cands = lockin.candidates(c)
print(f"lock_in: {t_lock:.2f} s → {lock and lock['identifier']} ({lock and lock['strength']}; agreed: {lock and ', '.join(lock['agreed'])})")
print(f"same_person: {t_link:.2f} s → {len(links)} records linked: " + "; ".join(sorted(set(links.values()))))
print(f"records with a number: {len(cands)} kept, {sum(1 for x in cands if x['score'] >= 2)} that could lock; "
      f"namesakes ruled out by birth year: {n - 680 - len(cands)}")
