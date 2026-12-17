"""Handle → the masked email or phone a site shows on its "find your account" page, used only as a clue.

One hard line: a site is read here only if its recovery page shows the masked hint BEFORE anything
is sent. The moment a flow emails, texts or pushes the owner on submitting the handle, it is out — the subject must
never be tipped off. So every entry in SITES declares `silent`: True only once its network calls have been read and
shown to send nothing before the hint appears, with the evidence in `why`. `lookup()` runs only the silent ones;
today that is none, because the sites Hunt is tested against (TikTok, Instagram, GitHub) all send a code or mail on
submit (holehe.NOISY classes Instagram's the same way). A human check on a flow drops that site too (no CAPTCHA
solving). Enabling a verified site is one line: set silent=True with the reason.

A hint is never proof. A masked "a•••••h@g••••.com" counts only when it fits an email or phone already in the case,
or the same mask on another confirmed account; then it is a {type:"email"|"phone", url, quote} clue for match.score.
The other direction — a full email the search surfaces → the sites it is registered on — already runs: ids.run adds
the email as a seed and search.fan_out puts it through holehe and the other email sources.
"""

import re

from . import match
from .seed import Finding, Seed

# name → how its recovery page would be read. silent: does the masked hint appear with NOTHING sent yet? Until a
# flow is read and shown silent it stays False and lookup() skips it. url/field/read are filled in only for a silent
# one (none yet), so no send-on-submit request is ever made from here.
SITES = {
    "instagram": {"silent": False, "why": "submitting the username on /accounts/password/reset/ sends an email or SMS "
                  "at once (holehe classes it a sign-up flow); the mask appears only after. Out."},
    "tiktok": {"silent": False, "why": "the forgot-password flow sends a code to the account on submit. Out."},
    "github": {"silent": False, "why": "the password reset mails the owner on submit and shows no mask. Out."},
    "twitter": {"silent": False, "why": "begin_password_reset shows a masked hint, but the same step can trigger a "
                "notification; not yet read closely enough to call silent. Out until read."},
}
BULLETS = "•*·"  # characters sites use to mask


def mask_matches(mask: str, value: str) -> bool:
    """Does a masked hint fit a full email or phone? The visible characters must agree where the mask shows them, and
    each bullet stands for exactly one character (the common length-preserving mask: 'ab•••@g••••.com', '•••-•••-1234')."""
    m = mask.strip().lower()
    v = value.strip().lower()
    if "@" in m and "@" in v:
        return all(_part_matches(mp, vp) for mp, vp in zip(m.split("@", 1), v.split("@", 1)))
    if "@" in m or "@" in v:
        return False
    return _part_matches(re.sub(r"[()\s.+-]", "", m), re.sub(r"[()\s.+-]", "", v))


def _part_matches(mask: str, value: str) -> bool:
    if len(mask) != len(value):
        return False
    return all(c in BULLETS or c == value[i] for i, c in enumerate(mask))


def hint_clue(case, hint: str, url: str, handle: str = "") -> dict | None:
    """A masked hint → an {type, weight, url, quote} clue, only when it fits an email or phone the case already holds
    (a seed, or an email/phone on a confirmed account). None when it fits nothing: a hint alone is never a clue."""
    import json
    known = {s.value for s in case.seeds() if s.kind in ("email", "phone")}
    confirmed = {u for u, d in case.decisions().items() if d["decision"] == "him"}
    for f in case.rows("select url, attrs from findings"):
        if match.norm_url(f["url"] or "") in confirmed:
            a = json.loads(f["attrs"] or "{}")
            known |= {str(a.get(k)) for k in ("email", "phone") if a.get(k)}
            known |= {e for e in match.phones(a)}
    kind = "email" if "@" in hint else "phone"
    hit = next((v for v in known if v and mask_matches(hint, v)), None)
    if not hit:
        return None
    return {"type": kind, "weight": match.CLUE_BITS.get(kind, match.bits(0.9, 0.001)), "url": url,
            "quote": f"its recovery hint {hint} fits {_redact(hit)}"}


def _redact(value: str) -> str:
    """Don't write the full address back into a clue quote: show it masked, as the site did."""
    if "@" in value:
        loc, _, dom = value.partition("@")
        return f"{loc[:1]}{'•' * max(1, len(loc) - 2)}{loc[-1:]}@{dom[:1]}{'•' * max(1, len(dom) - 5)}{dom[-4:]}"
    return f"•••-•••-{re.sub(chr(92) + 'D', '', value)[-4:]}"


async def lookup(handle: str, client=None) -> list[dict]:
    """[{site, hint}] masked hints for a handle, from the silent sites only. Empty while none are enabled."""
    out = []
    for name, spec in SITES.items():
        if not spec.get("silent"):
            continue
        hint = await spec["read"](handle, client)  # a silent site supplies its own reader
        if hint:
            out.append({"site": name, "hint": hint})
    return out


async def run(case, emit=lambda e: None) -> list[dict]:
    """For each confirmed account's handle, the masked hints the silent sites show, added as clues when they fit a
    known email or phone. Returns [{site, handle, hint, linked}]."""
    from .search import build, in_person
    confirmed = [c for c in build(case)["candidates"] if in_person(c)]
    handles = {h for c in confirmed if (h := (c["url"].rstrip("/").split("/")[-1].lstrip("@") or "")) and len(h) > 1}
    if not any(s.get("silent") for s in SITES.values()):
        emit({"type": "log", "message": "recovery hints: no site is enabled (none shows a hint before sending); nothing tried"})
        return []
    out = []
    for handle in handles:
        for hit in await lookup(handle):
            url = f"https://{hit['site']}.com/"
            clue = hint_clue(case, hit["hint"], url, handle)
            if clue:
                from .detective import add_clue
                add_clue(case, url, clue) or case.add_finding(Finding("recovery", Seed("username", handle), hit["site"].title(),
                                                                      url, {"clues": [clue]}))
            out.append({"site": hit["site"], "handle": handle, "hint": hit["hint"], "linked": bool(clue)})
    case.db.commit()
    case.audit("recovery hints", {"handles": len(handles), "hints": len(out), "linked": sum(h["linked"] for h in out)})
    return out
