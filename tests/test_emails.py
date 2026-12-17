"""Self-check for published emails (hunt/emails.py). Run: uv run python test_emails.py

Offline, fictional people and .test sites only: every request goes to a mock transport.
"""

import asyncio
import json
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp()

import httpx  # noqa: E402

from hunt import app, emails, pivot  # noqa: E402
from hunt.case import Case  # noqa: E402
from hunt.seed import Seed  # noqa: E402
from hunt.sources import _api  # noqa: E402

_api.BACKOFF = 0  # the one retry after a refusal, without the wait

HOME = """<html><body><h1>Vell Forge</h1><p>Say hi: <a href="mailto:hello@vellforge.test">write to us</a></p>
<a href="/work">Work</a> <a href="/contact-us">Contact</a> <a href="https://github.com/velvetforge">GitHub</a></body></html>"""
CONTACT = """<html><body><script>var x = "tracker@ads.test";</script>
<p>Dorian Vell, smith: d.vell@mail.test</p>
<p>Jane Roe, office manager: jane@vellforge.test</p>
<p>Jane Roe takes bookings at info@vellforge.test</p>
<p>My sister's email is mira@mail.test.</p>
<p>Orders: velvetforge.orders@mail.test</p><img src="/img/logo@2x.png"> logo@2x.png
<a href="mailto:%20dorian.vell@forgemail.test?subject=Hi">mail</a></body></html>"""
RDAP = {"entities": [
    {"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Dorian Vell"], ["email", {}, "text", "dv@forgemail.test"]]]},
    {"roles": ["technical"], "vcardArray": ["vcard", [["fn", {}, "text", "Host Co"], ["email", {}, "text", "noc@host.test"]]]},
    {"roles": ["registrar"], "entities": [{"roles": ["abuse"], "vcardArray": ["vcard", [["email", {}, "text", "abuse@reg.test"]]]}]}]}
PAGES = {"https://www.vellforge.test/": HOME, "https://www.vellforge.test/contact-us": CONTACT,
         "https://captcha.test/": "<html><title>Just a moment</title>Verify you are human</html>"}
asked = []


def handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    asked.append(url)
    if url == "https://rdap.org/domain/vellforge.test":
        return httpx.Response(200, json=RDAP)
    if url.startswith("https://walled.test"):
        return httpx.Response(403, text="Forbidden")
    if url in PAGES:
        return httpx.Response(200, text=PAGES[url], headers={"content-type": "text/html"})
    return httpx.Response(404)


emails.client = lambda timeout=20, **h: httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True, headers=h)

subject = [Seed("name", "Dorian Vell"), Seed("username", "velvetforge")]
acct = lambda url, p, site, decision=None: {"url": url, "site": "Tube", "probability": p, "verdict": "likely",
                                            "decision": decision, "seed": {"kind": "username", "value": "velvetforge"},
                                            "attrs": {"website": site}, "reasons": [], "tags": [], "found_by": ["maigret"], "evidence": []}
theirs = acct("https://tube.test/velvetforge", 0.9, "https://www.vellforge.test/about", decision="him")
report = {"subject_seeds": [{"kind": s.kind, "value": s.value} for s in subject], "candidates": [
    theirs,
    acct("https://chess.test/velvetforge", 0.9, "https://walled.test/", decision="him"),  # refuses: asked twice, then skipped
    acct("https://pics.test/velvetforge", 0.9, "https://captcha.test/", decision="him"),  # a bot wall: asked twice, then skipped
    acct("https://dev.test/velvetforge", 0.95, "https://github.com/velvetforge", decision="him"),  # a shared platform: skipped
    acct("https://lab.test/velvetforge", 0.9, "https://www.whitepages.com/name/Dorian-Vell", decision="him"),  # people search: skipped
    acct("https://far.test/velvetforge", 0.95, "https://stranger.test/"),  # scored likely but not marked: never read
    {**acct("https://set.test/velvetforge", 0.95, "https://www.vellset.test/"), "tier": "set"},  # Hunt set it by strong ties: read
    acct("https://nope.test/velvetforge", 0.9, "https://nope.test/", decision="not him"),
]}
case = Case("emails test", "self-check, fictional")
case.add_seeds(subject)
found = asyncio.run(emails.collect(case, report))
by = {e["value"]: e for e in found}

# Shown and theirs: a role address, a line naming the subject, an address carrying their handle, the RDAP registrant
assert set(by) == {"hello@vellforge.test", "d.vell@mail.test", "velvetforge.orders@mail.test", "dv@forgemail.test",
                   "dorian.vell@forgemail.test"}, by  # an encoded mailto: read; an image name never an address
assert by["hello@vellforge.test"]["why"] == "listed on www.vellforge.test's home page"
assert by["d.vell@mail.test"]["why"] == "listed on www.vellforge.test's contact page"
assert by["dv@forgemail.test"]["why"] == "the registrant contact in vellforge.test's public RDAP record"
# Never someone else's (C13): staff, a line naming another person, a relative, a script's string, technical/abuse contacts
assert not {"jane@vellforge.test", "info@vellforge.test", "mira@mail.test", "tracker@ads.test", "noc@host.test", "abuse@reg.test"} & set(by)
assert any(u.startswith("https://www.vellset.test/") for u in asked), asked
# Only the subject's own sites, each read once; a refused page is retried once, then skipped, and RDAP is still asked
assert not any(h in u for u in asked for h in ("github.com", "whitepages", "stranger.test", "nope.test")), asked
assert sum(u.startswith("https://walled.test") for u in asked) == 2 and sum(u.startswith("https://captcha.test") for u in asked) == 2
assert {"https://rdap.org/domain/walled.test", "https://rdap.org/domain/captcha.test"} <= set(asked)
assert sum(r["action"] == "email page" and "skipped" in r["detail"] for r in case.rows("select action, detail from audit")) == 2
before = len(asked)
asyncio.run(emails.collect(case, report))
assert len(asked) == before and len(emails.stored(case)) == len(found)  # read once: nothing asked again

# RDAP: a privacy or proxy service, or a contact named as someone else, is never kept
proxy = {"entities": [{"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "REDACTED FOR PRIVACY"],
                                                                         ["email", {}, "text", "x1@privacyguard.test"]]]}]}
other = {"entities": [{"roles": ["administrative"], "vcardArray": ["vcard", [["fn", {}, "text", "Webby Designs"],
                                                                             ["email", {}, "text", "studio@webby.test"]]]}]}
assert emails.registrant(proxy, report["subject_seeds"]) == [] and emails.registrant(other, report["subject_seeds"]) == []

# Leads, searched only when ticked, and the person card lists each with where it was shown
leads = {s["value"]: s for s in pivot.suggestions({**report, "published_emails": found})}
assert leads["d.vell@mail.test"] == {"value": "d.vell@mail.test", "kind": "email", "source_url": "https://www.vellforge.test/contact-us",
                                     "why": "listed on www.vellforge.test's contact page"}
card = {e["value"]: e["sources"] for e in app._profile([theirs], found)["emails"]}
assert card["d.vell@mail.test"] == ["www.vellforge.test's contact page"] and "dv@forgemail.test" in card
assert app._profile([], found)["emails"] == []  # the account that lists the site isn't theirs any more: nothing
# Records judged to be the subject already carry theirs: a lead and a card line, from the record itself
filing = {**acct("https://biz.test/filing/77", 0.9, ""), "site": "Business registry", "found_by": ["businesses"],
          "attrs": {"fullname": "Dorian Vell", "email": "forge@vell.test"}}
assert any(s["value"] == "forge@vell.test" for s in pivot.suggestions({**report, "candidates": [filing]}))
assert [e["sources"] for e in app._profile([filing])["emails"]] == [["Business registry"]]
# the name before the @ is a username lead too, unless it's a shared mailbox or a bare first name
blog = {**acct("https://kv.test/about", 0.9, ""), "attrs": {"bio": "write to kestrelvane@example.org or info@kv.test"}}
leads = {(x["kind"], x["value"]) for x in pivot.suggestions({**report, "candidates": [blog]})}
assert ("username", "kestrelvane") in leads and ("username", "info") not in leads and pivot.email_handle("dana@example.org") is None, leads
print("ok")

# A bio link → a link-in-bio page → the person's own site: a mailto link, a plain address, one written out
# ("name (at) domain (dot) test") and a résumé PDF; the agency's and the web designer's addresses are never theirs.
def _pdf(lines: list[str]) -> bytes:
    """A one-page PDF with a real text layer, made by hand (no PDF writer needed)."""
    stream = ("BT /F1 12 Tf 14 TL 72 740 Td " + " ".join(f"({x}) Tj T*" for x in lines) + " ET").encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)


LINKS = """<html><body><h1>@dquell</h1><a href="https://quellfilms.example">My site</a>
<a href="mailto:dq.links@mail.test">Email me</a><p>Brand deals: talent@agency.test</p></body></html>"""
SITE = """<html><head><title>Dorian Quell · Filmmaker</title></head><body><h1>Dorian Quell</h1>
<p>Say hi: <a href="mailto:dorian@quellfilms.example">write to me</a></p><p>Bookings: bookings@quellfilms.example</p>
<p>Personal: dorianq (at) mailbox (dot) example</p><a href="/files/Dorian-Quell-Resume.pdf">My résumé</a>
<footer>Site by Webco · help@webco.test</footer></body></html>"""
CV = _pdf(["Dorian Quell", "Filmmaker | Tucson, AZ | dorian.cv@mail.example", "", "Experience",
           "Director, Quell Films, 2019 - present", "Camera operator, Desert Media, 2015 - 2019", "", "Education",
           "B.A. Film Studies, University of Arizona, 2015", "", "Skills", "Directing, editing, color grading"])
asked2 = []


def handler2(request):
    url = str(request.url).rstrip("/")
    asked2.append(url)
    if url == "https://linktr.ee/dquell":
        return httpx.Response(200, text=LINKS, headers={"content-type": "text/html"})
    if url == "https://quellfilms.example":
        return httpx.Response(200, text=SITE, headers={"content-type": "text/html"})
    if url == "https://quellfilms.example/files/Dorian-Quell-Resume.pdf":
        return httpx.Response(200, content=CV, headers={"content-type": "application/pdf"})
    return httpx.Response(404)


emails.client = lambda timeout=20, **h: httpx.AsyncClient(transport=httpx.MockTransport(handler2), follow_redirects=True, headers=h)
case2 = Case("emails test 2", "self-check, fictional")
case2.add_seeds([Seed("name", "Dorian Quell")])
chosen = acct("https://insta.test/dquell", 0.95, "https://linktr.ee/dquell", decision="him")
report2 = {"subject_seeds": [{"kind": "name", "value": "Dorian Quell"}], "candidates": [chosen]}
import time  # noqa: E402
t0 = time.monotonic()
by2 = {e["value"]: e for e in asyncio.run(emails.collect(case2, report2))}
assert set(by2) == {"dq.links@mail.test", "dorian@quellfilms.example", "bookings@quellfilms.example", "dorianq@mailbox.example",
                    "dorian.cv@mail.example"}, by2
assert by2["dq.links@mail.test"]["why"] == "on the link-in-bio page linktr.ee"
assert by2["dorianq@mailbox.example"]["why"] == "written out on quellfilms.example's home page"
assert by2["dorian.cv@mail.example"]["why"] == "written in the résumé on quellfilms.example"
assert not {"talent@agency.test", "help@webco.test"} & set(by2)
assert time.monotonic() - t0 < 5, time.monotonic() - t0
print("ok: bio link -> link page -> site, mailto, plain, written-out and résumé addresses,", round(time.monotonic() - t0, 2), "s")

# No address of their own on their pages: the common forms from their handles and name (middle initial, a trailing
# digit), checked silently with Hunt's own email sources; what two checks confirm is a "possible email" naming both
from hunt import emailfind  # noqa: E402
checked = []


async def fake_confirm(addrs):
    checked.extend(addrs)
    return {"dq_films@gmail.com": ["Gravatar has a picture for it", "holehe finds an account for it"],
            "dq_films@outlook.com": ["outlook.com's sign-up page says the name is taken"]}  # one check: not enough
emails.CONFIRM = fake_confirm
emails.client = lambda timeout=20, **h: httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404)), headers=h)
case3 = Case("emails test 3", "self-check, fictional")
report3 = {"subject_seeds": [{"kind": "name", "value": "Dorian Quell"}, {"kind": "name", "value": "Dorian J Quell"}],
           "candidates": [acct("https://insta.test/dq_films", 0.95, "", decision="him")]}
by3 = {e["value"]: e for e in asyncio.run(emails.collect(case3, report3))}
# the handle step asks first (Outlook, iCloud: stage 1 only; its Gmail forms go to Google, signed out here), then the name step
# every Gmail form goes to Google first (11 here); the 5 left of the 16 are Outlook and iCloud, the handle as written first
assert checked[:5] == ["dq_films@outlook.com", "dq_films@icloud.com", "dqfilms@outlook.com", "dqfilms@icloud.com",
                       "realdqfilms@outlook.com"], checked
checked = checked[5:]
assert len(checked) <= emailfind.MOST and checked[:3] == ["dq_films@gmail.com", "dorian.quell@gmail.com", "dorianquell@gmail.com"], checked
assert {"doriamjquell@gmail.com"} - set(checked) and "dorianjquell@gmail.com" in checked and "dorianjquell5@gmail.com" in checked, checked
assert by3["dq_films@gmail.com"]["possible"] and by3["dq_films@gmail.com"]["from_url"] == "https://insta.test/dq_films"
assert by3["dq_films@gmail.com"]["why"] == "possible email: Gravatar has a picture for it; holehe finds an account for it", by3
assert "dq_films@icloud.com" not in by3  # no check says it exists
assert by3["dq_films@outlook.com"]["possible"] and by3["dq_films@outlook.com"]["why"] == (  # their own handle: one check is enough
    "possible email: its own handle dq_films on https://insta.test/dq_films; outlook.com's sign-up page says the name is taken")
forms = emailfind.candidates("Dorian Quell", ["dqx"], most=200)
assert {"realdqx@gmail.com", "thedqx@gmail.com", "dqxofficial@gmail.com", "dqxtv@gmail.com", "dqxmedia@gmail.com", "dqxfilms@gmail.com",
        "dquell@gmail.com", "dqx@yahoo.com", "dorian.quell@outlook.com"} <= set(forms), forms
emails.CONFIRM = None
print("ok: possible emails from handles, checked silently, labelled with the check")

# Handle-built guesses: exact handles first, Gmail's own rules, at most 12
g = emails.handle_guesses(["dq_films", "Mr.Quell99", "x"])
assert [a for a, _, _ in g][:4] == ["dqfilms@gmail.com", "mrquell99@gmail.com", "realdqfilms@gmail.com", "mrquell@gmail.com"], g
assert all(a.endswith("@gmail.com") and "." not in a.split("@")[0] for a, _, _ in g), g  # Gmail first; no "_", dots ignored
assert len(g) == emails.HANDLE_MOST and [e for _, _, e in g][:2] == [True, True] and not any("x@" in a for a, _, _ in g), g
assert emails.handle_forms("jane_doe_media")[:5] == ["jane_doe_media", "janedoemedia", "janedoe", "realjanedoemedia", "itsjanedoemedia"]
assert "janedoemediamedia" not in emails.handle_forms("jane_doe_media")  # no doubled suffix
assert emails._bare_name("doe", ["Jane Doe"]) and not emails._bare_name("janedoemedia", ["Jane Doe"])
# Google has two of them: one shows their name (their email, searched as an email only), one shows nobody (possible)
from hunt import workplace  # noqa: E402
async def gl(addr):
    return {"dqfilms@gmail.com": {"fullname": "Dorian Quell"}, "quelldorian@gmail.com": {"fullname": None}}.get(addr)
workplace.LOOKUP, emails.CONFIRM = gl, (lambda addrs: asyncio.sleep(0, {}))
real_google_on = emailfind._google_on
emailfind._google_on = lambda: True
found5 = {}
asked5 = asyncio.run(emails._from_handles(Case("emails test 5", "self-check, fictional"), found5, ["Dorian Quell"],
                                          {"dq_films": "https://insta.test/dq_films", "quelldorian": "https://tok.test/quelldorian"}, [], []))
workplace.LOOKUP, emails.CONFIRM, emailfind._google_on = None, None, real_google_on
by5 = {e["value"]: e for e in found5.values()}
assert set(by5) == {"dqfilms@gmail.com", "quelldorian@gmail.com"} and len(asked5) <= emails.HANDLE_MOST, by5
assert not by5["dqfilms@gmail.com"].get("possible") and by5["dqfilms@gmail.com"]["why"] == (
    "email: its own handle dq_films on https://insta.test/dq_films; its Google account shows the name 'Dorian Quell'"), by5
assert by5["quelldorian@gmail.com"]["possible"] and by5["quelldorian@gmail.com"]["why"].endswith("Google has an account for it")
assert list(by5) == ["dqfilms@gmail.com", "quelldorian@gmail.com"] or list(by5) == ["quelldorian@gmail.com", "dqfilms@gmail.com"]
# a bare-name address (the handle's last word dropped: dorian_quell → dorian) never ties by a name alone
async def gl6(addr):
    return {"dorian@gmail.com": {"fullname": "Dorian Quell"}}.get(addr)
workplace.LOOKUP, emails.CONFIRM, emailfind._google_on = gl6, (lambda addrs: asyncio.sleep(0, {})), (lambda: True)
found6 = {}
asyncio.run(emails._from_handles(Case("emails test 6", "self-check, fictional"), found6, ["Dorian Quell"],
                                 {"dorian_quell": "https://tok.test/dorian_quell"}, [], []))
workplace.LOOKUP, emails.CONFIRM, emailfind._google_on = None, None, real_google_on
assert [e["possible"] for e in found6.values()] == [True], found6  # Google shows the name, but strangers own dorian@
# stage 2 never runs for these (user-scanner's silent set includes Instagram's own check)
import inspect  # noqa: E402
assert "stage2=False" in inspect.getsource(emails._from_handles)
# "real" + their own exact handle, and Google says it exists (no name shown): a strong possible, ranked first
async def gl7(addr):
    return {"quelltech@gmail.com": {"fullname": None}, "realquelltech@gmail.com": {"fullname": None}}.get(addr)
workplace.LOOKUP, emails.CONFIRM, emailfind._google_on = gl7, (lambda addrs: asyncio.sleep(0, {})), (lambda: True)
found7 = {}
asyncio.run(emails._from_handles(Case("emails test 7", "self-check, fictional"), found7, ["Dorian Quell"],
                                 {"quelltech": "https://tok.test/@quelltech"}, [], []))
workplace.LOOKUP, emails.CONFIRM, emailfind._google_on = None, None, real_google_on
e7 = list(found7.values())
assert [e["value"] for e in e7] == ["realquelltech@gmail.com", "quelltech@gmail.com"], e7
assert e7[0]["strength"] == "strong" and e7[0]["why"] == ("possible email (strong): 'real' with their own handle quelltech on "
    "https://tok.test/@quelltech, a common way to build a personal address; Google has an account for it"), e7
assert "strength" not in e7[1] and e7[1]["possible"]
assert emails._brand("quelltechmedia", "quell_tech") == "media" and emails._brand("realquell", "quelltech") is None
# never strong on just their name (a Facebook vanity's realdorianquell) or a short stub (thedq)
async def gl8(addr):
    return {"realdorianquell@gmail.com": {"fullname": None}, "thedqx@gmail.com": {"fullname": None}}.get(addr)
workplace.LOOKUP, emails.CONFIRM, emailfind._google_on = gl8, (lambda addrs: asyncio.sleep(0, {})), (lambda: True)
found8 = {}
asyncio.run(emails._from_handles(Case("emails test 8", "self-check, fictional"), found8, ["Dorian Quell"],
                                 {"dorian.quell.48213": "https://fb.test/dorian.quell.48213", "dqx77": "https://gh.test/dqx77"}, [], []))
workplace.LOOKUP, emails.CONFIRM, emailfind._google_on = None, None, real_google_on
assert {e["value"] for e in found8.values()} == {"realdorianquell@gmail.com", "thedqx@gmail.com"} and \
    not any(e.get("strength") for e in found8.values()), found8
# Instagram's and Facebook's pictures go through the shared exits budget; others are read directly
from hunt import exits  # noqa: E402
sites = []
async def fake_arun(site, fn):
    sites.append(site)
    return "via exits"
real_arun, exits.arun = exits.arun, fake_arun
assert asyncio.run(workplace._picture("https://scontent-atl3-1.cdninstagram.com/v/t51/p.jpg")) == "via exits" and sites == ["instagram"]
assert asyncio.run(workplace._picture("https://scontent.xx.fbcdn.net/v/p.jpg")) == "via exits" and sites == ["instagram", "instagram"]
exits.arun = real_arun
print("ok: handle-built emails, Google-checked, tied by name, ranked; brand forms of their own handle are strong")

# A guessed address is never searched, never seeds a username, never ties an account (a common name's gmail exists for
# someone: the owner's self-test linked two strangers' Substacks through guessed fronts). Only a Gmail whose own Google
# account shows their name is searched, as an email only, under that label; a page's own address keeps "found on a page".
from hunt import search  # noqa: E402
case4 = Case("emails test 4", "self-check, fictional")
acc = "https://insta.test/jsmith_films"
case4.db.execute("insert or replace into meta values (?, ?)", (emails.KEY, json.dumps({"pages": [], "emails": [
    {"value": "johnsmith@gmail.com", "source_url": acc, "from_url": acc, "possible": True,
     "why": "possible email: Gravatar has a picture for it; holehe finds an account for it"},
    {"value": "jsmith7@gmail.com", "source_url": acc, "from_url": acc, "possible": True,
     "why": "possible email: its Google account shows the name 'John Smith'; Gravatar has a picture for it"},
    {"value": "hello@jsmithfilms.example", "source_url": "https://jsmithfilms.example/", "from_url": acc,
     "why": "listed on jsmithfilms.example's home page"},
    {"value": "jsmith@acme.example", "source_url": "https://acme.example/", "from_url": acc, "work": True,
     "why": "work email: flast@ is the pattern of acme.example's published addresses; its Google account shows the name 'John Smith'"},
    {"value": "john@acme.example", "source_url": "https://acme.example/", "from_url": acc, "work": True, "possible": True,
     "why": "possible work email: first@ is a common company pattern; Gravatar has a picture for it"}]})))
calls, logs = [], []
real_fan = search.fan_out
async def fake_fan(case, seeds, emit, soft=None, fronts=True):
    calls.append(([s.value for s in seeds], fronts))
search.fan_out = fake_fan
asyncio.run(search.search_found_emails(case4, logs.append))
search.fan_out = real_fan
seeded = {s.value for s in case4.seeds()}
assert "johnsmith@gmail.com" not in seeded and "johnsmith" not in seeded, seeded  # two checks: still only a possible email
assert not any("johnsmith@gmail.com" in v for v, _ in calls), calls
assert calls == [(["hello@jsmithfilms.example"], True), (["jsmith7@gmail.com", "jsmith@acme.example"], False)], calls  # tied: no front
msgs = [m["message"] for m in logs]
assert msgs == ["Searching hello@jsmithfilms.example: found on a page of theirs",
                "Searching jsmith7@gmail.com: possible email (its Google account shows the name 'John Smith')",
                "Searching jsmith@acme.example: work email (its Google account shows the name 'John Smith')"], msgs
assert "john@acme.example" not in {s.value for s in case4.seeds()}  # a possible work email: a label only
assert not any(s.kind == "username" for s in case4.seeds()), "no username from a guessed address"
print("ok: guessed emails stay possible: never searched, never a handle, unless Google shows their name")

# She typed two words; the locked record carries the middle name: the first+middle initial+last forms come in untyped
import json  # noqa: E402
checked.clear()
emails.CONFIRM = fake_confirm
case4 = Case("emails test 4", "self-check, fictional")
case4.add_seeds([Seed("name", "Dorian Quell")])
case4.db.execute("insert or replace into meta values ('locked_id', ?)", (json.dumps({"identifier": "Q123", "kind": "licence",
                 "site": "FL DBPR", "url": "https://records.test/q123", "record_name": "QUELL, DORIAN JAMES", "dates": {}}),))
case4.db.commit()
report4 = {"subject_seeds": [{"kind": "name", "value": "Dorian Quell"}],
           "candidates": [acct("https://insta.test/dq_films", 0.95, "", decision="him")]}
asyncio.run(emails.collect(case4, report4))
assert "dorianjquell@gmail.com" in checked and "dorianjquell5@gmail.com" in checked and "dorian.j.quell@gmail.com" in checked, checked
emails.CONFIRM = None
print("ok: the locked record's middle initial gives the first+mi+last guesses with nothing typed")
