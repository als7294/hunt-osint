"""Email → the breaches that list it, from XposedOrNot (xposedornot.com, free, no key; its code is open on GitHub).

One call (breach-analytics) names each breach with its site, year and the kinds of data it exposed. Each becomes a
registration finding (the email had an account on that site) with a "breach" clue, a lead to confirm. XposedOrNot never
returns record values, so there is nothing secret to drop; the fields still go through _breach.scrub.
"""

import json
from urllib.parse import quote

from ..seed import Finding
from ._api import client, fetch, tidy
from ._breach import MAX, clue, scrub

NAME = "xposedornot"
KINDS = {"email"}
API = "https://api.xposedornot.com/v1/breach-analytics?email="
HEALTH = "https://api.xposedornot.com/v1/breaches"


async def search(seed):
    email = seed.value.strip().lower()
    url = API + quote(email)
    async with client() as c:
        r = await fetch(c, url)
    d = (r.json() if r else None) or {}
    rows = ((d.get("ExposedBreaches") or {}).get("breaches_details")) or []
    pastes = int(((d.get("PastesSummary") or {}).get("cnt")) or 0)
    found = []
    for b in rows[:MAX]:
        name, dom, y = b.get("breach") or "unnamed breach", (b.get("domain") or "").strip().lower(), str(b.get("xposed_date") or "")
        rec = scrub({"breach": name, "breach_date": y, "domain": dom, "description": b.get("details"), "records": b.get("xposed_records"),
                     "verified": b.get("verified"),
                     "exposed": [x.strip() for x in str(b.get("xposed_data") or "").split(";") if x.strip()]})
        attrs = tidy({"kind": "registration", **rec,
                      "clues": [clue(url, f"listed in the {y + ' ' if y else ''}{name} breach ({dom or 'site not named'}) "
                                          f"with the email {email} (XposedOrNot)")]})
        found.append(Finding(NAME, seed, name, f"https://{dom}" if dom else f"https://xposedornot.com/xposed#{quote(name)}",
                             attrs, body=json.dumps(rec)))
    said = f"XposedOrNot lists it in {len(rows)} breaches" + (f" (the first {MAX} kept)" if len(rows) > MAX else "")
    return found, 1, (said if found else "XposedOrNot lists it in no breach") + (f"; {pastes} paste mentions (not opened)" if pastes else "")
