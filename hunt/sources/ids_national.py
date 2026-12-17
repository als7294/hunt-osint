"""Nationwide public identifiers (`ids_national`): name → records that carry a number tying a person down, any state.

- FINRA BrokerCheck and the SEC's adviser search (one index, two scopes): stockbrokers and investment advisers, with
  their CRD number, middle name, other names used, current and past firms and each branch's city.
- Federal Bureau of Prisons inmate locator: everyone in federal custody since 1982, with the register number, age,
  facility and release date.

Both are the agencies' own JSON behind their public search pages, read logged out, one request per name, through the
exits budget. NPI (doctors, nurses) and FMCSA (carriers) have their own sources. the project notes lists the rest.
"""

import httpx

from .. import exits
from ..seed import Finding
from . import _pages
from ._api import UA, tidy
from ._pages import Blocked
from ._socrata import _named, place

NAME = "ids_national"
KINDS = {"name"}
PLUG = True  # registers itself as a search source (sources._plugged, rank)
FINRA = "https://api.brokercheck.finra.org/search/individual"
BOP = "https://www.bop.gov/PublicInfo/execute/inmateloc"
HEALTH = [FINRA, BOP]
ROWS = 50


async def _json(url: str, params: dict) -> tuple[dict, str]:
    async def go(e):
        async with httpx.AsyncClient(proxy=e.proxy, timeout=30, follow_redirects=True,
                                     headers={"User-Agent": UA, "Accept": "application/json"}) as c:
            r = await c.get(url, params=params)
        if r.status_code in (401, 403, 429) or "json" not in r.headers.get("content-type", ""):
            raise Blocked(f"{httpx.URL(url).host} refused ({r.status_code})")
        return r
    r = await exits.arun(httpx.URL(url).host, go)
    return r.json(), r.text


def broker(src: dict) -> dict:
    """One BrokerCheck hit → the record's facts: CRD, name forms, firms and their branch towns."""
    jobs = src.get("ind_current_employments") or src.get("ind_ia_current_employments") or []
    first = jobs[0] if jobs else {}
    return tidy({"fullname": " ".join(p for p in (src.get("ind_firstname"), src.get("ind_middlename"),
                                                   src.get("ind_lastname")) if p).title(),
                 "middle_name": (src.get("ind_middlename") or "").title() or None,
                 "former_names": [n.title() for n in src.get("ind_other_names") or []],
                 "crd": str(src.get("ind_source_id") or "") or None, "licence": "Securities registration (FINRA/SEC)",
                 "licence_number": f"CRD {src['ind_source_id']}" if src.get("ind_source_id") else None,
                 "business": first.get("firm_name"), "location": place(first.get("branch_city"), first.get("branch_state")),
                 "employers": [j.get("firm_name") for j in jobs if j.get("firm_name")],
                 "status": "registered" if src.get("ind_bc_scope") == "Active" or src.get("ind_ia_scope") == "Active" else
                 "not currently registered", "disclosures": src.get("ind_bc_disclosure_fl") == "Y" or None,
                 "registered_since": src.get("ind_industry_cal_date")})


def inmate(x: dict) -> dict:
    """One BOP locator row → register number, name forms, age (a birth-year range), facility, release date."""
    return tidy({"fullname": " ".join(p for p in (x.get("nameFirst"), x.get("nameMiddle"), x.get("nameLast"),
                                                   x.get("suffix")) if p).title(),
                 "middle_name": (x.get("nameMiddle") or "").title() or None, "age": x.get("age") or None,
                 "register_number": x.get("inmateNum"), "licence": "Federal Bureau of Prisons register number",
                 "licence_number": x.get("inmateNum"), "facility": x.get("faclName"),
                 "released": x.get("actRelDate") or None, "release_planned": x.get("projRelDate") or None,
                 "sex": x.get("sex")})


async def _finra(source, seed, first, last) -> list[Finding]:
    data, body = await _json(FINRA, {"query": f"{first} {last}", "nrows": ROWS, "start": 0, "wt": "json",
                                     "includePrevious": "true"})
    out = []
    for hit in (data.get("hits") or {}).get("hits") or []:
        s = hit.get("_source") or {}
        if not _named({"n": f"{s.get('ind_firstname')} {s.get('ind_lastname')}"}, "n", first, last):
            continue
        out.append(Finding(source, seed, "FINRA BrokerCheck", f"https://brokercheck.finra.org/individual/summary/{s['ind_source_id']}",
                           {**broker(s), "roles": ["registered representative"]}, body=body))
    return out


async def _bop(source, seed, first, last) -> list[Finding]:
    data, body = await _json(BOP, {"todo": "query", "output": "json", "nameFirst": first, "nameLast": last})
    rows = data.get("InmateLocator") or []
    if data.get("Captcha") and not rows:
        raise Blocked("BOP inmate locator asks for a human check")
    return [Finding(source, seed, "Federal Bureau of Prisons inmate locator",
                    f"https://www.bop.gov/inmateloc/#{x['inmateNum']}", {**inmate(x), "roles": ["federal inmate"]}, body=body)
            for x in rows if x.get("inmateNum") and _named({"n": f"{x.get('nameFirst')} {x.get('nameLast')}"}, "n", first, last)]


SITES = [("FINRA BrokerCheck", _finra), ("Federal Bureau of Prisons", _bop)]


async def search(seed):
    return await _pages.run(NAME, seed, SITES, "nationwide ID registries")


def selftest():
    b = broker({"ind_source_id": 1234567, "ind_firstname": "DORIAN", "ind_middlename": "A", "ind_lastname": "QUILL",
                "ind_other_names": ["DORIAN QUILLE"], "ind_bc_scope": "Active",
                "ind_current_employments": [{"firm_name": "Example Securities", "branch_city": "Ocala", "branch_state": "FL"}]})
    assert b["licence_number"] == "CRD 1234567" and b["location"] == "Ocala, FL" and b["middle_name"] == "A", b
    i = inmate({"nameFirst": "DORIAN", "nameLast": "QUILL", "inmateNum": "12345-678", "age": "41", "faclName": "Example"})
    assert i["register_number"] == "12345-678" and i["age"] == "41", i
    print("ids_national selftest ok")


if __name__ == "__main__":
    selftest()
