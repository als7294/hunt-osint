"""One reader per records PLATFORM, so one reader covers every county running it.

Landmark Web (Pioneer Technology Group) runs official-records search for many Florida clerks: the same pages, the same
disclaimer, the same name form everywhere, so one browser reader reads them all. A county that puts it behind a
human check is marked, never passed (the reader returns {"needs_human": url}).
"""

import re
from urllib.parse import urlparse

from . import finder, human_check

TIMEOUT_MS = 40000


def landmark_base(url: str) -> str | None:
    """https://search.citrusclerk.org/LandmarkWeb/Home/Index → https://search.citrusclerk.org/LandmarkWeb"""
    m = re.search(r"(?i)^(https?://[^/]+/landmarkweb)", url or "")
    return m[1] if m else None


async def landmark(entry: dict, name: str, limit: int = 100) -> dict:
    """{rows: [{name, grantor, grantee, date, doc_type, book_page, instrument, url}], url} for "LAST FIRST" on a Landmark Web site."""
    from playwright.async_api import async_playwright
    base = landmark_base(entry.get("final_url") or entry.get("url") or "")
    if not base:
        return {"rows": [], "error": "not a Landmark Web url"}
    words = name.split()
    query = " ".join(words[-1:] + words[:-1])  # the index is surname first: "VELL DORIAN"
    async with async_playwright() as pw:
        from ..browser import NO_OS_AUTH, guard
        guard()
        browser = await pw.chromium.launch(headless=True, args=["--mute-audio", *NO_OS_AUTH])
        try:
            p = await browser.new_page()
            await p.goto(f"{base}/Home/Index", wait_until="networkidle", timeout=TIMEOUT_MS)
            if human_check(await p.content(), await p.title()):
                return {"rows": [], "needs_human": p.url}
            if await p.evaluate("typeof LaunchDisclaimerFromMenu === 'function'"):
                await p.evaluate("LaunchDisclaimerFromMenu('searchCriteriaName')")
            else:  # older versions: the search page itself, with the disclaimer on it
                await p.goto(f"{base}/search/index?theme=.blue&section=searchCriteriaName", wait_until="networkidle")
            try:  # the disclaimer slides in
                await p.click("#idAcceptYes", timeout=8000)
            except Exception:
                pass  # none on this site
            await p.wait_for_selector("#name-Name", timeout=TIMEOUT_MS)
            await p.fill("#name-Name", query)
            await p.press("#name-Name", "Enter")
            await p.wait_for_selector("#resultsTable tbody tr", state="attached", timeout=TIMEOUT_MS)
            await p.wait_for_timeout(1500)
            await finder.keep_page(p)
            heads = [h.strip().lower() for h in await p.locator("thead th").all_inner_texts()]  # the results' header is last
            rows = []
            for tr in (await p.locator("#resultsTable tbody tr").all())[:limit]:
                cells = [c.strip() for c in await tr.locator("td").all_inner_texts()]
                if len(cells) < 3:
                    continue
                row = dict(zip(heads[-len(cells):], cells))
                pick = lambda *ks: next((row[k] for k in ks if row.get(k)), "")
                rows.append({"name": pick("search name"), "grantor": pick("grantor", "direct name"),
                             "grantee": pick("grantee", "reverse name"), "date": pick("record date"),
                             "doc_type": pick("doc type"), "book_page": "/".join(x for x in (row.get("book"), row.get("page")) if x),
                             "instrument": pick("instrument #", "clerk file number"), "url": p.url})
            return {"rows": rows, "url": p.url, "searched": query, "site": urlparse(base).hostname}
        except Exception as e:  # a county that changed its pages: reported, not raised
            return {"rows": [], "error": f"{type(e).__name__}: {str(e)[:300]}"}
        finally:
            await browser.close()


async def any_form(entry: dict, name: str) -> dict:
    return await finder.run(entry, name)


READERS = {"Landmark Web": landmark, "Benchmark": landmark, "Any name search": any_form}  # → async reader(entry, name) → {rows, url}
ANY_TYPES = ("court", "property", "official_records", "inmate", "sex_offender", "marriage", "license")  # searched by a person's name
PARALLEL = 3  # pages open at once in one records-map run
_gates: dict = {}  # one per event loop


def for_entry(e: dict) -> str | None:
    """The reader that can query this entry: a Landmark Web url, else the platform verify saw or the map names."""
    if landmark_base(e.get("final_url") or e.get("url") or ""):
        return "Landmark Web"
    p = e.get("platform_seen") or e.get("platform") or ""
    named = next((k for k in READERS if k.lower() in p.lower()), None)
    if named or not (e.get("url") and e.get("access", "free") == "free" and e.get("type") in ANY_TYPES):
        return named
    return "Any name search"  # the source-finder: the page's own name form, its recipe learned once per site


async def read(e: dict, name: str) -> dict:
    import asyncio
    r = for_entry(e)
    if not r:
        return {"rows": [], "error": "no reader for this platform"}
    from ..browser import can_spawn
    from ..postshot import own_loop
    async with _gates.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(PARALLEL)):
        # a Windows selector loop can't start a browser: the reader runs on a loop of its own then (the host PC)
        return await (READERS[r](e, name) if can_spawn() else own_loop(READERS[r], e, name))
