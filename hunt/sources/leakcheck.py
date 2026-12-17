"""Email, username or phone → the breaches that list it, from LeakCheck (leakcheck.io).

Free and keyless: the public API names each breach (site and month) and the kinds of data the matching records hold, not
their values. Each breach becomes a registration finding (the identifier had an account on that site) with a "breach"
clue, a lead to confirm. HUNT_LEAKCHECK_KEY switches to the v2 API, whose records
also carry the other identifiers beside it (emails, usernames, names, phones, town): those are kept on the finding
(other_usernames feeds the pivots), and every password or hash in them is dropped at the parser (_breach.scrub).
"""

import json
import os
import re
from urllib.parse import quote

from ..seed import Finding
from ._api import Limited, client, fetch, tidy
from ._breach import MAX, clue, scrub, site_url, year

NAME = "leakcheck"
KINDS = {"email", "username", "phone"}
PUBLIC = "https://leakcheck.io/api/public?check="
V2 = "https://leakcheck.io/api/v2/query/"
KEY = "HUNT_LEAKCHECK_KEY"
KEY_URL = "https://leakcheck.io/pricing"
KEY_FREE = "paid ($9.99/month): each breach record's other emails, usernames, names, phones and town"
HEALTH = "https://leakcheck.io/api/public?check=example"  # an answer for a dummy word spends nothing of ours


def _value(seed) -> str:
    return re.sub(r"\D", "", seed.value) if seed.kind == "phone" else seed.value.strip()


def _say(seed) -> str:
    return {"email": "the email", "username": "the username", "phone": "the phone number"}[seed.kind] + f" {seed.value}"


async def search(seed):
    v, key = _value(seed), os.environ.get(KEY)
    url = (V2 + quote(v) + "?type=auto") if key else PUBLIC + quote(v)
    async with client(**({"X-API-Key": key} if key else {})) as c:
        r = await fetch(c, url, missing=())
    d = r.json()
    if not d.get("success"):
        err = str(d.get("error") or "")
        if err.lower() == "not found":
            return [], 1, "LeakCheck lists it in no breach"
        if re.search(r"limit|too many|quota", err, re.I):
            raise Limited(f"LeakCheck: {err}")
        raise RuntimeError(f"LeakCheck: {err}")
    # one entry per breach: {breach, breach_date, + the scrubbed record fields (v2 only)}
    breaches: dict[str, dict] = {}
    if key:
        for rec in d.get("result") or []:
            src = rec.get("source") or {}
            b = breaches.setdefault(src.get("name") or "unnamed breach", {"breach_date": src.get("breach_date") or "", "records": []})
            b["records"].append(scrub(rec))
    else:
        for s in d.get("sources") or []:
            breaches.setdefault(s.get("name") or "unnamed breach", {"breach_date": s.get("date") or "", "records": []})
    found = []
    for name, b in list(breaches.items())[:MAX]:
        recs = b["records"]
        each = lambda *ks: sorted({str(r[k]) for r in recs for k in ks if r.get(k)} - {v})
        y = year(b["breach_date"])
        attrs = tidy({"kind": "registration", "breach": name, "breach_date": b["breach_date"],
                      "linked_emails": each("email"), "other_usernames": each("username", "login"),
                      "names": each("name", "full_name", "profile_name") or sorted({" ".join(filter(None, (r.get("first_name"), r.get("last_name"))))
                                                                                     for r in recs} - {""}),
                      "phones": each("phone"), "dob": each("dob"), "address": each("address"), "city": each("city"),
                      "state": each("state"), "country": each("country"),
                      "clues": [clue(url, f"listed in the {y + ' ' if y else ''}{name} breach with {_say(seed)} (LeakCheck)")]})
        for k in ("dob", "address", "city", "state", "country"):  # one value reads as the field; several stay a list
            if isinstance(attrs.get(k), list) and len(attrs[k]) == 1:
                attrs[k] = attrs[k][0]
        found.append(Finding(NAME, seed, name, site_url(name) or f"{url}#{quote(name)}", attrs,
                             body=json.dumps({"breach": name, "date": b["breach_date"], "records": recs})))
    more = len(breaches) - len(found)
    kinds = ", ".join(f for f in d.get("fields") or [] if f != "password")
    return found, 1, (f"LeakCheck lists it in {len(breaches)} breaches" + (f" ({more} beyond the first {MAX} not kept)" if more else "")
                      + (f"; their records hold: {kinds}" if kinds else "")
                      + ("" if key else "; free lookup: breach names only, no record values"))
