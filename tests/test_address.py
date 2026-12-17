"""Possible address from the connected routes, offline, every person made up: a people-search page (the fake Hunt
browser), a licence row already in the case, the property roll (faked) by a relative's name; two routes agreeing make
the possible address, saved, seeded and given as a clue. A walled site is skipped, never handed to her."""

import asyncio
import json
import os
import tempfile
from datetime import date

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-address-")

from hunt import browser, peoplesearch  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.recordsmap import address  # noqa: E402
from hunt.seed import Finding, Seed  # noqa: E402
from hunt.sources import _bulk, businesses, licences, registries, voter  # noqa: E402

page = open("fixtures/extract/people_search.html").read()  # Dorian Vell, 38, 4410 E Example St, Tulsa; relatives
born = date.today().year - 38
ld = [{"@context": "https://schema.org", "@type": "Person", "name": "Dorian Vell", "birthDate": born,  # the same person
       "address": {"@type": "PostalAddress", "streetAddress": "4410 E Example St", "addressLocality": "Tulsa",
                   "addressRegion": "OK", "postalCode": "74135"},
       "homeLocation": {"@type": "Place", "address": [{"@type": "PostalAddress", "streetAddress": "5 Old Mill Rd",
                                                        "addressLocality": "Tulsa", "addressRegion": "OK"}]},
       "relatedTo": [{"@type": "Person", "name": "Dorian Vell", "address": {"@type": "PostalAddress",  # his father: nested
                      "streetAddress": "9 Nested Ln", "addressLocality": "Tulsa", "addressRegion": "OK"}}]},
      {"@type": "Person", "name": "Dorian Vell", "birthDate": born - 30,  # a namesake 30 years older
       "address": {"@type": "PostalAddress", "streetAddress": "77 Far Rd", "addressLocality": "Miami", "addressRegion": "FL"}}]
zaba = "<html><body>" + "".join(f'<script type="application/ld+json">{json.dumps(x)}</script>' for x in ld) + "</body></html>"


class _Page:
    def __init__(self, body): self.body = body
    async def wait_for_timeout(self, ms): pass
    async def inner_text(self, sel, timeout=0): return "Just a moment..." if self.body is None else "x" * 2000
    async def content(self): return self.body


class _Tab:
    def __init__(self, body): self.id, self.page = "t1", _Page(body)


async def fake_tab(platform=None, url=None): return _Tab({"FastPeopleSearch": page, "ZabaSearch": zaba}.get(platform))  # noqa: E302
async def fake_call(fn, *a, **k): return await fn(*a, **k)  # noqa: E302
async def none(seed, *a): return [], 0, ""  # noqa: E302


def owners(source, seed, tables):  # the roll: a relative owns the house the page lists; a namesake owns one elsewhere
    rows = {"Roland Vell": ("4410 E Example St", "Tulsa, OK"), "Dorian Vell": ("77 Far Rd", "Miami, FL")}
    if seed.value not in rows:
        return [], 1, ""
    a, loc = rows[seed.value]
    return [Finding("parcels", seed, "Tulsa County roll", f"https://roll.example/{seed.value}",
                    {"fullname": seed.value.upper(), "address": a, "location": loc, "homestead": True})], 1, ""

real = browser.tab, browser.call, licences.search, voter.search, businesses.search, registries.search, _bulk.search
browser.tab, browser.call = fake_tab, fake_call
peoplesearch.WALL_S = 0  # a fake check never clears: no wait
licences.search = voter.search = businesses.search = registries.search = none
_bulk.search = owners

c = Case.create("address")
c.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Tulsa, OK")])
c.set_details(subject_dob=f"{date.today().year - 38}-01-02")
c.add_finding(Finding("licences", Seed("name", "Dorian Vell"), "Oklahoma licence", "https://lic.example/1",
                      {"fullname": "DORIAN VELL", "licence_number": "OK1", "address": "4410 East Example Street",
                       "location": "Tulsa, OK"}))
c.add_finding(Finding("licences", Seed("name", "Dorian Vell"), "Texas licence", "https://lic.example/2",  # the name alone
                      {"fullname": "DORIAN VELL", "licence_number": "TX1", "address": "300 Nowhere Ave, Waco, TX"}))
c.db.commit()
got = asyncio.run(address.find(c))
browser.tab, browser.call, licences.search, voter.search, businesses.search, registries.search, _bulk.search = real

assert set(got["routes"]) == set(address.ROUTES) and all(r["ran"] for r in got["routes"].values()), got["routes"]
assert "3 walled" in got["routes"]["people_search"]["note"], got["routes"]["people_search"]
p = got["possible"]
assert p and p["key"] == "4410 EXAMPLE OK" and p["routes"] == ["people_search", "property", "records"], p
assert p["agreed"] == 4 and p["agreed_by"] == ["FastPeopleSearch", "ZabaSearch", "property rolls", "public records"], p
ps = [a for a in got["addresses"] if "people_search" in a["routes"]]
assert not any(a["key"].startswith(("9 NESTED", "77 FAR")) for a in ps), ps  # a relative's record, a namesake's: not his
assert any(a["key"] == "5 OLD OK" and not a["current"] for a in ps)  # a past address: kept, never the possible address
assert [x["year_of_birth"] for x in address.ld_people(zaba)] == [str(born), str(born - 30)]
assert address.agree([{"address": "1 Oak St, Tulsa, OK", "key": "1 OAK OK", "route": "people_search", "site": s, "url": "u",
                       "quote": "q"} for s in ("A", "B")])[0]["agreed_by"] == ["A", "B"]  # two sites agree
assert all(s["url"].startswith("https://") for s in p["sources"]), p["sources"]
assert not any(a["key"].startswith("300 NOWHERE") for a in got["addresses"])  # a common name alone is every namesake
assert not any(a["key"].startswith("77 FAR") and len(a["routes"]) > 1 for a in got["addresses"])  # one route: no agreement
assert json.loads(c.meta(address.KEY))["key"] == p["key"]
assert any(s.kind == "address" and "4410" in s.value for s in c.seeds())  # lock-in and the voter lookup use it now
cl = address.clue(c)
assert cl["type"] == "possible_address" and cl["weight"] == 6 and "4 public sources" in cl["quote"], cl
assert not any(w in cl["quote"].lower() for w in ("detected", "flagged", "automat", "hunt")), cl
assert address.key("212 S Sample Ave, Broken Arrow, OK 74012") == "212 SAMPLE OK"
print("ok")

# pages she opens herself in her own browser (the capture extension): the same reader and fit rule, and two sites agree
import tempfile as _t  # noqa: E402
from pathlib import Path  # noqa: E402

from hunt import extension  # noqa: E402

h = Case.create("address from her pages")
h.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Tulsa, OK")])
h.set_details(subject_dob=f"{born}-01-02")
h.db.commit()
d = Path(_t.mkdtemp())
(d / "zaba.html").write_text(zaba)
(d / "fps.html").write_text(page)
r1 = extension.add_page(h, "https://www.zabasearch.com/people/dorian+vell/oklahoma/", d / "zaba.html", None, d / "m1")
assert r1["people_search"]["addresses"] >= 1 and r1["people_search"]["possible"] is None, r1  # one site: not yet
r2 = extension.add_page(h, "https://www.fastpeoplesearch.com/name/dorian-vell_tulsa-ok", d / "fps.html", None, d / "m2")
p2 = json.loads(h.meta(address.KEY))
assert r2["people_search"]["possible"] and p2["key"] == "4410 EXAMPLE OK", (r2, p2)
assert p2["agreed"] == 2 and p2["agreed_by"] == ["FastPeopleSearch", "ZabaSearch"], p2
assert r1["people_search"]["agreed"] == 1 and r1["people_search"]["agreed_by"] == ["ZabaSearch"], r1  # one site so far
assert r2["people_search"]["agreed"] == 2 and r2["people_search"]["agreed_by"] == ["FastPeopleSearch", "ZabaSearch"], r2
assert r2["people_search"]["seeds"] >= 1  # the fitting listing's details as leads, as a pasted page gives
assert extension.add_page(h, "https://www.zabasearch.com/people/dorian+vell/oklahoma/", d / "zaba.html", None,
                          d / "m3")["people_search"]["possible"]  # the same page again: no double count, still agreed
assert len([x for x in json.loads(h.meta(address.HITS)) if x["url"].startswith("https://www.zabasearch")]) == 2  # current + past
assert extension.platform("https://www.zabasearch.com/people/x/") == "ZabaSearch"
print("ok her pages")

# a hometown in another state (his own video: "I grew up in Ocala"): its county counts like the typed city
from hunt.recordsmap import lockin  # noqa: E402

g = Case.create("grew up elsewhere")
g.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Austin, TX")])
g.set_details(subject_dob=f"{born}-01-02")
g.db.commit()
fl_rec = {"fullname": "DORIAN K VELL", "licence_number": "FL77", "location": "Ocala, FL", "address": "8 Silver Springs Blvd"}
assert not {"town", "county"} & set(lockin.score(lockin.subject(g), fl_rec)[1])  # before: Florida is nowhere in the case
assert lockin.add_hometown(g, "Ocala, FL", "I grew up in Ocala", "https://www.tiktok.com/@dv/video/1", "life_story")
assert not lockin.add_hometown(g, "ocala, fl")  # the same town twice is one hometown
assert lockin.hometowns(g) == ["Ocala, FL"]
assert "town" in lockin.score(lockin.subject(g), fl_rec)[1]  # after: Ocala agrees, as the typed city would
assert "county" in lockin.score(lockin.subject(g), {**fl_rec, "location": "Belleview, FL", "county": "Marion"})[1]  # its county

vrow = lambda vid, city, addr, county: "\t".join(  # noqa: E731  the Division's 38 columns, made up
    {0: county, 1: vid, 2: "VELL", 4: "DORIAN", 6: "N", 7: addr, 9: city, 11: "34470", 21: f"01/02/{born}",
     22: "01/02/2020", 28: "ACT"}.get(i, "") for i in range(38))
(voter.DIR / "FL").mkdir(parents=True, exist_ok=True)
(voter.DIR / "FL" / "MRN_20261016.txt").write_text(vrow("501", "OCALA", "8 Silver Springs Blvd", "MRN") + "\n")
(voter.DIR / "FL" / "DUV_20261016.txt").write_text(vrow("502", "JACKSONVILLE", "1 Bay St", "DUV") + "\n")
asyncio.run(voter.update("FL"))
hits, note = asyncio.run(address.records(g, lockin.subject(g)))
assert [h["key"] for h in hits] == ["8 SILVER FL"], (hits, note)  # the hometown county's voter, not Jacksonville's

moved = [{"@type": "Person", "name": "Dorian Vell", "birthDate": born,  # lives in Denver now; lived in Ocala
          "address": {"@type": "PostalAddress", "streetAddress": "40 Elm St", "addressLocality": "Denver", "addressRegion": "CO"},
          "homeLocation": {"@type": "Place", "address": [{"@type": "PostalAddress", "streetAddress": "8 Silver Springs Blvd",
                                                          "addressLocality": "Ocala", "addressRegion": "FL"}]}},
         {"@type": "Person", "name": "Dorian Vell", "birthDate": born,  # the same age, never anywhere the case knows
          "address": {"@type": "PostalAddress", "streetAddress": "3 Pine Rd", "addressLocality": "Boise", "addressRegion": "ID"}}]
html = "".join(f'<script type="application/ld+json">{json.dumps(x)}</script>' for x in moved)
ps, _ = address.page_hits(lockin.subject(g), "ZabaSearch", "https://www.zabasearch.com/x", html)
assert {h["key"] for h in ps} == {"40 ELM CO", "8 SILVER FL"}, ps  # known by his past address in the hometown
_bulk.search = lambda source, seed, tables: ([Finding("parcels", seed, "Florida property", "https://roll.example/m",
                                              {"fullname": "MARA VELL", "address": "8 Silver Springs Blvd", "location": "Ocala, FL"})], 1, "")
prop, _ = asyncio.run(address.property_(g, lockin.subject(g), ["Mara Vell"]))
_bulk.search = real[-1]
assert [h["key"] for h in prop] == ["8 SILVER FL"], prop  # a relative's parcel in the hometown's county counts
_, possible = address.settle(g, hits + ps + prop)
assert possible and possible["key"] == "8 SILVER FL" and possible["agreed"] == 3, possible
print("ok hometown")
