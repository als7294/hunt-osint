// Who: one calm form. Every field optional; Enter always submits (Shift+Enter for a new line). Two shortcuts: start
// from a profile link, or drop the assignment sheet and check what Hunt read from it. Below: recent cases and tools.
import { $, actions, busy, html, mount, raw, toast, words } from '../core.js';
import { page } from '../shell.js';
import { intro } from '../parts/dither.js';
import { brand, icon } from '../icons/index.js';
import { A, MOCK, follow } from '../api.js';
import { read } from '../parts/say.js';
import { dictate } from '../parts/assistant.js';
import { list, profile, query, seeds, splitPeople, when } from '../state.js';

// chips: several values each, added with Enter (no limit; the paid tool stops at three)
const FIELDS = [
  ['name', 'Names', 'chips', 'First and last name', 'wide'],
  ['dob', 'Date of birth', 'input', 'MM/DD/YYYY'],
  ['alias', 'Also known as', 'chips', 'Maiden name, nickname'],
  ['handle', 'Known usernames', 'chips', 'danamercer'],
  ['email', 'Emails', 'chips', 'name@example.com'],
  ['phone', 'Phone numbers', 'chips', '(813) 555-0100'],
  ['address', 'Addresses', 'chips', 'Street, city, state', 'wide'],
  ['injury_date', 'Date of injury', 'input', 'MM/DD/YYYY'],
  ['limits', 'What they say they can’t do', 'textarea', 'Lift more than 10 lb, kneel, drive far'],
  ['people', 'People they know', 'textarea', 'Spouse, emergency contact, employer. One per line: Luis Mercer, spouse', 'wide'],
  ['extra', 'Anything else', 'textarea', 'Links, other details', 'wide'],
];
// The one-off tools, each its own page. Each does exactly what its line says: a username is tried across sites; a
// profile link is taken as theirs and Hunt works out from it; a document comes back with personal details removed.
const TOOLS = [
  ['clean', 'Clean a document', 'file-text', 'Document', ''],
];
const CHIPS = FIELDS.filter(f => f[2] === 'chips').map(f => f[0]);
let draft = {}; // what she's typing in a chip field, not yet a chip
let form = {}, sheet = null, unsure = new Set(), photo = null, tool = null, mode = 'find';
// The box: what she typed in her own words (say), the facts read out of it that she crossed off (dropped), and what
// the server's reader added for text the patterns here couldn't place (heard, for the text it was asked about).
let say = '', dropped = new Set(), heard = null, heardFor = '', heardT = 0;
const FACT = { alias: ['user', 'Also known as'], photo: ['image', 'Photo'], name: ['user', ''], dob: ['cake', 'Born'], address: ['map-pin', ''], handle: ['at-sign', ''], email: ['mail', ''], phone: ['phone', ''], injury_date: ['clock', 'Injured'], age: ['user', 'Age'], limits: ['activity', ''], people: ['users', ''], link: ['link', ''], extra: ['text', ''] };
const TOWN = new Map(); // a name → whether it's a US town, as the server said
let townT = 0;
function askTowns(names) { // asked once per name, a moment after typing stops
  if (!names.length) return; clearTimeout(townT);
  townT = setTimeout(async () => { for (const n of names) TOWN.set(n.toLowerCase(), false);
    try { const { towns } = await A.towns(names.join(',')); for (const n of towns) TOWN.set(n.toLowerCase(), true); if (towns.length) paintFacts(); } catch { /* stays text */ } }, 400);
}
function said() { // the facts in the box, minus what she crossed off; the server's reading fills only what is still empty
  const r = read(say), h = heard && heardFor === say.trim() ? heard : null;
  if (h) { const place = [h.city, h.state].filter(Boolean).join(', '), ok = k => h[k] && (h.confidence?.[k] ?? 1) >= .75;
    if (!r.name.length && ok('name')) r.name = [h.name]; if (!r.dob && ok('dob')) r.dob = h.dob; if (!r.injury_date && ok('injury_date')) r.injury_date = h.injury_date; if (!r.limits && ok('limits')) r.limits = h.limits;
    if (!r.address.length && (ok('address') || place)) r.address = [[h.address, place].filter(Boolean).join(', ')];
    if (!r.people.length) r.people = (h.people || []).map(x => x.relation ? `${x.name}, ${x.relation}` : x.name);
    if (!r.email.length) r.email = h.emails || []; if (!r.phone.length) r.phone = h.phones || []; }
  // a bare town she typed ("…, Orlando,") is a place when Hunt's offline town table knows it
  const bits = String(r.extra || '').split(/\s*,\s*/).filter(Boolean), towns = bits.filter(b => TOWN.get(b.toLowerCase()) === true);
  if (towns.length) { r.address = [...r.address, ...towns]; r.extra = bits.filter(b => !towns.includes(b)).join(', '); }
  askTowns(bits.filter(b => /^[A-Z][\w.'-]*(?: [A-Z][\w.'-]*){0,2}$/.test(b) && !TOWN.has(b.toLowerCase())));
  for (const k of Object.keys(r)) r[k] = Array.isArray(r[k]) ? r[k].filter(v => !dropped.has(`${k}:${v}`)) : dropped.has(`${k}:${r[k]}`) ? '' : r[k];
  return r;
}
function paintFacts() { // chips under the box: one per fact, added and removed in place so typing never redraws the rest
  const box = $('#who-facts'); if (!box) return;
  const r = said(), rows = [...Object.keys(FACT).flatMap(k => list(form[k]).map((v, i) => [k, v, `form:${k}:${i}`])), ...(photo ? [['photo', photo.name, 'form:photo:0']] : []), ...Object.keys(FACT).flatMap(k => list(r[k]).map(v => [k, v, k === 'extra' || k === 'limits' ? k : `${k}:${v}`]))];
  const ids = new Set(rows.map(x => x[2])); for (const el of [...box.children]) if (!ids.has(el.dataset.id)) el.remove();
  const have = new Set(rows.map(x => x[0] === 'age' ? 'dob' : x[0])); document.querySelectorAll('.cpill').forEach(b => b.classList.toggle('has', have.has(b.dataset.k))); // a kind already in the box: its pill dims (more can still be added)
  for (const [k, v, id] of rows) { let el = [...box.children].find(x => x.dataset.id === id);
    if (!el) { box.insertAdjacentHTML('beforeend', html`<span class="fact k-${k}" data-id="${id}">${icon(FACT[k][0], { size: 15, opacity: .6 })}${FACT[k][1] ? html`<em>${FACT[k][1]}</em>` : ''}<b></b>${k === 'handle' ? sitePick(v) : ''}<button type="button" data-act="who-drop" aria-label="Leave this out">${icon('x', { size: 13 })}</button></span>`.s); el = box.lastElementChild; }
    el.querySelector('b').textContent = v; el.querySelector('button').dataset.k = id.startsWith('form:') ? 'form' : k; el.querySelector('button').dataset.v = id.startsWith('form:') ? id.slice(5) : v; }
}
function hear() { // a pause in typing, with words the patterns couldn't place: ask the server's reader about the whole text, once per text
  clearTimeout(heardT); const text = say.trim(); if (MOCK || text === heardFor || read(text).extra.split(/\s+/).length < 4) return;
  heardT = setTimeout(async () => { try { const r = await A.intake(text); if (say.trim() !== text) return; heard = r; heardFor = text; paintFacts(); } catch { /* the patterns' reading stands */ } }, 900);
}
let off = new Set(), more = false; // the report's seeds she unticked; the summary opened
const scan = { links: '', draft: '', picked: new Set(), text: '', options: null };
let cleaned = []; // Clean a document: one row per file, {name, r | error, template}
export const prefill = text => { say = text; form = {}; draft = {}; sheet = null; unsure = new Set(); tool = null; dropped = new Set(); heard = null; }; // the assistant: "find Jordan Ellis…"

const field = ([k, label, kind, ph, wide]) => kind === 'chips' ? html`<div class="field ${wide ? 'wide' : ''} ${unsure.has(k) ? 'unsure' : ''}"><span id="who-l-${k}">${label}${unsure.has(k) ? html` <em>check this</em>` : ''}${k === 'name' ? '' : html`<button type="button" class="clue-x" data-act="who-unclue" data-k="${k}" aria-label="Remove ${label}">${icon('x', { size: 20 })}</button>`}</span>
        <div class="chip-box" data-chips="${k}"><span class="chip-list">${chipList(k)}</span><input name="${k}" value="${draft[k] || ''}" placeholder="${list(form[k]).length ? 'Add another' : ph}" autocomplete="off" aria-labelledby="who-l-${k}"></div></div>`
        : html`<label class="field ${wide ? 'wide' : ''} ${unsure.has(k) ? 'unsure' : ''}"><span>${label}${unsure.has(k) ? html` <em>check this</em>` : ''}${k === 'name' ? '' : html`<button type="button" class="clue-x" data-act="who-unclue" data-k="${k}" aria-label="Remove ${label}">${icon('x', { size: 20 })}</button>`}</span>
        ${kind === 'input' ? html`<input name="${k}" value="${form[k] || ''}" placeholder="${ph}" autocomplete="off"${DATES.includes(k) ? html` inputmode="numeric" maxlength="10"` : ''}>` : html`<textarea name="${k}" rows="2" placeholder="${ph}">${form[k] || ''}</textarea>`}</label>`;

// The landing's line, one of a few at random each time Hunt opens; the hunt word sits in the middle, in pink
// the opening line: one for the time of day, or "the hunt starts here."
const HOUR = new Date().getHours(), PART = HOUR >= 5 && HOUR < 12 ? 'morning' : HOUR < 17 && HOUR >= 12 ? 'afternoon' : HOUR >= 17 && HOUR < 22 ? 'evening' : 'night';
const NOW = html`<span>the</span> <em>${PART} hunt</em> <span>begins</span><em>.</em>`; // the time of day and "hunt" both pink
const HEADLINE = [NOW, html`<span>the</span> <em>hunt</em> <span>starts here</span><em>.</em>`][Math.floor(Math.random() * 2)];
// The headline types in letter by letter, from just after Hunt opens until the search box has finished popping up
// (the box: 1.35 s + .55 s, tokens.css hPop)
function typeIn(h1, start = 400, end = 1250) {
  if (!h1 || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const nodes = [], walk = document.createTreeWalker(h1, NodeFilter.SHOW_TEXT); while (walk.nextNode()) nodes.push(walk.currentNode);
  const n = nodes.reduce((c, t) => c + t.data.length, 0); let i = 0;
  for (const t of nodes) { const f = document.createDocumentFragment();
    for (const ch of t.data) { const s = document.createElement('span'); s.className = 'ch'; s.textContent = ch; s.style.animationDelay = `${Math.round(start + (i++ / Math.max(1, n - 1)) * (end - start))}ms`; f.append(s); }
    t.replaceWith(f); }
}
// The box's hint: a made-up example of what she'd type, a different one each time (no real people)
const EXAMPLE = ['Dana Mercer, born 4/23/1988, Tampa FL', 'Marcus Webb, @mwebb_fit, Austin TX', 'Kayla Ortiz, 34, Phoenix, works at a gym', 'Jordan Ellis, jordan.ellis@gmail.com, Denver',
  'Chris Nolan Ray, born 1991, Columbus OH, wife Tanya', 'Alyssa Grant, (480) 555-0143, Mesa AZ'][Math.floor(Math.random() * 6)];
const DATES = ['dob', 'injury_date'];
// 04232002 → 04/23/2002 as she types digits; words ("April 23 2002") are left alone, and deleting never fights her
const slashes = (el, e) => { if (e.inputType?.startsWith('delete') || !/^[\d/.\- ]*$/.test(el.value)) return;
  const d = el.value.replace(/\D/g, '').slice(0, 8); el.value = d.length > 4 ? `${d.slice(0, 2)}/${d.slice(2, 4)}/${d.slice(4)}` : d.length > 2 ? `${d.slice(0, 2)}/${d.slice(2)}` : d; };
// The clue chips under the bar: each opens its field. One with a value (typed, or filled in from a report) is open already.
const CLUE_ICON = { alias: 'user', dob: 'cake', handle: 'at-sign', address: 'map-pin', email: 'mail', phone: 'phone', injury_date: 'clock', limits: 'activity', people: 'users', extra: 'text', photo: 'image' };
let pop = null, popSite = null; // the one clue being filled in, and a username just added whose site she may pick
let openClues = new Set(), tray = null, trayFresh = false; // tray: the chips under the bar, 'clues' or 'tools', closed until she asks
// The last search she ran on this computer, one tap to fill it again: shown by its name only
const last = () => { try { return JSON.parse(localStorage.getItem('hunt.last') || 'null'); } catch { return null; } };
const lastBtn = () => { const l = last(); return l?.label && !say.trim() && !Object.keys(form).length ? html`<button type="button" class="quiet-act last-search" data-act="who-last" title="Fill in your last search again">${icon('rotate-ccw', { size: 15 })}<span class="t">${l.label}</span></button>` : ''; };
const SHORT = { limits: 'Limits' }; // the pills fit on two lines
const POP = [...FIELDS.filter(f => f[0] !== 'name').map(f => [f[0], SHORT[f[0]] || f[1], f[2], f[3]]), ['photo', 'Photo', 'photo', '']];
function popCard() { // one small card at a time, a clear × on the right; Enter adds it as a pill in the box
  const [k, label, kind, ph] = POP.find(f => f[0] === pop);
  const body = popSite ? html`<p class="cp-ask">Which site is <b>@${popSite}</b> on? <span>Optional</span></p>
      <div class="cp-sites">${SITES.filter(([s]) => s).slice(0, 8).map(([s, name]) => html`<button type="button" class="cp-site" data-act="who-popsite" data-k="${s}" title="${name}">${brand(s, { size: 18 })}<span>${name}</span></button>`)}</div>
      <button type="button" class="cp-skip" data-act="who-unpop">Skip</button>`
    : kind === 'photo' ? html`<label class="photo-drop" id="who-photo"><div class="drop small">${icon('image', { size: 18 })}<span>Drop a photo of them, or click to choose</span></div><input type="file" accept="image/*" hidden></label>`
    : html`<div class="cp-row">${kind === 'textarea' ? html`<textarea name="pop" rows="2" placeholder="${ph}"></textarea>` : html`<input name="pop" placeholder="${ph}" autocomplete="off"${DATES.includes(k) ? html` inputmode="numeric" maxlength="10"` : ''}>`}
      <button type="button" class="btn primary cp-add" data-act="who-popadd">Add</button></div>`;
  return html`<div class="clue-pop k-${k}" role="dialog" aria-label="${label}"><div class="cp-head">${icon(CLUE_ICON[k] || FACT[k]?.[0] || 'plus', { size: 16 })}<b>${label}</b>
    <button type="button" class="cp-x" data-act="who-unpop" aria-label="Close">${icon('x', { size: 20 })}</button></div>${body}</div>`;
}
const isOpen = () => true; // every clue row always shows: no Add a clue button; its × clears it

// Hunt's first screen (and, with fetch, Fetch's: the same module in its paste-profiles mode)
// a clue card open: a click anywhere outside it closes it
document.addEventListener('click', e => { if (!e.target.closest?.('.site-menu, .site-wrap')) document.querySelector('.site-menu')?.remove(); if (pop && e.target.isConnected && !e.target.closest?.('.clue-pop, .cpill')) actions['who-unpop'](); });

export async function render({ stale, fetch, tool: asked } = {}) {
  if (stale()) return;
  document.body.toggleAttribute('data-still', fetch == null); // a redraw in place: no entrance again
  if (fetch != null) { mode = fetch ? 'scan' : 'find'; tray = null; tool = TOOLS.some(x => x[0] === asked) ? asked : null; } // arriving fresh: no empty clue rows left open from before // from the address; a redraw keeps the mode
  const t = TOOLS.find(x => x[0] === tool), rest = FIELDS.filter(f => f[0] !== 'name'), start = !t && mode !== 'scan';
  if (start || t) document.body.setAttribute('data-start', ''); else document.body.removeAttribute('data-start');
  const anyOpen = [...rest.map(f => f[0]), 'photo'].some(isOpen), fresh = trayFresh ? 'fresh' : ''; trayFresh = false;
  mount(page(html`<section class="who ${start ? 'start' : t || mode === 'scan' ? 'start toolpage' : ''}">
    ${start ? html`<h1 class="title" id="who-title" style="--n:${String(HEADLINE.s ?? HEADLINE).replace(/<[^>]*>/g, '').trim().length}">${HEADLINE}</h1>` : html`<h1 class="title">${words(t ? t[1] : 'AI Investigator')}</h1>`}
    ${start ? '' : html`<p class="facts">${tool === 'clean' ? 'Names, birthdays, addresses, phones, emails and claim numbers come out.' : t ? TOOL_LINE[tool] : 'Paste their profile links and pick what to look for. Hunt saves their posts and shows the moments worth a look.'}</p>`}
    ${tool === 'clean' ? cleanCard() : t ? toolForm(t) : mode === 'scan' ? html`${scanCard()}<div id="fetch-cases" class="fetch-cases"></div>` : html`
    ${sheet?.kind === 'tlo' ? tloCard() : sheet ? html`<p class="sheet-line">${icon('file-text', { size: 18 })}From the sheet: ${[sheet.claim_no && `Claim ${sheet.claim_no}`, sheet.client, sheet.adjuster && `Adjuster ${sheet.adjuster}`].filter(Boolean).join(' · ')}${unsure.size ? html` · <span class="check-me">Check the highlighted fields</span>` : ''}</p>` : ''}
    <form class="hunt-form" data-who-form>
      <div class="ask ${unsure.has('name') ? 'unsure' : ''}">
        <textarea name="say" rows="1" placeholder="${EXAMPLE}" autocomplete="off" spellcheck="false" aria-label="What you know about them">${say}</textarea>
        <div class="ask-row"><div class="quiet-acts"><div class="facts-row" id="who-facts" aria-live="polite"></div>
          <label class="quiet-act" id="who-sheet" tabindex="0" title="Drop any file: their report or assignment sheet fills in what Hunt reads from it, a photo of them becomes the reference photo">${icon('upload', { size: 17 })}<span class="t">Upload</span>
            <input type="file" hidden></label>${lastBtn()}
</div>
          <button type="button" class="mic-btn" data-act="who-mic" aria-label="Say what you know" title="Say it instead">${icon('mic', { size: 20 })}</button>
          <button class="btn primary go big" type="submit">Hunt</button></div></div>
      ${pop ? popCard() : html`<div class="clue-pills" role="group" aria-label="Add what else you know">${POP.map(([k, label], i) => html`<button type="button" class="cpill k-${k} ${k === 'people' ? 'beta' : ''}" style="--i:${i}" data-act="who-pop" data-k="${k}">${icon(CLUE_ICON[k] || FACT[k]?.[0] || 'plus', { size: 15 })}${label}</button>`)}</div>`}
      ${tray === 'clues' ? ''
        : tray === 'tools' ? html`<div class="tray ${fresh}" role="group" aria-label="Other ways to start">${TOOLS.map(([k, label, ic], i) => html`<button class="pill" style="--i:${i}" type="button" data-act="who-tool" data-k="${k}">${icon(ic, { size: 16, opacity: .6 })}${label}</button>`)}</div>` : ''}
    </form>`}
  </section>`, t ? { back: '#/' } : mode === 'scan' ? { back: '#/fetch' } : {}));
  wire();
  if (fetch != null && t) $('[data-who-form] [name=extra]')?.focus();
  if (start) { paintFacts(); grow(); }
  if (fetch === false && start) { $('[data-who-form] [name=say]')?.focus(); intro(); typeIn($('#who-title')); } // the headline types itself in and finishes as the box finishes popping up // arriving on Hunt: the cursor is in the bar, and the background plays its opening
  if (mode === 'scan' && !t) A.cases().then(all => { const box = $('#fetch-cases'), cases = all.filter(c => c.type !== 'media'); if (!box || !cases.length) return; // the newest cases (MediaPuller's live in MediaPuller), one tap to their footage
    box.innerHTML = html`<h2 class="fc-head">Or open a case</h2><div class="hist">${cases.slice(0, 5).map((c, i) => html`<a class="hist-row" style="--i:${i}" href="#/case/${encodeURIComponent(c.slug)}/reel">${c.pics?.length ? html`<span class="hc-pics">${c.pics.slice(0, 3).map(src => html`<img src="${src}" alt="" loading="lazy">`)}</span>` : html`<span class="hist-mark">${(c.label || '?').slice(0, 1).toUpperCase()}</span>`}
      <span class="hist-what"><b>${c.label}${c.sites?.length ? html`<span class="m-sites">${c.sites.map(k => brand(k, { size: 15 }))}</span>` : ''}</b><span>${c.headline || 'Not searched yet'}</span></span><time>${when(c.updated || c.created)}</time>${icon('arrow-right', { size: 18, opacity: .45 })}</a>`)}</div>
      ${cases.length > 5 ? html`<p class="muted more-cases"><a href="#/history">All ${cases.length} cases</a></p>` : ''}`.s; }).catch(() => {});
}

// "Scan these accounts": profile links in, things to look for, one Scan. Skips the find-a-person search.
const links = () => scan.links.split(/[\s,]+/).map(profile).filter(Boolean);
const OPTIONS = [['activity', 'Physical activity'], ['lifting', 'Lifting or carrying'], ['sport', 'Sport'], ['walks', 'Walks'], ['travel', 'Travel'], ['other_job', 'Another job'], ['driving', 'Driving'], ['injury', 'The injury']]; // until /api/quickscan/options answers
// the same box as Hunt's search: links in, one button; what to look for sits under it as pills
const scanCard = () => html`<form class="hunt-form" data-scan-form>
  <div class="ask"><textarea name="links" rows="1" placeholder="Paste their profile links" autocomplete="off" spellcheck="false" aria-label="Their profile links">${scan.draft}</textarea>
    <div class="link-chips" id="scan-chips">${chips()}</div>
    <div class="ask-row"><div class="quiet-acts"></div><button class="btn primary go big" type="submit">Investigate</button></div></div>
  <div class="tray look-tray" role="group" aria-label="What to look for"><span class="look-label">Look for</span><div class="look" id="scan-look">${looks()}</div>
    <input name="text" class="look-else" value="${scan.text}" placeholder="Something else to look for" autocomplete="off" aria-label="Something else to look for"></div></form>`;
// a pasted or typed link leaves the box and becomes a pill; hover one for its ×
const chips = () => html`${links().map((p, i) => html`<span class="link-chip">${brand(p.site, { size: 18 })}<span>${p.handle ? `@${p.handle}` : p.site}</span><button type="button" class="chip-x" data-act="who-unlink" data-i="${i}" aria-label="Remove this profile">${icon('x', { size: 13 })}</button></span>`)}`;
// commit every finished link in the box to the pills: on paste or a space/new line after it, or everything on leaving the box
function commitLinks(el, all) {
  const parts = el.value.split(/([\s,]+)/), keep = [], got = [];
  for (let i = 0; i < parts.length; i += 2) { const w = parts[i], done = all || i + 1 < parts.length; if (w && done && profile(w)) got.push(w); else if (w) keep.push(w); }
  if (!got.length) return;
  scan.links = [...scan.links.split(/\s+/).filter(Boolean), ...got].join(' '); scan.draft = el.value = keep.join(' ');
  $('#scan-chips').innerHTML = chips().s;
}
const looks = () => html`${(scan.options || OPTIONS.map(([key, label]) => ({ key, label }))).map(o => html`<button type="button" class="pill ${scan.picked.has(o.key) ? 'on' : ''}" aria-pressed="${String(scan.picked.has(o.key))}" data-act="who-look" data-k="${o.key}">${o.label}</button>`)}`;

// Clean a document: a PDF or Word file in, the same file with every personal detail replaced by [NAME 1]-style
// placeholders out (POST /api/sanitize on the host PC). Starts no case and keeps nothing on the screen but the counts.
const KINDS = { NAME: ['name', 'names'], DOB: ['birthday', 'birthdays'], ADDRESS: ['address', 'addresses'], PHONE: ['phone number', 'phone numbers'], DATE: ['date', 'dates'], LINK: ['link', 'links'],
  EMAIL: ['email', 'emails'], CLAIM: ['claim number', 'claim numbers'], SSN: ['Social Security number', 'Social Security numbers'] };
// Several files at once (her templates and a blanked past report): each is cleaned in turn and gets its own result row,
// with Download and "Use as my Social Media template" / "…Internet Mining template".
const cleanCard = () => html`<div class="card clean">
  ${cleaned.length ? html`<div class="clean-list">${cleaned.map((c, i) => html`<div class="clean-row">
      ${c.r ? icon('check', { size: 24, color: 'var(--good)' }) : c.error ? icon('x', { size: 24, color: 'var(--hunt)' }) : html`<span class="spinner"></span>`}
      <div class="clean-what"><b>${c.name}</b>${c.r ? html`<span>${c.r.removed === 1 ? '1 detail removed' : `${(c.r.removed || 0).toLocaleString('en-US')} details removed`}${Object.entries(c.r.by_kind || {}).some(([, n]) => n) ? html` · ${Object.entries(c.r.by_kind).filter(([, n]) => n).map(([k, n]) => `${n} ${(KINDS[k] || [k.toLowerCase(), k.toLowerCase()])[n === 1 ? 0 : 1]}`).join(' · ')}` : ''}</span>${(c.r.notes || []).map(n => html`<small>${n}</small>`)}`
        : c.error ? html`<span class="bad">${c.error}</span>` : html`<span>Cleaning…</span>`}
        ${c.template ? html`<small class="ok">Saved as your ${c.template} template.</small>` : ''}</div>
      ${c.r ? html`<div class="clean-btns"><a class="btn primary" href="${c.r.url}" download="${c.r.name || ''}">${icon('download', { size: 16 })} Download</a>
        ${TEMPLATE_KINDS.filter(([, label]) => label !== c.template).map(([k, label]) => html`<button class="btn" type="button" data-act="who-template" data-i="${i}" data-k="${k}" data-label="${label}">Use as my ${label} template</button>`)}</div>` : ''}</div>`)}</div>` : ''}
  <label class="drop ${cleaned.length ? '' : 'big-drop'}" id="who-clean" tabindex="0">${icon('upload', { size: 26 })}<span><b>Drop PDF or Word (.docx) files</b><br>${cleaned.length ? 'More files go below these.' : 'Several at once is fine. You get a clean copy of each to download.'}</span>
    <input type="file" accept=".pdf,.docx,.txt" multiple hidden></label>
</div>`;
const TEMPLATE_KINDS = [['social', 'Social Media'], ['mining', 'Internet Mining']];
async function clean(files) {
  const rows = files.map(f => ({ name: f.name, file: f })); cleaned.push(...rows); render({ stale: () => false });
  for (const row of rows) { // one at a time: the host's model reads them in turn anyway
    try { row.r = await A.sanitize(row.file); } catch (e) { row.error = e.status === 404 ? 'Cleaning documents isn’t ready yet.' : e.message; }
    delete row.file; if (tool === 'clean') render({ stale: () => false });
  }
}

const TOOL_LINE = { username: 'Hunt tries it on hundreds of sites.', link: 'Paste a profile you know is theirs. Hunt works out from it.' };
const TOOL_VERB = { username: 'Check', link: 'Start' };
const toolForm = ([k, , ic, label, ph]) => html`<form class="hunt-form" data-who-form data-tool="${k}">
  ${html`<div class="huntbar"><div class="chip-box">${icon(ic, { size: 22, opacity: .5 })}<input name="extra" value="${form.extra || ''}" placeholder="${ph}" autocomplete="off" aria-label="${label}"></div>
      <button class="btn primary go big" type="submit">${TOOL_VERB[k]}</button></div>`}</form>`;

// A username can say which site it's on, if she knows: a small picker beside it. Unpicked, Hunt checks every site.
const SITES = [['', 'Any site'], ['instagram', 'Instagram'], ['tiktok', 'TikTok'], ['facebook', 'Facebook'], ['x', 'X'], ['youtube', 'YouTube'], ['snapchat', 'Snapchat'], ['threads', 'Threads'], ['reddit', 'Reddit'], ['linkedin', 'LinkedIn']];
const siteOf = {}; // username (no @, lower case) -> site key
const hkey = v => String(v).replace(/^@/, '').toLowerCase();
const siteIc = k => k ? brand(k, { size: 14 }) : html`<b class="site-q">?</b>`; // untagged: a question mark
const sitePick = v => html`<button type="button" class="site-wrap" data-act="who-site" data-h="${hkey(v)}" title="Which site? (optional)" aria-label="Which site is ${v} on?">${siteIc(siteOf[hkey(v)])}</button>`;
const chipList = k => list(form[k]).map((v, i) => html`<span class="vchip">${v}${k === 'handle' ? sitePick(v) : ''}<button type="button" data-act="who-unchip" data-k="${k}" data-i="${i}" aria-label="Remove ${v}">${icon('x', { size: 14 })}</button></span>`);
function addChip(k, text) { // an address keeps its commas; the others split on commas and semicolons too
  const vals = String(text).split(k === 'address' ? /[;\n]+/ : /[,;\n]+/).map(s => s.trim()).filter(Boolean); if (!vals.length) return false;
  form[k] = [...new Set([...list(form[k]), ...vals])]; draft[k] = ''; paintChips(k); return true;
}
function paintChips(k) {
  const box = $(`[data-chips="${k}"]`); if (!box) return;
  box.querySelector('.chip-list').innerHTML = chipList(k).map(c => c.s).join('');
  const i = box.querySelector('input'); i.value = draft[k] || ''; i.placeholder = list(form[k]).length ? 'Add another' : FIELDS.find(f => f[0] === k)[3];
}

const grow = () => { const a = $('[data-who-form] [name=say]'); if (a) { a.style.height = 'auto'; a.style.height = `${Math.min(a.scrollHeight, 190)}px`; } }; // the box is as tall as what she typed, to a point
function wire() {
  if (tool === 'clean') return dropZone($('#who-clean'), clean, true);
  const sf = $('[data-scan-form]');
  if (sf) {
    sf.links.addEventListener('input', e => { scan.draft = sf.links.value; commitLinks(sf.links, e.inputType === 'insertFromPaste'); sf.links.style.height = 'auto'; sf.links.style.height = `${Math.min(sf.links.scrollHeight, 190)}px`; });
    sf.text.addEventListener('input', () => { scan.text = sf.text.value; });
    sf.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && (e.target.name === 'text' || e.target.name === 'links')) { e.preventDefault(); sf.requestSubmit(); } /* Enter starts it, as on the Hunt page; Shift+Enter is a new line */ });
    sf.addEventListener('submit', e => { e.preventDefault(); startScan(sf.querySelector('[type=submit]')); });
    if (!scan.options) A.quickscanOptions().then(o => { scan.options = (Array.isArray(o) ? o : o.options || o.look_for || []).map(x => typeof x === 'string' ? { key: x, label: x } : { key: x.key, label: (x.label || x.key).replace(/^./, c => c.toUpperCase()) });
      if (!scan.options.length) scan.options = null; if ($('#scan-look')) $('#scan-look').innerHTML = looks().s; }).catch(() => {});
    return;
  }
  const f = $('[data-who-form]');
  f.addEventListener('change', e => { if (e.target.matches('.site-pick')) { const h = e.target.dataset.h; if (e.target.value) siteOf[h] = e.target.value; else delete siteOf[h];
    const ic = e.target.previousElementSibling; if (ic) ic.innerHTML = siteIc(e.target.value).s ?? String(siteIc(e.target.value)); } });
  f.addEventListener('input', e => { if (e.target.name === 'pop') { if (DATES.includes(pop)) slashes(e.target, e); return; } if (e.target.name === 'say') { say = e.target.value; grow(); paintFacts(); hear(); return; } if (CHIPS.includes(e.target.name)) { draft[e.target.name] = e.target.value; return; } if (DATES.includes(e.target.name)) slashes(e.target, e); if (e.target.name) { form[e.target.name] = e.target.value; unsure.delete(e.target.name); e.target.closest('.field')?.classList.remove('unsure'); } });
  f.addEventListener('keydown', e => {
    if (e.target.name === 'pop' && e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); actions['who-popadd'](); return; }
    if (e.key === 'Escape' && pop) { actions['who-unpop'](); return; }
    const k = e.target.name;
    if (CHIPS.includes(k)) { // Enter (or a comma, outside addresses) makes a chip; Enter on an empty box searches; Backspace takes the last one back
      if ((e.key === 'Enter' || (e.key === ',' && k !== 'address')) && e.target.value.trim()) { e.preventDefault(); addChip(k, e.target.value); }
      else if (e.key === 'Backspace' && !e.target.value && list(form[k]).length) { e.preventDefault(); const v = list(form[k]); draft[k] = v.pop(); form[k] = v; paintChips(k); }
      return;
    }
    if (e.key === 'Enter' && !e.shiftKey && e.target.matches('textarea')) { e.preventDefault(); f.requestSubmit(); }
  });
  f.addEventListener('paste', e => { const k = e.target.name, t = e.clipboardData.getData('text'); if (CHIPS.includes(k) && /[\n;]/.test(t)) { e.preventDefault(); addChip(k, t); } });
  f.querySelectorAll('.chip-box').forEach(b => b.addEventListener('click', e => { if (e.target === b || e.target.classList.contains('chip-list')) b.querySelector('input').focus(); }));
  f.addEventListener('submit', e => { e.preventDefault(); go(f.querySelector('[type=submit]'), f.dataset.tool); });
  dropZone($('#who-photo'), file => { photo = file; pop = null; render({ stale: () => false }); });
  dropZone($('#who-sheet'), file => file?.type?.startsWith('image/') ? (photo = file, render({ stale: () => false })) : readSheet(file)); // any file: a photo is their face, the rest is read as their report
  $('#who-sheet')?.addEventListener('paste', e => { const t = e.clipboardData.getData('text'); if (t) readSheet(t); });
}
function dropZone(el, take, many = false) { // many: take() gets every file, else the first
  if (!el) return;
  const input = el.querySelector('input[type=file]'), give = list => { const fs = [...list]; if (fs.length) take(many ? fs : fs[0]); };
  el.addEventListener('click', e => { if (e.target !== input) { e.preventDefault(); input.click(); } });
  el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); } });
  input.addEventListener('change', () => give(input.files));
  el.addEventListener('dragover', e => { e.preventDefault(); e.stopPropagation(); el.classList.add('over'); });
  el.addEventListener('dragleave', () => el.classList.remove('over'));
  el.addEventListener('drop', e => { e.preventDefault(); e.stopPropagation(); el.classList.remove('over'); give(e.dataTransfer.files); });
}

async function readSheet(fileOrText) {
  const el = $('#who-sheet'); el.classList.add('working'); el.querySelector('.t').textContent = 'Reading their report…';
  try {
    const r = await A.intake(fileOrText);
    sheet = r; off = new Set(); more = false; unsure = new Set(Object.entries(r.confidence || {}).filter(([, v]) => v < 0.75).map(([k]) => k === 'city' || k === 'state' ? 'address' : k));
    const place = [r.city, r.state].filter(Boolean).join(', '), us = d => (m => m ? `${m[2]}/${m[3]}/${m[1]}` : d)(String(d || '').match(/^(\d{4})-(\d{2})-(\d{2})$/));
    const addr = r.address && r.city && r.address.includes(r.city) ? r.address : [r.address, place].filter(Boolean).join(', '), tlo = r.kind === 'tlo';
    form = { ...form, name: [...new Set([...list(r.name), ...list(form.name)])], dob: us(r.dob) || form.dob, address: [...new Set([...list(addr), ...list(form.address)])],
      injury_date: us(r.injury_date) || form.injury_date, limits: r.limits || form.limits,
      people: r.known_people || (r.people || []).map(p => p.relation ? `${p.name}, ${p.relation}` : p.name).join('\n') || form.people,
      email: tlo ? form.email : [...new Set([...list(form.email), ...(r.emails || [])])], phone: tlo ? form.phone : [...new Set([...list(form.phone), ...(r.phones || [])])] }; // a TLO report's go in as its ticked seeds
    toast(r.kind === 'tlo' ? 'Read the TLO report. Check it, then Find them.' : 'Filled in from the sheet. Check it, then Find them.');
  } catch (e) { toast(e.status === 404 ? 'Reading sheets isn’t ready yet: type what you know.' : `Couldn’t read the sheet: ${e.message}`); }
  render({ stale: () => false });
}

// The TLO report at a glance: name, one facts line, counts; a tap opens the details. Emails, phones, other names and
// addresses are chips she can untick: an unticked one is left out of the search and the case's subject file.
const phoneText = p => (m => m ? `(${m[1]}) ${m[2]}-${m[3]}` : p)(String(p).match(/^\+1(\d{3})(\d{3})(\d{4})$/));
const years = x => [x.from, x.to].filter(Boolean).map(d => (m => m ? `${['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][+m[1] - 1] || ''} ${m[2]}`.trim() : String(d))(String(d).match(/^(\d{1,2})\/(\d{4})$/))).join(' – ');
const cap = s => String(s || '').toLowerCase().replace(/\b[a-z]/g, c => c.toUpperCase()).replace(/\b(Llc|Inc|Llp|Lp|Pa|Pc)\b/g, w => w.toUpperCase());
function kept(r) { // the intake result minus what she unticked, for POST /subject-file
  const on = (kind, v) => !off.has(`${kind}:${v}`);
  return { ...r, emails: (r.emails || []).filter(e => on('email', e)), phones: (r.phones || []).filter(p => on('phone', p)),
    aliases: (r.aliases || []).filter(a => on('name', a)), addresses: (r.addresses || []).filter(a => on('address', a.address)) };
}
function tloCard() {
  const r = sheet, n = (k, w) => (r[k] || []).length ? `${(r[k] || []).length} ${w}${(r[k] || []).length === 1 ? '' : 's'}` : '';
  const counts = [n('emails', 'email'), n('phones', 'phone'), n('addresses', 'address').replace('addresss', 'addresses'), n('relatives', 'relative'), n('employers', 'job'), n('vehicles', 'vehicle')].filter(Boolean);
  const facts = [r.dob && `Born ${when(r.dob)}`, [r.city, r.state].filter(Boolean).join(', '), [r.physical?.height, r.physical?.weight].filter(Boolean).join(', ')].filter(Boolean);
  const chip = (kind, v, label) => { const on = !off.has(`${kind}:${v}`);
    return html`<button type="button" class="tick ${on ? 'on' : ''}" aria-pressed="${String(on)}" data-act="who-tick" data-seed="${kind}:${v}">${icon(on ? 'check' : 'x', { size: 16 })}<span>${label}</span></button>`; };
  const group = (title, items) => items.length ? html`<div class="tlo-group"><h3>${title}</h3><div class="tlo-items">${items}</div></div>` : '';
  const line = t => html`<p class="tlo-line">${t}</p>`;
  return html`<div class="card tlo"><div class="tlo-head">${icon('file-text', { size: 26, color: 'var(--hunt)' })}<div><h2>${r.name || 'TLO report'}</h2><p>${facts.join(' · ')}</p></div></div>
    <button type="button" class="tlo-counts" data-act="who-tlo-more" aria-expanded="${String(more)}"><span>${counts.join(' · ')}</span>${icon('chevron-down', { size: 20 })}</button>
    ${more ? html`<div class="tlo-more"><p class="muted">Untick anything that isn’t theirs.</p>
      ${group('Emails', (r.emails || []).map(e => chip('email', e, e)))}${group('Phones', (r.phones || []).map(p => chip('phone', p, phoneText(p))))}
      ${group('Other names', (r.aliases || []).map(a => chip('name', a, a)))}${group('Addresses', (r.addresses || []).map(a => chip('address', a.address, [a.address, years(a)].filter(Boolean).join(' · '))))}
      ${group('Relatives', (r.relatives || []).map(p => line([p.name, p.relation, p.city].filter(Boolean).join(', '))))}
      ${group('Work', (r.employers || []).map(e => line([cap(e.name), e.city, years(e)].filter(Boolean).join(' · '))))}
      ${group('Vehicles', (r.vehicles || []).map(v => line([[v.year, v.make, v.model].filter(Boolean).join(' '), v.colour, v.plate && `${v.plate_state || ''} ${v.plate}`.trim()].filter(Boolean).join(' · '))))}
    </div>` : ''}</div>`;
}

// "4/23/2002", "04-23-02\", "2002/04/23", "April 23, 2002" -> "2002-04-23"; null when it isn't a date.
export function isoDate(s) {
  s = String(s).trim();
  let m = s.match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$/), y, mo, d;
  if (m) [y, mo, d] = [+m[1], +m[2], +m[3]];
  else if ((m = s.match(/^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2}|\d{4})$/))) [mo, d, y] = [+m[1], +m[2], +m[3] < 100 ? +m[3] + (+m[3] > 30 ? 1900 : 2000) : +m[3]];
  else { const t = new Date(s); if (isNaN(t)) return null; [y, mo, d] = [t.getFullYear(), t.getMonth() + 1, t.getDate()]; }
  if (mo < 1 || mo > 12 || d < 1 || d > 31 || y < 1900 || y > 2100) return null;
  return `${y}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
}

async function go(btn, kind) {
  const f = { ...form }, r = said(); for (const k of CHIPS) f[k] = [...new Set([...list(form[k]), ...list(draft[k]), ...list(r[k])])]; // a value still in a field counts, and so does everything read from the box
  for (const k of ['dob', 'injury_date', 'age', 'limits']) f[k] = f[k] || r[k];
  f.people = [f.people, ...r.people].filter(Boolean).join('\n'); f.extra = [f.extra, ...r.link, r.extra].filter(Boolean).join(' ');
  if (!Object.values(f).some(v => list(v).join('').trim()) && !photo) { toast('Type at least one thing you know about them.'); $('[data-who-form] textarea, [data-who-form] input')?.focus(); return; }
  // a place, a date or a relative alone can't start a hunt: it needs something that is the person
  // ...and a lone first name isn't enough either ("stop just searching a first name"): a full name, or a username/email/phone/link/photo/report
  if (!list(f.name).some(n => n.trim().split(/\s+/).length >= 2) && ![f.handle, f.email, f.phone].some(v => list(v).length) && !/https?:\/\/|\b[\w-]+\.(com|net|org|tv|me|io)\/\S/i.test(f.extra || '') && !photo && !sheet) {
    toast(list(f.name).length ? 'Add their last name too, or a username, email, phone or profile link.' : 'Add who they are first: a full name, username, email, phone or profile link.'); $('[data-who-form] [name=say]')?.focus(); return; }
  f.handle_sites = siteOf;
  for (const k of ['dob', 'injury_date']) {  // she types dates any way she likes; the server wants YYYY-MM-DD
    if (!String(f[k] || '').trim()) continue;
    const d = isoDate(f[k]);
    if (!d) { toast(`That ${k === 'dob' ? 'date of birth' : 'date of injury'} doesn’t look like a date. Try 04/23/2002.`); return; }
    f[k] = d;
  }
  if (!kind) try { localStorage.setItem('hunt.last', JSON.stringify({ say, form, label: f.name[0] || f.handle[0] || f.email[0] || f.phone[0] || '' })); } catch { /* private mode */ } // the button to fill it again
  await busy(btn, async () => {
    const first = String(f.extra || '').trim().split(/\s+/)[0], asLink = kind === 'link' ? profile(first) : null;
    const label = f.name[0] || f.handle[0] || f.email[0] || (asLink?.handle ? `@${asLink.handle}` : first) || 'New case';
    const { slug } = await A.create({ label: label.slice(0, 120), kind: 'insurance', seeds: [...new Set([...seeds(f), ...(sheet?.seeds || []).filter(s => !off.has(s))])], subject_dob: f.dob || undefined, injury_date: f.injury_date || undefined,
      limits: f.limits || undefined, client: sheet?.client || undefined, adjuster: sheet?.adjuster || undefined, reference: sheet?.claim_no || undefined,
      fields: { ...(list(f.alias).length ? { aliases: list(f.alias) } : {}), people: splitPeople(f.people).map(p => p.relation ? `${p.name} (${p.relation})` : p.name), ...(String(f.extra || '').trim() ? { q: f.extra } : {}) } });  // the circle search reads these
    if (sheet) await A.subjectFile(slug, kept(sheet)).catch(e => toast(`The report’s details weren’t saved on the case: ${e.message}`));
    if (photo) await A.photo(slug, photo).catch(e => toast(`The photo didn’t upload: ${e.message}`));
    let job = '';
    try { ({ job } = await A.search(slug, { ...query(f), tool: kind || null })); } catch (e) { toast(`Search didn’t start: ${e.message}`); }
    form = {}; draft = {}; sheet = null; unsure = new Set(); photo = null; tool = null; off = new Set(); more = false; openClues = new Set(); tray = null; say = ''; dropped = new Set(); heard = null;
    location.hash = `#/case/${encodeURIComponent(slug)}/check${job ? `/${encodeURIComponent(job)}` : ''}`;
  }, 'Starting…');
}

async function startScan(btn) {
  const box = $('[data-scan-form] textarea'); if (box) commitLinks(box, true);
  const urls = links().map(p => p.url), look_for = [...scan.picked, ...scan.text.split(/[,;\n]+/).map(s => s.trim()).filter(Boolean)];
  if (!urls.length) { toast('Paste at least one profile link.'); return $('[data-scan-form] textarea').focus(); }
  if (!look_for.length) { toast('Pick or type what to look for.'); return $('[data-scan-form] [name=text]').focus(); }
  await busy(btn, async () => {
    const { slug, job, skipped } = await A.quickscan({ links: urls, look_for });
    if (skipped?.length) toast(`Skipped ${skipped.length === 1 ? 'one link' : `${skipped.length} links`} Hunt can’t scan: ${skipped.join(', ')}`);
    scan.links = ''; scan.draft = ''; scan.text = ''; scan.picked = new Set();
    location.hash = `#/case/${encodeURIComponent(slug)}/reel${job ? `/${encodeURIComponent(job)}` : ''}`;
  }, 'Starting…');
}

Object.assign(actions, {
  'who-site': el => { // Hunt's own little menu of site icons under the pill (a native menu didn't work for her)
    const open = document.querySelector('.site-menu'); open?.remove(); if (open?.dataset.h === el.dataset.h) return;
    el.insertAdjacentHTML('afterend', html`<span class="site-menu" data-h="${el.dataset.h}">${SITES.map(([k, name]) => html`<button type="button" data-act="who-site-set" data-h="${el.dataset.h}" data-k="${k}" title="${name || 'Not sure'}" class="${(siteOf[el.dataset.h] || '') === k ? 'on' : ''}">${siteIc(k)}</button>`)}</span>`.s); },
  'who-site-set': el => { const h = el.dataset.h; if (el.dataset.k) siteOf[h] = el.dataset.k; else delete siteOf[h];
    document.querySelectorAll(`.site-wrap[data-h="${h}"]`).forEach(b => { b.innerHTML = siteIc(siteOf[h]).s; }); el.closest('.site-menu')?.remove(); },
  'who-drop': el => { if (el.dataset.k === 'form') { const [k, i] = el.dataset.v.split(':'); if (k === 'photo') photo = null; else { const v = list(form[k]); v.splice(+i, 1); form[k] = CHIPS.includes(k) ? v : v[0] || ''; } } else dropped.add(`${el.dataset.k}:${el.dataset.v}`); paintFacts(); },
  'who-unchip': el => { const k = el.dataset.k, v = list(form[k]); v.splice(+el.dataset.i, 1); form[k] = v; paintChips(k); $(`[data-chips="${k}"] input`)?.focus(); },
  'who-tlo-more': () => { more = !more; render({ stale: () => false }); },
  'who-tick': el => { const s = el.dataset.seed; off.has(s) ? off.delete(s) : off.add(s); const on = !off.has(s);
    el.classList.toggle('on', on); el.setAttribute('aria-pressed', String(on)); el.querySelector('span[aria-hidden]')?.replaceWith(document.createRange().createContextualFragment(icon(on ? 'check' : 'x', { size: 16 }).s)); },
  'who-template': el => busy(el, async () => { const c = cleaned[+el.dataset.i];
    const r = await A.useTemplate(el.dataset.k, c.r.url);
    c.template = el.dataset.label; render({ stale: () => false });
    if (r?.headings?.length) toast(`Your ${el.dataset.label} reports now follow its ${r.headings.length} headings`); }),
  'who-tray': el => { tray = tray === el.dataset.k ? null : el.dataset.k; trayFresh = true; render({ stale: () => false }); },
  'who-mic': async el => { // tap to talk, tap again to stop; the words land in the box like typed ones
    if (el.classList.contains('on')) { el.dataset.stop = '1'; return; }
    el.classList.add('on'); delete el.dataset.stop;
    try { const t = await dictate(el); if (t) { say = say.trim() ? `${say.trim()}, ${t}` : t; const a = $('[data-who-form] [name=say]'); if (a) { a.value = say; grow(); paintFacts(); hear(); a.focus(); } } }
    catch (e) { toast(`Didn’t catch that: ${e.message}`); }
    finally { el.classList.remove('on'); el.style.removeProperty('--level'); }
  },
  'who-unlink': el => { const v = scan.links.split(/\s+/).filter(Boolean); v.splice(+el.dataset.i, 1); scan.links = v.join(' '); $('#scan-chips').innerHTML = chips().s; },
  'who-last': () => { const l = last(); if (!l) return; say = l.say || ''; form = l.form || {}; render({ stale: () => false }); const a = $('[data-who-form] [name=say]'); if (a) { grow(); paintFacts(); a.focus(); } },
  'who-pop': el => { pop = el.dataset.k; popSite = null; render({ stale: () => false }); $('[data-who-form] [name=pop]')?.focus(); },
  'who-unpop': () => { pop = null; popSite = null; render({ stale: () => false }); $('[data-who-form] [name=say]')?.focus(); },
  'who-popadd': () => { const el = $('[data-who-form] [name=pop]'), v = (el?.value || '').trim(), k = pop;
    if (!v) return actions['who-unpop']();
    if (CHIPS.includes(k)) form[k] = [...new Set([...list(form[k]), ...v.split(/[;\n]+/).map(x => x.trim()).filter(Boolean)])]; else form[k] = v;
    if (k === 'handle') { popSite = v.replace(/^@/, '').split(/[;\n]/)[0].trim(); render({ stale: () => false }); paintFacts(); return; } // then: which site, optional
    actions['who-unpop'](); },
  'who-popsite': el => { if (popSite && el.dataset.k) siteOf[hkey(popSite)] = el.dataset.k; actions['who-unpop'](); },
  'who-unclue': el => { const k = el.dataset.k; openClues.delete(k); delete form[k]; delete draft[k]; unsure.delete(k); if (k === 'photo') photo = null; render({ stale: () => false }); }, // a clue she opened by mistake closes, value and all
  'who-clue': el => { const k = el.dataset.k; openClues.add(k); tray = null; render({ stale: () => false }); $(`[data-who-form] .clues [name="${k}"]`)?.focus(); },
  'who-look': el => { const k = el.dataset.k; scan.picked.has(k) ? scan.picked.delete(k) : scan.picked.add(k); el.classList.toggle('on'); el.setAttribute('aria-pressed', String(scan.picked.has(k))); },
  'who-tool': el => { location.hash = el.dataset.k ? `#/tool/${el.dataset.k}` : '#/'; },
});
