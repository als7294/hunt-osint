"""Name → possible Instagram accounts, confirmed through Threads instead of Instagram.

Instagram blocked every read on every exit on 2026-12-04/05, so the handle forms Hunt makes from a name
("dorianvell_media") could not be checked there. A Threads profile always belongs to the Instagram account with the
same handle (Threads signs up with Instagram), and threads.com/@<handle> is read logged out, nobody sees a viewer, and
it answers while Instagram doesn't. So each form is asked on Threads; a form whose Threads page shows a person's name
becomes a possible Instagram account (instagram.com/<handle>), carrying what that page shows (name, bio, picture,
followers) for match.py to judge. Measured 2026-12-05: the owner's real Instagram, missed by every name + city search, found
this way in about a second; a made-up handle finds nothing.

The forms: pivot.handle_guesses (plain-name forms) and the name with a trade word (followup.TRADES), most likely first.
An account without a Threads profile isn't found here, and a namesake's is (its name matches): a lead, never proof.

Run on its own: python -m hunt.sources.instagram_threads selftest
"""

import asyncio

import httpx

from ..seed import Finding
from . import _api, threads

NAME = "instagram_threads"
PLUG = True  # joins search through sources._plugged() 
KINDS = {"name"}
HEALTH = threads.HEALTH
FORMS = 24  # forms asked per name: one Threads page each, at the exits budget's gap for Threads (~12 s in all)


def forms(name: str) -> list[str]:
    from ..followup import TRADES
    from ..pivot import _words, handle_guesses
    w = _words(name)
    if len(w) < 2:
        return []
    first, last = w[0], w[-1]
    trade = [f for t in TRADES if t not in ("real", "the", "official") for f in (f"{first}{last}_{t}", f"{first}{last}{t}")]
    plain = handle_guesses(name, limit=12)
    out = plain[:6] + trade[:12] + plain[6:] + trade[12:] + [f"{first}{last}official", f"real{first}{last}", f"the{first}{last}"]
    return [h for h in dict.fromkeys(out) if 3 < len(h) <= 30][:FORMS]


async def _read(c, h: str) -> dict | None:
    """The Threads profile for @h, or None when there is none. Blocked: a 429 (rests this exit for Threads)."""
    from .. import exits
    r = await c.get(f"https://www.threads.com/@{h}")
    if r.status_code == 429:
        raise exits.Blocked("threads: 429")
    return threads.profile(r.text, h) if r.status_code == 200 else None


def _client(transport=None, proxy=None):
    return httpx.AsyncClient(timeout=15, transport=transport, proxy=proxy, follow_redirects=True,
                             headers={"User-Agent": _api.UA, **threads.PAGE})


async def search(seed, transport=None):
    from ..exits import Blocked
    from .sherlock import _Ways
    hs = forms(seed.value)
    if not hs:
        return [], 0, "needs a first and last name"
    from .. import exits
    ways, gap = _Ways(transport, _client), exits.gap("threads")

    async def one(i, h):
        await asyncio.sleep(i * gap)  # one form every gap: the pace the exits budget sets for Threads
        try:
            return await ways("threads", lambda c: _read(c, h))
        except (Blocked, httpx.HTTPError, ValueError):
            return "unread"
    try:
        got = await _api.boxed(map(one, range(len(hs)), hs), _api.CHECK_S, "unread")
    finally:
        await ways.aclose()
    found = []
    for h, p in zip(hs, got):
        if not isinstance(p, dict) or not p.get("fullname"):
            continue
        page = f"https://www.threads.com/@{h}"
        attrs = _api.tidy({k: p.get(k) for k in ("fullname", "bio", "image", "followers", "private")} | {
            "seen_on": page, "clues": [{"type": "variant", "weight": 0.0, "url": page,
                                        "quote": f"threads.com/@{h} shows '{p['fullname']}'; '{h}' is a handle form of the name, "
                                                 "and a Threads profile runs on the Instagram account with the same handle"}]})
        found.append(Finding(NAME, seed, "Instagram", f"https://www.instagram.com/{h}/", attrs, body=None))
    unread = sum(p == "unread" for p in got)
    return found, len(hs) - unread, (f"asked Threads for {len(hs)} handle forms of '{seed.value}' (Instagram itself not read): "
                                    f"{len(found)} have a Threads profile, so an Instagram account"
                                    + (f"; {unread} not checked (Threads didn't answer)" if unread else ""))


def _selftest():
    from ..seed import Seed
    assert forms("Dorian Quell")[:2] == ["dorianquell", "dorian.quell"] and "dorianquell_media" in forms("Dorian Quell"), forms("Dorian Quell")
    assert forms("Cher") == []
    page = ('<meta property="og:title" content="Dorian Quell (@dorianquell_media) &#x2022; Threads, Say more" />'
            '<meta property="og:description" content="1.2K Followers &#x2022; 40 Threads &#x2022; Filmmaker in Tucson. See the '
            'latest conversations with @dorianquell_media." />')

    def answer(req):
        h = req.url.path.lstrip("/@")
        if h == "dorianquell_media":
            return httpx.Response(200, text=page)
        if h == forms("Dorian Quell")[-1]:
            return httpx.Response(429)  # Threads slowing down (asked last): not checked, never "no account"
        return httpx.Response(200, text="<html><head><title>Threads</title></head></html>")  # nobody: a bare shell

    found, checked, note = asyncio.run(search(Seed("name", "Dorian Quell"), httpx.MockTransport(answer)))
    assert [f.url for f in found] == ["https://www.instagram.com/dorianquell_media/"], (found, note)
    f = found[0]
    assert f.site == "Instagram" and f.attrs["fullname"] == "Dorian Quell" and "Tucson" in f.attrs["bio"], f.attrs
    assert f.attrs["clues"][0]["url"] == "https://www.threads.com/@dorianquell_media" and checked == len(forms("Dorian Quell")) - 1, (checked, note)
    print("ok", note)


if __name__ == "__main__":
    _selftest()
