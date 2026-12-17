"""Instagram either way: signed in first with its own budget, signed out when the session rests; homebox as
the last-resort exit for the live service only; HUNT_SKIP=instagram makes no request at all; the status says which mode
is in use and when a paused one resumes. Offline: fake readers, fake exits, a throwaway HUNT_HOME."""
import asyncio
import os
import tempfile

os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-igmodes-")
for k in ("HUNT_HOMEBOX", "HUNT_SKIP", "HUNT_BUDGET", "HUNT_EXITS_DB", "HUNT_PROXY", "HUNT_EXIT"):
    os.environ.pop(k, None)
os.environ["HUNT_EXITS"] = "vps1=socks5h://127.0.0.1:1083,vps2=socks5h://127.0.0.1:1084,homebox=socks5h://127.0.0.1:1085"
os.environ["HUNT_DATACENTER"] = "vps1,vps2"

from hunt import collect, exits, insite  # noqa: E402
from hunt.case import Case  # noqa: E402


def fresh_exits():
    exits._exits.clear()
    return exits.exits()


# homebox: a job, script, bench or scorecard (no HUNT_HOMEBOX) never has it, even with every other line resting
assert [e.name for e in fresh_exits()] == ["direct", "vps1", "vps2"], "homebox only in the live service"
for e in exits.exits():
    exits._rest_shared("instagram", e, "429")
try:
    exits.pick("instagram", reserve=False)
    raise AssertionError("no homebox outside the service: paused")
except exits.Paused as p:
    assert "Instagram paused until" in str(p)
os.environ["HUNT_EXIT"] = "homebox"  # not even pinned by name
try:
    fresh_exits()
    raise AssertionError("pinning homebox outside the service must fail")
except ValueError:
    pass
os.environ.pop("HUNT_EXIT")

# the service (HUNT_HOMEBOX=1): homebox last, Instagram only, 30/h
os.environ["HUNT_HOMEBOX"] = "1"
os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-igmodes-svc-")  # a clean record
ex = fresh_exits()
homebox = next(e for e in ex if e.name == "homebox")
assert homebox.residential and [e.name for e in ex] == ["direct", "vps1", "vps2", "homebox"]
assert exits.pick("instagram", reserve=False).name != "homebox", "homebox waits while another line can read"
for e in ex[:3]:
    exits._rest_shared("instagram", e, "429")
assert exits.pick("instagram", reserve=False).name == "homebox", "every other line resting: homebox"
assert homebox.free_at("tiktok") == float("inf") and exits.pick("tiktok", reserve=False).name != "homebox", "homebox is Instagram only"
assert [exits._tokens("instagram", homebox, True) for _ in range(2)] == [0.0, 0.0] and 3600 / exits.EXIT_BUDGET[("instagram", "homebox")][0] - 1 < exits._tokens("instagram", homebox, False) <= 3600 / exits.EXIT_BUDGET[("instagram", "homebox")][0]
exits._rest_shared("instagram", homebox, "a 401 please wait")
assert homebox.free_at("instagram") == float("inf"), "homebox rests on the first warning like the others"
os.environ.pop("HUNT_HOMEBOX")

# HUNT_SKIP=instagram: nothing goes out, every reader says so
os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-igmodes-skip-")
os.environ["HUNT_SKIP"] = "instagram"
fresh_exits()
asked = []
try:
    exits.run("instagram", lambda e: asked.append(e), reserve=False)
    raise AssertionError("switched off")
except exits.Paused as p:
    assert asked == [] and "switched off" in str(p)
assert exits.off("instagram_embed") and exits.off("instagram_signed") and not exits.off("tiktok")
got = asyncio.run(insite.profile("https://www.instagram.com/someone/"))
assert got["read"] == "skipped" and "switched off" in got["how"], got
case = Case.create("ig modes check")
r = asyncio.run(collect.account(case, "https://www.instagram.com/someone/", lambda e: None))
assert r["listed"] == 0 and "switched off" in r["notes"][0], r
try:
    asyncio.run(collect.free(case, "instagram", "https://www.instagram.com/someone/", lambda e: None))
    raise AssertionError("free must skip")
except collect.Skip:
    pass
assert asyncio.run(collect.ig_status())["mode"] == "off"
os.environ.pop("HUNT_SKIP")

# signed in: her session first with its own budget; a challenge rests it and the same read goes signed out
os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-igmodes-signed-")
fresh_exits()
real = collect._connected, collect._signed_reads, collect.free
order = []


async def yes(p):
    return True


async def signed_reads(case, platform, url, emit):
    order.append("signed")
    if challenge[0]:
        raise collect.Skip("gallery-dl: Instagram asked to confirm it's you: challenge_required")
    return [{"url": "https://www.instagram.com/p/A/", "posted_at": "2026-11-01T00:00:00+00:00", "text": "", "media": []}], True


async def free_reads(case, platform, url, emit):
    order.append("free")
    return [{"url": "https://www.instagram.com/p/B/", "posted_at": "2026-11-02T00:00:00+00:00", "text": "", "media": []}], True
challenge = [False]
collect._connected, collect._signed_reads = yes, signed_reads
collect.CHAINS["instagram"] = [("free", free_reads), ("signed", collect.signed)]
try:
    st = asyncio.run(collect.ig_status())
    assert st["mode"] == "signed in" and st["signed_in"] and st["resumes"] is None, st
    asyncio.run(collect.account(case, "https://www.instagram.com/someone/", lambda e: None, fresh=True, with_comments=False))
    assert order == ["signed"], ("signed in goes first and is enough", order)
    spent = exits._tokens(collect.SIGNED_SITE, collect.signed_exit(), False)
    order.clear()
    challenge[0] = True  # Instagram challenges the session: it rests, the read goes signed out in the same run
    r = asyncio.run(collect.account(case, "https://www.instagram.com/someone/", lambda e: None, fresh=True, with_comments=False))
    assert order == ["signed", "free"] and any("challenged" in n for n in r["notes"]), (order, r["notes"])
    rest = exits.resting(collect.SIGNED_SITE, collect.signed_exit())
    assert rest and 3599 < rest[0] - __import__("time").time() <= 3600 and "challenge" in rest[1], rest
    assert not any("items (signed in)" in n for n in r["notes"]) and any("never opens Stories or Highlights" in n for n in r["notes"]), "never highlights signed in"
    st = asyncio.run(collect.ig_status())
    assert st["mode"] == "signed out" and st["resumes"] and st["session"]["resting_until"] == st["resumes"], st
    order.clear()  # the session resting: signed out first, the session isn't even asked
    asyncio.run(collect.account(case, "https://www.instagram.com/someone/", lambda e: None, fresh=True, with_comments=False))
    assert order == ["free"], order
    # every signed-out line resting too: paused, with the time the first one resumes
    for e in exits.exits():
        exits._rest_shared("instagram", e, "429")
    st = asyncio.run(collect.ig_status())
    assert st["mode"] == "paused" and st["resumes"], st
    # the session's own budget: 100/h with a burst of 4, never the lines' budget
    assert exits.BUDGET["instagram_signed"]["residential"] == (100, 4) and spent == 0.0
    # followers, likers and follows (CircleReads) spend the same session budget; a challenge there rests it too
    os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-igmodes-circle-")
    real_vc, real_call = insite.vault.connected, insite.browser.call
    calls = []

    async def vault_yes(p):
        return True

    async def list_of_60(fn, *a):
        calls.append(fn.__name__)
        if challenge[0]:
            raise RuntimeError("Instagram: challenge_required (please wait a few minutes)")
        return [{"handle": f"p{i}"} for i in range(60)]
    insite.vault.connected, insite.browser.call = vault_yes, list_of_60
    try:
        challenge[0] = False
        cr = insite.CircleReads()
        assert len(asyncio.run(cr.followers("https://www.instagram.com/someone/"))) == 60
        e = collect.signed_exit()
        assert exits._tokens(collect.SIGNED_SITE, e, False) == 0.0, "1 + 2 pages of a 4-burst: one token left"
        asyncio.run(cr.likers("https://www.instagram.com/someone/"))
        assert exits._tokens(collect.SIGNED_SITE, e, False) > 0, "the session's burst is spent: the next read waits its turn"
        challenge[0] = True
        os.environ["HUNT_HOME"] = tempfile.mkdtemp(prefix="hunt-test-igmodes-challenge-")  # a full bucket: no 36 s wait
        assert asyncio.run(insite.CircleReads().followers("https://www.instagram.com/other/")) == []
        assert exits.resting(collect.SIGNED_SITE, e), "a challenge in a circle read rests her session"
        n = len(calls)
        cr2 = insite.CircleReads()
        assert asyncio.run(cr2.likers("https://www.instagram.com/other/")) == [] and len(calls) == n, "resting: not asked"
        assert any("resting" in x for x in cr2.notes), cr2.notes
    finally:
        insite.vault.connected, insite.browser.call = real_vc, real_call
finally:
    collect._connected, collect._signed_reads = real[0], real[1]
    collect.CHAINS["instagram"] = [("free", collect.free), ("signed", collect.signed)]
print("ok")
