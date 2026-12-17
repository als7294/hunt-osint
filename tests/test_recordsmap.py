"""Self-check for hunt/recordsmap: the loader, normaliser, lookup and platform reading. Offline."""

from hunt import recordsmap as rm

assert len(rm.entries()) > 1000
assert all(e["access"] in rm.ACCESS for e in rm.entries())
assert rm.normalise({"state": "fl", "county": "Marion County", "access": "unknown"})["county"] == "Marion"
assert rm.normalise({"state": "fl", "access": "unknown"})["access"] == "none"
marion = rm.lookup("FL", "Marion")
assert marion[0]["county"] == "Marion" and any(not e["county"] for e in marion), marion[:2]
assert all(e["type"] == "court" for e in rm.lookup("fl", "marion county", "court"))
assert rm.platform('<script src="/LandmarkWeb/scripts/x.js">') == "Landmark Web"
assert rm.platform("", "https://qpublic.schneidercorp.com/Application.aspx?AppID=1") == "qPublic/Schneider"
assert rm.human_check("<title>Just a moment...</title>") and not rm.human_check("<title>Clerk of Court</title>")
assert rm.county_of("Ocala, Marion County, FL", "FL") == "Marion"
assert rm.county_of("Miami, FL", "FL") == "Miami-Dade" and rm.county_of("Hialeah", "FL") == "Miami-Dade"  # a town: GeoNames' county
assert rm.county_of("Coral Gables, FL 33134", "FL") == "Miami-Dade" and rm.county_of("Ocala, FL", "FL") == "Marion"
assert rm.county_of("Nowhere Special, FL", "FL") is None
p = rm.for_place("FL", "Marion")
assert set(p) == {"free", "paid", "blocked"} and sum(map(len, p.values())) == len(marion)
print("ok")

# mugshots: a free inmate/offender source is flagged photo; FL Dept. of Corrections is one
import os, tempfile  # noqa: E402
os.environ.setdefault("HUNT_HOME", tempfile.mkdtemp())
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, os.environ["HUNT_HOME"], ignore_errors=True)
assert rm.has_photo({"type": "inmate", "access": "free", "name": "County Jail inmate search", "returns": "name, booking photo"})
assert not rm.has_photo({"type": "property", "access": "free", "name": "Property Appraiser", "returns": "owner, value"})
assert not rm.has_photo({"type": "inmate", "access": "paid", "name": "x", "returns": ""})  # not free
fdc = [m for m in rm.mugshot_sources("FL") if "Corrections" in m["name"]]
assert fdc and fdc[0]["type"] == "inmate", rm.mugshot_sources("FL")
assert all(e["photo"] in (True, False) for e in rm.entries())

# reference_photo_leads only when the case has name + DOB
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402
c = Case.create("mug")
c.add_seeds([Seed("name", "Dorian Vell"), Seed("location", "Ocala, FL")])
assert rm.reference_photo_leads(c) == []  # no DOB yet
c.add_seeds([Seed("dob", "1994-04-23")])
leads = rm.reference_photo_leads(c)
assert leads and any("Corrections" in l["name"] for l in leads) and "booking photo" in leads[0]["note"], leads

# nationwide: places_in reads state + county from several address strings; relatives' cities are covered too
pairs = rm.places_in(["12 Oak St, Marion County, FL 34470", "Austin, TX", "nothing here", "Georgia"])
assert ("FL", "Marion") in pairs and ("TX", "Travis") in pairs and ("GA", None) in pairs, pairs
assert rm.places_in(["Ocala, FL"]) == [("FL", "Marion")]  # a city: its county from GeoNames
# a relative in another state pulls that state's sources in via the `places` arg
c.add_seeds([Seed("address", "500 Main St, Ocala, FL")])
wide = rm.reference_photo_leads(c, places=["Nashville, TN"])
assert any(l["name"].startswith("FL") or l.get("county") for l in wide)  # FL still there
print("ok mugshots")

# a custody-only locator is not a photo source; laws and confirmed no-roster counties are facts, not sources
assert not rm.has_photo({"type": "inmate", "access": "free", "name": "Inmate locator", "returns": "custody status; no booking photo"})
wa = rm.photo_facts([("WA", None)])
assert any(f["kind"] == "booking_photo_law" and "doesn't publish booking photos" in f["text"] for f in wa), wa
nj = rm.photo_facts([("NJ", "Camden")])
assert any(f["kind"] == "no_booking_photos" and f["county"] == "Camden" for f in nj), nj
assert all(not e["photo"] for e in rm.entries() if e["type"] in rm.FACT_TYPES)
assert not any(i["type"] in rm.FACT_TYPES for b in rm.for_place("NJ", "Camden").values() for i in b)  # never listed as a site
print("ok facts")

# a records-map run is kept on the case for her report (meta records_searched), merged by url
import json  # noqa: E402
cs = Case.create("records searched")
run1 = {"free": [{"type": "court", "name": "Clerk A", "url": "https://a.test", "results": {"rows": []}},
                 {"type": "property", "name": "No reader", "url": "https://b.test"}]}
rm.save_run(cs, "fl", "Marion", run1)
rm.save_run(cs, "fl", "Marion", {"free": [{"type": "court", "name": "Clerk A", "url": "https://a.test",
                                          "results": {"rows": [], "needs_human": "https://a.test"}}]})
kept = json.loads(cs.meta("records_searched"))
assert kept == [{"state": "FL", "county": "Marion", "type": "court", "name": "Clerk A", "url": "https://a.test",
                 "results": {"rows": [], "needs_human": "https://a.test"}}], kept
print("ok records searched")

# the source-finder: any free name-search page is searched through its own form, its recipe learned once per site
import asyncio  # noqa: E402
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402

from hunt import websearch  # noqa: E402
from hunt.recordsmap import finder, readers  # noqa: E402
finder.GAP_S = 0  # the live pacing (one request per site per minute) is not for a local test server
finder.IDLE_MS = 1500  # local pages go quiet at once; a page that never does (search_modes.html) needn't hold the test 8 s a step
finder.FORM_MS = 2000  # late_form.html draws its form at 1.5 s

assert finder.learn([{"id": "q", "label": "Case number"}, {"name": "LastName", "form": 0}, {"name": "FirstName", "form": 0}]) == \
    {"last": '[name="LastName"]', "first": '[name="FirstName"]'}
assert finder.learn([{"id": "partyName", "placeholder": "Last, First"}]) == {"full": "#partyName", "order": "last, first"}
assert finder.learn([{"id": "ownerName", "label": "Owner name"}]) == {"full": "#ownerName"}
assert finder.learn([{"id": "parcel"}, {"name": "zip"}, {"id": "username"}]) is None  # no name search here
assert finder.learn([{"name": "systemUser_firstName", "aria": "First Name"}, {"name": "systemUser_lastName", "aria": "Last Name"}]) == \
    {"last": '[name="systemUser_lastName"]', "first": '[name="systemUser_firstName"]'}  # "user" in a field name is not a login
assert finder.learn([{"id": "qs", "placeholder": "Search by Parcel Number (PIN), Owner, Property Address, AIN"}]) == {"full": "#qs"}
assert finder.learn([{"id": "kw", "placeholder": "Address or Street Name (Ex: 25 Main)"}]) is None  # a street's name
assert finder.moved([{"text": "here", "href": "https://new.test/search"}], "If you are not automatically redirected, click here", "https://a.test/") == "https://new.test/search"
assert finder.moved([{"text": "redirect", "href": "/go", "refresh": True}], "", "https://a.test/x") == "https://a.test/go"
assert finder.moved([{"text": "Home", "href": "/"}], "Welcome to the county", "https://a.test/x") is None
# a site that never answers, and ignores being cancelled (a browser stuck closing), never holds the caller past its limit
real_run = finder._run


async def stuck(entry, name):
    try:
        await asyncio.sleep(3600)  # no answer
    finally:
        await asyncio.sleep(3600)  # and closing its browser hangs too, until a second cancel (the run's own shutdown)


async def two_sites():
    import time as _t
    t0 = _t.monotonic()
    got = await finder.run({"url": "https://stuck.test/"}, "Dorian Quill", limit=0.5)
    return got, _t.monotonic() - t0
finder._run = stuck
got, took = asyncio.run(two_sites())
finder._run = real_run
assert got["error"].startswith("no answer within") and took < 2, (got, took)
assert finder.fits(["SMITH, JORDAN", "2021"], "Smith") and not finder.fits(["SMITHSON, A"], "Smith")
assert readers.for_entry({"type": "court", "access": "free", "url": "https://clerk.test/search"}) == "Any name search"
assert readers.for_entry({"type": "ucc", "access": "free", "url": "https://x.test"}) is None  # not a person search
assert readers.for_entry({"type": "court", "access": "paid", "url": "https://x.test"}) is None
assert readers.for_entry({"type": "court", "url": "https://x.test/LandmarkWeb/Home/Index"}) == "Landmark Web"

real_ws = websearch.search
async def fake_ws(qs, results=10):  # noqa: E302
    return {q: [{"title": "Clerk of Court - Case Search", "url": "https://www.examplecountyclerk.gov/search", "snippet": ""},
                {"title": "Find anyone", "url": "https://www.truepeoplesearch.com/x", "snippet": ""},
                {"title": "Blog", "url": "https://someblog.com/court", "snippet": ""}] for q in qs}
websearch.search = fake_ws
got = asyncio.run(finder.discover("FL", "Marion", "court"))
websearch.search = real_ws
assert [g["url"] for g in got] == ["https://www.examplecountyclerk.gov/search"] and got[0]["reader"] == "Any name search", got

PAGE = b"""<html><body><form action="/results"><label for="ln">Last Name</label><input id="ln" name="ln">
<label for="fn">First Name</label><input id="fn" name="fn"><input type="submit"></form></body></html>"""
RESULTS = b"""<html><body><table><tr><th>Party</th><th>DOB</th><th>Case</th></tr>
<tr><td>QUILL, DORIAN</td><td>03/14/1990</td><td>2019-CC-1 Ocala, FL</td></tr>
<tr><td>QUILLEN, MAX</td><td>01/01/1950</td><td>2001-CA-9</td></tr></table></body></html>"""


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("content-type", "text/html")
        self.end_headers()
        self.wfile.write(RESULTS if self.path.startswith("/results?ln=Quill&fn=Dorian") else PAGE)
    def log_message(self, *a): pass  # noqa: E301


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}/search"
r = asyncio.run(finder.run({"url": url, "type": "court"}, "Dorian Quill"))
assert [x["cells"][0] for x in r["rows"]] == ["QUILL, DORIAN"], r  # only the row with the surname as a word
assert finder.recipe("127.0.0.1")["last"] == "#ln" and finder.recipe("127.0.0.1")["worked"] == 1
assert r["shot"][:4] == b"\x89PNG"  # the results page as it showed, for her records exhibit
r = asyncio.run(finder.run({"url": url, "type": "court"}, "Dorian Quill"))  # the kept recipe runs again
assert len(r["rows"]) == 1 and finder.recipe("127.0.0.1")["worked"] == 2

# a kept recipe whose box is gone (the site changed) is learned again
finder.keep("127.0.0.1", {"last": "#gone", "url": url, "worked": 5})
r = asyncio.run(finder.run({"url": url, "type": "court"}, "Dorian Quill"))
assert len(r["rows"]) == 1 and finder.recipe("127.0.0.1")["last"] == "#ln", (r, finder.recipe("127.0.0.1"))
srv.shutdown()

# fixture pages of common county platforms (fixtures/records): each one's name boxes found, or none
from pathlib import Path  # noqa: E402
FIX = Path(__file__).parent.parent / "fixtures" / "records"


class F(BaseHTTPRequestHandler):
    def _send(self, body):
        self.send_response(200)
        self.send_header("content-type", "text/html")
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):  # noqa: E301
        page = self.path.strip("/").split("?")[0]
        if page == "api_owners":  # a search app's own JSON feed
            body = b'{"Total": 2, "Items": [{"Owner": "QUILL DORIAN", "Site": "100 FICTION AVE", "City": "Ocala"},' \
                   b' {"Owner": "QUILLEN MAX", "Site": "9 ELM ST"}]}' if "Quill" in self.path else b'{"Total": 0, "Items": []}'
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            return self.wfile.write(body)
        if page == "results_btn":  # only the Search button's own post-back searches
            return self._send(RESULTS if "btnSearch=Search" in self.path and "Quill" in self.path else b"<html><body>Web Inquiry</body></html>")
        if page == "results_wants":
            return self._send(b"<html><body><h1>Case search</h1><p>Please select a court location.</p></body></html>")
        if page == "results_range":  # nothing without the date range; the birth date must stay empty
            ok = "from=01%2F01%2F1900" in self.path and "dob=&" in self.path + "&" and "name=Quill+Dorian" in self.path
            return self._send(b"<html><body><table><tr><td><table><tr><td>QUILL DORIAN</td><td>Deed</td></tr></table></td></tr>"
                              b"</table></body></html>" if ok else b"<html><body>A date range is required.</body></html>")
        if page == "results_list":  # a list, not a table; nothing until a district is chosen
            ok = "district=all" in self.path and "Quill" in self.path
            return self._send(b"<html><body><h2>Results for QUILL DORIAN</h2><ul><li>QUILL DORIAN - Deed - 03/14/2019</li>"
                              b"<li>QUILLEN MAX - Lien</li></ul></body></html>" if ok else b"<html><body>Pick a district</body></html>")
        self._send(RESULTS if page == "results" and "Quill" in self.path else (FIX / page).read_bytes())
    def do_POST(self):  # noqa: E301
        n = int(self.headers.get("content-length") or 0)
        self._send(RESULTS if "Quill" in self.rfile.read(n).decode() else b"<html>none</html>")
    def log_message(self, *a): pass  # noqa: E301


fs = ThreadingHTTPServer(("127.0.0.1", 0), F)
threading.Thread(target=fs.serve_forever, daemon=True).start()
base = f"http://localhost:{fs.server_port}"
want = {"aspnet_webforms.html": {"last": "#ctl00_Main_txtLastName", "first": "#ctl00_Main_txtFirstName"},
        "one_box.html": {"full": "#txtOwner", "order": "last, first"},
        "disclaimer.html": {"last": '[name="surname"]', "first": '[name="given"]'},
        "accept_caps.html": {"last": '[name="lastName"]', "first": '[name="firstName"]'},
        "app_search.html": {"full": "#propertyOwnerInput"},
        "search_modes.html": {"full": "#propertyOwnerInput", "mode": 'input[name="propertySearchType"][value="propertySearchOwnerName"]'}}
for page, rec in want.items():
    import shutil as _sh  # noqa: E402
    _sh.rmtree(finder._home(), ignore_errors=True)  # one host for every fixture: learn each fresh
    r = asyncio.run(finder.run({"url": f"{base}/{page}", "type": "court"}, "Dorian Quill"))
    kept = finder.recipe("localhost")
    assert {k: kept.get(k) for k in rec} == rec and [x["cells"][0] for x in r["rows"]] == ["QUILL, DORIAN"], (page, r, kept)
_sh.rmtree(finder._home(), ignore_errors=True)
r = asyncio.run(finder.run({"url": f"{base}/list_results.html", "type": "official_records"}, "Dorian Quill"))
assert [x["text"] for x in r["rows"]] == ["QUILL DORIAN - Deed - 03/14/2019"], r  # a list, the echo line left out; district "All"
_sh.rmtree(finder._home(), ignore_errors=True)
r = asyncio.run(finder.run({"url": f"{base}/date_range.html", "type": "official_records"}, "Dorian Quill"))
assert [x["cells"][0] for x in r["rows"]][:1] == ["QUILL DORIAN"], r  # the widest date range filled, the birth date left alone
_sh.rmtree(finder._home(), ignore_errors=True)
r = asyncio.run(finder.run({"url": f"{base}/app_json.html", "type": "property"}, "Dorian Quill"))
assert [x["text"] for x in r["rows"]] == ["QUILL DORIAN | 100 FICTION AVE | Ocala"], r["rows"]  # read from the app's own data feed
_sh.rmtree(finder._home(), ignore_errors=True)
r = asyncio.run(finder.run({"url": f"{base}/aspnet_button.html", "type": "official_records"}, "Dorian Quill"))
assert [x["cells"][0] for x in r["rows"]] == ["QUILL, DORIAN"], r.get("rows")  # its own Search button, not Clear, not a bare submit
_sh.rmtree(finder._home(), ignore_errors=True)
r = asyncio.run(finder.run({"url": f"{base}/wants_more.html", "type": "court"}, "Dorian Quill"))
assert r["error"] == "the page wants more than a name: Please select a court location." and not r["rows"], r  # never a silent 0
_sh.rmtree(finder._home(), ignore_errors=True)  # the Salesforce Experience family (NM RLD, IA, DC Health, MO MOPRO): shadow DOM
r = asyncio.run(finder.run({"url": f"{base}/salesforce_lwr.html", "type": "license"}, "Dorian Quill"))
row = (r.get("rows") or [{}])[0]
assert {k: row.get(k) for k in ("fullname", "licence_number", "profession", "status", "expires", "location")} == {
    "fullname": "QUILL, DORIAN", "licence_number": "RN 1001", "profession": "Registered Nurse", "status": "Active",
    "expires": "01/31/2028", "location": "Ocala"}, r  # every column named, the empty action columns dropped
kept = finder.recipe("localhost")
assert kept["full"] == '[name="LicenseHolderName"]' and "Licensee Name" in kept["mode"], kept  # never the generated id
_sh.rmtree(finder._home(), ignore_errors=True)
r = asyncio.run(finder.run({"url": f"{base}/visible_captcha.html", "type": "court"}, "Dorian Quill"))
assert r.get("needs_human") and not r["rows"], r  # a challenge on screen: marked, never touched
assert finder.label({"MUSW__License_Number__c": "X1", "Contact_Name__c": "Dorian Quill", "MUSW__Status__c": "Active",
                     "Board__c": "Nursing", "City__c": "Ocala"}) == {"licence_number": "X1", "fullname": "Dorian Quill",
                     "status": "Active", "profession": "Nursing", "location": "Ocala"}  # a Salesforce feed's field names
assert finder._sel({"id": "input-13", "name": "LicenseHolderName"}) == '[name="LicenseHolderName"]'
assert finder._sel({"id": "txtOwner", "name": "owner"}) == "#txtOwner"
lic = Case.create("salesforce rows")
lic.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
row_out = {"free": [{"type": "license", "name": "Made-up licence search", "url": f"{base}/salesforce_lwr.html",
                     "results": {"rows": [row], "url": f"{base}/salesforce_lwr.html"}}]}
rm.save_run(lic, "FL", None, row_out)
rm.save_run(lic, "FL", None, row_out)  # saved twice: one record
got = lic.rows("select url, attrs from findings where source = 'records'")
assert len(got) == 1 and json.loads(got[0]["attrs"])["licence_number"] == "RN 1001", got
from hunt.recordsmap import lockin as _lk  # noqa: E402
assert _lk.lock_in(lic, save=False)["identifier"] == "RN 1001"  # name + town: the licence row locks in

# backlog 5: results pages saved before a rule existed are read again when the ID is checked (made-up people)
old = Case.create("saved earlier")
old.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
old.db.execute("insert or replace into meta values ('records_searched', ?)", (json.dumps([
    {"state": "FL", "type": "license", "name": "Board A", "url": "https://a.test/search", "results": {"url": "https://a.test/r",
     "rows": [{"cells": ["Dorian", "Quill", "ME 4471", "Ocala"],
               "fields": {"First Name": "Dorian", "Last Name": "Quill", "License #": "ME 4471", "City": "Ocala"}}]}},
    {"state": "FL", "type": "license", "name": "Board B", "url": "https://b.test/search", "results": {"url": "https://b.test/r",
     "rows": [{"cells": ["QUILL, DORIAN", "RN884213", "Active", "32601", "01/31/2028"]},  # no header: the one number-shaped cell
              {"cells": ["QUILL, DORIAN P", "RN884214", "LPN5512", "Tampa"]}]}},  # two numbers: can't tell which, nothing
    {"state": "FL", "type": "court", "name": "Clerk", "url": "https://c.test/search", "results": {"rows": []}}]),))
assert rm.records_pass(old) == 2 and rm.records_pass(old) == 0  # once each
got = {json.loads(r["attrs"])["licence_number"]: json.loads(r["attrs"])["fullname"] for r in old.rows("select attrs from findings")}
assert got == {"ME 4471": "Dorian Quill", "RN884213": "QUILL, DORIAN"}, got
assert rm._guess({"cells": ["Quill, Dorian", "32601", "(352) 555-0101", "2019-03-02", "12"]}, "QUILL") == {}  # zip, phone, date, count
fresh = Case.create("saved earlier, checked")
fresh.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL")])
fresh.db.execute("insert or replace into meta values ('records_searched', ?)", (old.meta("records_searched"),))
assert _lk.lock_in(fresh)["identifier"] == "ME 4471"  # the check itself runs the pass: name + town locks
assert len(fresh.rows("select 1 from findings where source = 'records'")) == 2

# backlog 8: a confirmed hometown is a second place for the records map and the ID score (made-up person)
ht = Case.create("hometown second state")
ht.add_seeds([Seed("name", "Dorian Quill"), Seed("location", "Ocala, FL"), Seed("dob", "1990-05-01")])
_lk.add_hometown(ht, "Boise, ID", "grew up in Boise", "https://example.test/p/1")
assert ("ID", "Ada") in rm.case_places(ht) and ("FL", "Marion") in rm.case_places(ht), rm.case_places(ht)
sub = _lk._subject(ht)
assert _lk.score(sub, {"fullname": "Dorian Quill", "location": "Boise, ID", "year_of_birth": "1990"})[0] >= _lk.LOCK  # an old licence there
assert _lk.score(sub, {"fullname": "Dorian Quill", "location": "Reno, NV", "year_of_birth": "1990"})[0] < _lk.LOCK  # a namesake elsewhere
_sh.rmtree(finder._home(), ignore_errors=True)
r = asyncio.run(finder.run({"url": f"{base}/no_search.html", "type": "court"}, "Dorian Quill"))
assert r["error"] == "no name search on this page" and finder.recipe("localhost")["none"], r
fs.shutdown()
r = asyncio.run(finder.run({"url": f"{base}/no_search.html", "type": "court"}, "Dorian Quill"))  # server gone: not reopened
assert r["error"] == "no name search on this page", r

# the page settles after each step: a mode that reloads the page from the server, a form drawn late by the page's scripts
async def settle_checks():
    from playwright.async_api import async_playwright
    srv2 = ThreadingHTTPServer(("127.0.0.1", 0), F)
    threading.Thread(target=srv2.serve_forever, daemon=True).start()
    out = {}
    async with async_playwright() as pw:
        b = await pw.chromium.launch(headless=True)
        for page in ("reload_mode.html", "late_form.html"):
            p = await b.new_page()
            await p.goto(f"http://127.0.0.1:{srv2.server_port}/{page}", wait_until="load")
            out[page] = await finder.inspect(p)
        await b.close()
    srv2.shutdown()
    return out
sc = asyncio.run(settle_checks())  # noqa: E305
assert sc["reload_mode.html"][0] and sc["reload_mode.html"][0]["last"] == "#ln", sc  # the boxes on the reloaded page
assert sc["late_form.html"][0] == {"full": "#owner"}, sc
print("ok source-finder")


# the source-finder on county record sites it has never seen (fixtures/records/sites: 17 real pages from 17 states, saved
# once over plain HTTP and reduced to their search structure, plus the second page where it follows a link). No per-site
# code: each page gets a name box, a link toward one, or nothing. Before the general pass: 2 of 20 reached a name box.
SITES = FIX / "sites"
WANT = {  # page: ("box", check) | ("link", part of the URL) | ("none",)
    "tx-harris-official-records": ("box", lambda r: r["full"].endswith("txtNameOR") and r.get("order") == "last first"),
    "ok-oklahoma-court": ("box", lambda r: (r.get("last"), r.get("first")) == ("#ln", "#fn")),
    "wi-dane-property": ("box", lambda r: r.get("full") == "#inputQuickSearch" and not r.get("order")),  # "(First Middle Last)"
    "fl-pinellas-property": ("link", "quick-search"),
    "fl-pinellas-property.2": ("box", lambda r: r.get("full") == "#txtKeyWord" and r.get("mode") == "#dogradio1"),  # owner mode
    "ak-anchorage-municipality-official-records": ("link", "NameMenu"),
    "ak-anchorage-municipality-official-records.2": ("box", lambda r: r.get("full") == "#starting_name"),
    "ct-hartford-court": ("link", "PartySearch"),
    "ct-hartford-court.2": ("box", lambda r: r.get("last", "").endswith("txtLastName") and "mode" not in r),
    "de-new-castle-court": ("link", "srch_options"),  # a frameset: its search frame
    "de-new-castle-court.2": ("link", "search_option=party"),  # "Search by person name, business name or …"
    "de-new-castle-court.3": ("link", "srch_link"),  # its disclaimer is a frameset too: the frame that leads on
    "mo-st-louis-property": ("link", "SearchInput.aspx"),  # "Real Estate Page Has Moved"
    "wy-campbell-official-records": ("link", "Property-Search"),  # not the site's own search box
    "ar-pulaski-property": ("link", "arcountydata"),
    "vt-chittenden-official-records": ("none",), "nc-mecklenburg-official-records": ("none",),  # a state portal; a login
    "or-clackamas-property": ("none",), "il-cook-court": ("none",), "pa-philadelphia-property": ("none",),  # parcel only; blocked; script-only
    # the second 20, from 20 more states (jail rosters too)
    "ma-bristol-inmate": ("box", lambda r: r.get("last", "").endswith("txt_im_last_name")),  # not the requester's own name boxes
    "nv-clark-property": ("box", lambda r: r.get("last", "").endswith("txtBxLastName")),
    "la-jefferson-inmate": ("box", lambda r: r.get("full") == "#Name"),
    "ca-santa-barbara-inmate": ("box", lambda r: r.get("last", "").endswith("sbsoCustodyLastName")),  # not the site's search
    "co-adams-inmate": ("box", lambda r: (r.get("last"), r.get("first")) == ("#last_name", "#first_name")),
    "ut-salt-lake-inmate": ("link", "iml.saltlakecounty.gov"),
    "ut-salt-lake-inmate.2": ("box", lambda r: r.get("last") == '[name="systemUser_lastName"]'),  # "user" in its field names  # "Search Jail Dockets & Rosters" area: the inmate locator
    "id-kootenai-property": ("link", "publicaccessnow"),  # "ParcelInfo Search"
    "ne-sarpy-official-records": ("link", "apps.sarpy.gov"),  # "Property Search"
    "ks-leavenworth-inmate": ("none",), "md-anne-arundel-inmate": ("none",), "nm-santa-fe-court": ("none",),
    "al-jefferson-property": ("none",), "az-pima-property": ("none",),  # script-only apps
    "in-marion-court": ("none",),  # a script redirect a live browser follows by itself
    "oh-franklin-court": ("none",)}


class Sites(BaseHTTPRequestHandler):
    def do_GET(self):
        page = SITES / (self.path.strip("/").split("?")[0])
        self.send_response(200 if page.is_file() else 404)
        self.send_header("content-type", "text/html")
        self.end_headers()
        self.wfile.write(page.read_bytes() if page.is_file() else b"")
    def log_message(self, *a): pass  # noqa: E301


async def board():
    from playwright.async_api import async_playwright
    ss = ThreadingHTTPServer(("127.0.0.1", 0), Sites)
    threading.Thread(target=ss.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{ss.server_port}/"
    out = {}
    async with async_playwright() as pw:
        b = await pw.chromium.launch(headless=True)
        ctx = await b.new_context()
        await ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
        for page in WANT:
            p = await ctx.new_page()
            await p.goto(f"{base}{page}.html", wait_until="load")
            out[page] = await finder.inspect(p)
            await p.close()
        await b.close()
    ss.shutdown()
    return out


got = asyncio.run(board())
for page, want in WANT.items():
    r, go = got[page]
    ok = {"box": lambda: bool(r) and want[1](r), "link": lambda: not r and bool(go) and want[1] in go, "none": lambda: not r}[want[0]]()
    assert ok, (page, want[0], r, go)
print("ok source-finder on 17 county sites it has never seen")
