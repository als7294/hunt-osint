"""Email or username → infostealer logs that hold it, from Hudson Rock's free OSINT lookup (cavalier.hudsonrock.com).

An infostealer log is what malware copied off one infected computer. Hudson Rock's free lookup says when, the computer's
name (Windows puts the user's name in it, "DESKTOP-1AB2C3D (Jane)"), its system and the logins saved on it, masked by
Hudson Rock itself ("j*******@gmail.com"). Each computer becomes one mention with a "breach" clue, a lead to confirm. The
saved passwords it also returns (masked) and the malware's path are dropped at the parser (_breach.scrub), never kept.
"""

import json
from urllib.parse import quote

from ..seed import Finding
from ._api import client, fetch, tidy
from ._breach import clue, scrub

NAME = "hudsonrock"
KINDS = {"email", "username"}
API = "https://cavalier.hudsonrock.com/api/json/v2/osint-tools/search-by-"
HEALTH_NOTE = "a free lookup with no status page; a probe would spend a lookup"


async def search(seed):
    v = seed.value.strip()
    url = f"{API}{seed.kind}?{seed.kind}={quote(v)}"
    async with client() as c:
        r = await fetch(c, url, missing=(400, 404))  # 400: a reserved domain (example.com) it won't search
    stealers = ((r.json() if r else None) or {}).get("stealers") or []
    found = []
    for i, s in enumerate(stealers):
        when = str(s.get("date_compromised") or "")[:10]
        rec = scrub({"date_compromised": when, "computer_name": s.get("computer_name"), "operating_system": s.get("operating_system"),
                     "stealer_family": s.get("stealer_family"), "user_services": s.get("total_user_services"),
                     "top_logins": [x for x in s.get("top_logins") or [] if x],
                     "top_passwords": s.get("top_passwords"), "malware_path": s.get("malware_path")})  # the last two: dropped
        pc = rec.get("computer_name") or "a computer"
        attrs = tidy({**rec, "clues": [clue(url, f"an infostealer log from {pc}, infected {when or 'on an unknown date'}, holds the "
                                                 f"{seed.kind} {v} (Hudson Rock)")]})
        found.append(Finding(NAME, seed, "Infostealer log (Hudson Rock)", f"{url}#{i + 1}", attrs, body=json.dumps(rec)))
    return found, 1, (f"Hudson Rock: {len(found)} infected computers hold it" if found
                      else "Hudson Rock: no infostealer log holds it")
