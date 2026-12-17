"""Email finder routes (hunt/emailfind.py selftest: GitHub events and GPG keys, keyserver, resume PDF, link-in-bio, silent guess checks; all mocked)."""
from hunt import emailfind

emailfind._selftest()

# Gmail confirmed by Google's own account lookup: it counts alone only when the account's own name agrees with the
# subject (a common name is fine then); a Google account under someone else's name never does. Fixture, no network.
import asyncio  # noqa: E402
import types  # noqa: E402

import httpx  # noqa: E402

from hunt.seed import Finding, Seed  # noqa: E402
from hunt.sources import mailcat  # noqa: E402

accounts = {"dorianjquell5@gmail.com": "Dorian J Quell", "dorianquell@gmail.com": "Dorian Quellington-Ray"}


async def g_search(seed):
    n = accounts.get(seed.value)
    return ([Finding("google_account", seed, "Google", "https://maps.example/1", {"fullname": n, "image": None})], 1, "") if n else ([], 1, "")
fake = types.SimpleNamespace(NAME="google_account", KINDS={"email"}, search=g_search)
emailfind._google_on, real_source = (lambda: True), emailfind._source
emailfind._source = lambda name: fake if name == "google_account" else None
checks, mailcat.CHECKS = mailcat.CHECKS, {}
try:
    guesses = emailfind.candidates(["Dorian Quell", "Dorian J Quell"], ["dq_films"])
    assert "dorianjquell5@gmail.com" in guesses and len(guesses) <= emailfind.MOST, guesses
    said = asyncio.run(emailfind.confirm(guesses, transport=httpx.MockTransport(lambda r: httpx.Response(404)),
                                         names=["Dorian Quell", "Dorian J Quell"]))
    pos = emailfind.possible(said)
    assert set(pos) == {"dorianjquell5@gmail.com"}, said
    assert pos["dorianjquell5@gmail.com"] == ["its Google account shows the name 'Dorian J Quell'"], pos
    # A common name: Google showing "John Smith" proves nothing on a bare-name guess (any John Smith may own johnsmith@).
    # It ties only with a guess built from their set account's handle, the case's middle initial, or their picture.
    assert emailfind.common("John Smith")
    accounts.update({"johnsmith@gmail.com": "John Smith", "realjsmithfilms@gmail.com": "John Smith",
                     "johnrsmith@gmail.com": "John R Smith", "johnksmith@gmail.com": "John K Smith",
                     "jsmith@gmail.com": "John Smith"})
    pics = {"jsmith@gmail.com"}
    real_pic = emailfind._same_picture
    async def same_pic(url, pictures):
        return url == "pic:jsmith@gmail.com"
    async def g_search2(seed):
        got = await g_search(seed)
        for f in got[0]:
            f.attrs["image"] = f"pic:{seed.value}" if seed.value in pics else None
        return got
    fake.search, emailfind._same_picture = g_search2, same_pic
    names = ["John Smith", "John R Smith"]
    tie = lambda a: asyncio.run(emailfind.google_tie(a, names, ["https://insta.example/me.jpg"], ["jsmithfilms"]))
    assert tie("johnsmith@gmail.com") == "its Google account is named 'John Smith', a common name"  # a label only
    assert tie("realjsmithfilms@gmail.com") == "its Google account shows the name 'John Smith'"  # built from their handle
    assert tie("johnrsmith@gmail.com") == "its Google account shows the name 'John R Smith'"  # the middle initial the case knows
    assert tie("johnksmith@gmail.com") is None  # another middle initial: another John Smith
    assert tie("jsmith@gmail.com") == "its Google account shows the same picture as one of their accounts"
    assert "johnsmith@gmail.com" not in emailfind.possible({"johnsmith@gmail.com": [tie("johnsmith@gmail.com")]})
    emailfind._same_picture = real_pic
finally:
    emailfind._source, mailcat.CHECKS = real_source, checks
print("ok: a Gmail guess confirmed by the name on its Google account; one under another name is not; a common name needs more")

# Nothing confirmed at stage 1: stage 2 has nothing to ask and confirm returns empty (it crashed on an empty wait)
emailfind._google_on, mailcat.CHECKS, emailfind._source = (lambda: False), {}, (lambda name: None)  # no live source
assert asyncio.run(emailfind.confirm(["nobody@nowhere.example"], transport=httpx.MockTransport(lambda r: httpx.Response(404)))) == {}
mailcat.CHECKS, emailfind._source = checks, real_source
print("ok: nothing confirmed, nothing asked at stage 2")
