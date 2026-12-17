"""Licence rosters that boards behind a human check also publish as free files, loaded into local tables (_bulk) so
the same licences are found without the check.

One general reader for every roster: columns are found by their names (first / middle / last name or a full name,
licence number, type, status, issue and expiry dates, address, city, state, county), so a new board's file needs only
its URLs. Loaded so far:
- Maryland Board of Physicians: active doctors and allied health (PAs, respiratory, radiation…), monthly CSVs.
- Alabama Board of Medical Examiners: every active licence (doctors, PAs, CRNPs…), a daily roster behind one button.
- Ohio construction contractors (OCILB), California contractors (CSLB personnel joined to the licence master).
- FAA airmen (every state): pilots, instructors, mechanics, dispatchers…, with the FAA's ID for each person and the
  street address on file, from the FAA's monthly releasable file (about 57 MB zipped).
Searched by `licences` like every bulk table. A plain file downloads with `python -m hunt.sources.records update <name>`;
a roster behind a form's buttons (ASP.NET postbacks, no human check) with `python -m hunt.sources.ids_bulk update <name>`,
its requests through the exits budget.
"""

import asyncio
import csv
import io
import re
import zipfile
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from .. import exits
from . import _bulk
from ._api import UA
from ._bulk import Table, rows
from ._pages import hidden
from ._socrata import day, joined, place

MD = "https://mbp.state.md.us/forms/{}"
MD_FILES = {"doctor_list_revised.csv": "Physician (Maryland Board of Physicians)",
            "allied_health_list.csv": "Allied health licence (Maryland Board of Physicians)"}
MD_VERIFY = "https://www.mbp.state.md.us/bpqapp/"
COLS = {  # attr → column-name pattern (lower case), first match wins
    "first": r"^first|first.?name", "middle": r"middle", "last": r"^last|last.?name|surname", "full": r"^(full.?)?name$|licensee",
    "number": r"licen[cs]e.?(no|num|#)|^lic.?(no|num|#)|^license$|credential", "type": r"licen[cs]e.?type|^type$|profession",
    "status": r"status", "issued": r"orig|issue|effective", "expires": r"expir", "address": r"address|street",
    "city": r"city", "state": r"^state$|state$", "county": r"county", "specialty": r"practice.?area|specialt", "business": r"^company$|business.?name"}


def columns(header) -> dict:
    """{attr: column} for one roster's header row."""
    out = {}
    for attr, pat in COLS.items():
        hit = next((h for h in header if h and re.search(pat, h.strip().lower()) and h not in out.values()), None)
        if hit:
            out[attr] = hit
    return out


def roster(path: Path, label: str, url: str, verify: str, kind: str):
    """Any licence roster → _bulk records (one person per row)."""
    cols = None
    for r in rows(path):
        cols = cols or columns(list(r))
        g = lambda k: (r.get(cols[k]) or "").strip() if k in cols else ""  # noqa: E731
        name = joined(g("first"), g("middle"), g("last")) if g("first") else g("full").title()
        if not name or not g("number"):
            continue
        attrs = {"licence": g("type") or kind, "licence_number": g("number"), "status": g("status").lower() or None,
                 "issued": day(g("issued")), "expires": day(g("expires")), "address": g("address").title() or None,
                 "location": place(g("city"), g("state")), "county": g("county").title() or None,
                 "middle_name": g("middle").title() or None, "specialty": g("specialty") or None,
                 "business": g("business") or None}
        yield f"{url}#{g('number')}", "\t".join(str(v) for v in r.values()), {"verify": verify}, \
            [(name, "licence holder", {k: v for k, v in attrs.items() if v})]


def _md(path: Path):
    name = re.sub(r"^[^_]*?_(?=[a-z]+_list|doctor)", "", path.name)  # the temp file keeps the URL's name
    return roster(path, "", MD.format(name), MD_VERIFY, MD_FILES.get(name, "Maryland Board of Physicians licence"))


@dataclass
class Form:
    """A roster behind a form: each step posts the page's own state back with these fields; a value "re:<pattern>"
    is the page's own postback target that matches (a download link's id). The last step's answer is the file."""
    url: str
    file: str
    steps: tuple[dict, ...]
    fetch: tuple[str, str] | None = None  # (pattern on the last page, file URL with {} for its match): a GET after the posts


async def _postback(form: Form, path: Path) -> None:
    """Every step but the last as a plain post; the last one's answer streamed into `path`. A file the server cuts off
    raises (CSLB's ends at about 150 s from a slow line): a partial roster is never indexed."""
    async def go(e):
        async with httpx.AsyncClient(proxy=e.proxy, timeout=httpx.Timeout(60, read=600), follow_redirects=True,
                                     headers={"User-Agent": UA}) as c:
            page = await c.get(form.url) if form.steps or form.fetch else None  # a plain file: streamed below
            hit = None
            for i, step in enumerate(form.steps):
                fields = {}
                for k, v in step.items():
                    if isinstance(v, str) and v.startswith("re:"):
                        hit = re.search(rf"__doPostBack\((?:&#39;|')({v[3:]})(?:&#39;|')", page.text)
                        if not hit:
                            raise ValueError(f"{form.url}: no {v[3:]} on the page")
                        v = hit[1]
                    fields[k] = v
                await asyncio.sleep(1)
                data = {**hidden(page.text), **fields}
                if i < len(form.steps) - 1 or form.fetch:
                    page = await c.post(form.url, data=data)
                    page.raise_for_status()
                    continue
            if form.fetch:
                hit = re.search(form.fetch[0], page.text)
                if not hit:
                    raise ValueError(f"{form.url}: the file's id isn't on the page")
                await asyncio.sleep(2)
            method, target, kw = ("GET", form.fetch[1].format(hit[1]), {}) if form.fetch else \
                ("POST", form.url, {"data": data}) if form.steps else ("GET", form.url, {})
            async with c.stream(method, target, **kw) as r:
                r.raise_for_status()
                if "html" in r.headers.get("content-type", ""):
                    raise ValueError(f"{form.url}: a page came back, not a file")
                with open(path, "wb") as f:
                    async for chunk in r.aiter_bytes():  # httpx raises on a cut-off chunked body
                        f.write(chunk)
    await exits.arun(httpx.URL(form.url).host, go)


async def load(t: Table) -> dict:
    """Download every form-gated file of a table into a temp folder and index it (_bulk.update with paths)."""
    with tempfile.TemporaryDirectory(dir=_bulk.HOME) as tmp:
        paths = []
        for f in FORMS[t.name]:
            await _postback(f, p := Path(tmp) / f.file)
            paths.append(p)
        return await _bulk.update(t, paths)


def _al(path: Path):
    return roster(path, "", AL_ROSTER, AL_VERIFY, "Alabama medical licence")


AL_ROSTER = "https://dashboard.albme.gov/Verification/roster.aspx"
AL_VERIFY = "https://www.albme.gov/consumers/licensee-search/"
ALABAMA = Table("Alabama medical licence (BME)", "al-bme", _al, (), "`python -m hunt.sources.ids_bulk update al-bme`")
MARYLAND = Table("Maryland medical licence (Board of Physicians)", "md-mbp", _md, tuple(MD.format(f) for f in MD_FILES),
                 "`python -m hunt.sources.records update md-mbp`")
TABLES = [MARYLAND, ALABAMA]
CSLB = "https://www.cslb.ca.gov/onlineservices/dataportal/ContractorList"
CSLB_VERIFY = "https://www.cslb.ca.gov/OnlineServices/CheckLicenseII/CheckLicense.aspx"


def _cslb(path: Path):
    """CSLB personnel: one row per licence and person (several joined by "|"): LIC-NO, Name as fixed-width
    surname/given/middle, EMP-Titl-CDE (owner, officer, RMO…), ASSN-DT. The licence master, when loaded beside it
    (master.csv), adds the business, address and city by licence number."""
    if path.name != "personnel.csv":
        return
    master = {}
    if (m := path.with_name("master.csv")).exists():
        for r in rows(m):
            master[(r.get("LicenseNo") or r.get("LIC-NO") or "").strip()] = r
    for r in rows(path):
        lic = (r.get("LIC-NO") or "").strip()
        names, roles = (r.get("Name") or "").split("|"), (r.get("EMP-Titl-CDE") or "").split("|")
        kinds, since = (r.get("Name-TP") or "").split("|"), (r.get("ASSN-DT") or "").split("|")
        b = master.get(lic, {})
        for i, raw in enumerate(names):
            parts = [p.strip() for p in re.split(r"\s{2,}", raw.strip()) if p.strip()]
            if not lic or len(parts) < 2 or "business" in (kinds[i] if i < len(kinds) else "").lower():
                continue
            last, first, middle = parts[0], parts[1], parts[2] if len(parts) > 2 else ""
            attrs = {"licence": "California contractor licence (CSLB)", "licence_number": lic,
                     "role": (roles[i] if i < len(roles) else "").strip().lower() or None,
                     "registered": day((since[i] if i < len(since) else "").strip()), "middle_name": middle.title() or None,
                     "business": (b.get("BusinessName") or "").strip() or None,
                     "address": (b.get("MailingAddress") or b.get("Address") or "").strip().title() or None,
                     "location": place(b.get("City"), b.get("State")) or None}
            yield f"{CSLB_VERIFY}#{lic}", raw, {"verify": CSLB_VERIFY}, \
                [(joined(first, middle, last), "licence holder", {k: v for k, v in attrs.items() if v})]


CALIFORNIA_CSLB = Table("California contractor licence (CSLB)", "ca-cslb", _cslb, (),
                        "`python -m hunt.sources.ids_bulk update ca-cslb` (two files, about 60 and 100 MB: run it on a fast line)")
TABLES.append(CALIFORNIA_CSLB)
OH_ROSTER = "https://elicense4.com.ohio.gov/Lookup/GenerateRoster.aspx"
OH_VERIFY = "https://elicense.ohio.gov/oh_verifylicense"


def _oh(path: Path):
    return roster(path, "", OH_ROSTER, OH_VERIFY, "Ohio construction licence (OCILB)")


OHIO_OCILB = Table("Ohio construction licence (OCILB)", "oh-ocilb", _oh, (), "`python -m hunt.sources.ids_bulk update oh-ocilb`")
TABLES.append(OHIO_OCILB)

FAA_PAGE = "https://www.faa.gov/licenses_certificates/airmen_certification/releasable_airmen_download"
FAA_VERIFY = "https://amsrvs.registry.faa.gov/airmeninquiry/"
CERT = {"P": "pilot", "F": "flight instructor", "G": "ground instructor", "E": "flight engineer", "M": "mechanic",
        "R": "repairman", "D": "aircraft dispatcher", "N": "flight navigator", "T": "control tower operator",
        "W": "parachute rigger", "I": "inspection authorization", "X": "remote pilot (drone)"}
LEVEL = {"A": "airline transport", "C": "commercial", "P": "private", "S": "student", "R": "recreational", "T": "sport"}


def _faa(path: Path):
    """The FAA's releasable airmen zip: *_CERT (certificates per person) joined to *_BASIC (name, street, city, state,
    medical class and date) by the FAA's unique ID."""
    with zipfile.ZipFile(path) as z:
        def table(name):
            with z.open(name) as f:
                for r in csv.DictReader(io.TextIOWrapper(f, encoding="latin-1", newline="")):
                    yield {(k or "").strip(): (v or "").strip() for k, v in r.items()}
        certs = {}
        for name in (n for n in z.namelist() if n.endswith("_CERT.csv")):
            for r in table(name):
                kind = CERT.get(r.get("TYPE"), r.get("TYPE"))
                level = LEVEL.get(r.get("LEVEL")) if r.get("TYPE") == "P" else None
                certs.setdefault(r.get("UNIQUE ID"), []).append(f"{level} {kind}" if level else kind)
        for name in (n for n in z.namelist() if n.endswith("_BASIC.csv")):
            for r in table(name):
                uid = r.get("UNIQUE ID")
                if not uid or not r.get("LAST NAME"):
                    continue
                given = r.get("FIRST NAME", "").split()
                attrs = {"faa_id": uid, "licence": "FAA airman certificate: " + ", ".join(dict.fromkeys(certs.get(uid) or ["airman"])),
                         "middle_name": " ".join(given[1:]).title() or None,
                         "address": joined(r.get("STREET 1"), r.get("STREET 2")) or None,
                         "location": place(r.get("CITY"), r.get("STATE")) or None, "zip": r.get("ZIP CODE") or None,
                         "medical": f"class {r['MED CLASS']}, {r['MED DATE'][:2]}/{r['MED DATE'][2:]}" if r.get("MED CLASS") and
                         len(r.get("MED DATE") or "") == 6 else None}
                yield f"{FAA_VERIFY}#{uid}", ",".join(r.values()), {"verify": FAA_VERIFY}, \
                    [(joined(r.get("FIRST NAME"), r.get("LAST NAME")), "airman", {k: v for k, v in attrs.items() if v})]


FAA_AIRMEN = Table("FAA airman certificate", "faa-airmen", _faa, (), "`python -m hunt.sources.ids_bulk update faa-airmen` (monthly)")
TABLES.append(FAA_AIRMEN)

FCC_AMATEUR = "https://data.fcc.gov/download/pub/uls/complete/l_amat.zip"
FCC_VERIFY = "https://wireless2.fcc.gov/UlsApp/UlsSearch/searchLicense.jsp"
FCC_STATUS = {"A": "active", "E": "expired", "C": "cancelled", "T": "terminated"}


def _fcc(path: Path):
    """The FCC's ULS amateur radio file: EN.dat (licensee name, street, city, state, ZIP, email, FRN) joined to HD.dat
    (licence status, grant and expiry dates) by call sign. Pipe-delimited; individuals only (entity type L, a person)."""
    with zipfile.ZipFile(path) as z:
        def lines(name):
            with z.open(name) as f:
                for line in io.TextIOWrapper(f, encoding="latin-1", newline=""):
                    yield line.rstrip("\r\n").split("|")
        heads = {r[4]: r for r in lines("HD.dat") if len(r) > 8}
        for r in lines("EN.dat"):
            if len(r) < 23 or r[5] != "L" or not r[10]:
                continue
            call, h = r[4], heads.get(r[4]) or []
            attrs = {"callsign": call, "licence": "FCC amateur radio licence", "licence_number": call,
                     "status": FCC_STATUS.get(h[5], h[5]) if len(h) > 5 else None, "issued": day(h[7]) if len(h) > 7 else None,
                     "expires": day(h[8]) if len(h) > 8 else None, "middle_name": r[9].title() or None,
                     "address": r[15].title() or None, "location": place(r[16], r[17]) or None, "zip": r[18] or None,
                     "email": r[14].lower() or None, "frn": r[22] or None}
            yield f"https://wireless2.fcc.gov/UlsApp/UlsSearch/license.jsp?licKey={r[1]}", "|".join(r), {"verify": FCC_VERIFY}, \
                [(joined(r[8], r[9], r[10], r[11]), "licensee", {k: v for k, v in attrs.items() if v})]


FCC = Table("FCC amateur radio licence", "fcc-amateur", _fcc, (), "`python -m hunt.sources.ids_bulk update fcc-amateur` (weekly, 193 MB)")
TABLES.append(FCC)
FORMS = {"al-bme": [Form(AL_ROSTER, "roster.csv", ({"ctl00$Content$btnSubmit": "Get Roster"},))],
         "ca-cslb": [Form(CSLB, name, ({"ctl00$MainContent$ddlStatus": code, "__EVENTTARGET": "ctl00$MainContent$ddlStatus"},
                                       {"ctl00$MainContent$ddlStatus": code, "__EVENTTARGET": f"re:ctl00\\$MainContent\\${btn}"}))
                     for code, btn, name in (("M", "lbMasterCSV", "master.csv"), ("P", "lbtnPersonnelcsv", "personnel.csv"))],
         "faa-airmen": [Form(FAA_PAGE, "airmen.zip", (), fetch=(r'(https://registry\.faa\.gov/database/CS\d{6}\.zip)', "{}"))],
         "fcc-amateur": [Form(FCC_AMATEUR, "l_amat.zip", ())],
         # OCILB: electrical, HVAC, hydronics, plumbing and refrigeration contractors; the roster is built, then fetched
         "oh-ocilb": [Form(OH_ROSTER, "ocilb.csv", ({"ctl00$MainContentPlaceHolder$ckbRoster0": "on",
                                                     "ctl00$MainContentPlaceHolder$ucSearchCriteria139$lbMultipleCredentialTypePrefix":
                                                         ["63", "64", "65", "66", "67"],
                                                     "ctl00$MainContentPlaceHolder$btnRosterContinue": "Continue"},),
                           fetch=(r'RosterIdnt="(\d+)"', "https://elicense4.com.ohio.gov/Lookup/FileDownload.aspx?Idnt={}&Type=Comma"))]}


def selftest():
    import tempfile
    p = Path(tempfile.mkdtemp()) / "doctor_list_revised.csv"
    p.write_text("Maryland Board of Physicians\nGenerated 12/01/2026\n\n"
                 "License Number,First Name,Last Name,Public Address,City,State,Zip,County,License Status,"
                 "Practice Area,Expiration Date,Original License Date\n"
                 "D12345,Dorian,Quill,1 Main St,Towson,MD,21204,Baltimore,Active,Family Medicine,09/30/2027,07/01/2010\n")
    (url, _, extra, [(name, role, a)]), = list(_md(p))
    assert name == "Dorian Quill" and a["licence_number"] == "D12345" and a["location"] == "Towson, MD", a
    assert a["issued"] == "2010-07-01" and a["expires"] == "2027-09-30" and a["specialty"] == "Family Medicine", a
    assert url.endswith("doctor_list_revised.csv#D12345"), url
    q = Path(tempfile.mkdtemp())
    (q / "personnel.csv").write_text("LIC-NO,LastUpdated,REC-TP,SEQ-NO,Name-TP,Name,EMP-Titl-CDE,CL-CDE,CL-CDE-STAT,ASSN-DT\n"
                                    "1234567,01/01/2026,x,1, Principal| AKA, QUILL                          DORIAN"
                                    "         A| QUILLE                         DORIAN, Sole Owner| Sole Owner,B,A, 03/02/2019| 03/02/2019\n")
    (q / "master.csv").write_text("LicenseNo,BusinessName,MailingAddress,City,State\n1234567,Quill Marine,1 Main St,Fresno,CA\n")
    got = list(_cslb(q / "personnel.csv"))
    assert [g[3][0][0] for g in got] == ["Dorian A Quill", "Dorian Quille"], got
    a = got[0][3][0][2]
    assert a["licence_number"] == "1234567" and a["location"] == "Fresno, CA" and a["registered"] == "2019-03-02", a
    assert list(_cslb(q / "master.csv")) == []
    o = Path(tempfile.mkdtemp()) / "ocilb.csv"
    o.write_text("FormattedCredential,Name,LastName,Type,Status,State,County,Effective Date,Expiration Date,Company,"
                 "Company Address,Company Address 2,Company City,Company State\n"
                 "EL.12345,Dorian Quill,Quill,EL,Active,OH,Franklin,03/02/2019,03/31/2027,Quill Electric,1 Main St,,Columbus,OH\n")
    (_, _, _, [(name, _, a)]), = list(_oh(o))
    assert name == "Dorian Quill" and a["licence_number"] == "EL.12345" and a["issued"] == "2019-03-02", (name, a)
    assert a["business"] == "Quill Electric" and a["location"] == "Columbus, OH", a
    zp = Path(tempfile.mkdtemp()) / "airmen.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("PILOT_BASIC.csv", "UNIQUE ID, FIRST NAME, LAST NAME, STREET 1, STREET 2, CITY, STATE, ZIP CODE, COUNTRY, "
                   "REGION, MED CLASS, MED DATE, MED EXP DATE,\nA0000001,DORIAN JAMES,QUILL,1 MAIN ST,,OCALA,FL,34470,USA,SO,3,052024,,\n")
        z.writestr("PILOT_CERT.csv", "UNIQUE ID, FIRST NAME, LAST NAME, TYPE, LEVEL, EXPIRE DATE,\n"
                   "A0000001,DORIAN JAMES,QUILL,P,P,,\nA0000001,DORIAN JAMES,QUILL,F, ,,\n")
    (u, _, _, [(name, role, a)]), = list(_faa(zp))
    assert name == "Dorian James Quill" and a["faa_id"] == "A0000001" and a["middle_name"] == "James", a
    assert a["licence"] == "FAA airman certificate: private pilot, flight instructor" and a["location"] == "Ocala, FL", a
    assert a["address"] == "1 Main St" and a["medical"] == "class 3, 05/2024", a
    fz = Path(tempfile.mkdtemp()) / "l_amat.zip"
    en = ["EN", "4001", "", "", "KQ4XYZ", "L", "", "Quill, Dorian A", "Dorian", "A", "Quill", "", "", "", "dq@example.test",
          "1 Main St", "Ocala", "FL", "34470", "", "", "", "0001234567"]
    hd = ["HD", "4001", "", "", "KQ4XYZ", "A", "HA", "03/02/2019", "03/02/2029"]
    with zipfile.ZipFile(fz, "w") as z:
        z.writestr("EN.dat", "|".join(en) + "\r\n")
        z.writestr("HD.dat", "|".join(hd) + "\r\n")
    (_, _, _, [(name, _, a)]), = list(_fcc(fz))
    assert name == "Dorian A Quill" and a["callsign"] == "KQ4XYZ" and a["status"] == "active", a
    assert a["issued"] == "2019-03-02" and a["expires"] == "2029-03-02" and a["location"] == "Ocala, FL", a
    print("ids_bulk selftest ok")


if __name__ == "__main__":
    if sys.argv[1:2] == ["update"]:
        for name in sys.argv[2:] or list(FORMS):
            print(name, asyncio.run(load(next(t for t in TABLES if t.name == name))))
    else:
        selftest()
