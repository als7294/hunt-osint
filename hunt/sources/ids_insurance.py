"""Insurance producer licences (`ids_insurance`): name → agents and adjusters licensed in the 31 states and DC that run
NAIC's State Based Systems, with their NPN (the national producer number, one per person across every state), licence
number, type and lines of authority, residency, issue and expiry dates, and business town and phone.

The lookup page (sbs.naic.org/solar-external-lookup) has no human check; this reads the JSON behind it, one request per
jurisdiction (the API asks for one), individuals only, at most 25 rows each. Every read goes through the exits budget.
Texas (TDI) and Florida (DFS) producers come from `licences`; the other states' insurance departments are in
the project notes.
"""

import asyncio

import httpx

from .. import exits
from ..seed import Finding
from . import _pages
from ._api import UA, tidy
from ._pages import Blocked
from ._socrata import _named, day

NAME = "ids_insurance"
KINDS = {"name"}
PLUG = True  # registers itself as a search source (sources._plugged, rank)
API = "https://api.prod.naic.org/sbs-external-lookup-api"
HEALTH = [f"{API}/lookup"]
STATES = ("AL", "AK", "AZ", "AR", "CT", "DE", "DC", "HI", "ID", "IL", "IA", "KS", "MD", "MA", "MO", "MT", "NE", "NH", "NJ",
          "NM", "NC", "ND", "OK", "OR", "RI", "SC", "SD", "TN", "VT", "WV", "WI")  # SBS jurisdictions, territories left out
AT_ONCE = 4
HEADERS = {"User-Agent": UA, "Accept": "application/json", "Origin": "https://sbs.naic.org", "Referer": "https://sbs.naic.org/"}


def record(st: str, x: dict) -> dict:
    """One SBS row → the record's facts. Its name reads 'LAST, FIRST M' and its address 'City, ST 12345'."""
    town = (x.get("businessAddress") or "").strip()
    return tidy({"fullname": " ".join((x.get("name") or "").split()), "roles": ["insurance licensee"],
                 "licence": f"Insurance: {(x.get('licenseType') or '').title()} ({st})".replace(":  (", ": ("),
                 "licence_number": str(x.get("licenseNumber") or "") or None, "npn": x.get("npn") or None,
                 "lines": x.get("loas") or None, "resident": {"RS": "resident", "NR": "non-resident"}.get(x.get("residency"), x.get("residency")),
                 "issued": day(x.get("licenseEffectiveDate")), "expires": day(x.get("licenseExpirationDate")),
                 "location": town.rsplit(" ", 1)[0] if town[-5:].isdigit() else town or None, "phone": x.get("businessPhone") or None,
                 "business": x.get("dbaName") or None})


async def _state(st: str, first: str, last: str) -> list[dict]:
    async def go(e):
        async with httpx.AsyncClient(proxy=e.proxy, timeout=30, headers=HEADERS) as c:
            r = await c.get(f"{API}/licenseLookup/search", params={
                "jurisdiction": st, "searchType": "Licensee", "entityType": "I", "lastName": last, "firstName": first,
                "businessName": "", "npn": "", "licenseNumber": "", "licenseType": "", "licenseStatus": ""})
        if r.status_code in (401, 403, 429):
            raise Blocked(f"NAIC SBS refused ({r.status_code})")
        r.raise_for_status()
        return r.json()
    return await exits.arun("api.prod.naic.org", go)


async def _all(source, seed, first, last) -> list[Finding]:
    gate = asyncio.Semaphore(AT_ONCE)

    async def one(st):
        async with gate:
            return st, await _state(st, first, last)
    out = []
    for st, rows in await asyncio.gather(*(one(s) for s in STATES)):
        for x in rows or []:
            if not _named({"n": x.get("name")}, "n", first, last):
                continue
            url = f"https://sbs.naic.org/solar-external-lookup/lookup/licensee/summary/{x.get('npn')}?jurisdiction={st}" \
                  f"&licenseNumber={x.get('licenseNumber')}"
            out.append(Finding(source, seed, f"Insurance licence ({st}, NAIC SBS)", url, record(st, x)))
    return out


async def search(seed):
    return await _pages.run(NAME, seed, [("NAIC State Based Systems (31 states and DC)", _all)], "insurance licence lookups")


def selftest():
    r = record("NC", {"name": " QUILL, DORIAN A", "npn": "1234567", "licenseNumber": 1000342361, "licenseType": "PERSONAL LINES",
                      "licenseEffectiveDate": "03/02/2019", "licenseExpirationDate": "03/31/2027", "residency": "RS",
                      "businessAddress": "RALEIGH, NC 27601", "loas": "Property Casualty"})
    assert r["licence_number"] == "1000342361" and r["npn"] == "1234567" and r["issued"] == "2019-03-02", r
    assert r["location"] == "RALEIGH, NC" and r["resident"] == "resident" and r["fullname"] == "QUILL, DORIAN A", r
    print("ids_insurance selftest ok")


if __name__ == "__main__":
    selftest()
