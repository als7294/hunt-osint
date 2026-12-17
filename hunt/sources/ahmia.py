"""Email, username or phone → .onion pages that mention it, from Ahmia's public index (ahmia.fi, on the open web).

Ahmia indexes Tor hidden services and filters abuse material out. Hunt reads only its clearnet search page: it never opens a
.onion address, never goes through Tor, never reads a marketplace or a forum. A result counts only when its title or
snippet contains the identifier itself; each becomes a mention with a "breach" clue quoting what the index shows, a lead to
confirm, never proof.
"""

import html
import json
import re
from urllib.parse import quote, unquote

from ..seed import Finding
from ._api import client, fetch, tidy
from ._breach import MAX, clue

NAME = "ahmia"
KINDS = {"email", "username", "phone"}
HOME = "https://ahmia.fi/"
SEARCH = "https://ahmia.fi/search/"
HEALTH = HOME
TOKEN = re.compile(r'<input type="hidden" name="([^"]+)" value="([^"]+)"')  # the search form's anti-bot field
RESULT = re.compile(r'<li class="result">(.*?)</li>', re.S)
TEXT = lambda s: " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s or "")).split())


def parse(page: str, term: str) -> list[dict]:
    """The results whose title or snippet holds the term: {onion, title, snippet, last_seen}."""
    out = []
    for block in RESULT.findall(page):
        link = re.search(r'redirect_url=([^"&]+)', block)
        title = TEXT((re.search(r"<h4>(.*?)</h4>", block, re.S) or [None, ""])[1])
        snippet = TEXT((re.search(r"<p>(.*?)</p>", block, re.S) or [None, ""])[1])
        seen = re.search(r'data-timestamp="([^"]+)"', block)
        if link and term.lower() in f"{title} {snippet}".lower():
            out.append({"onion": unquote(link[1]), "title": title[:200], "snippet": snippet[:300], "last_seen": seen[1] if seen else ""})
    return out


async def search(seed):
    term = re.sub(r"\D", "", seed.value) if seed.kind == "phone" else seed.value.strip()
    shown = SEARCH + "?q=" + quote(term)
    async with client(Accept="text/html") as c:
        home = await fetch(c, HOME)
        tok = TOKEN.search(home.text if home else "")
        r = await fetch(c, SEARCH, params={"q": term, **({tok[1]: tok[2]} if tok else {})})
    hits = parse(r.text if r else "", term)
    found = [Finding(NAME, seed, "Onion page (Ahmia index)", f"{shown}#{h['onion']}",  # opens Ahmia's page, never the onion
                     tidy({**h, "clues": [clue(shown, f"Ahmia's index of .onion pages shows '{term}' on {h['onion'][:60]}: "
                                                      f"{(h['title'] + ' · ' + h['snippet'])[:110]}")]}), body=json.dumps(h))
             for h in hits[:MAX]]
    return found, 1, (f"Ahmia: {len(hits)} .onion pages mention it (index only, none opened" + (f"; the first {MAX} kept)" if len(hits) > MAX else ")") if found
                      else "Ahmia: no .onion page in its index mentions it")
