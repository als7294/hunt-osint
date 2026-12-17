"""Self-check for the breach lookups (hunt/sources/_breach, leakcheck, xposedornot, hudsonrock, ahmia).
Run: uv run python test_breach.py  (offline; every identifier here is fictional)"""

import json
import os

from sourcecheck import run, serve
from hunt import match
from hunt.sources import _api, _breach, ahmia, hudsonrock, leakcheck, xposedornot

SECRETS = ("hunter2", "5f4dcc3b5aa765d61d8327deb882cf99", "4111111111111111", "078-05-1120", "fluffy", "Pa55", "C:\\Users\\Kvane\\Temp\\x.exe")
kept = lambda f: json.dumps(f.attrs) + (f.body or "")
clean = lambda fs: all(s not in kept(f) for f in fs for s in SECRETS)

# the parser keeps identifiers and drops every secret, whatever the key is called
rec = {"email": "kv@example.org", "username": "kvane", "password": "hunter2", "hash": "5f4dcc3b5aa765d61d8327deb882cf99",
       "salt": "x", "ssn": "078-05-1120", "card_number": "4111111111111111", "security_answer": "fluffy", "city": "Tampa", "ip": "1.2.3.4"}
assert _breach.scrub(rec) == {"email": "kv@example.org", "username": "kvane", "city": "Tampa"}, _breach.scrub(rec)
assert _breach.site_url("Duolingo.com") == "https://duolingo.com" and _breach.site_url("TrueCaller India") is None
assert _breach.year("2023-08") == "2023" and _breach.year("") == ""
assert match.CLUE_BITS["breach"] < match.CORROBORATES  # a lead, never a second identifier

# LeakCheck, free: breach names → registration findings with a clue each
os.environ.pop(leakcheck.KEY, None)
seen = serve(leakcheck, {"api/public": (200, {"success": True, "found": 2, "fields": ["username", "password", "city"],
                                              "sources": [{"name": "Duolingo.com", "date": "2023-08"}, {"name": "Stratfor", "date": ""}]})})
fs, n, note = run(leakcheck, "kv@example.org", "email")
assert [f.site for f in fs] == ["Duolingo.com", "Stratfor"] and fs[0].url == "https://duolingo.com", fs
assert fs[1].url.startswith(leakcheck.PUBLIC) and fs[0].attrs["kind"] == "registration", fs[1].url
c = fs[0].attrs["clues"][0]
assert c["type"] == "breach" and c["url"].startswith(leakcheck.PUBLIC) and "2023 Duolingo.com breach" in c["quote"], c
assert "password" not in note and "2 breaches" in note, note
serve(leakcheck, {"api/public": (200, {"success": False, "error": "Not found"})})
assert run(leakcheck, "nobody", "username")[0] == []
serve(leakcheck, {"api/public": (200, {"success": False, "error": "Too many requests"})})
try:
    run(leakcheck, "kvane")
    raise AssertionError("a LeakCheck limit is Limited")
except _api.Limited:
    pass
seen = serve(leakcheck, {"api/public": (200, {"success": True, "sources": []})})
run(leakcheck, "+1 (555) 010-0199", "phone")
assert "check=15550100199" in str(seen[0].url), seen

# LeakCheck with a key: the records' other identifiers are kept, their secrets never
os.environ[leakcheck.KEY] = "k"
seen = serve(leakcheck, {"api/v2/query": (200, {"success": True, "found": 2, "result": [
    {"email": "kv@example.org", "source": {"name": "Wattpad.com", "breach_date": "2020-05"}, "username": "kvane_reads",
     "password": "hunter2", "first_name": "Kay", "last_name": "Vane", "city": "Tampa", "fields": ["password"]},
    {"email": "kay.vane@example.net", "source": {"name": "Wattpad.com", "breach_date": "2020-05"}, "hash": SECRETS[1],
     "security_answer": "fluffy", "card_number": SECRETS[2]}]})})
(f,), _, note = run(leakcheck, "kv@example.org", "email")
assert seen[0].headers["x-api-key"] == "k" and "/api/v2/query/kv%40example.org" in str(seen[0].url), seen[0].url
assert f.attrs["other_usernames"] == ["kvane_reads"] and f.attrs["linked_emails"] == ["kay.vane@example.net"], f.attrs
assert f.attrs["names"] == ["Kay Vane"] and f.attrs["city"] == "Tampa" and clean([f]), kept(f)
assert "free lookup" not in note
os.environ.pop(leakcheck.KEY)

# XposedOrNot
serve(xposedornot, {"breach-analytics": (200, {"ExposedBreaches": {"breaches_details": [
    {"breach": "Wattpad", "domain": "wattpad.com", "xposed_date": "2020", "xposed_data": "Email addresses;Passwords;Usernames",
     "details": "A story site.", "xposed_records": 271000000, "verified": "Yes", "password_risk": "easytocrack"}]},
    "PastesSummary": {"cnt": 2}})})
(f,), _, note = run(xposedornot, "kv@example.org", "email")
assert f.url == "https://wattpad.com" and f.attrs["exposed"] == ["Email addresses", "Passwords", "Usernames"], f.attrs
assert "password_risk" not in f.attrs and "2020 Wattpad breach" in f.attrs["clues"][0]["quote"] and "2 paste" in note
serve(xposedornot, {"breach-analytics": (200, {"ExposedBreaches": None, "PastesSummary": {"cnt": 0}})})
assert run(xposedornot, "nobody@example.org", "email")[0] == []

# Hudson Rock: the computer and the masked logins kept; the passwords and the malware path dropped
serve(hudsonrock, {"search-by-username": (200, {"stealers": [{"date_compromised": "2025-02-01T10:00:00.000Z",
    "computer_name": "DESKTOP-1AB (Kvane)", "operating_system": "Windows 11", "stealer_family": "Lumma", "total_user_services": 40,
    "top_logins": ["k****@gmail.com", ""], "top_passwords": ["Pa55", "hunter2"], "malware_path": SECRETS[-1], "ip": "1.2.***"}]})})
(f,), _, _ = run(hudsonrock, "kvane")
assert f.attrs["computer_name"] == "DESKTOP-1AB (Kvane)" and f.attrs["top_logins"] == ["k****@gmail.com"] and clean([f]), kept(f)
assert "2025-02-01" in f.attrs["clues"][0]["quote"] and "ip" not in f.attrs
serve(hudsonrock, {"search-by-email": (400, "Cannot complete search for a reserved domain.")})
assert run(hudsonrock, "kv@example.com", "email")[0] == []

# Ahmia: the form's token is sent; only results that show the term count; the onion is never the link opened
HOME = '<form><input id="id_q" name="q"><input type="hidden" name="91" value="ab12"></form>'
PAGE = """<li class="result"><h4><a href="/search/redirect?search_term=kvane&redirect_url=http://abc.onion/u/kvane">kvane's page</a></h4>
<p>posts by kvane</p><cite>abc.onion</cite><span class="lastSeen" data-timestamp="Dec. 1, 2026">3 days</span></li>
<li class="result"><h4><a href="/search/redirect?search_term=kvane&redirect_url=http://xyz.onion/">Market</a></h4><p>other</p></li>"""
seen = serve(ahmia, {"/search/": (200, PAGE), "ahmia.fi/": (200, HOME)})
(f,), _, _ = run(ahmia, "kvane")
assert "91=ab12" in str(seen[-1].url) and f.attrs["onion"] == "http://abc.onion/u/kvane", seen[-1].url
assert f.url.startswith("https://ahmia.fi/search/?q=kvane#") and f.attrs["clues"][0]["url"] == "https://ahmia.fi/search/?q=kvane"
assert all("onion" not in r.url.host for r in seen)  # never asks a .onion host
serve(ahmia, {"/search/": (200, PAGE.split("\n<li")[0] * 70), "ahmia.fi/": (200, HOME)})
fs, _, note = run(ahmia, "kvane")
assert len(fs) == _breach.MAX and "70 .onion pages" in note and "first 60 kept" in note, note
print("ok")
