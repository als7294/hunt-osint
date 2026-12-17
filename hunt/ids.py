"""Identifier pivots: an email or phone → the public pages and accounts that carry it, and a confirmed account → the
emails it publishes. Silent only: reading public pages and search results, never a sign-up, login or reset form, so
nothing reaches the subject.

- commit_emails(): a confirmed GitHub account's commit author emails (GitHub's no-reply addresses skipped).
- web(): the exact email or phone (in its usual written forms) searched on Google through Apify; result pages on
  the main platforms become candidate accounts with an `identifier` clue quoting the snippet that shows it.
- run(): both, for the case's email and phone seeds and its confirmed GitHub accounts; new emails become seeds and
  go through every email source Hunt already has (Gravatar, GitHub, OpenPGP, user-scanner, holehe's silent checks).
"""

from __future__ import annotations  # annotations stay text: a test may stand a function in for httpx.AsyncClient

import re
from urllib.parse import urlparse

import httpx

from . import match
from .seed import Finding, Seed

PROFILE = re.compile(r"^https?://(?:www\.|m\.)?(instagram\.com|tiktok\.com|facebook\.com|x\.com|twitter\.com|linkedin\.com|"
                     r"youtube\.com|threads\.net|pinterest\.com|github\.com|linktr\.ee|venmo\.com|cash\.app)/"
                     r"(@?[A-Za-z0-9_.-]+)(?:/([A-Za-z0-9_-]+))?/?(?:[?#].*)?$", re.I)
SITE = {"instagram.com": "Instagram", "tiktok.com": "TikTok", "facebook.com": "Facebook", "x.com": "X", "twitter.com": "X",
        "linkedin.com": "LinkedIn", "youtube.com": "YouTube", "threads.net": "Threads", "pinterest.com": "Pinterest",
        "github.com": "GitHub", "linktr.ee": "Linktree", "venmo.com": "Venmo", "cash.app": "Cash App"}
NOT_A_PROFILE = {"p", "reel", "reels", "explore", "watch", "search", "hashtag", "tags", "share", "pages", "groups", "login",
                 "status", "home", "in", "company", "r", "video", "events", "marketplace", "help", "about", "policies"}


def phone_forms(phone: str) -> list[str]:
    """'+1 (352) 555-0134' → ['352-555-0134', '(352) 555-0134', '3525550134']: how US numbers are written on pages."""
    d = re.sub(r"\D", "", phone)[-10:]
    return [f"{d[:3]}-{d[3:6]}-{d[6:]}", f"({d[:3]}) {d[3:6]}-{d[6:]}", d] if len(d) == 10 else [phone]


def profile(url: str) -> tuple[str, str] | None:
    """(site, canonical profile url) for a result that is an account page, else None."""
    m = PROFILE.match(url or "")
    if not m or m[2].lower().lstrip("@") in NOT_A_PROFILE - {"in"}:
        return None
    host, handle = m[1].lower(), m[2]
    if host == "linkedin.com":
        return ("LinkedIn", f"https://www.linkedin.com/in/{m[3]}") if m[2].lower() == "in" and m[3] else None
    if m[3]:
        return None  # a page under the account (a post, a video), not the account
    return SITE[host], f"https://{'www.' if host not in ('linktr.ee', 'cash.app') else ''}{host}/{handle}"


async def commit_emails(github_url: str, repos: int = 5, client: httpx.AsyncClient | None = None) -> list[tuple[str, str]]:
    """(email, commit url) from a GitHub account's recent own commits, newest repos first. Unauthenticated: 60 calls/h."""
    user = urlparse(github_url).path.strip("/").split("/")[0]
    if not user:
        return []
    own, out = client is None, {}
    client = client or httpx.AsyncClient(timeout=20, headers={"Accept": "application/vnd.github+json"})
    try:
        r = await client.get(f"https://api.github.com/users/{user}/repos", params={"per_page": repos, "sort": "pushed"})
        for repo in (r.json() if r.status_code == 200 else [])[:repos]:
            if repo.get("fork"):
                continue
            c = await client.get(f"https://api.github.com/repos/{repo['full_name']}/commits", params={"per_page": 10, "author": user})
            for cm in c.json() if c.status_code == 200 else []:
                email = ((cm.get("commit") or {}).get("author") or {}).get("email") or ""
                if "@" in email and not email.endswith("noreply.github.com"):
                    out.setdefault(email.lower(), cm.get("html_url"))
    finally:
        if own:
            await client.aclose()
    return list(out.items())


async def web_rows(queries: list[str]) -> list[dict]:
    """The search session's free web search (hunt/websearch.py) in the row shape the Google actor gave:
    [{searchQuery: {term}, organicResults: [{url, title, description}]}]. [] until websearch is here."""
    try:
        from . import websearch
    except ImportError:
        return []
    answers = await websearch.search(list(queries))
    return [{"searchQuery": {"term": q}, "organicResults": [{"url": h.get("url"), "title": h.get("title") or "",
                                                             "description": h.get("snippet") or ""} for h in hits or []]}
            for q, hits in answers.items()]


async def web(case, seed: Seed, emit) -> list[dict]:
    """Accounts on public pages that show this exact email or phone: [{site, url, quote, from}]; each is added to the
    case as a candidate with an `identifier` clue."""
    forms = [seed.value] if seed.kind == "email" else phone_forms(seed.value)
    rows = await web_rows([f'"{f}"' for f in forms])
    have = {match.norm_url(r["url"]) for r in case.rows("select url from findings where url is not null")}
    found = {}
    for page in rows:
        for o in page.get("organicResults") or []:
            text = f"{o.get('title', '')} {o.get('description', '')}"
            hit = next((f for f in forms if f.lower() in text.lower()), None)
            p = profile(o.get("url") or "")
            if hit and p and p[1] not in found:
                found[p[1]] = {"site": p[0], "url": p[1], "quote": (o.get("description") or o.get("title") or "")[:240],
                               "from": o.get("url")}
    for f in found.values():
        clue = {"type": "identifier", "weight": __import__("hunt.circle", fromlist=["x"]).strength("identifier", 0.9), "url": f["from"], "quote": f["quote"],
                "why": f"a public page shows this {seed.kind} on the {f['site']} account"}
        if match.norm_url(f["url"]) in have:
            from .detective import add_clue
            add_clue(case, f["url"], clue)
        else:
            case.add_finding(Finding("identifier", seed, f["site"], f["url"], {"clues": [clue], "found_by_" + seed.kind: seed.value}))
    case.db.commit()
    case.add_run("identifier", seed, "found" if found else "nothing found", len(found), len(rows), "exact search on public pages (free web search)")
    emit({"type": "log", "message": f"{seed.kind} pivot: {len(found)} accounts on public pages carry it"})
    return list(found.values())


async def run(case, emit=lambda e: None) -> dict:
    """Every identifier pivot the case allows. {emails: [(email, from_url)], accounts: [...]}."""
    from . import search
    from .search import in_person
    report = search.build(case)
    emails = []
    for c in report["candidates"]:
        if in_person(c) and "github.com/" in c["url"]:
            try:
                emails += await commit_emails(c["url"])
            except httpx.HTTPError as e:
                emit({"type": "log", "message": f"GitHub commit emails skipped ({e})"})
    have = {s.value.lower() for s in case.seeds()}
    new = [Seed("email", e) for e, _ in emails if e not in have]
    if new:
        case.add_seeds(new, {s.value.lower(): src for s, (_, src) in zip(new, emails)})
        emit({"type": "log", "message": f"{len(new)} new email(s) from public commits; checking every email source"})
        await search.fan_out(case, new, emit)
    accounts = []
    # only what she typed, or what a confirmed account shows: a pivot's guesses carry strangers' emails and phones
    derived, mine = case.derived(), {match.norm_url(c["url"]) for c in report["candidates"] if in_person(c)}
    trusted = lambda s: s.value.lower() not in derived or match.norm_url(derived[s.value.lower()]) in mine
    for s in case.seeds():
        if s.kind in ("email", "phone") and trusted(s):
            try:
                accounts += await web(case, s, emit)
            except Exception as e:  # noqa: BLE001  one engine down never stops the rest
                emit({"type": "log", "message": f"{s.kind} pivot skipped ({type(e).__name__})"})
    case.audit("identifier pivots", {"emails_found": len(emails), "accounts": len(accounts)})
    return {"emails": emails, "accounts": accounts}
