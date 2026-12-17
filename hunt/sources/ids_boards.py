"""State licensing boards, one reader per vendor family (`ids_boards`): name → licences with their numbers.

Many boards run the same software, so one reader covers every board on it:
- MyLicense eGov (`.../verification/Search.aspx`, ASP.NET, fields `t_web_lookup__first_name` / `__last_name`): New
  Jersey Consumer Affairs (about 50 boards) and Rhode Island Health (every health profession). Its results table is
  read by its header, so a board that orders or names its columns differently still reads.
- GL Suite "Gateway" verification pages (Georgia and Mississippi medical, Mississippi nursing, Alabama medical, North
  Carolina medical), Indiana's eVerification and Nursys sit behind a human check: the records map lists them
  (data/ids_sources.json, access "captcha"): never passed, not searched, noted quietly (lockin.not_searched).

Every request goes through the exits budget (one site per host). A challenge page raises Blocked, so the note names
the board and the others carry on. the project notes lists every state and what reads it.
"""

import re
from urllib.parse import urljoin

import httpx

from .. import exits
from ..seed import Finding
from . import _pages
from ._api import UA, tidy
from ._pages import WALL, Blocked, cells, hidden
from ._socrata import _named, place

NAME = "ids_boards"
KINDS = {"name"}
PLUG = True  # registers itself as a search source (sources._plugged, rank)
MYLICENSE = [  # (label, state, search page)
    ("New Jersey licence (Consumer Affairs)", "NJ", "https://newjersey.mylicense.com/verification/Search.aspx"),
    ("Rhode Island health licence (RIDOH)", "RI", "https://healthri.mylicense.com/verification/Search.aspx"),
]
HEALTH = [u for _, _, u in MYLICENSE]
COLUMNS = {"full name": "fullname", "name": "fullname", "license number": "licence_number", "license #": "licence_number",
           "profession": "profession", "license type": "licence", "license status": "status", "status": "status",
           "city": "city", "state": "state", "expiration date": "expires", "issue date": "issued"}


def rows(page: str) -> list[dict]:
    """The results table by its header: [{fullname, licence_number, profession, licence, status, city, state, href}]."""
    out, head = [], None
    for row in cells(page):
        keys = [COLUMNS.get(c.lower().strip(" :")) for c in row[:-1]]
        if "fullname" in keys and "licence_number" in keys:
            head = keys
            continue
        if head and len(row) - 1 == len(head):
            r = {k: v for k, v in zip(head, row[:-1]) if k and v}
            r["href"] = row[-1]
            out.append(r)
    return out


def _record(label, state, url, r) -> dict:
    kind, prof = r.get("licence"), r.get("profession")
    return tidy({"fullname": r.get("fullname"), "roles": ["licence holder"],
                 "licence": f"{prof}: {kind}" if prof and kind and kind != prof else prof or kind,
                 "licence_number": r.get("licence_number"), "status": r.get("status"),
                 "location": place(r.get("city"), r.get("state") or state), "issued": r.get("issued"),
                 "expires": r.get("expires"), "verify": url})


async def mylicense(label: str, state: str, url: str, first: str, last: str) -> list[Finding]:
    """One MyLicense search: the form's own fields posted back with the name filled in."""
    async def go(e):
        async with httpx.AsyncClient(proxy=e.proxy, timeout=40, follow_redirects=True, headers={"User-Agent": UA}) as c:
            form = await c.get(url)
            if form.status_code in (403, 429) or WALL.search(form.text[:20000]):
                raise Blocked(f"{label}: a human check ({form.status_code})")
            fields = re.findall(r'<(?:input|select)[^>]*name="(t_web_lookup__\w+|sch_button)"', form.text)
            await _pages.sleep()
            r = await c.post(url, data={**hidden(form.text), **{f: "" for f in fields}, "sch_button": "Search",
                                        "t_web_lookup__first_name": first, "t_web_lookup__last_name": last})
            if r.status_code in (403, 429) or WALL.search(r.text[:20000]):
                raise Blocked(f"{label}: a human check ({r.status_code})")
            return r
    r = await exits.arun(httpx.URL(url).host, go)
    found = {}
    for row in rows(r.text):
        if not _named({"name": row.get("fullname")}, "name", first, last):
            continue
        link = urljoin(str(r.url), row["href"]) if row.get("href") else f"{url}#{row.get('licence_number')}"
        found.setdefault(link, Finding(NAME, None, label, link, _record(label, state, url, row), body=r.text))
    return list(found.values())


def _site(label, state, url):
    async def fn(source, seed, first, last):
        out = await mylicense(label, state, url, first, last)
        for f in out:
            f.seed = seed
        return out
    return label, fn


SITES = [_site(*s) for s in MYLICENSE]


async def search(seed):
    found, answered, note = await _pages.run(NAME, seed, SITES, "licensing boards (MyLicense)")
    return found, answered, note


def selftest():
    page = ("<table><tr><th>Full Name</th><th>License Number</th><th>Profession</th><th>License Type</th>"
            "<th>License Status</th><th>City</th><th>State</th></tr>"
            '<tr><td><a href="Details.aspx?result=1">QUILL, DORIAN A</a></td><td>MD12345</td><td>Medicine</td>'
            '<td>Physician</td><td>Active</td><td>Newport</td><td>RI</td></tr></table>')
    got = rows(page)
    assert got == [{"fullname": "QUILL, DORIAN A", "licence_number": "MD12345", "profession": "Medicine",
                    "licence": "Physician", "status": "Active", "city": "Newport", "state": "RI",
                    "href": "Details.aspx?result=1"}], got
    rec = _record("RI", "RI", "https://x/Search.aspx", got[0])
    assert rec["licence"] == "Medicine: Physician" and rec["location"] == "Newport, RI", rec
    print("ids_boards selftest ok")


if __name__ == "__main__":
    selftest()
