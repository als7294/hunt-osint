"""State, county and city court records from official open-data portals: name → cases naming the person.

Nearly every court case-search portal is a web form that bars scripts (robots.txt, a WAF
that answers 403, a CAPTCHA, or terms that limit use to a person at a browser), so Hunt
searches only the tables that courts and cities publish as open data, and gives the
investigator the portals' search pages to open by hand (search_links). Survey, terms and
the per-state table: the project notes, "Court records".

Searched (Socrata, keyless): New York City Housing Court cases brought by HPD, civil suits
against the City (Law Department), OATH trials and DOB summonses heard at OATH/ECB; New York
State tax warrants (docketed judgments); the Ohio Court of Claims; Chicago administrative
hearings (ordinance violations); Texas TCEQ civil judgments. Federal dockets and state
appellate case law are the courtlistener source's. Add a table in _socrata.py's three steps.

Each record carries the case number, court, filing date, the person's role, case type,
status and whatever city or address the record shows (`address` as one postal line, the
form match.place_text geocodes; `employer` where a case is between an employer and its
employee), so the matcher can separate namesakes. No open court table carries a date of
birth; OSCN's by-hand form filters on one.
"""

import re
from urllib.parse import quote_plus, urlencode

from ..seed import Seed
from . import _socrata
from ._socrata import Dataset, day, joined, place, words

NAME = "courts"
KINDS = {"name"}
KEY, KEY_URL, KEY_FREE = _socrata.KEY, _socrata.KEY_URL, _socrata.KEY_FREE
NYC = "data.cityofnewyork.us"
BORO = {"1": "Manhattan", "2": "Bronx", "3": "Brooklyn", "4": "Queens", "5": "Staten Island"}
NY_COUNTY = {"New York": "Manhattan", "Kings": "Brooklyn", "Queens": "Queens", "Bronx": "Bronx", "Richmond": "Staten Island"}
CHICAGO = "Chicago administrative hearing"
OATH = "New York City OATH trial"
VS = re.compile(r"\s+(?:v\.?|vs\.?)\s+", re.I)
ROLE = re.compile(r"\s+(plaintiff|defendant|requester|respondent|claimant|petitioner)s?\s*$", re.I)
SIDES = {  # captions name the person on one side; that side's role when the caption doesn't say
    "New York City civil litigation (Law Department)": ("plaintiff", "defendant"),
    "New York City OATH trial": ("petitioner", "respondent"),
    "Ohio Court of Claims case": ("plaintiff", "defendant"),
}


def _ymd(v) -> str | None:  # DOB writes dates as yyyymmdd (Socrata's usual shape is _socrata.day's)
    v = str(v or "").strip()
    return f"{v[:4]}-{v[4:6]}-{v[6:]}" if re.fullmatch(r"\d{8}", v) else day(v)


def _link(v):
    return v.get("url") if isinstance(v, dict) else v


def _addr(street, city, state, zip_code=None) -> str:
    """One postal line, 'Street, City, ST ZIP', so the geocoder sees the whole address."""
    street, city = joined(street), joined(city)
    tail = " ".join(p for p in (str(state or "").strip(), str(zip_code or "").strip()) if p)
    return ", ".join(p for p in (street, city, tail) if p) if street else ""


def _ny_court_place(court) -> str:
    county = str(court or "").rpartition(" - ")[2]
    return place(NY_COUNTY[county], "NY") if county in NY_COUNTY else ""


DATASETS = [
    Dataset("New York City Housing Court case (HPD)", NYC, "59kj-x8nc", {"respondent": "respondent"},
            lambda r, role: {"court": "New York City Housing Court", "case_type": r.get("casetype"),
                             "filed": day(r.get("caseopendate")), "status": r.get("casestatus"),
                             "judgment": r.get("casejudgement"), "harassment_finding": r.get("findingofharassment"),
                             "finding_date": day(r.get("findingdate")), "penalty": r.get("penalty"),
                             "address": _addr(joined(r.get("housenumber"), r.get("streetname")), BORO.get(str(r.get("boroid"))),
                                              "NY", r.get("zip")),
                             "location": place(BORO.get(str(r.get("boroid"))), "NY"), "litigation_id": r.get("litigationid")},
            key="litigationid"),
    Dataset("New York City civil litigation (Law Department)", NYC, "pjgc-h7uv", {"matter_name": "party"},
            lambda r, role: {"caption": r.get("matter_name"), "case": r.get("matter_name"), "court": r.get("court_name"),
                             "docket_number": r.get("docket_index"), "filed": day(r.get("lit_start")),
                             "closed": day(r.get("closed_date")), "disposition": r.get("disposition"),
                             "disposition_amount": r.get("total_disposition_amt"), "city_paid": r.get("total_city_payout_amt"),
                             "location": _ny_court_place(r.get("court_name"))},
            key="docket_index", url=lambda r: f"https://{NYC}/resource/pjgc-h7uv.json?"
            + urlencode({"docket_index": r.get("docket_index", ""), "court_name": r.get("court_name", "")})),
    Dataset(OATH, NYC, "y3hw-z6bm", {"name": "party"},
            lambda r, role: {"caption": r.get("name"), "case": r.get("name"), "court": "New York City OATH Trials Division",
                             "docket_number": r.get("case_number"),
                             "case_type": joined(r.get("type"), r.get("category"), r.get("subcategory")),
                             "filed": day(r.get("opened")), "trial": day(r.get("original_trial_date")),
                             "closed": day(r.get("record_closed")), "disposition": r.get("dispo_code"),
                             "decision": r.get("agency_head_decision"), "premises": r.get("premises")},
            key="case_number"),
    Dataset("New York City OATH/ECB summons (DOB)", NYC, "6bgk-3dad", {"respondent_name": "respondent"},
            lambda r, role: {"court": "New York City OATH Hearings Division (ECB)", "docket_number": r.get("ecb_violation_number"),
                             "status": r.get("ecb_violation_status"), "hearing_status": r.get("hearing_status"),
                             "issued": _ymd(r.get("issue_date")), "served": _ymd(r.get("served_date")),
                             "hearing": _ymd(r.get("hearing_date")), "severity": r.get("severity"),
                             "case_type": r.get("violation_type"), "violation": r.get("violation_description"),
                             "penalty": r.get("penality_imposed"), "paid": r.get("amount_paid"), "balance": r.get("balance_due"),
                             "address": _addr(joined(r.get("respondent_house_number"), r.get("respondent_street")),
                                              r.get("respondent_city"), "NY", r.get("respondent_zip")),
                             "location": place(r.get("respondent_city"), "NY"), "zip": r.get("respondent_zip")},
            key="ecb_violation_number"),
    Dataset("New York State tax warrant", "data.ny.gov", "v7ua-z23v",
            {f"debtor_name_{i}": "debtor" for i in (1, 2, 3, 4)},
            lambda r, role: {"court": "New York State tax warrant (docketed with the Department of State and county clerk)",
                             "docket_number": r.get("warrant_id"), "status": r.get("status_code"),
                             "amount": r.get("warrant_filed_amount"), "filed": day(r.get("warrant_filed_date")),
                             "satisfied": day(r.get("warrant_satisfaction_date")), "vacated": day(r.get("warrant_vacate_date")),
                             "expires": day(r.get("warrant_expiration_date")), "county": r.get("county_code"),
                             "location": place(r.get("city"), r.get("state")),
                             "address": _addr(r.get("debtor_address_1"), r.get("city"), r.get("state"), r.get("zip_code")),
                             "co_debtors": [n for n in (r.get(f"debtor_name_{i}") for i in (2, 3, 4))
                                            if n and n.upper() != "AND/OR"], "warrant": _link(r.get("url"))},
            key="warrant_id", url=lambda r: _link(r.get("url")) or f"https://data.ny.gov/resource/v7ua-z23v.json?"
            + urlencode({"warrant_id": r.get("warrant_id", "")})),
    Dataset("Ohio Court of Claims case", "data.ohiocourtofclaims.gov", "etc6-cwcf", {"style": "party"},
            lambda r, role: {"caption": r.get("style"), "case": r.get("style"), "court": "Ohio Court of Claims",
                             "docket_number": r.get("casenbr"), "case_type": r.get("utypename"),
                             "case_subtype": r.get("subtypename"), "filed": day(r.get("fileddate")),
                             "status": r.get("casestatdesc"), "status_date": day(r.get("casestatdate")),
                             "agencies": r.get("allagencynames"), "last_event": r.get("lasteventtypecodeword"),
                             "last_event_date": day(r.get("lasteventdate"))},
            key="casenbr"),
    Dataset(CHICAGO, "data.cityofchicago.org", "6br9-quuz", {"respondents": "respondent"},
            lambda r, role: {"respondents": [s.strip() for s in str(r.get("respondents") or "").split("|") if s.strip()],
                             "court": "Chicago Department of Administrative Hearings", "docket_number": r.get("docket_number"),
                             "department": r.get("issuing_department"), "hearing": day(r.get("hearing_date")),
                             "disposition": r.get("case_disposition"), "fine": r.get("imposed_fine"),
                             "violation": r.get("violation_description"), "violation_date": day(r.get("violation_date")),
                             "address": _addr(r.get("address"), "Chicago", "IL"), "location": "Chicago, IL"},
            key="docket_number"),
    Dataset("Gainesville code enforcement case", "data.cityofgainesville.org", "vu9p-a5f7", {"primary_party": "respondent (owner)"},
            lambda r, role: {"court": "City of Gainesville Code Enforcement (special magistrate)", "docket_number": r.get("number"),
                             "case_type": r.get("case_type"), "filed": day(r.get("infraction")), "status": r.get("status"),
                             "violation": r.get("infraction_description"), "parcel": r.get("parcel"),
                             "address": _addr(r.get("address"), "Gainesville", "FL"), "location": "Gainesville, FL"},
            key="number"),
    Dataset("Texas TCEQ civil judgment", "data.texas.gov", "7ift-kbgd", {"respondent_name": "respondent"},
            lambda r, role: {"court": "Texas district court (Attorney General for TCEQ)",
                             "docket_number": r.get("district_court_docket_no"), "case_number": r.get("case_no"),
                             "program": r.get("program"), "ordered": day(r.get("order_date")),
                             "penalty": r.get("penalty_assessed"), "penalty_deferred": r.get("penalty_deferred"),
                             "payable": r.get("payable_amount"), "attorney_fees": r.get("attorney_fees"),
                             "court_costs": r.get("court_costs"),
                             "location": f"{r['county'].title()} County, TX" if r.get("county") else None},
            key="case_no"),
]
HEALTH = [f"https://{d.domain}/api/views/{d.id}.json" for d in DATASETS]


def _party(caption: str, last: str) -> tuple[str, str | None, int]:
    """The side of a case caption that names the person, the role word it carries, and which side it is."""
    sides = VS.split(re.sub(r"\s*\(\d{2}/\d{2}/\d{4}\)\s*$", "", caption), maxsplit=1)
    i = next((i for i, s in enumerate(sides) if last in words(s)), 0)
    side, role = sides[i], None
    if m := ROLE.search(side):
        side, role = side[:m.start()], m.group(1).lower()
    return side.strip(" ,"), role, min(i, 1)


async def search(seed):
    found, checked, note = await _socrata.search(NAME, seed, DATASETS)
    last = ([w for w in words(seed.value) if w not in _socrata.SUFFIXES] or [""])[-1]
    for f in found:  # a caption or a respondents list names several parties: keep the one searched for
        if caption := f.attrs.pop("caption", None):
            party, role, side = _party(caption, last)
            f.attrs["fullname"], f.attrs["roles"] = party, [role or SIDES[f.site][side]]
            if f.site == OATH and side == 1 and str(f.attrs.get("case_type", "")).startswith("Personnel"):
                f.attrs["employer"] = VS.split(caption, maxsplit=1)[0].strip()  # the agency disciplining its employee
        elif f.site == CHICAGO:
            seg = next((s for s in f.attrs["respondents"] if last in words(s)), f.attrs["fullname"])
            business, _, person = seg.rpartition(" C/O ")  # "ACME LLC C/O VELL, DORIAN": the person minds the company's case
            if business and last in words(person):
                f.attrs["fullname"], f.attrs["business"] = person, business
            else:
                f.attrs["fullname"] = seg
    return found, checked, note


# --- investigator links: the portals that bar scripts, opened by hand ---

STATES = dict(s.split(" ", 1) for s in (
    "AK Alaska|AL Alabama|AR Arkansas|AZ Arizona|CA California|CO Colorado|CT Connecticut|DC District of Columbia|DE Delaware|"
    "FL Florida|GA Georgia|HI Hawaii|IA Iowa|ID Idaho|IL Illinois|IN Indiana|KS Kansas|KY Kentucky|LA Louisiana|MA Massachusetts|"
    "MD Maryland|ME Maine|MI Michigan|MN Minnesota|MO Missouri|MS Mississippi|MT Montana|NC North Carolina|ND North Dakota|"
    "NE Nebraska|NH New Hampshire|NJ New Jersey|NM New Mexico|NV Nevada|NY New York|OH Ohio|OK Oklahoma|OR Oregon|PA Pennsylvania|"
    "RI Rhode Island|SC South Carolina|SD South Dakota|TN Tennessee|TX Texas|UT Utah|VA Virginia|VT Vermont|WA Washington|"
    "WI Wisconsin|WV West Virginia|WY Wyoming").split("|"))
NATIONAL = [  # {name} is the quoted name; {last}/{first} its parts
    ("CourtListener: federal dockets (RECAP) with party {name}", "https://www.courtlistener.com/?type=r&q=party%3A{name}"),
    ("CourtListener: case law with {name} in the caption", "https://www.courtlistener.com/?type=o&q=caseName%3A{name}"),
    ("PACER Case Locator (your own PACER account; searches cost $0.10 a page)", "https://pcl.uscourts.gov/pcl/index.jsf"),
]
NYS = "https://iapps.courts.state.ny.us"
PORTALS = {  # checked 2026-10-29: the project notes has each one's terms and what it covers
    "CA": [("California appellate courts, search by party", "https://appellatecases.courtinfo.ca.gov/search.cfm?dist=0"),
           ("Los Angeles Superior Court online services (name searches are paid)", "https://www.lacourt.ca.gov/online-services"),
           ("San Francisco Superior Court case query", "https://webapps.sftc.org/ci/CaseInfo.dll"),
           ("San Diego Superior Court register of actions", "https://odyroa.sdcourt.ca.gov/"),
           ("Orange County Superior Court case access", "https://www.occourts.org/online-services/case-access/"),
           ("Santa Clara County (San Jose) Superior Court portal", "https://portal.scscourt.org/")],
    "TX": [("re:SearchTX, statewide civil records (free registration)", "https://research.txcourts.gov/CourtRecordsSearch/"),
           ("Texas appellate courts case search", "https://search.txcourts.gov/CaseSearch.aspx"),
           ("Harris County (Houston) district courts", "https://www.hcdistrictclerk.com/edocs/public/search.aspx"),
           ("Harris County (Houston) civil, probate and misdemeanor courts", "https://www.cclerk.hctx.net/Applications/WebSearch/"),
           ("Harris County (Houston) justice courts", "https://jpwebsite.harriscountytx.gov/PublicExtracts/search.jsp"),
           ("Dallas County courts portal", "https://courtsportal.dallascounty.org/DALLASPROD/"),
           ("Tarrant County (Fort Worth, Arlington) courts", "https://portal-txtarrant.tylertech.cloud/PublicAccess/default.aspx")],
    "FL": [("Miami-Dade County (Miami): civil, family and probate courts", "https://www2.miamidadeclerk.gov/ocs/"),
           ("Miami-Dade County (Miami): criminal courts", "https://www2.miamidadeclerk.gov/cjis/"),
           ("Broward County (Fort Lauderdale, Hollywood) courts", "https://www.browardclerk.org/Web2/CaseSearchECA/"),
           ("Palm Beach County (West Palm Beach, Boca Raton) courts", "https://appsgp.mypalmbeachclerk.com/eCaseView/"),
           ("Hillsborough County (Tampa) courts, HOVER", "https://hover.hillsclerk.com/"),
           ("Orange County (Orlando) courts", "https://myeclerk.myorangeclerk.com/Cases/Search"),
           ("Pinellas County (St. Petersburg, Clearwater) courts", "https://courtrecords.mypinellasclerk.gov/"),
           ("Duval County (Jacksonville) courts", "https://core.duvalclerk.com/CoreCms.aspx"),
           ("Lee County (Fort Myers, Cape Coral) courts", "https://matrix.leeclerk.org/"),
           ("Polk County (Lakeland) civil courts, Polk Records Online", "https://pro.polkcountyclerk.net/PRO/"),
           ("Volusia County (Daytona Beach, Deltona) courts", "https://ccms.clerk.org/"),
           ("Manatee County (Bradenton) courts", "https://records.manateeclerk.com/CourtRecords/"),
           ("Lake County (Clermont, Leesburg) courts", "https://www.lakecountyclerkfl.gov/departments/courts-management/"
            "court-data-records-division/search-online-court-records/"),
           ("Leon County (Tallahassee) courts", "https://cvweb.leonclerk.com/"),
           ("Escambia County (Pensacola) courts", "https://public.escambiaclerk.com/"),
           ("Florida district courts of appeal (ACIS)", "https://acis.flcourts.gov/portal")],
    "NY": [("WebCivil Supreme: Supreme Court civil cases statewide", f"{NYS}/webcivil/FCASMain"),
           ("eCourts WebCivil Local: city, district and county civil cases", f"{NYS}/webcivilLocal/LCMain"),
           ("WebCrims: pending criminal cases", f"{NYS}/webcrim_attorney/Login"),
           ("NYSCEF e-filed cases, by party name", f"{NYS}/nyscef/CaseSearch?TAB=name"),
           ("NYC OATH summons finder", "https://a820-ecbticketfinder.nyc.gov/searchHome.action"),
           ("New York State tax warrant search", "https://www.tax.ny.gov/warrants/")],
    "PA": [("UJS portal: criminal, magisterial district and appellate docket sheets statewide", "https://ujsportal.pacourts.us/CaseSearch"),
           ("Philadelphia County: Common Pleas and Municipal Court civil dockets",
            "https://fjdefile.phila.gov/efsfjd/zk_fjd_public_qry_00.zp_disclaimer"),
           ("Allegheny County (Pittsburgh): civil and family dockets (free registration; a case-number lookup needs none)",
            "https://dcr.alleghenycounty.us/Civil/View/Search.aspx"),
           ("Montgomery County (Norristown) civil dockets (free registration)", "https://courtsapp.montcopa.org/psi/v/search/case"),
           ("Bucks County (Doylestown) civil dockets", "https://propublic.buckscountyonline.org/PSI/v/search/case")],
    "IL": [("Cook County Clerk of the Circuit Court", "https://casesearch.cookcountyclerkofcourt.org/"),
           ("Judici: other Illinois counties", "https://www.judici.com/courts/cases/case_search.jsp")],
    "OH": [("Franklin County (Columbus) Clerk of Courts", "https://fcdcfcjs.co.franklin.oh.us/CaseInformationOnline/"),
           ("Cuyahoga County (Cleveland) Clerk of Courts", "https://cpdocket.cp.cuyahogacounty.gov/"),
           ("Hamilton County (Cincinnati) Clerk of Courts", "https://www.courtclerk.org/records-search/"),
           ("Supreme Court of Ohio case search", "https://www.supremecourt.ohio.gov/Clerk/ecms/")],
    "GA": [("PeachCourt: participating counties (free registration)", "https://peachcourt.com/"),
           ("Fulton County (Atlanta) Clerk of Superior and Magistrate Courts", "https://www.fultonclerk.org/"),
           ("Supreme Court of Georgia docket", "https://www.gasupreme.us/docket-search/"),
           ("Georgia Court of Appeals", "https://www.gaappeals.us/")],
    "NC": [("eCourts portal, statewide", "https://portal-nc.tylertech.cloud/Portal/")],
    "MI": [("MiCOURT case search: trial courts statewide", "https://micourt.courts.michigan.gov/case-search/"),
           ("Wayne County (Detroit) Third Circuit Court", "https://cmspublic.3rdcc.org/"),
           ("Michigan appellate courts", "https://www.courts.michigan.gov/case-search/")],
    "OK": [("OSCN dockets statewide, prefilled with {name}",
            "https://www.oscn.net/dockets/Results.aspx?db=all&lname={last}&fname={first}")],
    "MD": [("Maryland Judiciary Case Search", "https://casesearch.courts.state.md.us/casesearch/")],
    "WA": [("Washington Courts case search", "https://dw.courts.wa.gov/")],
    "AZ": [("Arizona public access to court information", "https://apps.azcourts.gov/publicaccess/caselookup.aspx"),
           ("Maricopa County (Phoenix) Superior Court docket", "https://www.superiorcourt.maricopa.gov/docket/")],
    "CO": [("Colorado courts docket search", "https://www.coloradojudicial.gov/dockets")],
    "MA": [("Massachusetts trial courts eAccess", "https://www.masscourts.org/")],
    "VA": [("Virginia online case information", "https://eapps.courts.state.va.us/ocis/")],
    "WI": [("Wisconsin Circuit Court Access", "https://wcca.wicourts.gov/")],
    "MN": [("Minnesota Court Records Online", "https://publicaccess.courts.state.mn.us/CaseSearch")],
    "MO": [("Missouri Case.net", "https://www.courts.mo.gov/casenet/")],
    "IN": [("Indiana mycase", "https://public.courts.in.gov/mycase")],
    "OR": [("Oregon eCourt case information (free registration)", "https://publicaccess.courts.oregon.gov/PublicAccessLogin/")],
    "NV": [("Clark County (Las Vegas) District Court records", "https://www.clarkcountycourts.us/Anonymous/default.aspx")],
    "SC": [("South Carolina county public index", "https://publicindex.sccourts.org/")],
    "KS": [("Kansas district courts public access", "https://casesearch.kscourts.gov/")],
    "NM": [("New Mexico courts case lookup", "https://caselookup.nmcourts.gov/")],
    "DC": [("DC Courts eAccess", "https://eaccess.dccourts.gov/eaccess/home.page.2")],
    "AK": [("Alaska CourtView", "https://records.courts.alaska.gov/")],
    "ID": [("Idaho iCourt portal", "https://mycourts.idaho.gov/")],
    "RI": [("Rhode Island judiciary public portal", "https://publicportal.courts.ri.gov/PublicPortal/")],
    "ND": [("North Dakota courts public search", "https://publicsearch.ndcourts.gov/")],
    "IA": [("Iowa Courts Online", "https://www.iowacourts.state.ia.us/ESAWebApp/DefaultFrame")],
    "AL": [("Alacourt public access, trial courts statewide (paid per search)", "https://pa.alacourt.com/")],
    "AR": [("Arkansas CourtConnect, district and circuit courts", "https://caseinfo.arcourts.gov/opad/")],
    "CT": [("Connecticut Superior Court civil, family, housing and small claims, by party name",
            "https://civilinquiry.jud.ct.gov/PartySearch.aspx")],
    "DE": [("Delaware CourtConnect: Superior Court and Court of Common Pleas civil",
            "https://courtconnect.courts.delaware.gov/cc/cconnect/ck_public_qry_main.cp_main_idx")],
    "HI": [("Hawaii eCourt Kokua (guest access)", "https://jimspss1.courts.state.hi.us/JIMSExternal/")],
    "KY": [("Kentucky CourtNet 2.0 (paid subscription)", "https://kcoj.kycourts.net/CourtNet/")],
    "LA": [("Louisiana Supreme Court docket (parish courts are subscription services)", "https://www.lasc.org/Docket")],
    "ME": [("Maine eCourts public information", "https://www.courts.maine.gov/ecourts/")],
    "MS": [("Mississippi Electronic Courts (paid subscription)", "https://courts.ms.gov/clerks/clerk_mec.php")],
    "MT": [("Montana Supreme Court docket (trial courts have no statewide search)", "https://supremecourtdocket.mt.gov/")],
    "NE": [("Nebraska JUSTICE court calendar by name (case search is paid)", "https://www.nebraska.gov/justicecc/ccname.cgi")],
    "NJ": [("New Jersey Courts public records: civil case jackets by party, judgments, Tax Court", "https://www.njcourts.gov/public")],
    "SD": [("South Dakota PARS public access record search (paid)", "https://ujspars.sd.gov/")],
    "TN": [("Tennessee appellate courts public case history", "https://www.tncourts.gov/PublicCaseHistory/"),
           ("Davidson County (Nashville) Circuit Court Clerk", "https://circuitclerk.nashville.gov/"),
           ("Davidson County (Nashville) Criminal Court Clerk", "https://sci.ccc.nashville.gov/"),
           ("Shelby County (Memphis) criminal justice portal", "https://cjs.shelbycountytn.gov/")],
    "UT": [("Utah Xchange (paid subscription)", "https://legacy.utcourts.gov/xchange/")],
}


def states_in(seeds) -> list[str]:
    """State codes named by location and address seeds: 'Tucson, AZ', 'Tucson Arizona 85701', 'Washington, DC'."""
    out = []
    for s in seeds:
        if s.kind not in ("location", "address"):
            continue
        v = re.sub(r"\s+", " ", s.value.upper().replace(".", "")).strip()
        hit = next((a for a in STATES if re.search(rf"(?:,|\s){a}(?:\s+\d{{5}}(?:-\d{{4}})?)?$", v)), None)
        found = [hit] if hit else [a for a, n in STATES.items() if re.search(rf"\b{n.upper()}\b", v)]
        out += [a for a in found if a not in out]
    return out


STATE_WORDS = {w for n in STATES.values() for w in words(n)}


def search_links(seeds) -> list[dict]:
    """[{label, url, state}] for the investigator to open in their own browser: each portal of the states the
    case's location and address seeds name, the county those places name first, then CourtListener and PACER
    for every name. Hunt itself never requests any of these; the portals' terms bind the person using them."""
    seeds = [seeds] if isinstance(seeds, Seed) else list(seeds)
    names = [s.value.strip() for s in seeds if s.kind == "name" and s.value.strip()]
    if not names:
        return []
    place_words = {w for s in seeds if s.kind in ("location", "address") for w in words(s.value) if len(w) > 3} - STATE_WORDS

    def local(portal) -> bool:  # "Hillsborough County (Tampa) courts" for a case in Tampa
        return bool(place_words & set(words(portal[0])))

    links = []
    for name in names:
        parts = words(name)
        fill = {"name": quote_plus(f'"{name}"'), "first": quote_plus(parts[0].title()) if parts else "",
                "last": quote_plus(parts[-1].title()) if parts else ""}
        listed = [(st, sorted(PORTALS[st], key=lambda p: not local(p))) for st in states_in(seeds) if st in PORTALS]
        for state, portals in listed + [(None, NATIONAL)]:
            for label, url in portals:
                link = {"label": label.format(name=f'"{name}"'), "url": url.format(**fill), "state": state}
                if link not in links:
                    links.append(link)
    return links
