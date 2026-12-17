"""The source-finder:
any public records page with a name search becomes a source, without a reader written for it.

    discover(state, county, type)   web search for the official lookup pages the records map doesn't list yet
    learn(inputs)                   which of a page's inputs take the last name, first name, or the whole name
    run(entry, name)                the page in a browser: its recipe (learned once, kept per site in HUNT_HOME/recipes),
                                    the name typed in, and the results table's rows that carry the surname

The recipe store, one JSON per host: {last, first?} or {full, order?}, the url, and how often it worked. A page with no
name search is kept as {none, checked} and not opened again for NONE_DAYS; a kept recipe whose box is gone (the site
changed) is learned again on the spot. Fixture pages of common county platforms: fixtures/records/.

A page behind a human check is marked, never passed ({"needs_human": url}), like every other reader here.
"""

import asyncio
import json
import os
import re
from datetime import date, timedelta
from urllib.parse import urlparse

from . import _STATE_NAME, HUMAN, human_check

TIMEOUT_MS = 30000
IDLE_MS = 8000
FORM_MS = 5000  # how long a page's scripts get to draw its form
APP_MS = 20000  # a Salesforce Experience (Aura / Lightning) page: its form is drawn by scripts seconds after load
APP = re.compile(r"\.my\.site\.com|\.force\.com|/s/[\w-]*$|/s/[\w-]*[?#]", re.I)  # a Salesforce Experience page's url
APP_PAGE = re.compile(r"/sfsites/|auraConfig|data-aura-rendered", re.I)  # …or its markup
BOX_MS = 8000  # how long a box may take to be typed into  # how long to wait for a page to go quiet
SITE_S = 420  # the most one site may take, every hop and the pacing between them included
HOPS = 5  # links or frames from the map's page: Delaware's court goes frameset, party search, disclaimer frameset, action
GAP_S = float(os.environ.get("HUNT_FINDER_GAP", 60))  # seconds between two requests to one site (lead's rule until the shared budget)
_last: dict[str, float] = {}  # links followed from the page the map names toward its name search
NONE_DAYS = 30  # a page with no name search is looked at again after this
ROWS = 100
LAST = re.compile(r"last|surname|lname|apellido", re.I)
FIRST = re.compile(r"first|fname|given|nombre", re.I)
FULL = re.compile(r"name|party|owner|defendant|litigant|grantor|grantee|inmate|offender", re.I)  # not "search": a site's own search box
SKIP = re.compile(r"middle|suffix|business|company|captcha|email|password|user.?name|login|case.?n|citation|parcel|address|"
                  r"street|zip|date|year|book|page|instrument|account", re.I)
# A box that names a person is a name box even when it also takes a parcel or an address (one shared search box), but
# never a login, an email or a captcha, and a street's, a business's or a user's name is not a person's.
PERSON = re.compile(r"owner|party|person|grantor|grantee|defendant|litigant|inmate|offender|"
                    r"(?<!street )(?<!street)(?<!business )(?<!company )(?<!user )(?<!user)(?<!file )name", re.I)
HARD = re.compile(r"captcha|email|password|user.?name|login|business|company|tangible", re.I)
GONE = re.compile(r"\b404\b|not found|service unavailable|could not be satisfied|page cannot be|error page", re.I)  # a dead page's title
BLOCKED = re.compile(r"^\s*(?:403\b|access denied|forbidden|not authori[sz]ed|request rejected|error 403)", re.I)  # a refusal page's title
ACCEPT = re.compile(r"^\W*(?:i\s+)?(?:accept|agree|continue|proceed)\b", re.I)  # a records disclaimer's button, any case
REDIRECT = re.compile(r"redirect|page has moved|has been moved|click here|new address|new location", re.I)
OFFICIAL = re.compile(r"\.(?:gov|us)$|clerk|court|county|appraiser|sheriff|recorder|propertyappraiser|pa\.|"
                      r"board|licens|boardsofnursing|\.state\.", re.I)  # a licensing board's own site too
NOT_OFFICIAL = re.compile(r"truepeoplesearch|fastpeoplesearch|whitepages|spokeo|beenverified|instantcheckmate|truthfinder|"
                          r"mylife|radaris|intelius|peoplefinders|publicrecordsnow|arrests\.org|mugshots\.com|"
                          r"facebook|wikipedia|yelp|indeed", re.I)
WORDS = {"court": "court records case search by name", "property": "property appraiser search by owner name",
         "official_records": "official records search by name", "inmate": "jail inmate search",
         "sex_offender": "sex offender search", "license": "professional license verification lookup by name"}


async def keep_page(p) -> None:
    """The results page into extract's shared cache (steer's case board, monthly rechecks: "a new row since last
    month"). Never raises; a no-op until hunt/extract is merged."""
    try:
        from .. import extract
        extract.keep(await p.content(), url=p.url)
    except Exception:  # noqa: BLE001  the cache is a side copy: a records search never fails on it
        pass


def _home():
    from ..case import HOME
    return HOME / "recipes"


def recipe(host: str) -> dict | None:
    p = _home() / f"{host}.json"
    return json.loads(p.read_text()) if p.exists() else None


def keep(host: str, r: dict) -> None:
    _home().mkdir(parents=True, exist_ok=True)
    (_home() / f"{host}.json").write_text(json.dumps(r, indent=1))


def _sel(i: dict) -> str:
    """The box's id, unless the page generates it on every load (Salesforce's "input-13") and the box has a name."""
    made = re.search(r"-\d+$", i.get("id") or "") and i.get("name")
    return f'#{i["id"]}' if i.get("id") and re.fullmatch(r"[A-Za-z][\w-]*", i["id"]) and not made else f'[name="{i["name"]}"]'


def _order(text: str) -> str | None:
    """How one box wants the name: 'last, first' ("Last, First"), 'last first' ("Last Name First - No Punctuation"),
    None for first then last ("First Middle Last")."""
    lp, fp = LAST.search(text), FIRST.search(text)
    if not (lp and fp) or fp.start() < lp.start():
        return None
    return "last, first" if "," in text[lp.start():fp.end()] and not re.search(r"no punct", text, re.I) else "last first"


def learn(inputs: list[dict]) -> dict | None:
    """{last, first?} or {full, order?} selectors from a page's visible text inputs [{id, name, label, placeholder,
    form}], the two name fields of one form first; None when the page has no name search (a site's own search box is
    not one)."""
    def words(i):
        return " ".join(str(i.get(k) or "") for k in ("label", "placeholder", "aria", "id", "name"))
    whole = lambda i: LAST.search(words(i)) and FIRST.search(words(i))  # noqa: E731  "(First Middle Last)" is a name box
    shared = lambda i: PERSON.search(words(i)) and not HARD.search(words(i))  # noqa: E731  "Parcel, Owner or Address"
    ok = [i for i in inputs if (i.get("id") or i.get("name")) and (whole(i) or shared(i) or not SKIP.search(words(i)))]
    for i in ok:
        if LAST.search(words(i)) and FIRST.search(words(i)):  # one box for the whole name
            return {"full": _sel(i), **({"order": o} if (o := _order(words(i))) else {})}
        if LAST.search(words(i)):
            first = next((j for j in ok if j is not i and j.get("form") == i.get("form") and FIRST.search(words(j))), None)
            return {"last": _sel(i), "first": _sel(first) if first else None}
    full = next((i for i in ok if FULL.search(words(i))), None)
    return {"full": _sel(full)} if full else None


VERB = re.compile(r"search|look\W*up|find|locat|inquiry|query|portal|access|menu|options|verif", re.I)
NOUN = re.compile(r"propert|real estate|parcel|deed|records?|case|court|document|docket|recorder|inmate|jail|roster|custody|"
                  r"booking|detain|prisoner|offender|arrest|"
                  r"licen[cs]|credential|certifica|registrant|practitioner|contractor|nurse|physician", re.I)  # licence lookups


class _Both:  # a short link that says both what to do and what about: "Search Jail Dockets & Rosters", "ParcelInfo Search"
    @staticmethod
    def search(text: str) -> bool:
        return len(text.split()) <= 12 and bool(VERB.search(text)) and bool(NOUN.search(text))


LINK = [  # what a link or frame toward a name search says, best first
    re.compile(r"(party|owner|person|people|defendant|grantor|inmate)\W*name|by name|name search|search by name", re.I),
    _Both]
NOT_LINK = re.compile(r"business|tangible|comparable|map|gis|sales|help|faq|about|contact|request|fee|form|tax bill|pay", re.I)


OFF_SITE = re.compile(r"(?:^|\.)(?:youtube\.com|youtu\.be|google\.com|facebook\.com|twitter\.com|x\.com|instagram\.com|"
                      r"linkedin\.com|adobesign\.com|docusign\.net|vimeo\.com)$", re.I)  # never the way to a records search


def pick_link(links: list[dict], here: str) -> str | None:
    """The link (or frame) most likely to lead to a name search: [{text, href}] → an absolute URL, or None."""
    from urllib.parse import urljoin
    for n, rank in enumerate(LINK):
        for x in links:
            text, href = (x.get("text") or "").strip(), x.get("href") or ""
            if not href or href.startswith(("javascript:", "mailto:", "#")) or (n and NOT_LINK.search(text)):
                continue
            url = urljoin(here, href)
            if OFF_SITE.search(urlparse(url).hostname or ""):
                continue
            if url.split("#")[0] != here.split("#")[0] and (rank.search(text) or (x.get("frame") and rank.search(href))):
                return url
    frames = [x for x in links if x.get("frame") and x.get("href") and not x["href"].startswith("javascript:")
              and not CHALLENGE_URL.search(x["href"])]  # a reCAPTCHA or hCaptcha frame is never the search
    pick = next((x for pat in (r"s(?:ea)?rch|inquiry|query", r"main") for x in frames if re.search(pat, x["href"], re.I)),
                frames[-1] if frames else None)  # a frameset: its search frame, else its main or last one
    return urljoin(here, pick["href"]) if pick else None


async def inspect(p, r: dict | None = None) -> tuple[dict | None, str | None]:
    """One loaded page: (recipe, None) when it has a name search (a disclaimer accepted and a "search by: name" mode
    picked first), else (None, the link or frame most likely to lead to one), else (None, None)."""
    try:  # a form drawn by the page's own scripts after load (a Salesforce page takes longer)
        slow = APP.search(p.url) or APP_PAGE.search((await p.content())[:200000])
        await p.wait_for_selector("input:visible, frame, iframe", state="attached", timeout=APP_MS if slow else FORM_MS)
    except Exception:  # noqa: BLE001  none: links may still lead to one
        pass
    b = p.get_by_role("button", name=ACCEPT)  # a disclaimer to accept before the search shows ("I Accept", "ACCEPT")
    if await b.count() and await b.first.is_visible():
        await b.first.click()
        await _settle(p)
    mode = (r or {}).get("mode") or (None if r else await _eval(p, MODE_JS))
    if mode and await p.locator(mode).count():  # "search by: Owner Name" first
        await p.locator(mode).first.evaluate("e => e.click()")  # a styled radio hides its own box: click it as script
        await _settle(p)  # it may reload the page (ASP.NET) or draw the box
    if r and not await p.locator(r.get("full") or r["last"]).count():
        r, mode = None, None  # the site changed: learn it again
    r = r or ({**x, **({"mode": mode} if mode else {})} if (x := learn(await _eval(p, INPUTS_JS))) else None)
    if not r and mode and (box := await _eval(p, MODE_BOX_JS, mode)):  # one shared box that the mode turns into a name search
        r = {"full": box, "mode": mode}
    if r:
        return r, None
    links = await _eval(p, LINKS_JS)
    text = await _eval(p, "() => document.body ? document.body.innerText.slice(0, 3000) : ''")
    return None, pick_link(links, p.url) or moved(links, text, p.url)


def moved(links: list[dict], text: str, here: str) -> str | None:
    """A page that only points somewhere else ("If you are not automatically redirected, click here", a meta refresh,
    "This page has moved"): the link it points to, when it has few."""
    from urllib.parse import urljoin
    out = [x for x in links if x.get("href") and not x["href"].startswith(("javascript:", "mailto:", "#"))]
    refresh = [x for x in out if x.get("refresh")]
    if refresh:
        return urljoin(here, refresh[0]["href"])
    return urljoin(here, out[0]["href"]) if REDIRECT.search(text or "") and 0 < len(out) <= 3 else None


async def _eval(p, js: str, arg=None):
    """p.evaluate, once more after the page settles when it was reloading underneath (an ASP.NET post-back)."""
    for again in (True, False):
        try:
            return await p.evaluate(js, arg)
        except Exception as e:  # noqa: BLE001
            if not again or not re.search(r"context was destroyed|navigat", str(e), re.I):
                raise
            await _settle(p)


def fits(cells: list[str], last: str) -> bool:
    return any(re.search(rf"\b{re.escape(last)}\b", c, re.I) for c in cells)


async def discover(state: str, county: str | None, type: str) -> list[dict]:
    """Official-looking lookup pages a web search finds for the place and kind of record, as records-map entries
    (source "web search"); people-search and mugshot sites are left out."""
    from .. import websearch
    st = next((k.title() for k, v in _STATE_NAME.items() if v == state.upper()), state)
    q = f"{county + ' County ' if county else ''}{st} {WORDS.get(type, type.replace('_', ' ') + ' search')}"
    out, seen = [], set()
    for h in (await websearch.search([q], results=8)).get(q, []):
        host = urlparse(h["url"]).hostname or ""
        if host in seen or NOT_OFFICIAL.search(host) or not OFFICIAL.search(host):
            continue
        seen.add(host)
        out.append({"state": state.upper(), "county": county or "", "type": type, "name": h["title"][:120], "url": h["url"],
                    "access": "free", "source": "web search", "reader": "Any name search"})
    return out[:3]


DEEP = """const deep = (sel, root = document) => {  // querySelectorAll through open shadow roots (Salesforce LWR pages)
  const out = [...root.querySelectorAll(sel)];
  for (const e of root.querySelectorAll('*')) if (e.shadowRoot) out.push(...deep(sel, e.shadowRoot));
  return out; };"""
INPUTS_JS = """() => { """ + DEEP + """ return deep('input[type=text], input[type=search], input:not([type])')
  .filter(e => e.offsetParent !== null)
  .map(e => ({id: e.id, name: e.name, placeholder: e.placeholder, aria: e.getAttribute('aria-label'),
              label: (e.labels && e.labels[0] ? e.labels[0].innerText : ''),
              form: e.form ? [...document.forms].indexOf(e.form) : -1})); }"""
MODE_JS = """() => { """ + DEEP + """ // a search-type radio for the owner's or a person's name (its box shows once picked)
  const r = deep('input[type=radio]').filter(e => e.offsetParent !== null).find(e => {
    const t = `${e.value} ${e.id} ${e.labels && e.labels[0] ? e.labels[0].innerText : ''}`;
    return /owner|party|name/i.test(t) && !/business|company|address|folio|parcel|case|starts|contains|equal|exact|soundex|phonetic/i.test(t); });
  return r ? (r.id && !/-\\d+$/.test(r.id) ? `#${r.id}` : `input[name="${r.name}"][value="${r.value}"]`) : null; }"""
SUBMIT_JS = """e => { """ + DEEP + """ const go = b => /search|find|go\\b|submit|look.?up|view|ok\\b/i.test(`${b.value || ''} ${b.innerText || ''} ${b.id} ${b.name}`)
    && !/clear|reset|cancel|back/i.test(`${b.value || ''} ${b.innerText || ''} ${b.id}`);
  if (e.form) {  // the form's own Search button (an ASP.NET page only searches for the button pressed), else a bare submit
    const b = [...e.form.querySelectorAll('input[type=submit], input[type=image], button[type=submit], button:not([type])')].find(go);
    return b ? b.click() : e.form.requestSubmit(); }
  const up = n => n.parentElement || (n.getRootNode && n.getRootNode().host) || null;  // out through a shadow root too
  for (let n = up(e), i = 0; n && i < 10; n = up(n), i++) {  // else the nearest visible button beside the box
    const shown = deep('button, input[type=submit], input[type=button], a.slds-button, [role=button]', n.shadowRoot || n)
      .concat(n.shadowRoot ? deep('button, input[type=submit], input[type=button], a.slds-button, [role=button]', n) : [])
      .filter(b => b.offsetParent !== null);  // a Salesforce page's Search is a link styled as a button
    const b = shown.find(go) || (i < 4 && shown.find(b => b.tagName !== 'A'));
    if (b) return b.click(); } }"""
MODE_BOX_JS = """m => { """ + DEEP + """ // the one free-text box beside a picked "search by" radio (its form, or the nearest block)
  const r = deep(m)[0]; if (!r) return null;
  const up = n => n.parentElement || (n.getRootNode && n.getRootNode().host) || null;
  const site = /website search|site search|search this site|^q$|custom.search|nav.search|locator|number|folio|parcel|pin$|book|bkpg|page|date|instrument|case|subdiv|condo|gps|lat|lon/i;
  for (let n = r.form || up(r), i = 0; n && i < 10; n = up(n), i++) {
    const b = deep('input[type=text], input[type=search], input:not([type])', n.shadowRoot || n).find(e => e.offsetParent !== null
      && !site.test(`${e.id} ${e.name} ${e.placeholder} ${e.getAttribute('aria-label') || ''}`));
    if (b) return b.id ? `#${b.id}` : (b.name ? `[name="${b.name}"]` : null); }
  return null; }"""
LINKS_JS = """() => [...[...document.querySelectorAll('a[href]')]  // visible links first, then the ones folded into menus
    .sort((a, b) => (b.offsetParent !== null) - (a.offsetParent !== null))
    .map(a => ({text: (a.innerText || a.textContent || a.title || a.getAttribute('aria-label') || '').trim().slice(0, 80),
                href: a.getAttribute('href')})),
  ...[...document.querySelectorAll('meta[http-equiv="refresh" i]')].map(m => ({text: 'redirect', refresh: true,
      href: ((m.getAttribute('content') || '').match(/url\\s*=\\s*['"]?([^'";]+)/i) || [])[1]})).filter(x => x.href),
  ...[...document.querySelectorAll('frame[src], iframe[src]')].map(f => ({text: f.title || f.name || '', href: f.getAttribute('src'), frame: true}))]"""
LINES_JS = """() => (document.body ? document.body.innerText : '').split('\\n').map(l => l.trim()).filter(l => l.length > 3 && l.length < 300)"""
CHOOSE_JS = """e => { // a dropdown in the box's form left on a blank choice ("District: --select--"): pick its all / any option
  const f = e.form || e.closest('div, section, table'); if (!f) return 0; let n = 0;
  for (const s of f.querySelectorAll('select')) {
    if (s.offsetParent === null || (s.value && !/^(-+|0|select.*)$/i.test(s.value.trim()))) continue;
    if (/^\\W*none\\W*$/i.test((s.options[s.selectedIndex] || {}).text || '')) continue;  // "--None--": an optional filter, left off
    const o = [...s.options].find(o => /\\b(all|any|statewide|every)\\b/i.test(o.text)) || [...s.options].find(o => o.value && !/select|choose/i.test(o.text));
    if (o) { s.value = o.value; s.dispatchEvent(new Event('change', {bubbles: true})); n++; } }
  return n; }"""
RANGE_JS = """(e, [from, to]) => { // an empty from/to date pair in the box's form (not a birth date): the widest range
  const f = e.form || e.closest('div, section, table'); if (!f) return 0;
  const d = [...f.querySelectorAll('input')].filter(x => x.offsetParent !== null && !x.value && (x.type === 'date'
    || /mm.?dd.?yy|date/i.test(`${x.placeholder} ${x.id} ${x.name}`)) && !/birth|dob/i.test(`${x.placeholder} ${x.id} ${x.name}`));
  if (d.length !== 2) return 0;
  d.forEach((x, i) => { const v = i ? to : from; x.value = x.type === 'date' ? v.iso : v.us;
    x.dispatchEvent(new Event('input', {bubbles: true})); x.dispatchEvent(new Event('change', {bubbles: true})); });
  return 2; }"""
WANTS = re.compile(r"\b(required|please (?:enter|select|provide|choose)|must (?:enter|be|select)|is invalid|invalid date)\b", re.I)
ROWS_JS = """() => { """ + DEEP + """ return deep('table tr').filter(r => !r.querySelector('table'))  // innermost rows only
  .map(r => {
    const t = r.closest('table'), hr = (t.tHead && t.tHead.rows.length ? t.tHead.rows[t.tHead.rows.length - 1] : null)
      || [...t.rows].find(x => x.querySelector('th') && !x.querySelector('td'));
    const head = hr && hr !== r ? [...hr.cells].map(c => (c.getAttribute('aria-label') || c.innerText || '').trim().split('\\n')[0]) : [];
    return {cells: [...r.cells].map(c => c.innerText.trim()), head};
  })
  .filter(x => x.cells.length > 1); }"""


async def _combos(p) -> int:
    """Salesforce's own dropdowns (a button with role combobox, its choices drawn on click) left empty: pick the "all"
    choice, else leave it (a native <select> is CHOOSE_JS's)."""
    n = 0
    for box in await p.get_by_role("combobox").all():
        try:
            if not await box.is_visible() or (await box.evaluate("e => e.tagName")) == "SELECT":
                continue
            shown = (await box.inner_text() or await box.get_attribute("aria-label") or await box.get_attribute("placeholder") or "")
            if shown.strip() and not re.search(r"select|choose|--|none", shown, re.I):
                continue
            await box.click(timeout=3000)
            opt = p.get_by_role("option", name=re.compile(r"\b(all|any|every)\b", re.I))
            if await opt.count():
                await opt.first.click(timeout=3000)
                n += 1
            else:
                await p.keyboard.press("Escape")
        except Exception:  # noqa: BLE001  a box that isn't a real dropdown
            pass
    return n


CHALLENGE_URL = re.compile(r"recaptcha|hcaptcha|challenges\.cloudflare|turnstile", re.I)
SCRIPT_ONLY = ("g-recaptcha", "recaptcha/api", "hcaptcha", "captcha")  # in a page's code on many plain forms (Salesforce
# guest pages load reCAPTCHA's invisible scorer): a human check only when a challenge is on screen
CHALLENGE_JS = """() => [...document.querySelectorAll('iframe')].some(f => {
  if (!/recaptcha\\/api2\\/(anchor|bframe)|hcaptcha|challenges\\.cloudflare/.test(f.src)) return false;
  const r = f.getBoundingClientRect(), s = getComputedStyle(f);
  return s.visibility !== 'hidden' && s.display !== 'none' && r.width >= 300 && r.height >= 70;  // the badge is 256 x 60
})"""


async def _walled(p) -> bool:
    """A human check this page puts in front of the search: a wall's words (Cloudflare, F5, "verify you are human"), or a
    challenge widget on screen (the "I'm not a robot" box, a picture challenge). An invisible scorer's script or badge
    alone is a plain page: nothing is shown to anyone, and nothing is solved or touched."""
    html, title = await p.content(), await p.title()
    if not human_check(html, title):
        return False
    text = f"{title}\n{html[:200000]}".lower()
    if any(m in text for m in HUMAN if m not in SCRIPT_ONLY):
        return True
    return bool(await _eval(p, CHALLENGE_JS))


async def _found(p, last: str) -> list[dict]:
    """The results that carry the surname: a table's rows, else (a list, cards, a grid of divs) the page's lines."""
    rows = [{"cells": x["cells"], "text": " | ".join(x["cells"]), **_fields(x["head"], x["cells"])}
            for x in await _eval(p, ROWS_JS) if fits(x["cells"], last)]
    rows = rows or [{"cells": [x], "text": x} for x in await _eval(p, LINES_JS) if fits([x], last) and not ECHO.search(x)]
    return rows[:ROWS]


ECHO = re.compile(r"\b(results?|search(?:ed|ing)?|records? found|no records|showing|matches)\b", re.I)  # "Results for SMITH"


# A result's column (a table header, or a Salesforce field's API name: MUSW__License_Number__c) → the record's field.
# First match wins, so "license type" is the profession before "license" can be the number.
LABELS = [("profession", r"(licen[cs]e|credential|permit|profession) ?(type|category|class)|^profession|^occupation|^board|^specialt"),
          ("status", r"status"),
          ("expires", r"expir|exp ?date|valid (?:to|through|until)|^expires"),
          ("issued", r"issue|original|effective|granted|licensed (?:on|since)"),
          ("licence_number", r"(licen[cs]e|credential|permit|certificate|registration|cert)( ?(number|no|num|#|id))?$|^number$|^lic ?#"),
          ("fullname", r"^(full ?)?name$|licensee|^person|^individual|^contact|^practitioner|^first ?last|^name ?\(|^applicant"),
          ("location", r"^city|address|location|^county|^town|^state$|^city ?state")]


def _key(head: str) -> str:
    """'MUSW__License_Number__c' → 'license number'; 'License #' → 'license #'; 'Expiration Date' → 'expiration date'."""
    h = re.sub(r"__c$", "", str(head or "").strip())
    h = re.sub(r"^[A-Za-z0-9]+__", "", h)  # a managed package's namespace
    h = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", h).replace("_", " ")
    return re.sub(r"\s+", " ", h).strip().lower()


def label(fields: dict) -> dict:
    """A result's {column: value} as the record's fields: licence_number, fullname, profession, status, issued, expires,
    location (each the first column that names it). Values only as written."""
    out = {}
    for head, value in fields.items():
        k = _key(head)
        if not k or not str(value or "").strip():
            continue
        for field, pat in LABELS:
            if field not in out and re.search(pat, k):
                out[field] = str(value).strip()
                break
    if "fullname" not in out:  # separate name columns (First Name, Middle, Last Name): the name as one
        parts = {_key(h): str(v).strip() for h, v in fields.items() if str(v or "").strip()}
        first = next((v for k, v in parts.items() if re.search(r"^first ?name$|^first$|^given", k)), "")
        last = next((v for k, v in parts.items() if re.search(r"^last ?name$|^last$|^surname|^family name", k)), "")
        mid = next((v for k, v in parts.items() if re.search(r"^middle", k)), "")
        if first and last:
            out["fullname"] = " ".join(x for x in (first, mid, last) if x)
    return out


def _fields(head: list, cells: list) -> dict:
    """{"fields": {header: cell}, **label(...)} when the header lines up with the cells, else nothing."""
    head = list(head or [])
    while len(head) > len(cells) and not str(head[-1]).strip():  # action and icon columns at the end (DC Health's grid)
        head.pop()
    if not head or len(head) != len(cells):
        return {}
    f = {h: c for h, c in zip(head, cells) if h}
    return {"fields": f, **label(f)} if f else {}


def json_rows(data: list, last: str) -> list[dict]:
    """Records in the JSON a search app fetched: every list of objects in it, each object whose words carry the surname,
    its text values as the row's cells."""
    out, seen = [], set()

    def walk(x):
        if isinstance(x, list) and x and all(isinstance(i, dict) for i in x):
            for i in x:
                flat = {k: str(v).strip() for k, v in i.items() if isinstance(v, (str, int, float)) and str(v).strip()}
                cells = list(flat.values())
                if fits(cells, last) and (t := " | ".join(cells)) not in seen:
                    seen.add(t)
                    out.append({"cells": cells, "text": t, **_fields(list(flat), cells)})
        for v in (x.values() if isinstance(x, dict) else x if isinstance(x, list) else []):
            if isinstance(v, (dict, list)):
                walk(v)
    for d in data:
        walk(d)
    return out[:ROWS]


def _box(p, sel: str):
    """The visible copy of a box: a site can keep a hidden one (a mobile layout) under the same id."""
    return p.locator(f"{sel} >> visible=true").first


async def _pace(url: str) -> None:
    """Wait until this site's last page load or submit is GAP_S old (one process; collect's shared budget replaces it)."""
    import asyncio
    import time
    host = urlparse(url).hostname or ""
    if (wait := _last.get(host, -1e9) + GAP_S - time.monotonic()) > 0:
        await asyncio.sleep(wait)
    _last[host] = time.monotonic()


async def _settle(p) -> None:
    try:  # a page whose slideshow or tracker never goes quiet is read after this
        await p.wait_for_load_state("load", timeout=TIMEOUT_MS)
        await p.wait_for_load_state("networkidle", timeout=IDLE_MS)
    except Exception:  # noqa: BLE001  a busy page: read what is there
        pass
    await p.wait_for_timeout(1500)


async def run(entry: dict, name: str, limit: float | None = None) -> dict:
    """One site, never longer than `limit` seconds (SITE_S): past it the site is left behind and the caller goes on.
    (asyncio.wait_for would wait for the cancelled site to finish closing its browser, and a browser closed in the middle
    of a navigation can wait forever: batch 2's live check stalled that way.) A left-behind browser is closed in the
    background when it lets go."""
    task = asyncio.ensure_future(_run(entry, name))
    done, _ = await asyncio.wait({task}, timeout=limit or SITE_S)
    if task in done:
        return task.result()
    task.cancel()  # not awaited: that wait is what hung
    _left.add(task)
    task.add_done_callback(lambda t: (_left.discard(t), t.cancelled() or t.exception()))
    return {"rows": [], "error": f"no answer within {int(limit or SITE_S)} s: left behind"}


_left: set = set()  # sites left behind, kept referenced until their browsers let go


async def _run(entry: dict, name: str) -> dict:
    """{rows: [{cells, text}], url, site, searched} from the page's own name search, or {rows: [], error | needs_human}.
    What it saw on the way (each page: inputs, links, the link taken; after the search: rows and lines) is left in
    entry["trace"], structure only, to find why a site wasn't searched."""
    from playwright.async_api import async_playwright
    url = entry.get("final_url") or entry.get("url") or ""
    host = urlparse(url).hostname or ""
    words = name.split()
    if len(words) < 2 or not host:
        return {"rows": [], "error": "needs a first and last name and a page"}
    first, last = words[0], words[-1]
    r = recipe(host)
    if r and r.get("none"):
        if date.fromisoformat(r["checked"]) > date.today() - timedelta(days=NONE_DAYS):
            return {"rows": [], "error": "no name search on this page"}  # looked at lately: not opened again
        r = None
    async with async_playwright() as pw:
        from ..browser import NO_OS_AUTH, guard
        guard()
        proxy = os.environ.get("HUNT_PROXY")  # e.g. a VPS exit (socks5h is socks5 to Chromium)
        browser = await pw.chromium.launch(headless=True, args=["--mute-audio", *NO_OS_AUTH],
                                           proxy={"server": proxy.replace("socks5h://", "socks5://")} if proxy else None)
        try:
            p = await browser.new_page()
            trace = entry.setdefault("trace", [])
            go = (r or {}).get("url") or url
            for _ in range(HOPS + 1):  # the page itself, then up to HOPS links toward its name search
                await _pace(go)
                await p.goto(go, wait_until="load", timeout=TIMEOUT_MS)
                await _settle(p)
                if await _walled(p):
                    return {"rows": [], "needs_human": p.url}
                if GONE.search(await p.title()):  # a moved or dead page: said so, and not kept as "none" (a new url gets tried)
                    return {"rows": [], "error": f"page gone: {(await p.title())[:60]}", "url": p.url}
                if BLOCKED.search(await p.title()):  # the site refused this browser: she opens it, and it isn't kept as "none"
                    return {"rows": [], "needs_human": p.url, "blocked": (await p.title())[:60]}
                r, go = await inspect(p, r)
                trace.append({"page": p.url[:120], "title": (await p.title())[:60], "frames": len(p.frames),
                              "inputs": len(await _eval(p, INPUTS_JS)), "links": len(await _eval(p, LINKS_JS)),
                              "recipe": {k: v for k, v in (r or {}).items() if k != "url"}, "follow": (go or "")[:120]})
                if r or not go:
                    break
                r = None
            if r and not r.get("url"):
                r["url"] = p.url  # next time straight to the page with the name search
            if not r:
                keep(host, {"none": True, "checked": date.today().isoformat()})
                return {"rows": [], "error": "no name search on this page"}
            if r.get("full"):
                field = _box(p, r["full"])
                order = {"last, first": f"{last}, {first}", "last first": f"{last} {first}"}
                await field.fill(order.get(r.get("order"), f"{first} {last}"), timeout=BOX_MS)
            else:
                field = _box(p, r["last"])
                await field.fill(last, timeout=BOX_MS)
                if r.get("first"):
                    await _box(p, r["first"]).fill(first, timeout=BOX_MS)
            today = date.today()
            await _combos(p)
            try:
                await field.evaluate(CHOOSE_JS)
                await field.evaluate(RANGE_JS, [{"us": "01/01/1900", "iso": "1900-01-01"},
                                                {"us": today.strftime("%m/%d/%Y"), "iso": today.isoformat()}])
            except Exception:  # noqa: BLE001  no form around it
                pass
            data: list = []  # JSON the page fetches while it searches (an app that draws results from its own data feed)

            async def keep_json(resp):
                try:
                    if "json" in (resp.headers.get("content-type") or "") and len(data) < 20:
                        data.append(await resp.json())
                except Exception:  # noqa: BLE001  a body that isn't JSON after all, or gone
                    pass
            p.on("response", keep_json)
            before = p.url
            await _pace(p.url)
            try:
                await field.press("Enter", timeout=BOX_MS)  # the form's own default button, as a person would
            except Exception:  # noqa: BLE001  the box went away (a page that reloads as it is typed in): try its button
                pass
            await _settle(p)
            if p.url == before and not await _found(p, last) and not json_rows(data, last):  # nothing changed: the box's own button
                try:
                    await field.evaluate(SUBMIT_JS, timeout=BOX_MS)
                except Exception:  # noqa: BLE001  the page navigated away mid-call: that is the submit
                    pass
                await _settle(p)
            if await _walled(p):
                return {"rows": [], "needs_human": p.url}
            rows = await _found(p, last) or json_rows(data, last)
            await keep_page(p)
            lines = await _eval(p, LINES_JS)
            trace.append({"after": p.url[:120], "moved": p.url != before, "table_rows": len(await _eval(p, ROWS_JS)),
                          "lines": len(lines), "surname_lines": sum(fits([x], last) for x in lines), "rows": len(rows)})
            shot = await p.screenshot(full_page=True) if rows else None  # the results page as it showed: her record exhibit
            if not rows and (wants := next((x for x in await _eval(p, LINES_JS) if WANTS.search(x)), None)):
                return {"rows": [], "error": f"the page wants more than a name: {wants[:120]}", "url": p.url}
            keep(host, {**r, "url": r.get("url") or url, "worked": (r.get("worked") or 0) + 1})  # a search ran: kept for next time
            return {"rows": rows, "url": p.url, "site": host, "searched": name, **({"shot": shot} if shot else {})}
        except Exception as e:  # a page that changed or never loaded: reported, not raised
            return {"rows": [], "error": f"{type(e).__name__}: {str(e)[:300]}"}
        finally:
            try:  # a cancelled run (its time ran out) must not hang on closing the browser
                await asyncio.wait_for(browser.close(), 10)
            except Exception:  # noqa: BLE001
                pass
