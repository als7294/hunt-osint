// Are these them? One short list: the few accounts worth a look, best first, each with a one-line reason and yes / no.
// Saying yes or no brings the next best up. Everything else sits folded away by site. Once one is confirmed: Get their posts.
// Reachable from the case at any time (#/case/{slug}/check); a running search's job id rides in the address.
import { $, $$, actions, busy, decode, esc, flip, html, load, mount, raw, toast, turn } from '../core.js';
import { logo, page } from '../shell.js';
import { brand, brandUrl, hasBrand, icon } from '../icons/index.js';
import { A, follow } from '../api.js';
import { nextCard } from '../parts/next.js';
import { peopleCard } from '../parts/peoplesearch.js';
import * as helpq from '../parts/helpqueue.js';
import * as possibleid from '../parts/possibleid.js';
import { pulse } from '../parts/dither.js';
import { pic } from '../parts/ditherpic.js';
import { grouped, likeness, many, progress, ranked, shortlist, ties, when } from '../state.js';

const FIRST = 8; // accounts a folded site shows before "Show all"
let S = { slug: '', data: null, running: false, details: [], all: new Set(), asked: 0, answered: 0, t0: 0, timer: 0, change: null, fresh: new Set() };

export async function render({ slug, job, stale }) {
  clearInterval(S.timer); clearInterval(S.change?.poll);
  S = { slug, data: null, pid: null, sugg: [], q: null, known: new Set(), auto: !!job, running: !!job, details: [], all: new Set(), asked: 0, answered: 0, t0: Date.now(), timer: 0, change: null, fresh: new Set(), entered: new Set(), finds: [], job: job || '', moves: [], log: [], recs: new Map(), tools: new Map(), tiles: new Map(), posed: new Set(), queue: [], asking: false, shots: Promise.resolve(), shotN: 0, docN: 0, seeds: [] };
  mount(page(html`<section class="check searching" id="check">
    <h1 class="title" id="check-title">Accounts</h1>
    <div class="hunt-stage" id="check-scan">
      <div class="hf-head"><p class="hs-title" id="hs-title"></p><p class="hero-now" id="scan-now">Searching every site</p></div>
      <div class="hs-hud tr"><span id="scan-count"></span><button class="btn small" type="button" data-act="check-stop">Stop</button></div>
      <aside class="hx-side hx-conf" aria-label="Confirmed clues" hidden><h2><i aria-hidden="true"></i>Confirmed</h2><ul id="hx-known"></ul><button class="hx-all hx-addclue" type="button" data-act="check-clue">Add a clue</button></aside>
      <aside class="hx-side hx-now" aria-label="What Hunt is doing" hidden><h2><i aria-hidden="true"></i><span id="hx-now-t">Live</span></h2><ol id="hx-feed" aria-live="polite"></ol><button class="hx-all" type="button" data-act="check-steps" id="hx-steps"></button></aside>
      <div class="hx-scenes"><div class="hf-wall" id="hf-wall"></div><div class="hx-scene" id="hx-rec"></div><div class="hx-scene" id="hx-net"></div><div class="hx-scene" id="hx-dig"></div></div>
      <div class="hf-foot"><span class="hf-go"><button class="btn primary go big" type="button" data-act="check-answer" id="hs-ask" hidden></button><button class="btn primary go big" type="button" data-act="check-collect" id="hs-wrap" hidden></button><button class="btn primary go big" type="button" data-act="check-clue" id="hs-clue" hidden>Add a clue</button><button class="btn big" type="button" data-act="check-again" id="hs-again" hidden>Search again</button><button class="btn big" type="button" data-act="check-down" id="hs-down" hidden><span id="hs-down-t"></span><em id="hs-down-n" aria-label="items"></em></button></span>
        </div></div>
    <dialog class="sheet wide more" id="check-more" data-tab="acct"><div class="sheet-head"><h2>Everything Hunt found</h2><button class="icon-btn" type="button" aria-label="Close" data-act="check-later">${icon('x', { size: 20 })}</button></div><div class="sheet-body">
      <div class="more-tabs" role="tablist" aria-label="Everything found">${[['acct', 'Accounts'], ['ppl', 'People and names'], ['out', 'Ruled out']].map(([t, n], i) => html`<button type="button" role="tab" data-act="check-tab" data-t="${t}" aria-selected="${String(!i)}">${n}<em id="mt-${t}"></em></button>`)}</div>
      <div id="check-help"></div>
      <div id="check-id"></div>
      <div id="check-asks"></div>
      <div id="check-out"></div>
      <div id="check-list"></div>
      <details class="fold" id="check-notes"><summary>${icon('file-text', { size: 20 })}<b>What Hunt did</b>${icon('chevron-down', { size: 18 })}</summary>
        <div id="check-next"></div><div id="check-people"></div></details>
      <div class="quiet-row"><button class="btn ghost" type="button" data-act="check-trail">How we found them</button><button class="btn ghost" type="button" data-act="check-details" aria-expanded="false">What Hunt checked</button></div>
      <div id="check-details" hidden></div></div></dialog>
  </section>`)); // no case bar here: the hunt has the whole screen; Wrap up leads on, the top bar leads out
  if (stale()) return;
  $('#check-list').addEventListener('error', e => { if (e.target.tagName === 'IMG') e.target.remove(); }, true); // a photo that's gone: the initial under it shows
  await load($('#check-list'), 'Getting what Hunt found', () => A.results(slug), d => { S.data = d; draw(); });
  nextNote(slug); peopleCheck(slug); helpq.mount($('#check-help')); possibleid.mount($('#check-id'), slug); steer(slug); askHer(); peopleReplan(slug);
  A.possibleId(slug).then(d => { if (S.slug !== slug || !d?.identifier) return; S.pid = d; pending(); scan(); }).catch(() => {});
  A.question(slug).then(r => { if (S.slug === slug) { S.qa = r?.answered || []; known(); } }).catch(() => {});
  job ||= S.data?.running; // a search started elsewhere, or before a reload
  if (job) {
    S.running = true; S.job = job; S.timer = setInterval(() => { if (!$('#check')) return clearInterval(S.timer); count(); if (!S.lateDrawn && late().length) { S.lateDrawn = true; draw(false); } }, 1000);
    const soon = (fn, ms) => { let t = 0; return () => { t ||= setTimeout(() => { t = 0; fn(); }, ms); }; }; // at most one re-read per 900 ms, and never starved by a burst of events
    const refresh = soon(() => A.results(slug).then(d => {
      if (S.slug !== slug) return;
      const had = new Set(ranked(S.data.platforms).map(c => c.url)); // what turned up since the last look: a find
      for (const c of ranked(d.platforms)) if (!had.has(c.url)) { S.fresh.add(c.url); S.finds.push(c); }
      if (S.finds.length) pulse(); // a find: one ring through the background
      paintFinds();
      S.data = d; draw(true);
    }).catch(() => {}), 900);
    follow(job, ev => {
      tick(ev);
      if (ev.type === 'stage' && ev.stage === 'done' && ev.first_pass) { S.digging = true; dig(); refresh(); } // first results: the page reads as found, the job keeps going
      else if (S.digging && ['source', 'move', 'account', 'log'].includes(ev.type)) dig(ev);
      if (ev.type === 'source') S.details.push(`${ev.source}: ${ev.status}${ev.found ? `, ${ev.found} found` : ''}`);
      if (['account', 'source'].includes(ev.type)) refresh();
      if (ev.type === 'people_search') { S.psWanted = true; peopleCheck(slug); }
      if (ev.type === 'lead') leadMoved(ev);
      if (ev.type === 'move' && ev.status === 'running') { logLine(`Trying: ${String(ev.text || '').replace(/^Search(?:ing)? (?:for )?/i, '')}`, 'hit'); pulse(); } // 'Trying: court records for…', not 'Trying: Search court records…' // Hunt's own turn: a line and a ripple; the full-screen steering moment is for her answers
      if (ev.type === 'move' && ev.status !== 'running' && ev.found) logLine(`${ev.text}: ${many(ev.found, 'new lead')}`); // a move that found nothing was already shown once when it started
      if (ev.type === 'done' || ev.type === 'follow') askHer(); // a pass ended: it may have a question for her
      if (ev.type === 'done' || ev.type === 'error') { S.stopped = ev.type === 'error' && ev.message === 'cancelled'; /* Stop stays on Stopping… until the idle scene hides it: the title follows a moment later */ S.running = false; S.digging = false; dig(); clearInterval(S.timer); nextNote(slug); refresh(); feed(); setTimeout(() => S.slug === slug && pending(true), 1500); if (ev.type === 'error' && ev.message !== 'cancelled') toast(`The search stopped: ${ev.message}`); }
    }, () => { S.running = false; S.digging = false; dig(); clearInterval(S.timer); refresh(); });
  }
}

// The searching panel says only what really happened: each site and its result as it comes back, the counts, the
// latest step the search job reported, and how long it has run (no estimate of time left: Hunt can't know it).
const SRC = { sidedoor: 'Asking search engines', majors: 'Checking the big sites', maigret: 'Trying the handle on hundreds of sites', holehe: 'Checking which sites know the email',
  x_signedin: 'Looking it up on X', google_account: 'Looking up the Google account', websearch: 'Searching the web', circle: 'Reading the people they know', threads: 'Checking Threads', facebook: 'Checking Facebook' };
const LOG = [[/trying (\d+) handles guessed/, 'Trying $1 handles guessed from the name'], [/fetching 1 profile photos?/, 'Getting 1 profile photo'], [/fetching (\d+) profile photos/, 'Getting $1 profile photos'],
  [/compared faces/, 'Comparing faces with your photo'], [/capturing (\d+) likely/, 'Saving the $1 likely matches'], [/newspaper/, 'Asking the newspaper archives']];
// What Hunt is doing right now, read from its own events. Each angle is its own scene with its own title
// 2026-12-05: 'each page should have a different, unique, cool visual for the angle its currently pursuing and a way to
// see its live thinking'): scan = the faces (only here), records = one sheet per records source, links = a map of the
// people they know, dig = the one account she chose, up close, with what Hunt reads off it. A scene holds at least
// 2.5 s so a burst of events doesn't flicker. Under every scene: the last steps Hunt reported for that angle.
const MODES = [[/circle|kin|famil|relative|people/i, 'links'], [/court|record|voter|propert|parcel|ucc|licen|sex.?off|mugshot|booking|newspaper/i, 'records']];
// Public-records sources by the name the search reports them under: [what it is called, what it holds, its mark].
// Named plainly so the screen says which records are being read
// being checked'); a state court or licence source is named for its state. the mark is the fallback, in letters, for a
// kind with no picture in RECPIC.
// Every place Hunt can look, from the server's one list (A.sources(): the search registry, the records-map sites, the
// other readers; the owner, 2026-12-05: 'after you add the rest of our sources'). A row names the source as it should read
// on screen and says what it is, so its tile gets the right picture: a site's own logo, a drawing for its kind of
// record, or an icon for its group. The maps below (REC, RECPIC, TOOL) are only the fallback for a server without the list.
let SRCS = new Map(), HOSTS = new Map(), SRC_TOTALS = null;
const hostOfUrl = u => String(u || '').toLowerCase().replace(/^https?:\/\/(www\d*\.)?/, '').replace(/[/?#].*$/, '');
A.sources().then(r => { for (const x of r.sources || []) { const k = String(x.name || '').toLowerCase(); SRCS.set(k, x); if (/^https?:|\.[a-z]{2,}(\/|$)/.test(k)) HOSTS.set(hostOfUrl(k), x); } SRC_TOTALS = r.total ? r : null; }).catch(() => {});
const rowOf = src => { const k = String(src || '').toLowerCase(); return SRCS.get(k) || HOSTS.get(hostOfUrl(k)) || null; };
const KINDPIC = { court: 'rec/court', carrier: 'rec/truck', vehicle: 'rec/car', licence: 'rec/licence', property: 'rec/property', voter: 'rec/vote', health: 'rec/health', donor: 'rec/donor', company: 'rec/company', census: 'users', vital: 'users' };
const GROUPPIC = { contact: 'mail', web: 'search', people: 'users', archive: 'history', accounts: 'at-sign', records: 'file-text' };
const REC = { courtlistener: ['CourtListener', 'Federal court dockets', 'CL'], fec: ['FEC', 'Campaign donor records', 'FEC'], edgar: ['SEC EDGAR', 'Company filings', 'SEC'], fmcsa: ['FMCSA', 'Trucking and bus companies', 'DOT'],
  npi: ['NPI Registry', 'Healthcare providers', 'NPI'], census1950: ['1950 Census', 'Household records', '1950'], florida: ['Florida DBPR and Sunbiz', 'Licences and businesses', 'FL'], licences: ['State licence portals', 'Professional licences', 'LIC'],
  discipline: ['Licensing boards', 'Discipline actions', 'BRD'], businesses: ['State business registries', 'Businesses they run', 'BIZ'], opencorporates: ['OpenCorporates', 'Company officers', 'OC'], ucc: ['UCC filings', 'Loans and liens', 'UCC'],
  parcels: ['County parcel records', 'Property', 'LOT'], voter: ['Voter rolls', 'Registration records', 'VOTE'], ids_boards: ['State licensing boards', 'Licence numbers', 'ID'], ids_insurance: ['Insurance licences', 'Agents and adjusters', 'INS'],
  ids_national: ['Nationwide registers', 'Numbered records', 'US'], registries: ['Public registries', 'Registers by name', 'REG'], vitals: ['Vital records', 'Births, marriages, deaths', 'VIT'], statefiles: ['State bulk files', 'Official state records', 'ST'], courts: ['State courts', 'Court cases', 'CRT'] };
const recOf = src => { const row = rowOf(src); if (row) return row.group === 'records' ? [row.label || row.name, [row.holds, row.county && `${row.county}${/county|parish/i.test(row.county) ? '' : ' County'}`].filter(Boolean).join(' · '), '', `/v2/icons/${KINDPIC[row.record_kind] || 'file-text'}.svg`] : null;
  const k = String(src || '').toLowerCase(), m = /^(court|licen[cs]e|voter|propert|parcel|ucc)\w*?_([a-z]{2})$/.exec(k), st = m && m[2].toUpperCase();
  return REC[k] || (m ? [`${possibleid.STATES[st] || st} ${{ court: 'courts', voter: 'voter roll', ucc: 'UCC filings' }[m[1]] || (/^lic/.test(m[1]) ? 'licence boards' : 'property records')}`, { court: 'Court cases', voter: 'Registration records', ucc: 'Loans and liens' }[m[1]] || (/^lic/.test(m[1]) ? 'Professional licences' : 'Property'), st] : RECORDS.some(([re]) => re.test(k)) ? [RECORDS.find(([re]) => re.test(k))[1], 'Public records', k.slice(0, 3)] : null); };
// Plain things Hunt noticed on an account (steer: clues of type 'observation' with `say`, the post's `url` or `posts`, and `ties_to` only when it matches the file). Printed as written, never styled as evidence unless ties_to is there.
const obsOf = c => [...(c.clues || []), ...(c.ties || [])].filter(k => (k.type === 'observation' || k.kind === 'observation') && (k.say || k.text)).map(k => ({ text: k.say || k.text, url: k.url || (k.posts || [])[0] || '', quote: k.quote || '', ties_to: k.ties_to || '', type: 'observation' }));
const NOT_RIGHT = true; // on since rank's clues/off fix (12a2590) reached the batch (lead, 2026-12-05); one switch for the button, should it need to come off again
const FIXED = new Set(['name', 'handle', 'city', 'place', 'birthday', 'dob', 'birth_year']); // an account's own name, place and birthday: the server won't switch these off, so no button
// The picture each kind of record comes together as: Hunt's own drawings in icons/rec/, by what the source holds
const RECPIC = [[/court|docket/i, 'court'], [/vehicle|dmv|plate|motor veh/i, 'car'], [/fmcsa|truck|carrier/i, 'truck'], [/licen|ids_|board|discipline/i, 'licence'], [/parcel|propert/i, 'property'], [/voter/i, 'vote'], [/npi|health/i, 'health'], [/fec|donor/i, 'donor'], [/edgar|business|corporat|ucc|florida/i, 'company']];
// Search tools that aren't one site (a handle tried everywhere, an email looked up, a web search): [icon file, what it is]. A site by name gets its own logo.
const TOOL = { maigret: ['at-sign', 'The handle, on hundreds of sites'], sherlock: ['at-sign', 'The handle, site by site'], wmn: ['at-sign', 'The handle, site by site'], user_scanner: ['at-sign', 'The handle, site by site'], social_analyzer: ['at-sign', 'The handle, site by site'],
  holehe: ['mail', 'Sites that know the email'], mailcat: ['mail', 'Mailboxes under the name'], websearch: ['search', 'Web search'], sidedoor: ['search', 'Search engines'], searxng: ['search', 'Search engines'], majors: ['globe', 'The big sites'], wayback: ['history', 'Archived copies'], phone: ['phone', 'The phone number'] };
const toolOf = src => { const row = rowOf(src), k0 = String(src || '').toLowerCase(); // a tool that tries many sites says how many
  if (row) return [row.site && hasBrand(row.site) ? brandUrl(row.site) : `/v2/icons/${TOOL[k0]?.[0] || GROUPPIC[row.group] || 'globe'}.svg`, `${TOOL[k0]?.[1] || row.label || row.name}${row.sites ? ` · ${Number(row.sites).toLocaleString('en-US')} sites` : ''}`];
  const k = k0, site = k.replace(/_(signedin|account|free|people|threads)$/, ''); return TOOL[k] ? [`/v2/icons/${TOOL[k][0]}.svg`, TOOL[k][1]] : [hasBrand(site) ? brandUrl(site) : '/v2/icons/globe.svg', SRC[k] || k.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase())]; };
const SLOW = 1200; // a records source joins the scene once it has been reading this long (or came back with something): a lookup that answers in a blink isn't worth a tile
const SCENE = { scan: 'Looking for their accounts', records: 'Checking public records', links: 'Mapping people they know' }, ANGLE = { scan: 'Accounts', records: 'Public records', links: 'People they know', dig: 'One account' };
function mode(m, now) {
  const box = $('#check-scan'), s = S; clearTimeout(S.modeT); S.modeWant = m; if (!box || (box.dataset.mode || '') === m) return;
  if (!now && Date.now() < (S.modeHold || 0)) { S.modeT = setTimeout(() => S === s && mode(m), S.modeHold - Date.now() + 20); return; } // the newest one takes over when the hold ends
  box.dataset.mode = m; S.modeHold = Date.now() + 2500; scan(); feed();
}
const put = (el, sig, make) => { const k = JSON.stringify(sig); if (!el || el.dataset.sig === k) return; el.dataset.sig = k; el.innerHTML = make().s; }; // redrawn only when what it shows changed, so entrances don't replay
const REC_MAX = 6;
function scenes() {
  const m = $('#check-scan')?.dataset.mode, ch = S.change;
  for (const [k, r] of S.recs) { // each source: its mark comes half together while it is read, fills when it returns something, runs away when it returns nothing
    if (!r.el && !r.gone && (r.n > 0 || Date.now() - r.t0 >= SLOW)) { const [name, what, mark, art0] = recOf(k), box = $('#hx-rec'); if (!box) break;
      if (box.children.length >= REC_MAX) { const old = [...S.recs.values()].find(o => o.el && o.n != null); if (!old) continue; old.el.remove(); old.el = null; old.gone = true; } // two rows at most: the oldest finished one makes room; its count is already in Live and Everything found
      box.insertAdjacentHTML('beforeend', html`<div class="rec" style="--i:${box.children.length}"><span class="dp-pic rec-mark"><canvas aria-hidden="true"></canvas></span><b>${name}</b><span class="rec-what">${what}${r.seed ? ` · ${r.seed}` : ''}</span><small></small></div>`.s);
      r.el = box.lastElementChild; const art = RECPIC.find(([re]) => re.test(`${k} ${what}`)); r.pic = pic(r.el.querySelector('canvas'), { src: '', glyph: mark, logo: art0 || (art ? `/v2/icons/rec/${art[1]}.svg` : /census|vital|household/i.test(`${k} ${what}`) ? '/v2/icons/users.svg' : '/v2/icons/file-text.svg'), tone: 'grey', gone: () => { r.el?.remove(); r.el = null; r.gone = true; } }); } // nothing under the name: it runs away and leaves the scene to the next source
    if (r.el) { const state = r.n == null || r.again ? 'checking' : r.n ? 'hit' : 'none', text = r.n == null ? 'Reading' : r.n ? `${many(r.n, 'record')} under this name` : 'Nothing under this name';
      if (r.el.dataset.state !== state) { r.el.dataset.state = state; r.el.classList.toggle('checking', state === 'checking'); if (r.n != null) r.pic.settle(r.n ? 'fit' : 'weak'); }
      const sm = r.el.querySelector('small'); if (sm.textContent !== text) sm.textContent = text; } }
  if (m === 'links') { const ppl = (S.data.asks || []).filter(a => a.kind !== 'alias' && a.answer !== 'no' && a.answer !== false).slice(0, 8), n = Math.max(ppl.length, 6), yes = a => a?.answer === 'yes' || a?.answer === true;
    const at = i => { const t = (-90 + (i + .5) * 360 / n) * Math.PI / 180; return [50 + 41 * Math.cos(t), 50 + 35 * Math.sin(t)]; };
    put($('#hx-net'), [ppl.map(a => [a.id, a.answer]), S.data.subject], () => html`<div class="net-in"><svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">${Array.from({ length: n }, (_, i) => { const [x, y] = at(i); return html`<line class="${yes(ppl[i]) ? 'yes' : ppl[i] ? '' : 'ghost'}" x1="50" y1="50" x2="${x}" y2="${y}"/>`; })}</svg>
      <span class="net-node me" style="left:50%;top:50%"><span>${icon('user', { size: 40 })}</span><b>${S.data.subject || ''}</b></span>
      ${Array.from({ length: n }, (_, i) => { const [x, y] = at(i), a = ppl[i]; return a ? html`<button type="button" class="net-node ${yes(a) ? 'yes' : ''}" style="left:${x}%;top:${y}%;--i:${i}" data-act="check-node" data-id="${a.id}"><span>${a.photo ? html`<img src="${a.photo}" alt="">` : icon('user', { size: 28 })}</span><b>${a.name}</b><small>${yes(a) ? 'Confirmed' : askKind(a)}</small></button>`
        : html`<span class="net-node ghost" style="left:${x}%;top:${y}%;--i:${i}"><span></span></span>`; })}</div>`); }
  if (m === 'dig' && ch?.c) { const c = ch.c, found = ranked(S.data.platforms).filter(x => ch.news.has(x.url));
    const rows = [...(ch.started || []).slice(0, 3).map(t => ['search', t]), ...(ch.learned || []).filter(x => x.text).slice(0, 4).map(x => [(TIE[x.kind] || ['check'])[0], x.text]), ...found.slice(0, 3).map(x => ['plus', `New possible account: ${who(x)}`])];
    put($('#hx-dig'), [c.url, rows], () => html`<div class="dig-pic"><span>${c.photo ? html`<img src="${c.photo}" alt="">` : (c.name || c.handle || '?').slice(0, 1).toUpperCase()}</span><i>${brand(String(c.platformName || '').split('.')[0], { size: 24 })}</i></div>
      <ul class="dig-facts">${rows.length ? rows.map(([ic, t], i) => html`<li style="--i:${i}"><i>${icon(ic, { size: 20 })}</i><span>${t}</span></li>`) : html`<li class="wait"><span class="spinner"></span><span>Reading the page again</span></li>`}</ul>`); }
}
// Live, down the right side, as quiet as Confirmed on the left: the last five steps Hunt reported, newest last and brightest; the link under them opens every step
function feed() { const el = $('#hx-feed'); if (!el) return; if (!S.running) for (const l of S.log) l.text = l.text.replace(/^Trying: /, 'Tried: '); /* once the search is over, what it tried is in the past, whenever the line arrived */ const rows = S.log.slice(-5), side = el.parentElement; side.hidden = !rows.length; if (!rows.length) return;
  const sig = rows.map(l => l.at + l.text).join(); if (el.dataset.sig === sig) return; el.dataset.sig = sig;
  el.innerHTML = rows.map(l => html`<li class="${l.cls}">${l.text}</li>`.s).join(''); $('#hx-steps').textContent = S.log.length > 5 ? `All ${S.log.length} steps` : ''; }
function tick(ev) {
  let t = '';
  if (ev.type === 'source' && !recOf(ev.source) && ev.source) { const k = `t:${String(ev.source).toLowerCase()}`, t = S.tools.get(k) || { t0: Date.now(), src: ev.source }, s0 = S; S.tools.set(k, t); t.done = ev.status !== 'running'; if (!t.done) { t.t0 = t.el ? t.t0 : Date.now(); setTimeout(() => S === s0 && scan(), SLOW + 50); } }
  if (ev.type === 'source' && ev.status === 'running') mode(recOf(ev.source) ? 'records' : rowOf(ev.source)?.group === 'people' ? 'links' : (MODES.find(([re]) => re.test(ev.source || '')) || [, 'scan'])[1]);
  if (ev.type === 'source' && recOf(ev.source)) { const k = String(ev.source).toLowerCase(), r = S.recs.get(k) || { t0: Date.now(), n: null, seed: ev.seed }, s0 = S; S.recs.set(k, r);
    if (ev.status === 'running') { if (r.n != null) r.again = true; if (r.gone) { r.gone = false; r.t0 = Date.now(); r.n = null; } setTimeout(() => S === s0 && scenes(), SLOW + 50); } else { r.n = Math.max(ev.found || 0, r.n || 0); r.again = false; } scenes(); }
  if (ev.type === 'source' && ev.status !== 'running' && ev.found > 0 && RECORDS.some(([re]) => re.test(ev.source || ''))) note(RECORDS.find(([re]) => re.test(ev.source))[1], `${many(ev.found, 'record')} under this name`);
  if (ev.type === 'source' && ev.status === 'running') { S.asked++; t = `${SRC[ev.source] || (/^court/.test(ev.source) ? 'Looking in court records' : `Checking ${String(ev.source).replace(/_/g, ' ')}`)} for ${ev.seed}`; }
  else if (ev.type === 'source') S.answered++;
  else if (ev.type === 'log') { const m = LOG.find(([re]) => re.test(ev.message)); if (m) t = ev.message.match(m[0]) && m[1].replace('$1', ev.message.match(m[0])[1] || ''); }
  if (t) { decode($('#scan-now'), t); logLine(t); }
  count();
}
// A notable find during the hunt (a records source that came back with something). It says only what the source is
// and how many it returned under the name, never that a record is theirs.
const RECORDS = [[/court/i, 'Court records'], [/voter/i, 'Voter roll'], [/propert|parcel/i, 'Property records'], [/licen/i, 'Licence records'], [/ucc/i, 'Business filings'], [/mugshot|booking/i, 'Booking records'], [/sex.?off/i, 'Offender registry']];
function note(title, sub) { logLine(`${title}: ${sub}`); } // the record itself joins the wall from the results, as a picture of its page
// What Hunt just did, one line at the foot of the screen (the last thing it really reported), each said once
const TRYING = { facts: 'the facts in the file', variants: 'name forms as usernames', web_words: 'words from their pages', hometown: 'their hometown', family: 'family accounts', faces: 'matching faces', sweep: 'a wider sweep of sites', records: 'public records' };
const cap = t => t.charAt(0).toUpperCase() + t.slice(1);
function logLine(text, cls = '') {
  if (/face (models not downloaded|comparison skipped)/i.test(text || '')) text = 'Face comparison isn’t set up on this computer'; else if (/\w\(\)|Traceback|Errno|\.py\b|skipped\b|Exception|[A-Z][a-z]+Error\b|^[a-z ]+: /.test(text || '')) return; // written for a developer, not for her
  text = String(text || '').replace(/^Re-planned after \d+ changes?: 0 moves run\.?$/i, 'Hunt re-planned. Nothing new to try.').replace(/^Re-planned after \d+ changes?: (\d+) moves? run\.?$/i, (_, n) => `Hunt re-planned: ${many(+n, 'new thing')} to try.`).replace(/^Getting 1 profile photos$/, 'Getting 1 profile photo');
  if (!text || S.log.at(-1)?.text === text) return; S.log.push({ text, cls, mode: S.change?.busy && !searching() ? 'dig' : S.modeWant || 'scan', at: Date.now() }); if (S.log.length > 400) S.log.shift(); feed();
}
function paintFinds() { for (const c of S.finds.splice(0)) logLine(`Found ${c.handle ? `@${c.handle}` : c.name} on ${c.platformName}`, 'hit'); }
// Steering: a clue she types, or one Hunt noticed on a likely account, goes on the case and a search starts from it
const steerWith = (el, seeds, from) => busy(el, async () => { const slug = S.slug; const job = (await A.addSeeds(slug, seeds, from))?.job || (await A.search(slug, {})).job; el.closest('dialog')?.close(); // POST /seeds starts steer's re-plan itself; null means a search is running and re-plans at its end turn(`Searching with ${seeds.join(', ')}`);
  const at = `#/case/${encodeURIComponent(slug)}/check${job ? `/${encodeURIComponent(job)}` : ''}`; if (location.hash === at) window.dispatchEvent(new HashChangeEvent('hashchange')); else location.hash = at; }, 'Starting…');
const skipped = () => { try { return new Set(JSON.parse(localStorage.getItem(`hunt.skip.${S.slug}`) || '[]')); } catch { return new Set(); } };
const skip = k => { try { localStorage.setItem(`hunt.skip.${S.slug}`, JSON.stringify([...skipped().add(k)])); } catch { /* private mode: asked again next visit */ } };
function steer(slug) { // what Hunt noticed (a handle in a bio, an email on a page): each likely one is a question for her
  A.suggestions(slug).then(list => { if (S.slug !== slug) return; S.sugg = list.filter(x => !/very unlikely/i.test(x.why || '')).slice(0, 4); pending(); }).catch(() => {});
}
// A suggestion as a pill: a link loses its protocol and query string; the icon is the site it is, or the site it was seen on
const isLink = v => /^https?:/i.test(v) || (/^[\w-]+(\.[\w-]+)+(\/\S*)?$/.test(v) && !v.includes('@'));
const bare = v => isLink(v) ? String(v).replace(/^https?:\/\/(www\.)?/i, '').replace(/[?#].*$/, '').replace(/\/$/, '') : v;
const hostOf = u => { try { return new URL(/^https?:/i.test(u) ? u : `https://${u}`).hostname.split('.').slice(-2, -1)[0] || ''; } catch { return ''; } };
const sugIcon = x => { const link = isLink(x.value), site = hostOf(link ? x.value : x.source_url || '');
  return site && hasBrand(site) ? brand(site, { size: 16 }) : icon(link ? 'globe' : { email: 'mail', phone: 'phone', username: 'at-sign' }[x.kind] || 'plus', { size: 16, opacity: .6 }); };
const brief = s => { const t = String(s || '').replace(/\s*\((?:almost certain|very likely|likely|probable|possible|unlikely|very unlikely|certain)\)/gi, '').replace(/https?:\/\/(?:www\.)?([^\s?#)]+)[^\s)]*/gi, '$1').replace(/\s+/g, ' ').trim(); return t.length > 110 ? `${t.slice(0, 107)}…` : t; };
// A lead from their posts changed (circle's job event {type: 'lead', id, status, found}): redraw the brief, open lines kept open
function paintNext() {
  const el = $('#check-next'); if (!el || !S.next) return;
  const open = new Set([...el.querySelectorAll('details[open][data-lead]')].map(d => d.dataset.lead));
  el.innerHTML = nextCard(S.next).s || '';
  el.querySelectorAll('details[data-lead]').forEach(d => { if (open.has(d.dataset.lead)) d.open = true; });
}
function leadMoved(ev) { const l = (S.next?.brief?.leads || []).find(x => String(x.id) === String(ev.id)); if (!l) return; Object.assign(l, { status: ev.status, found: ev.found }); paintNext(); }
function nextNote(slug) { A.next(slug).then(n => { if (S.slug !== slug || !$('#check-next')) return; S.next = n; paintNext();
  if ((n.brief?.next || [])[0]?.action === 'paste' || (n.moves || []).some(m => /people-search/i.test(m.text || ''))) { S.psWanted = true; peopleCheck(slug); } }).catch(() => {}); }
// After the first pass (stage done + first_pass, about a minute in) the page reads as found while the job goes on with
// relatives, records and the detective: searching() is the "Searching" wording, S.running is still listening.
const searching = () => S.running && !S.digging;
// People-search sites: shown when the detective asks for them (its next move "paste", or the job's people_search event)
// or once a page was read; a pasted page that gives new leads starts a search, which this screen then follows.
function peopleCheck(slug) {
  A.peopleSearch(slug).then(d => {
    if (S.slug !== slug || !(S.psWanted || (d.read || []).length)) return;
    peopleCard($('#check-people'), slug, d, job => { // follow the search it started (the same address again still re-draws)
      const at = `#/case/${encodeURIComponent(slug)}/check/${encodeURIComponent(job)}`;
      if (location.hash === at) window.dispatchEvent(new HashChangeEvent('hashchange')); else location.hash = at;
    });
  }).catch(() => {});
}
const DIG = [[/circle|kin|famil|relative|people/i, 'relatives'], [/court|record|voter|propert|parcel|ucc|licen|sex.?off|mugshot|booking/i, 'records'],
  [/detective|move|next/i, 'the detective']];
function dig(ev) {
  if (!S.digging) return;
  const what = ev && (ev.type === 'move' ? 'the detective' : ev.type === 'account' ? `a new account${ev.site ? ` on ${ev.site}` : ''}`
    : (DIG.find(([re]) => re.test(`${ev.source || ''} ${ev.message || ''}`)) || [, ev.source && (SRC[ev.source] || String(ev.source).replace(/_/g, ' '))])[1]);
  if (what && !(S.dug ||= []).includes(what)) S.dug = [...S.dug, what].slice(-3);
}
const clock = ms => { const s = Math.round(ms / 1000); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
function count() {
  const el = $('#scan-count'); if (!el) return;
  el.textContent = searching() ? clock(Date.now() - S.t0) : ''; // just the clock: the count of lookups ran into the title
}
// A site still silent 90 s into the search (LinkedIn often never answers): "Didn't answer", and the page reads as finished.
const LATE = 90000, waiting = x => !x.status || x.status === 'not_checked';
const late = () => searching() && Date.now() - S.t0 > LATE ? [...grouped(S.data.platforms).main, ...grouped(S.data.platforms).other].filter(waiting) : [];
// The hunt, the size of the screen. Each account found so far starts as loose dots and its profile picture comes
// half together out of them (the same dots as the background) while Hunt weighs it. A fit (strong or possible, by
// Hunt's own score) fills in and the real picture takes over; a weak one stalls there, comes apart and is gone. With
// no score yet it waits half drawn. A records source that came back with something joins the same way. Along the
// foot, every site and where it stands: still being checked, found something, or nothing. A click opens the account.
const WALL = 8, SHOTS = 4, DOCS = 0, WEAK = 8; // DOCS 0: name-only records stay in the list below, never fill the live wall; // tiles on the wall; pictures of pages asked for in one search (each is a page load on the engine); record sources shown; weak ones dissolving at once
// A record find starts as a drawn page and becomes a picture of the real page when one comes back: the one the search
// kept, or taken now, logged out (POST …/account/shot). One at a time, a few a search; LinkedIn is never opened. If
// none comes the drawn page stays.
function pageShot(el, h, url) {
  if (S.shotN >= SHOTS || /linkedin\.com/i.test(url)) return;
  S.shotN++; const slug = S.slug;
  S.shots = S.shots.then(() => A.pageShot(slug, url)).then(r => { if (!el.isConnected || !r?.shot) return;
    el.querySelector('.dp-pic').insertAdjacentHTML('beforeend', html`<img class="dp-real" src="${r.shot}" alt="">`.s); h.show(r.shot); }).catch(() => {});
}
// The wall is up while the search runs, and again while Hunt follows an account she chose
const walled = () => searching() || !!S.change?.busy;
// Hunt's own call on an account: 'chosen' is hers; 'fit' it could be them: the real photo fills in
// and the screen asks her about it; 'weak' it thinks not, or she ruled it out: it fades away completely; '' not sure
// yet, still digging: it waits half formed in dots, no real photo.
const call = c => c.confirmed === true ? 'chosen' : c.confirmed === false ? 'weak' : c.score == null ? '' : { good: 'fit', grey: 'weak' }[likeness(c.score).tone] || '';
// The one way on from here: every account she chose, their photos and videos fetched
const wrapUp = n => `Wrap up: get media from ${many(n, 'chosen account')}`;
const tag = c => c.handle ? `@${c.handle}` : c.name || c.platformName || ''; // no handle and no name: the site's name, never a blank tile
function scan() {
  const box = $('#check-scan'); if (!box || !S.data) return; const live = walled(), ch = S.change?.busy ? S.change : null;
  box.classList.toggle('steered', !!ch); box.classList.toggle('idle', !live && !S.digging);
  if (ch) mode(ch.kind === 'people' || /^ask/.test(ch.kind || '') ? 'links' : ch.kind === 'no' || ch.kind === 'unsure' ? 'scan' : 'dig', true); else if (!live && !S.digging) mode('', true); else if (!box.dataset.mode || box.dataset.mode === 'dig') mode('scan', true); $('.hs-hud', box).hidden = !S.running; // the whole job, not only its first pass: she can stop a search after the first results
  const wall = $('#hf-wall');
  // Every site still being checked: its own logo, half formed out of the dots. It gives way to the faces when the site
  // finds some, and runs away when the site comes back with nothing. A search tool that takes a moment gets a tile the same way.
  const sites = [...grouped(S.data.platforms).main, ...grouped(S.data.platforms).other].filter(x => x.key !== 'other').map(x => [`p:${x.key}`, x.name || x.key, brandUrl(x.name || x.key), searching() && waiting(x) && !(x.candidates || []).length, (x.candidates || []).length]);
  const tools = [...S.tools].filter(([k]) => !sites.some(s => s[1].toLowerCase() === k.slice(2))).map(([k, t]) => [k, toolOf(t.src)[1], toolOf(t.src)[0], searching() && !t.done && Date.now() - t.t0 >= SLOW, 0]);
  for (const [k, name, logo, on, found] of [...sites, ...tools]) { let t = S.tiles.get(k);
    if (!t && on && wall.querySelectorAll('.dp.site').length < 5) { wall.insertAdjacentHTML('beforeend', html`<span class="dp site" title="Checking ${name}"><span class="dp-pic"><canvas aria-hidden="true"></canvas></span><span class="dp-cap"><b>${name}</b></span></span>`.s);
      const el = wall.lastElementChild; t = { el, pic: pic(el.querySelector('canvas'), { src: '', logo, glyph: '', tone: 'grey', gone: () => el.remove() }) }; S.tiles.set(k, t); }
    if (t && !t.left && !on) { t.left = true; if (found) t.el.remove(); else t.pic.settle('weak'); if (k.startsWith('t:')) S.tiles.delete(k); } }
  // One tile per account. Her pick and what came from it first, then hers, then the ones that could be them.
  const cands = ranked(S.data.platforms), fresh = c => !!ch?.news.has(c.url), first = c => (ch?.url === c.url ? 8 : 0) + (fresh(c) ? 4 : 0) + ({ chosen: 2, fit: 1 }[call(c)] || 0);
  for (const c of [...cands].sort((x, y) => first(y) - first(x))) {
    const v = call(c) || (live ? '' : 'fit'), site = c.platformName.split('.')[0]; let t = S.tiles.get(c.url); // the search is over: what it never scored still shows
    if (!t) { if (c.confirmed === false || (v === 'weak' && !live) || (wall.querySelectorAll('button.dp').length >= WALL && first(c) < 2)) continue; // ruled out before it was ever shown; a full wall still takes hers and what her pick found
      wall.insertAdjacentHTML('beforeend', html`<button type="button" class="dp ${c.photo ? '' : 'mark'}" data-act="check-open" data-url="${c.url}" title="${tag(c)} on ${c.platformName}">
        <span class="dp-pic"><canvas aria-hidden="true"></canvas>${c.photo ? html`<img class="dp-real" src="${c.photo}" alt="">` : ''}</span><span class="dp-cap">${brand(site, { size: 18 })}<b>${tag(c)}</b></span><span class="dp-why"></span></button>`.s);
      const el = wall.lastElementChild; t = { el, v: null, pic: pic(el.querySelector('canvas'), { src: c.photo || '', logo: brandUrl(site), glyph: (c.name || c.handle || '?').slice(0, 1), gone: () => el.remove() }) }; S.tiles.set(c.url, t); }
    if (t.v !== v) { const was = t.v; t.v = v; t.el.classList.toggle('chosen', v === 'chosen');
      t.el.querySelector('.dp-why').textContent = v === 'chosen' ? 'Chosen' : clueList(c, ties(c, S.anchors, S.data.subject)).find(k => k.tone === 'strong' || k.tone === 'medium')?.label || ''; // the one clue that says most
      if (v === 'fit' || v === 'chosen') { t.pic.settle('fit'); if (v === 'fit') pose(c); }
      else if (v === 'weak') { if (was === 'fit' || was === 'chosen') { t.el.classList.add('out'); t.pic.leave(); } else t.pic.settle('weak'); } } // a drawn one fades; a half-formed one comes apart
    t.el.classList.toggle('lead', ch?.url === c.url);
    if (fresh(c) && !t.el.classList.contains('from-pick')) { t.el.classList.add('from-pick'); t.el.insertAdjacentHTML('beforeend', '<small>New</small>'); }
  }
  // Record finds under the name (never said to be theirs): one tile per source, its records stacked. A drawn page
  // until the picture of the real one arrives.
  const recs = new Map(); for (const r of S.data.same_name_records || []) recs.set(r.site, [...(recs.get(r.site) || []), r]);
  for (const [site, list] of recs) {
    const key = `r:${site}`; let t = S.tiles.get(key);
    if (!t) { if (S.docN >= DOCS || wall.children.length >= WALL) continue; S.docN++;
      wall.insertAdjacentHTML('beforeend', html`<a class="dp doc" href="${list[0].url}" target="_blank" rel="noopener noreferrer" title="Open ${site}"><span class="dp-pic"><canvas aria-hidden="true"></canvas></span><span class="dp-cap"><b>${site}</b><em class="dp-n"></em></span><small>Under this name</small></a>`.s);
      const el = wall.lastElementChild; t = { el, n: 0, pic: pic(el.querySelector('canvas'), { src: '', glyph: 'doc', tone: 'grey', whole: true }) }; t.pic.settle('fit'); S.tiles.set(key, t); pageShot(el, t.pic, list[0].url); }
    if (t.n !== list.length) { under(t, list.length, ''); t.el.querySelector('.dp-n').textContent = list.length > 1 ? list.length : ''; }
  }
  const fits = cands.filter(c => c.confirmed !== false && call(c) !== 'weak');
  const idle = !live && !S.digging, m = box.dataset.mode, title = idle ? (fits.length ? many(fits.length, 'possible account') : S.stopped ? 'Search stopped' : 'Nothing found yet') /* she stopped it: not the same as Hunt finishing with nothing */ : m === 'dig' && ch ? `Reading ${tag(ch.c) || ch.who}` : SCENE[m] || `Hunting for ${S.data.subject || 'them'}`, h = $('#hs-title'); // each angle has its own title; the line under it is the step
  if (h.dataset.t !== title) { h.dataset.t = title; h.textContent = title; }
  const now = ch && !searching() ? ch.step || (ch.c?.handle ? `Searching from ${tag(ch.c)}` : 'Searching from what you confirmed') : idle ? (fits.length ? 'Open one to see why, then choose the ones that are theirs' : 'Add a clue and search again') : ''; if (now && $('#scan-now').textContent !== now) $('#scan-now').textContent = now;
  const picked = cands.filter(c => c.confirmed === true).length; $('#hs-wrap').hidden = !picked; $('#hs-wrap').textContent = wrapUp(picked); box.classList.toggle('has-wrap', !!picked);
  const none = !S.running && !cands.length; $('#hs-clue').hidden = $('#hs-again').hidden = !none; // nothing found: the next step is a button, not small print
  $('#hs-down').hidden = S.running && !cands.length && !(S.data.same_name_records || []).length; $('#hs-down-t').textContent = none ? 'What Hunt checked' : 'Everything found';
  known(); pending(); scenes();
  const on = live || !!S.digging, liveEl = $('.hx-now'); if (liveEl) { liveEl.classList.toggle('on', on); $('#hx-now-t').textContent = on ? 'Live' : 'Last steps'; } // it only says Live, and only pulses, while Hunt is working
}
// Confirmed, down the side: every account, person, name, answer and ID she said yes to, and every plain fact Hunt has
// read off the accounts she chose
// click one to get more info on it or hover and click an x to remove it as a clue'). A click opens that one; the x
// takes it back with the call that owns it. A fact she removes is told to the server (clueOff) and leaves at once.
function known() {
  const ul = $('#hx-known'); if (!ul || !S.data) return; const ch = S.change, off = S.offed ||= new Set(), chosen = ranked(S.data.platforms).filter(c => c.confirmed === true);
  const un = (act, o) => raw(`data-act="${act}" ${Object.entries(o).map(([k, v]) => `data-${k}="${esc(v)}"`).join(' ')}`);
  const fact = (ic, t, from, acct) => { const clue = { url: acct || t.url || '', type: t.type || t.kind || 'observation', quote: t.quote || t.line || t.text }, k = JSON.stringify(clue); return off.has(k) ? null : { ic, text: t.text, sub: from, clue, more: { title: t.text, sub: `Read from ${from}`, quote: t.quote && t.quote !== t.text ? t.quote : '', url: t.url } }; };
  const rows = S.rows = [...chosen.map(c => ({ ic: `b:${c.platformName.split('.')[0]}`, text: tag(c), sub: tag(c) === c.platformName ? '' : c.platformName, undo: un('check-decide', { d: 'unsure', url: c.url }), acct: c.url })),
    ...(S.data.asks || []).filter(a => a.answer === 'yes' || a.answer === true).map(a => ({ ic: a.kind === 'alias' ? 'user' : 'users', text: a.name, sub: a.kind === 'alias' ? 'Other name' : askKind(a), undo: un('check-ask', { id: a.id, a: 'undo' }),
      more: { title: a.name, sub: a.kind === 'alias' ? 'An other name you confirmed' : `You confirmed: ${askKind(a)}`, lines: (a.reasons || []).filter(r => r.text).map(r => ({ text: r.line || r.text, url: r.url })) } })),
    ...(S.qa || []).filter(x => x.status === 'answered').map(x => ({ ic: 'check', text: (x.added || []).join(', ') || x.answer, sub: 'Your answer', undo: un('check-q-undo', { id: x.id }), more: { title: x.text || 'Your answer', sub: `You answered: ${x.answer}`, lines: (x.added || []).map(t => ({ text: `Added ${t}` })) } })),
    ...chosen.flatMap(c => obsOf(c).map(t => fact('eye', t, who(c), c.url))),
    ...(ch?.learned || []).filter(x => x.text).map(x => fact((TIE[x.kind] || ['eye'])[0], x, ch.who, ch.c?.url)),
    ...(S.pid?.decision === 'keep' ? [{ ic: 'file-text', text: [S.pid.type, S.pid.identifier].filter(Boolean).join(' '), sub: 'Possible ID', undo: un('check-id', { d: 'not it' }), id: true }] : [])].filter(Boolean);
  const sig = JSON.stringify(rows); if (ul.dataset.sig === sig) return; ul.dataset.sig = sig;
  ul.innerHTML = rows.map((r, i) => { const k = `${r.text}|${r.sub}`, fresh = S.knownInit && !S.known.has(k); S.known.add(k);
    return html`<li class="${fresh ? 'new' : ''}"><button type="button" class="hx-row" data-act="check-known" data-i="${i}"><i>${r.ic.startsWith('b:') ? brand(r.ic.slice(2), { size: 18 }) : icon(r.ic, { size: 18 })}</i><span><b>${r.text}</b><small>${r.sub}</small></span></button>
      <button type="button" class="hx-x" ${r.undo || un('check-fact-off', { i })} aria-label="Remove ${r.text}" title="Remove">${icon('x', { size: 16 })}</button></li>`.s; }).join('');
  if (!rows.length) ul.innerHTML = '<li class="none">Nothing confirmed yet</li>'; ul.parentElement.hidden = false; S.knownInit ||= Date.now() - S.t0 > 2500; // always in its place on the left, so she knows where her answers land
}
// One confirmed clue up close: what it is, where it was read (its own words when there are any), a link to the source, and Remove
function openKnown(r, i) {
  if (r.acct) { const c = ranked(S.data.platforms).find(c => c.url === r.acct); return c && open(c); } if (r.id) return openId();
  const m = r.more, body = modal('', '', 'wide pop k-fact');
  body.innerHTML = html`<h1 class="ask-title">${m.title}</h1><p class="ask-sub">${m.sub}</p>${m.quote ? html`<blockquote class="pk-quote">${m.quote}</blockquote>` : ''}
    ${(m.lines || []).length ? html`<ul class="obs">${m.lines.map(l => html`<li>${l.url ? html`<a href="${l.url}" target="_blank" rel="noopener noreferrer">${l.text} ${icon('external-link', { size: 14 })}</a>` : l.text}</li>`)}</ul>` : ''}
    <div class="cand-actions">${m.url && !/linkedin\./i.test(m.url) ? html`<a class="btn primary big" href="${m.url}" target="_blank" rel="noopener noreferrer">Open the source ${icon('external-link', { size: 16 })}</a>` : ''}
      <button class="btn big" type="button" ${r.undo || raw(`data-act="check-fact-off" data-i="${i}"`)}>Remove this clue</button><button class="btn ghost" type="button" data-act="check-later">Close</button></div>`.s;
}
// Everything still waiting on her, in the order it is asked: people and names, accounts that could be them, Hunt's own
// question, the possible ID, then what Hunt noticed. Each is one pop-up over the hunt. After a search they are asked
// by themselves; on a later visit one button starts them.
function pending(run) {
  if (!S.data) return; const sk = skipped();
  const keys = [...(S.data.asks || []).filter(a => a.answer == null).map(askKey), ...ranked(S.data.platforms).filter(c => c.confirmed == null && call(c) === 'fit').map(c => c.url),
    S.q && `q:${S.q.id}`, S.pid?.identifier && S.pid.decision !== 'keep' && `id:${S.pid.identifier}`, ...S.sugg.map(x => `sug:${x.value}`)].filter(k => k && !sk.has(k));
  if (run ?? (S.auto && !S.running)) { for (const k of keys) if (!S.posed.has(k)) { S.posed.add(k); S.queue.push(k); } nextQ(); }
  const b = $('#hs-ask'); if (b) { b.hidden = !keys.length || S.asking; /* a question waits for her answer: one she closed is back behind this button at once, during a search too */ b.textContent = `Answer ${many(keys.length, 'question')}`; }
}
// A fit, once its photo has filled in: the whole screen asks her about that one possible account. One question at a
// time (the rest queue). While Hunt follows her pick, only what that pick found is asked: the rest she has seen in the list.
function pose(c) {
  const ch = S.change?.busy ? S.change : null;
  if (c.confirmed != null || S.posed.has(c.url) || !(searching() || ch?.news.has(c.url))) return;
  S.posed.add(c.url); const s = S; setTimeout(() => { if (S !== s || !$('#check')) return; S.queue.push(c.url); nextQ(); }, 3600); // the photo fills in first
}
function nextQ() {
  if (S.asking || !$('#check')) return;
  if (Date.now() < (S.hold || 0)) { clearTimeout(S.holdT); const s = S; S.holdT = setTimeout(() => S === s && nextQ(), S.hold - Date.now()); return; } // after a yes the wall shows where it led before the next question
  const k = S.queue.shift(); if (k == null) return;
  const [kind, id] = (/^(ask|q|id|sug):(.*)$/s.exec(k) || []).slice(1), c = kind ? null : ranked(S.data.platforms).find(x => x.url === k), a = kind === 'ask' && (S.data.asks || []).find(x => askKey(x) === k), x = kind === 'sug' && S.sugg.find(x => x.value === id);
  const d = kind === 'ask' ? a && a.answer == null && openAsk(a) : kind === 'q' ? S.q && openQ() : kind === 'id' ? S.pid?.identifier && openId() : kind === 'sug' ? x && openSug(x) : c && c.confirmed == null && open(c, true);
  if (!d) return nextQ(); // answered meanwhile
  if (S.queue.length) d.querySelector('.sheet-body')?.insertAdjacentHTML('afterbegin', html`<span class="q-more">${many(S.queue.length, 'more question')} after this</span>`.s); // the rest wait their turn behind this one: nothing replaces it
  S.asking = true; pending(false); const s = S;
  d.addEventListener('close', () => { if (S !== s) return; S.asking = false; if (d.dataset.quit) { S.queue = []; pending(false); return; } // × or Escape ends the run: the rest wait behind Answer N questions. An answer or Not sure moves on.
    S.hold = Date.now() + (S.change?.busy || (S.change && Date.now() - S.change.t0 < 3000) ? 4500 : 700); pending(false); nextQ(); }); // her answer just started or queued something: its line and the scene get their moment before the next question covers them
}

// Choosing an account changes the search, and says how: the server re-ranks at once (`moved`) and reads the account again
// for what leads on, then searches from that (a job when the server gives one; else the list is re-read for 3 minutes).
// The line names what really changed: new possible accounts found from it, and accounts that moved.
const who = c => `${c.platformName} ${c.handle ? `@${c.handle}` : c.name || ''}`.trim();
// She named people on the People tab: that job ends with Hunt's re-plan. If it is still going, the card follows it here.
function peopleReplan(slug) {
  let job = ''; try { job = sessionStorage.getItem(`hunt.replan.${slug}`) || ''; } catch { /* private mode */ } if (!job) return;
  const wait = () => { if (S.slug !== slug || !$('#check')) return; if (!S.data) return setTimeout(wait, 400); if (S.change?.busy) return;
    followChoice({ platformName: 'people they know', url: 'people' }, { job }, new Set(ranked(S.data.platforms).map(c => c.url)), 'people'); }; wait();
}
function followChoice(chosen, r, before, kind) {
  clearInterval(S.change?.poll); clearInterval(S.change?.tick);
  if ($('#check-scan')) $('#check-scan').dataset.fx = kind === 'no' || kind === 'askno' || kind === 'unsure' ? 'out' : 'in';
  if (kind !== 'people') turn(kind === 'no' || kind === 'askno' ? `Ruled out ${who(chosen)}` : kind === 'ask' ? `Confirmed ${who(chosen)}` : kind === 'unsure' ? `Undid ${who(chosen)}` : `Searching from ${tag(chosen)}`);
  const ch = S.change = { kind, who: who(chosen), c: chosen, url: chosen.url, started: r.started || [], news: new Set(r.found || []), moved: r.moved || [], t0: Date.now(), busy: !!(r.job || r.following), before, poll: 0, tick: 0 };
  const done = () => { if (kind === 'people') try { sessionStorage.removeItem(`hunt.replan.${S.slug}`); } catch { /* private mode */ } if (S.change !== ch) return; ch.busy = false; clearInterval(ch.poll); clearInterval(ch.tick); paintChange(); draw(false); };
  const reread = () => A.results(S.slug).then(d => { if (S.change !== ch || !$('#check')) return; S.data = d; for (const c of ranked(d.platforms)) if (!before.has(c.url)) { S.fresh.add(c.url); if (!r.job && !searching()) ch.news.add(c.url); } draw(true); paintChange(); }).catch(() => {}); // with no follow job to name them and no search running, what turns up now came from her pick
  ch.tick = setInterval(() => { if (!$('#check')) { clearInterval(ch.tick); clearInterval(ch.poll); return; } paintChange(); }, 1000);
  const queued = !!r.job && r.job === S.job && S.running, // S.running, not searching(): the first pass ends in a second, the job runs on for a minute or more
    name = chosen.platformName || '';
  const wait = queued ? (kind === 'no' || kind === 'askno' ? 'Ruled out. Hunt re-plans as soon as this search ends.' : kind === 'ask' ? ((r.started || []).length ? `Confirmed. Hunt reads ${name}’s accounts as soon as this search ends.` : '') : !kind ? `Chosen. Hunt follows ${tag(chosen)} as soon as this search ends.` : '')
    : kind === 'ask' && !r.job && !(r.started || []).length ? `Confirmed ${name}. No account of theirs to read yet.` : '';
  if (wait) { logLine(wait, 'hit'); if (queued) { $('#hx-wait')?.remove(); $('#hx-feed')?.insertAdjacentHTML('beforebegin', html`<p id="hx-wait" role="status">${wait}</p>`.s); } } // stays above Live until the search ends (draw() takes it down)
  if (queued) done();
  else if (r.job) follow(r.job, ev => { // search's follow job: its steps, then {type: follow, new, moved} with what the second pass changed
    if (ev.type === 'log' && (kind || /^(Reading|After your choice|Searching)/.test(ev.message || '')) && ev.message) { ch.step = ev.message.replace(/\.$/, ''); logLine(ch.step); paintChange(); }
    if (kind && ev.type === 'stage' && (ev.text || ev.stage)) { ch.step = ev.text || ev.stage; logLine(ch.step); paintChange(); } // steer's re-plan says each step in its own words
    if (ev.type === 'learned') { ch.learned = ev.learned || ch.learned; ch.digging = ev.digging || ch.digging; if (ev.last?.gave && ch.lastRound !== ev.last.round) { ch.lastRound = ev.last.round; logLine(`${cap(TRYING[ev.last.strategy] || 'The last pass')}: ${ev.last.gave}`, ev.last.paid ? 'hit' : ''); } /* what the round before gave, in steer's own words */ if (TRYING[ev.strategy] && ch.strategy !== ev.strategy) { ch.strategy = ev.strategy; logLine(`Now trying: ${TRYING[ev.strategy]}`); } paintChange(); } // steer names the approach each round is using: one line per change of approach
    if (ev.type === 'follow') { ch.learned = ev.learned || []; ch.digging = ev.digging || []; ch.started = ev.started || []; ch.same = ev.same_posts || []; ch.moved = [...ch.moved.filter(m => !(ev.moved || []).some(x => x.url === m.url)), ...(ev.moved || [])]; for (const u of ev.new || []) { S.fresh.add(u); ch.news.add(u); } }
    if (ev.type === 'account' && ev.url) ch.news.add(ev.url); // the follow job's own finds: new from her pick
    if (ev.type === 'account' || ev.type === 'follow' || ev.type === 'done') reread();
    if (ev.type === 'done' || ev.type === 'error') setTimeout(done, 1200);
  }, done);
  else if (r.following) { let n = 0; ch.poll = setInterval(() => { reread(); if (++n >= 30) setTimeout(done, 1500); }, 6000); }
  else done();
  paintChange();
  if (ch.busy && !kind) { draw(false); window.scrollTo({ top: 0, behavior: 'smooth' }); } // back up to the wall: her pick in the middle, what it finds rising from it
}
function paintChange() { // no card of its own: the wall shows her pick and what it found, the line under the title says the step, and what Hunt learned joins Confirmed
  const ch = S.change; if (!ch) return;
  if (ch.busy) scan(); else known();
}

// Records that share only the name (no birth date, age, town or relative): never with the accounts, one folded line
// under the results, nearest town first, each a site, how far its town is from theirs, and a link to open it.
const km = n => n == null ? 'town not known' : n < 1 ? 'same town' : `${Math.round(n).toLocaleString('en-US')} km from their town`;
const sameName = (recs, unfolded) => (recs || []).length ? html`<details class="site same-name" data-k="same-name" ${unfolded.has('same-name') ? 'open' : ''}>
    <summary>${icon('file-text', { size: 20, color: 'var(--ink-3)' })}<b>Records under the same name</b><span>${recs.length}</span>${icon('chevron-down', { size: 18 })}</summary>
    <p class="muted">Only the name matches: nothing else ties these to them. Open one to check.</p>
    <ul class="same-name-list">${recs.map(r => html`<li><b>${r.site}</b><span>${km(r.km)}</span><a href="${r.url}" target="_blank" rel="noopener noreferrer">Open ${icon('external-link', { size: 14 })}</a></li>`)}</ul></details>` : '';

// Other people with this name: accounts the server set aside as namesakes (each platform's `namesakes`, with its own
// one-sentence reason), in their own group under the possible accounts, never mixed in. `hidden` is the full count.
const otherPeople = (sites, unfolded) => { const rows = sites.flatMap(s => s.namesakes.map(n => ({ ...n, site: n.site || s.name }))), all = sites.reduce((t, s) => t + (s.hidden || 0), 0);
  return rows.length ? html`<details class="site same-name" data-k="namesakes" ${unfolded.has('namesakes') ? 'open' : ''}>
    <summary>${icon('users', { size: 20, color: 'var(--ink-3)' })}<b>Other people with this name</b><span>${Math.max(all, rows.length)}</span>${icon('chevron-down', { size: 18 })}</summary>
    <p class="muted">Left out of the possible accounts: nothing else ties them to the subject. Open one to check.</p>
    <ul class="same-name-list namesakes">${rows.slice(0, 50).map(n => html`<li><span><b>${n.name || 'No name shown'}</b> on ${n.site}<small>${n.why || ''}</small></span><a href="${n.url}" target="_blank" rel="noopener noreferrer">Open ${icon('external-link', { size: 14 })}</a></li>`)}</ul>
    ${rows.length > 50 || all > rows.length ? html`<p class="muted">${Math.max(all, rows.length) - Math.min(rows.length, 50)} more are not listed here.</p>` : ''}</details>` : ''; };

function draw(animate) {
  if (!S.data || !$('#check')) return;
  const p = progress(S.data.platforms, searching()), { anchors, set, top, sites, out } = shortlist(S.data.platforms, S.data.subject), list = $('#check-list');
  const ask = set.filter(c => c.confirmed == null);
  S.anchors = anchors;
  const asks = (S.data.asks || []).filter(a => a.answer == null), asksBox = $('#check-asks'), saidNo = (S.data.asks || []).filter(a => a.answer === 'no' || a.answer === false), sig = JSON.stringify([asks.map(a => a.id), saidNo.map(a => a.id), S.tie]); // saidNo: the ones she said no to, kept so a wrong no can be taken back
  const saidYes = (S.data.asks || []).filter(a => a.answer === 'yes' || a.answer === true), askDone = a => html`<article class="cand ask-cand ${saidYes.includes(a) ? 'yes' : 'no'}"><div class="cand-main">${askFace(a)}<div class="cand-body"><div class="cand-head"><b>${a.name}</b><span class="muted">${askKind(a)}</span></div></div></div><div class="cand-actions"><button class="btn small" type="button" data-act="check-ask" data-id="${a.id}" data-a="undo">Undo</button></div></article>`;
  if (asksBox && asksBox.dataset.sig !== sig + saidYes.length) { asksBox.dataset.sig = sig + saidYes.length; asksBox.innerHTML = asks.length || saidYes.length ? html`${asks.map(askRow)}${saidYes.map(askDone)}`.s : '<div class="empty">No people or other names yet.</div>'; }
  $('#check-out').innerHTML = saidNo.length || out.length ? html`${saidNo.map(askDone)}${out.map(card)}`.s : '<div class="empty">Nothing ruled out.</div>'; // one place for every no, each with Undo
  for (const [t, n] of [['acct', anchors.length + ask.length + top.length], ['ppl', asks.length], ['out', saidNo.length + out.length]]) $(`#mt-${t}`).textContent = n || '';
  const dn = $('#hs-down-n'), total = anchors.length + ask.length + top.length + asks.length + saidYes.length + (S.data.same_name_records || []).length; // the badge on Everything found counts what is in it, and pops when it grows
  if (dn && dn.textContent !== String(total || '')) { const up = total > (+dn.textContent || 0); dn.textContent = total || ''; if (up) { dn.classList.remove('bump'); void dn.offsetWidth; dn.classList.add('bump'); } }
  for (const a of asks) if (searching() && S.posed && !S.posed.has(askKey(a))) { S.posed.add(askKey(a)); S.queue.push(askKey(a)); nextQ(); }
  const silent = late(), all = [...grouped(S.data.platforms).main, ...grouped(S.data.platforms).other], settled = searching() && silent.length && all.every(x => !waiting(x) || silent.includes(x));
  if (!S.running) $('#hx-wait')?.remove();
  scan(); document.body.toggleAttribute('data-live', walled());
  const unfolded = new Set($$('details[open]', list).map(d => d.dataset.k)), after = animate !== false ? flip(list) : () => {};
  const has = new Set(ranked(S.data.platforms).map(c => c.platform)), folds = sites.filter(s => s.more.length), empty = sites.filter(s => s.status === 'none' && !has.has(s.key)).map(s => s.name), priv = sites.filter(s => s.status === 'private' && !has.has(s.key)).map(s => s.name);
  const still = searching() && !settled ? sites.filter(s => (!s.status || s.status === 'not_checked') && !silent.some(x => x.key === s.key)).map(s => s.name) : [];
  // Every site ends in words, never a blank: still checking, searched with nothing found, not reached, switched off, and
  // how many other people with the same name were left out (the server's count; nothing ties them to the subject)
  const andList = a => a.length > 1 ? `${a.slice(0, -1).join(', ')} and ${a.at(-1)}` : a[0];
  const blocked = sites.filter(s => s.status === 'blocked' && !has.has(s.key)); // the site refused every read: not looked at, which is not the same as nothing there
  const missed = searching() ? [] : sites.filter(s => (!s.status || s.status === 'not_checked') && !has.has(s.key)), others = sites.filter(s => s.hidden > 0 && !s.namesakes.length); // with the accounts themselves to list, the group below says it
  const offs = sites.filter(s => s.status === 'off' && !has.has(s.key)).map(s => s.name);
  const notes = html`${still.length ? html`<p class="muted site-note">Still checking ${words(still)}.</p>` : ''}
    ${empty.length ? html`<p class="muted site-note">Searched, nothing found on ${words(empty)}.</p>` : ''}
    ${priv.length ? html`<p class="muted site-note priv">${andList(priv)}: no visible content is available, which may be due to privacy settings.</p>` : ''}
    ${blocked.length ? html`<p class="muted site-note" title="${blocked.map(s => `${s.name}: ${s.why_not || ''}`).join('\n')}">Blocked: ${andList(blocked.map(s => s.name))} refused the read. Try again later or open it yourself.</p>` : ''}
    ${missed.length ? html`<p class="muted site-note" title="${missed.map(s => `${s.name}: ${s.why_not || 'not searched'}`).join('\n')}">Not reached: ${andList(missed.map(s => s.name))}. Hunt can’t say what is there.</p>` : ''}
    ${others.length ? html`<p class="muted site-note">Left out: ${andList(others.map(s => `${s.hidden} other ${s.hidden === 1 ? 'person' : 'people'} with this name on ${s.name}`))}. Nothing else ties them to the subject.</p>` : ''}
    ${offs.length ? html`<p class="muted site-note">${words(offs)} ${offs.length > 1 ? 'are' : 'is'} switched off on this computer, so Hunt didn’t look there.</p>` : ''}`;
  const notesFold = html`<details class="site-notes" data-k="notes" ${unfolded.has('notes') ? 'open' : ''}><summary>Sites with nothing to show ${icon('chevron-down', { size: 16 })}</summary>${notes}</details>`;
  const fold = (k, label, cands) => html`<details class="site" data-k="${k}" ${unfolded.has(k) ? 'open' : ''}>
    <summary>${k === 'out' ? icon('x', { size: 20, color: 'var(--ink-3)' }) : brand(k === 'other' ? 'globe' : label, { size: 22 })}<b>${label}</b><span>${many(cands.length, 'account')}</span>${icon('chevron-down', { size: 18 })}</summary>
    ${cands.slice(0, S.all.has(k) ? cands.length : FIRST).map(card)}
    ${cands.length > FIRST && !S.all.has(k) ? html`<button class="btn ghost" type="button" data-act="check-all" data-k="${k}">Show all ${cands.length}</button>` : ''}</details>`;
  list.innerHTML = (set.length || top.length || folds.length ? html`
    ${anchors.length ? html`<div class="sec-head"><h2 class="h2">Chosen</h2><button class="btn primary go" type="button" data-act="check-collect">${wrapUp(anchors.length)}</button></div>${anchors.map(card)}` : ''}
    ${ask.length ? html`<div class="sec-head"><h2 class="h2">Possible accounts</h2>
        <button class="btn small" type="button" data-act="check-yes-all">${icon('check', { size: 16 })} Yes, that’s them</button></div>${ask.map(card)}` : ''}
    ${top.length ? html`<h2 class="h2">${set.length ? 'Other possible accounts' : 'Worth a look'}</h2>${top.map(card)}` : ''}
    ${folds.length ? html`<h2 class="h2">${set.length || top.length ? 'Everything else' : 'Nothing stands out. Here’s everything.'}</h2>
      <div class="card sites">${folds.map(s => fold(s.key, s.name, s.more))}</div>` : ''}
    ${notesFold}
    ${otherPeople(sites, unfolded)}${sameName(S.data.same_name_records, unfolded)}`
    : html`<div class="empty">${searching() ? 'Nothing yet.' : 'No accounts found. Add a clue and search again.'}</div>${notes}`).s;
  after(); for (const u of S.fresh) S.entered.add(u); // a find's entrance plays once
}
// A tie with something to see: the two pictures side by side, each with its site and date (a same-post or a face tie).
// Describe only: the sentence above says what matches; the pictures are the evidence for it.
const pair = (t, small) => (t.pics || []).length >= 2 ? html`<span class="tie-pics ${small ? 'small' : ''}">${t.pics.slice(0, 2).map(p => html`<figure>
    ${p.url && !small ? html`<a href="${p.url}" target="_blank" rel="noopener noreferrer"><img src="${p.src}" alt="${p.site || ''} ${when(p.date)}"></a>` : html`<img src="${p.src}" alt="">`}
    ${small ? '' : html`<figcaption>${[p.site, when(p.date)].filter(Boolean).join(' · ')}</figcaption>`}</figure>`)}</span>` : '';
const words = a => a.length > 1 ? `${a.slice(0, -1).join(', ')} or ${a.at(-1)}` : a[0];

// One row: the picture with its site, the name and handle, and ONE line (the most telling tie, else their bio). Her
// choice is the row's own state (a check, a soft green edge). The rest (bio, counts, the other ties) waits behind the
// row: it shows on hover or focus, and all of it is in the pop-up a click opens.
// Facebook, the investigator's way: a relative in the friends list, the birthday, the same photo or face, each in the server's own
// sentence (ties[].text, printed as written), then what is known about the friends list. "not read" is the usual case
// (Hunt holds no Facebook sign-in) and means unknown: it is never shown as empty or as "no relatives".
const FRIENDS = { private: 'Friends list: hidden from visitors.', 'not listed': 'Friends list: the profile shows none.', 'not read': 'Friends list: not read. Hunt has no Facebook sign-in, so who is in it is unknown.' };
// Clues as labels: each is 2 to 4
// words with an icon and a colour for strength. A click opens ONE short line under the row, and that line is itself the
// link to the exact source (the comment, the post, the friends list); a clue with something to see shows the two
// pictures. The server's own `label`, `line` and `word` win; this map is the fallback by kind: [icon, label, one word].
const TIE = { circle: ['users', 'Tied to people they know', 'People'], relative: ['users', 'Relative in friends', 'Relative'], comment: ['message-circle', 'Comments on their posts', 'Comments'],
  birthday: ['cake', 'Birthday matches', 'Birthday'], dob: ['cake', 'Birth date matches', 'Birthday'], birth_year: ['cake', 'Birth year matches', 'Birth year'],
  photo: ['image', 'Same profile photo', 'Photo'], post: ['image', 'Same photo posted', 'Photo'], vehicle: ['image', 'Same vehicle', 'Vehicle'], face: ['user', 'Same face', 'Face'],
  employer: ['briefcase', 'Same employer', 'Work'], city: ['map-pin', 'Same town', 'Town'], place: ['map-pin', 'Mentions their area', 'Town'], email: ['mail', 'Email matches', 'Email'],
  phone: ['phone', 'Phone matches', 'Phone'], link: ['link', 'Linked from another account', 'Link'], ai_link: ['text', 'Reads like the same person', 'Writing'], described: ['text', 'Mentions what you described', 'Mention'],
  name: ['user', 'Name matches', 'Name'], handle: ['at-sign', 'Same handle', 'Handle'] };
const WHERE = { video: ['video', 'In a video', 'Video'], post: ['image', 'In a post', 'Post'], comment: ['message-circle', 'In a comment', 'Comment'], friends: ['users', 'In their friends list', 'Friends'], profile: ['user', 'On their profile', 'Profile'] }; // where a relative or other name was seen (rank's `where` on each reason)
const LIST = { private: 'Friends list hidden', 'not listed': 'No friends list shown', 'not read': 'Friends list not read', listed: 'No one you named in friends' };
const CLUES = new Map(); // account url -> its labels, for the click that opens one
const clueList = (c, why) => {
  const out = why.filter(t => t.kind !== 'none' && t.kind !== 'yes' && t.kind !== 'observation' && t.text).slice(0, 5).map(t => { const [ic0, label0, word] = TIE[t.where] || TIE[t.kind] || ['check', t.short || t.text, 'Clue'], ic = t.icon || ic0, label = t.label || label0, no = t.for === false; // the server's list of clue types names the icon and label (A.results puts them on each tie); TIE is the fallback for a server without it
    if (t.off) return { ic: 'x', label: 'Marked not right', word: 'Off', tone: 'quiet', line: t.line || t.text, url: t.url || t.to || '' }; // she switched it off: quiet, never drawn as a clue against
    return { ic: no ? 'x' : ic, label: no ? t.short || t.text || t.label : t.label || label, word: t.word || word, tone: no ? 'against' : t.strong ? 'strong' : 'medium', line: t.line || t.text, url: t.url || t.to || '', pics: t.pics }; });
  if (/facebook/i.test(c.platform) && c.friends_list && !(c.friends_list === 'listed' && (c.ties || []).some(t => t.kind === 'circle' && t.for && t.strong)))
    out.push({ ic: c.friends_list === 'listed' ? 'users' : 'lock', label: LIST[c.friends_list] || 'Friends list unknown', word: 'Friends', tone: 'quiet', line: FRIENDS[c.friends_list] || 'Friends list: read. No one you named is in it.', url: '' });
  CLUES.set(c.url, out); return out; };
// The opened clue: one short line, linked to where it was read. Never a LinkedIn link: opening it shows her as a viewer.
const clueLine = k => html`${k.url && !/linkedin\./i.test(k.url) ? html`<a href="${k.url}" target="_blank" rel="noopener noreferrer">${k.line} ${icon('external-link', { size: 14 })}</a>` : html`<span>${k.line}</span>`}${pair(k)}`;
const clueRow = (c, list) => { const open = S.tie?.url === c.url ? S.tie.i : -1;
  return list.length ? html`<div class="clues" role="group" aria-label="Clues">${list.map((k, i) => html`<button type="button" class="clue ${k.tone}" data-act="check-tie" data-url="${c.url}" data-i="${i}" aria-expanded="${String(i === open)}"><i>${icon(k.ic, { size: 16 })}</i><span>${k.label}</span><small>${k.word}</small></button>`)}</div>
    <div class="clue-line" aria-live="polite" ${list[open] ? '' : 'hidden'}>${list[open] ? clueLine(list[open]) : ''}</div>` : ''; };
// People and names to confirm: a possible relative, partner or other name is a key clue, asked the
// way an account is ("Is this them?") because her yes steers the search. They come with the list as `asks`:
// rank's possible_relatives (and possible_aliases, same shape): {key, name, relation, said, reasons: [{text, url}], accounts, decision};
// api.js turns each into {id, kind, name, relation, said, photo, answer, reasons: [{text, url, label, where, pics}], raw}.
const PRON = { mother: 'her', sister: 'her', daughter: 'her', wife: 'her', grandmother: 'her', aunt: 'her', girlfriend: 'her', father: 'him', brother: 'him', son: 'him', husband: 'him', grandfather: 'him', uncle: 'him', boyfriend: 'him' };
const pron = a => PRON[String(a.relation || '').toLowerCase()] || 'them', askKey = a => `ask:${a.id}`, askKind = a => (a.said || (a.kind === 'alias' ? 'possible other name' : `possible ${a.relation || 'relative'}`)).replace(/\s*\(possible minor\)$/, '') + (a.minor ? ' (possible minor)' : ''); // rank's `said` may already end with it: said once // rank's own words ("possible mother"), never the bare relation
const askClue = a => { const k = (a.reasons || []).filter(r => r.text).slice(0, 4).map(r => { const [ic, label, word] = WHERE[r.where] || TIE[r.where] || ['users', 'Tied to them', 'Clue']; return { ic: r.icon || ic, label: r.label || (r.text && r.text.length <= 40 ? r.text : ({ video: 'In a video', post: 'In a post', comment: 'In a comment', photo: 'In a photo' })[(/^An? (video|post|comment|photo)\b/i.exec(r.text || '') || [])[1]?.toLowerCase()] || label), word, /* a full sentence is the opened line, not the chip too (it showed twice) */ tone: 'strong', line: r.line || r.text, url: postOf(r) || r.url || '', pics: r.pics }; }); CLUES.set(askKey(a), k); return k; };
const postOf = r => { const p = (r.posts || [])[0]; return typeof p === 'string' ? p : p?.url || ''; }; // a reason that names posts opens the first post, not the profile
const askPic = a => a.photo || [a.accounts?.[0]?.photo, a.accounts?.[0]?.avatar, a.accounts?.[0]?.pic, (a.pics || [])[0], a.avatar].find(Boolean) || ''; // the person's own picture when the ask carries one
const askBtns = (a, big) => html`<button class="btn primary ${big ? 'big' : ''}" type="button" data-act="check-ask" data-id="${a.id}" data-a="yes">${icon('check', { size: 18 })} ${a.kind === 'alias' ? 'Yes' : `That’s ${pron(a)}`}</button>
  <button class="btn ${big ? 'big' : ''}" type="button" data-act="check-ask" data-id="${a.id}" data-a="no">${a.kind === 'alias' ? 'No' : `Not ${pron(a)}`}</button>`;
const askFace = (a, big) => html`<div class="cand-photo ${big ? 'big' : ''}"><span>${(a.name || '?').replace(/^@/, '').slice(0, 1).toUpperCase() || '?'}</span>${askPic(a) ? html`<img src="${askPic(a)}" alt="">` : ''}<i>${icon(a.kind === 'alias' ? 'user' : 'users', { size: big ? 18 : 15 })}</i></div>`;
const askRow = a => html`<article class="cand ask-cand" data-key="${askKey(a)}"><div class="cand-main">${askFace(a)}<div class="cand-body"><div class="cand-head"><b>${a.name}</b><span class="muted">${askKind(a)}</span></div></div></div>
  ${clueRow({ url: askKey(a) }, askClue(a))}<div class="cand-actions">${askBtns(a)}</div></article>`;
function openAsk(a) {
  const alias = a.kind === 'alias', body = modal('', '', `wide pop ${alias ? 'k-aka' : 'k-rel'}`), me = S.data.subject || 'The subject'; // a relative: the two people and the tie between them; another name: the two names
  body.innerHTML = html`<h1 class="ask-title">${alias ? `Also known as ${a.name}?` : `Is ${a.name} a ${askKind(a).replace(/\s*\(possible minor\)$/, '')}?`}</h1><p class="ask-sub">${alias ? 'A possible other name Hunt found.' : /friend/i.test(askKind(a)) ? 'Someone around their posts.' : 'A possible relative Hunt found.'} Your answer steers the search.${a.minor || /possible minor/.test(a.said || '') ? ' May be under 18.' : ''}</p>
    ${alias ? html`<div class="pk-aka"><b>${me}</b><i>${icon('arrow-right', { size: 26 })}</i><b class="new">${a.name}</b></div>`
      : html`<div class="pk-link"><span class="pk-node"><span>${me.slice(0, 1).toUpperCase()}</span><b>${me}</b></span><span class="pk-line"><em>${askKind(a)}</em></span><span class="pk-node big">${askFace(a, true)}<b>${a.name}</b></span></div>`}
    ${clueRow({ url: askKey(a) }, askClue(a))}
    <div class="cand-actions">${askBtns(a, true)}<button class="btn ghost" type="button" data-act="check-later">Not sure</button></div>`.s;
  body.addEventListener('error', e => { if (e.target.tagName === 'IMG') e.target.remove(); }, true); // a picture that's gone: the initial under it shows
  S.tie = null; body.querySelector('.clue')?.click(); // the first clue opens by itself: its own words and the link to where it was read
  return body.closest('dialog');
}
// One question for her (the investigator, hunt/api2/askher.py): when look-alike accounts can't be told apart from the
// file, Hunt asks ONE plain thing. Yes / No for a nickname or a city, her own words for the rest, a photo for "photo".
// Her answer becomes something typed for the next pass; the card then says what was added. Skipped: never asked again.
async function askHer(said) {
  const slug = S.slug; if (said) turn(said);
  const r = await A.question(slug).catch(() => null); if (S.slug !== slug || !$('#check')) return; S.q = r?.question || null; S.qa = r?.answered || []; known(); pending();
}
// Why Hunt is asking, by the kind of question (a question with no context is confusing: the owner, 2026-12-05); `about` names the accounts it can't tell apart
const WHYQ = { nickname: 'Some possible accounts go by this name, and the file doesn’t say if it is theirs.', city: 'Possible accounts list different places, and the file doesn’t say which is theirs.', relative: 'Relatives are how Hunt tells look-alike accounts apart, and the file names none.', photo: 'A photo lets Hunt compare faces across the possible accounts.' };
function openQ() {
  const q = S.q, slug = S.slug, about = ranked(S.data.platforms).filter(c => (q.about || []).includes(c.url)).slice(0, 4), body = modal('', '', 'wide pop k-q'), yn = q.kind === 'nickname'; // a city question names its places in `options`: one button each, never a bare Yes
  body.innerHTML = html`<div class="pk-q"><i>${logo(44)}</i><h1 class="ask-title" id="askher-t">${q.text}</h1></div><p class="ask-sub">${WHYQ[q.kind] || 'Hunt found accounts it can’t tell apart from the file.'} Your answer steers the next pass.</p>
    ${about.length ? html`<div class="pk-about"><small>The accounts this is about</small>${about.map(c => html`<button type="button" class="pk-acct" data-act="check-open" data-url="${c.url}"><span class="cand-photo"><span>${(c.name || c.handle || '?').slice(0, 1).toUpperCase()}</span>${c.photo ? html`<img src="${c.photo}" alt="">` : ''}<i>${brand(c.platformName.split('.')[0], { size: 14 })}</i></span><b>${c.name || tag(c)}</b><em>${tag(c)} on ${c.platformName}</em></button>`)}</div>` : ''}
    <form class="askher-form" data-q="${q.id}">${q.kind === 'photo' ? html`<a class="btn primary big" href="#/case/${encodeURIComponent(slug)}/who">Add a photo</a>`
      : (q.options || []).length ? html`${q.options.map(o => html`<button class="btn primary big" type="submit" name="a" value="${o}">${o}</button>`)}<button class="btn big" type="submit" name="a" value="No">Neither</button>`
      : yn ? html`<button class="btn primary big" type="submit" name="a" value="Yes">Yes</button><button class="btn big" type="submit" name="a" value="No">No</button>`
      : html`<input name="say" autocomplete="off" aria-labelledby="askher-t" placeholder="Type what you know"><button class="btn primary big" type="submit">Answer</button>`}
      <button class="btn ghost" type="button" data-act="check-q-skip">Skip</button></form>`.s;
  body.querySelector('form').addEventListener('submit', e => { e.preventDefault(); const f = e.target, answer = e.submitter?.value || f.say?.value.trim(); if (!answer) return f.say?.focus();
    f.closest('dialog').close(); busy(e.submitter || f.querySelector('[type=submit]'), async () => { const r = await A.answerQuestion(slug, { id: q.id, answer }); S.q = null; askHer(r?.added?.length ? `Added ${r.added.join(', ')}` : 'Saved for the next pass'); }); });
  return body.closest('dialog');
}
// The possible ID (one public record the server holds for the case): shown once as a pop-up, then kept under Confirmed
// as "Possible ID". It states what the record says, never that it is theirs.
function openId() {
  const d = S.pid, body = modal('', '', 'wide pop k-id'), more = [d.status && `Status: ${d.status}`, d.expires && `expires ${possibleid.fullDate(d.expires)}`, d.issuer].filter(Boolean).join(' · ');
  body.innerHTML = html`<h1 class="ask-title">Possible ID</h1><p class="ask-sub">A public record Hunt found under this name.</p>
    <div class="pk-card"><small>${[d.state, d.type].filter(Boolean).join(' · ')}</small><b>${d.identifier}</b><span>${[d.name, d.city].filter(Boolean).join(' · ')}</span>
      <footer>${[d.issued && `Issued ${possibleid.fullDate(d.issued)}`, d.expires && `Expires ${possibleid.fullDate(d.expires)}`, d.status && `Status: ${d.status}`].filter(Boolean).map(t => html`<span>${t}</span>`)}</footer>${d.issuer ? html`<em>${d.issuer}</em>` : ''}</div>
    <div class="cand-actions">${d.decision === 'keep' ? '' : html`<button class="btn primary big" type="button" data-act="check-id" data-d="keep">${icon('check', { size: 18 })} Keep it</button>`}<button class="btn big" type="button" data-act="check-id" data-d="not it">${d.decision === 'keep' ? 'Remove this clue' : 'Not theirs'}</button>
      ${d.url ? html`<a class="btn big" href="${d.url}" target="_blank" rel="noopener noreferrer">Open the record ${icon('external-link', { size: 16 })}</a>` : ''}<button class="btn ghost" type="button" data-act="check-later">Later</button></div>`.s;
  return body.closest('dialog');
}
function openSug(x) {
  const page = /^https?:|\//i.test(x.value) || /\.(com|org|net|io|co|us|uk|ca|gov|edu|me|tv|app|info|biz|example)$/i.test(x.value); // a dotted handle (dorian.vell.mesa) is a handle, not a page
  const kind = /^(username|handle)$/.test(x.kind || '') || /^@/.test(x.value) || (isLink(x.value) && !page) ? 'username' : isLink(x.value) ? 'link' : x.kind || 'clue', body = modal('', '', 'wide pop k-sug'); // a handle with dots in it is still a handle
  body.innerHTML = html`<h1 class="ask-title">${{ email: 'Search with this email?', phone: 'Search with this number?', username: 'Search with this handle?', link: 'Search from this page?' }[kind] || 'Search with this too?'}</h1><p class="ask-sub">Hunt noticed it. ${brief(x.why)}</p>
    <div class="pk-token ${kind}"><i>${sugIcon(x)}</i><b>${bare(x.value)}</b></div>
    <div class="cand-actions"><button class="btn primary big" type="button" data-act="check-sug" data-v="${x.value}">${icon('check', { size: 18 })} Yes, search with it</button>
      <button class="btn big" type="button" data-act="check-sug-no" data-v="${x.value}">No</button><button class="btn ghost" type="button" data-act="check-later">Later</button></div>`.s;
  return body.closest('dialog');
}
const card = c => {
  const like = likeness(c.score), yes = c.confirmed === true, no = c.confirmed === false, why = ties(c, S.anchors, S.data.subject).filter(t => t.kind !== 'yes');
  const reason = why.find(t => t.for) || (c.bio || (c.facts || []).length ? null : why[0]), one = reason ? reason.short || reason.text : c.bio || (c.facts || [])[0] || ''; // nothing for it and no bio: the first thing Hunt read
  const rest = [!yes && !no && like.text, ...(c.facts || []).filter(f => f !== one), ...why.filter(t => t !== reason).slice(0, 2).map(t => t.short || t.text)].filter(Boolean).join(' · ');
  const labels = clueList(c, why), pics = labels.length ? null : (c.ties || []).find(t => t.for && (t.pics || []).length >= 2);
  const linkedin = /linkedin/i.test(c.platform); // opening it would show her as a viewer: the subject must never see that
  return html`<article class="cand ${yes ? 'yes' : ''} ${no ? 'no' : ''} ${S.fresh.has(c.url) && !S.entered.has(c.url) ? 'found' : ''}" data-key="${c.url}">
    <button class="cand-main" type="button" data-act="check-open" data-url="${c.url}" aria-label="See everything about this account">
    <div class="cand-photo"><span>${(c.name || c.handle || c.platformName || '?').slice(0, 1).toUpperCase()}</span>${c.photo ? html`<img src="${c.photo}" alt="" loading="lazy">` : ''}<i>${brand(c.platformName.split('.')[0], { size: 16 })}</i></div>
    <div class="cand-body">
      <div class="cand-head"><b>${c.name || tag(c)}</b><span class="muted">${c.handle && c.name ? `@${c.handle} on ` : ''}${c.name || c.handle ? c.platformName : ''}</span></div>
      ${one && !labels.length ? html`<p class="cand-one">${one}</p>` : ''}
      ${(reason && c.bio) || rest || pics ? html`<div class="cand-more"><div>${reason && c.bio ? html`<p>${c.bio}</p>` : ''}${rest ? html`<p>${rest}</p>` : ''}
        ${pics ? html`<div class="cand-pair" title="${pics.short || pics.text}">${pair(pics, true)}</div>` : ''}</div></div>` : ''}
    </div></button>${clueRow(c, labels)}
    <div class="cand-actions">
      ${yes ? html`<button class="pick on" type="button" data-act="check-decide" data-d="unsure" data-url="${c.url}" aria-pressed="true" aria-label="Chosen. Undo" title="Chosen. Undo">${icon('check', { size: 18 })}</button>`
        : no ? html`<button class="btn small" type="button" data-act="check-decide" data-d="unsure" data-url="${c.url}">Undo</button>`
        : html`<button class="pick" type="button" data-act="check-decide" data-d="them" data-url="${c.url}" aria-pressed="false">That’s them</button>
               <button class="icon-btn not" type="button" data-act="check-decide" data-d="not them" data-url="${c.url}" aria-label="Not them" title="Not them">${icon('x', { size: 18 })}</button>`}
      ${linkedin ? '' : html`<a class="icon-btn" href="${c.url}" target="_blank" rel="noopener noreferrer" aria-label="Open the profile" title="Open the profile">${icon('external-link', { size: 17 })}</a>`}
    </div></article>`;
};

// The same pop-up from another screen (the case's identity graph): her yes or no is saved the same way.
export function openAccount(slug, data, url) {
  S.slug = slug; S.data = data; S.anchors = shortlist(data.platforms, data.subject).anchors;
  const c = ranked(data.platforms).find(x => x.url === url); if (c) open(c);
}

// One account up close: the picture, their own words, the numbers, why Hunt thinks so, and a picture of the profile page.
function open(c, ask) {
  const like = likeness(c.score), yes = c.confirmed === true, no = c.confirmed === false, linkedin = /linkedin/i.test(c.platform);
  const body = modal('', '', 'wide pop k-acct'), obs = obsOf(c); // always the centred pop-up, whether Hunt asks or she opened it from Confirmed or the wall
  body.innerHTML = html`${ask ? html`<h1 class="ask-title">Is this them?</h1><p class="ask-sub">A possible account Hunt found. Your answer steers the search.</p>` : ''}<div class="acct-top"><div class="cand-photo big"><span>${(c.name || c.handle || '?').slice(0, 1).toUpperCase()}</span>${c.photo ? html`<img src="${c.photo}" alt="">` : ''}<i>${brand(c.platformName.split('.')[0], { size: 20 })}</i></div>
      <div><h2>${c.name || `@${c.handle}`}</h2><p class="muted">${c.handle && c.name ? `@${c.handle} on ` : ''}${c.platformName}</p>
        <span class="chip ${yes ? 'good' : like.tone}">${yes ? 'Chosen' : no ? 'Not them' : like.text}</span></div></div>
    ${c.bio ? html`<p class="acct-bio">${c.bio}</p>` : ''}
    ${(c.facts || []).length ? html`<div class="acct-facts">${c.facts.map(f => html`<span class="chip">${f}</span>`)}</div>` : ''}
    <div class="cand-actions">
      ${yes || no ? html`<button class="btn" type="button" data-act="check-decide" data-d="unsure" data-url="${c.url}">Undo</button>`
        : html`<button class="btn primary ${ask ? 'big' : ''}" type="button" data-act="check-decide" data-d="them" data-url="${c.url}">${icon('check', { size: 18 })} That’s them</button>
               <button class="btn ${ask ? 'big' : ''}" type="button" data-act="check-decide" data-d="not them" data-url="${c.url}">Not them</button>`}
      ${ask ? html`<button class="btn ghost" type="button" data-act="check-later">Not sure</button>` : ''}
      ${linkedin ? '' : html`<a class="btn ghost" href="${c.url}" target="_blank" rel="noopener noreferrer">Open the profile ${icon('external-link', { size: 15 })}</a>`}</div>
    <h3 class="h3">Why Hunt thinks so</h3>
    <ul class="ties">${ties(c, S.anchors, S.data.subject).map((t, i) => t.kind === 'observation' ? '' : html`<li class="${t.off ? 'off' : t.for === false ? 'against' : t.for ? 'for' : ''}">${icon(t.off ? 'clock' : t.for === false ? 'x' : t.for ? 'check' : 'clock', { size: 18 })}
      <span>${t.for === false && !t.off ? html`<b>Against:</b> ` : ''}${t.url && !linkedin ? html`<a href="${t.url}" target="_blank" rel="noopener noreferrer">${t.text}</a>` : t.text}${t.quote ? html`<q>${t.quote}</q>` : ''}${pair(t)}</span>${NOT_RIGHT && t.for != null && t.kind !== 'yes' && !FIXED.has(t.type || t.kind) ? html`<button type="button" class="tie-off" data-act="check-off" data-url="${c.url}" data-i="${i}" data-undo="${t.off ? '1' : ''}">${t.off ? 'Put it back' : 'Not right'}</button>` : ''}</li>`)}</ul>
    ${obs.length ? html`<h3 class="h3">What Hunt noticed</h3><ul class="obs">${obs.map(o => html`<li>${o.url && !linkedin ? html`<a href="${o.url}" target="_blank" rel="noopener noreferrer">${o.text} ${icon('external-link', { size: 14 })}</a>` : o.text}${o.ties_to ? html`<small>${o.ties_to}</small>` : ''}</li>`)}</ul>` : ''}
    <div id="acct-more"></div>`.s;
  body.addEventListener('error', e => { if (e.target.tagName === 'IMG') e.target.remove(); }, true);
  const more = $('#acct-more', body);
  load(more, 'Getting what Hunt read', () => A.account(S.slug, c.url), d => {
    more.innerHTML = html`${d.info.length ? html`<h3 class="h3">What the profile says</h3><dl class="acct-info">${d.info.map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl>` : ''}
      <h3 class="h3">The profile page</h3><div id="acct-shot" class="acct-shot"></div>
      <p class="muted acct-src">Found by ${d.sources.join(', ')}</p>`.s;
    const shot = $('#acct-shot', more), show = src => { shot.innerHTML = html`<a href="${src}" target="_blank" rel="noopener"><img src="${src}" alt="A picture of the profile page"></a>`.s; };
    if (d.shot) show(d.shot);
    else if (linkedin) shot.innerHTML = html`<p class="muted">Hunt doesn’t open LinkedIn pages.</p>`.s;
    else load(shot, 'Getting a picture of the profile', () => A.shot(S.slug, c.url), r => show(r.shot)).catch(() => {});
  });
  return body.closest('dialog');
}

function modal(title, body, wide) {
  const d = document.createElement('dialog'); d.className = `sheet ${wide || ''}`;
  d.innerHTML = html`<div class="sheet-head"><h2>${title}</h2><button class="icon-btn" type="button" aria-label="Close">${icon('x', { size: 20 })}</button></div><div class="sheet-body"></div>`.s;
  document.body.appendChild(d); d.querySelector('.icon-btn').addEventListener('click', () => { d.dataset.quit = '1'; d.close(); }); d.addEventListener('cancel', () => { d.dataset.quit = '1'; }); // × or Escape: she is leaving, not skipping to the next one d.addEventListener('close', () => { d.remove(); if (document.activeElement === document.body) $('#main')?.focus({ preventScroll: true }); }); // the row that opened it may have been redrawn: focus goes to the screen, not back to the logo
  d.showModal(); queueMicrotask(() => d.setAttribute('aria-label', d.querySelector('.ask-title')?.textContent.trim() || title || 'Details')); // a screen reader hears what the pop-up asks (its body is filled right after this returns)
  return d.querySelector('.sheet-body');
}

Object.assign(actions, {
  'check-decide': (el) => busy(el, async () => {
    const url = el.dataset.url, d = el.dataset.d, chosen = ranked(S.data.platforms).find(c => c.url === url), before = new Set(ranked(S.data.platforms).map(c => c.url));
    el.closest('dialog.pop')?.close(); if (d === 'them') el.closest('#check-more')?.close(); // closes on the click, not when the server answers
    const r = await A.decide(S.slug, url, d, (CLUES.get(url) || []).some(k => k.word === 'Face')); // face_shown: the investigator learns from it
    if (d === 'not them' && chosen && !r?.job) { turn(`Ruled out ${who(chosen)}`); clearInterval(S.change?.poll); clearInterval(S.change?.tick); S.change = { kind: 'no', who: who(chosen), url: chosen.url, news: new Set(), moved: r?.moved || [], before, busy: false, t0: Date.now() }; }
    for (const p of S.data.platforms) for (const c of p.candidates || []) if (c.url === url) c.confirmed = d === 'them' ? true : d === 'not them' ? false : null;
    draw(true);
    if (d === 'not them' && chosen && !r?.job) paintChange();
    if (d === 'them' && chosen) followChoice(chosen, r || {}, before);
    else if (r?.job && chosen) followChoice(chosen, r, before, d === 'not them' ? 'no' : 'unsure'); // Hunt re-plans after a no or an undo: the card follows that job
  }),
  'check-yes-all': el => busy(el, async () => { // every undecided account in the set, one call each: the server keeps each decision on its own
    for (const c of shortlist(S.data.platforms, S.data.subject).set) if (c.confirmed == null) { await A.decide(S.slug, c.url, 'them'); for (const p of S.data.platforms) for (const x of p.candidates || []) if (x.url === c.url) x.confirmed = true; }
    draw(true);
  }, 'Saving…'),
  'check-ask': el => busy(el, async () => { const a = (S.data.asks || []).find(x => String(x.id) === el.dataset.id), yes = el.dataset.a === 'undo' ? null : el.dataset.a === 'yes'; if (!a) return;
    el.closest('dialog.pop')?.close(); // on the click, as with an account
    const r = await A.answerAsk(S.slug, a, yes) || {}, before = new Set(ranked(S.data.platforms).map(c => c.url).filter(u => !(r.found || []).includes(u))); a.answer = yes == null ? null : yes ? 'yes' : 'no';
    el.closest('dialog.pop')?.close(); draw(); followChoice({ platformName: a.kind === 'alias' ? `the name ${a.name}` : a.name, url: askKey(a) }, r, before, yes == null ? 'unsure' : yes ? 'ask' : 'askno'); }),
  'check-q-skip': el => busy(el, async () => { await A.answerQuestion(S.slug, { id: el.closest('form').dataset.q, dismiss: true }); S.q = null; el.closest('dialog')?.close(); askHer(); }),
  'check-id': el => busy(el, async () => { const keep = el.dataset.d === 'keep'; S.pid = await A.decidePossibleId(S.slug, el.dataset.d) || {}; el.closest('dialog')?.close(); turn(keep ? 'Possible ID kept' : 'Possible ID removed'); known(); pending(false); }), // saved on the server; "not it" brings the next best record, if any
  'check-q-undo': el => busy(el, async () => { await A.undoQuestion(S.slug, el.dataset.id); turn('Answer removed'); S.data = await A.results(S.slug); draw(false); askHer(); }),
  'check-known': el => { const r = S.rows?.[+el.dataset.i]; if (r) openKnown(r, +el.dataset.i); },
  'check-fact-off': el => busy(el, async () => { const r = S.rows?.[+el.dataset.i]; if (!r?.clue) return; await A.clueOff(S.slug, r.clue); S.offed.add(JSON.stringify(r.clue)); el.closest('dialog')?.close(); turn('Clue removed'); known(); }),
  'check-off': async el => { try { const c = ranked(S.data.platforms).find(c => c.url === el.dataset.url), t = c && ties(c, S.anchors, S.data.subject)[+el.dataset.i], undo = el.dataset.undo === '1'; if (!t) return; // one clue she says is wrong: Hunt stops counting it; the same button brings it back
    await A.clueOff(S.slug, { url: c.url, type: t.type || t.kind, quote: t.quote || t.line || t.text }, undo); // the account's url, not the clue's own link: that would flag another account el.dataset.undo = undo ? '' : '1'; el.textContent = undo ? 'Not right' : 'Put it back'; el.closest('li').classList.toggle('off', !undo);
    A.results(S.slug).then(d => { S.data = d; draw(false); }).catch(() => {}); } catch (e) { toast(e.message || String(e)); } },
  'check-sug-no': el => busy(el, async () => { const v = el.dataset.v; skip(`sug:${v}`); await A.suggestNo(S.slug, v); S.sugg = S.sugg.filter(x => x.value !== v); el.closest('dialog')?.close(); pending(false); }),
  'check-sug': el => { const x = S.sugg.find(x => x.value === el.dataset.v); if (!x) return; skip(`sug:${x.value}`); steerWith(el, [x.value], x.source_url ? { [x.value]: x.source_url } : null); },
  'check-answer': () => { S.posed = new Set(); S.queue = []; pending(true); },
  'check-tie': el => { const on = el.getAttribute('aria-expanded') === 'true', line = el.parentElement.nextElementSibling; // one open at a time, in place
    $$('.clue[aria-expanded="true"]').forEach(b => b.setAttribute('aria-expanded', 'false')); $$('.clue-line').forEach(l => { l.hidden = true; });
    S.tie = on ? null : { url: el.dataset.url, i: +el.dataset.i }; const k = CLUES.get(el.dataset.url)?.[+el.dataset.i]; if (on || !k) return;
    el.setAttribute('aria-expanded', 'true'); line.innerHTML = clueLine(k).s; line.hidden = false; },
  'check-clue': () => { const body = modal('', '', 'wide pop');
    body.innerHTML = html`<h1 class="ask-title">Add a clue</h1><p class="ask-sub">Hunt searches again with it.</p>
      <form class="askher-form"><input name="clue" placeholder="A username, email, phone, city or link" autocomplete="off" aria-label="Add a clue to search with"><button class="btn primary big" type="submit">Search</button></form>`.s;
    const f = body.querySelector('form'); f.addEventListener('submit', e => { e.preventDefault(); const v = f.clue.value.trim(); if (!v) return f.clue.focus(); steerWith(f.querySelector('button'), [v]); }); f.clue.focus(); },
  'check-later': el => el.closest('dialog')?.close(), // skipped: it stays in the list below
  'check-open': el => { const c = ranked(S.data.platforms).find(c => c.url === el.dataset.url); if (c) open(c); },
  'check-node': el => { const a = (S.data.asks || []).find(x => String(x.id) === el.dataset.id); if (a && a.answer == null) openAsk(a); },
  'check-steps': () => { const body = modal('Every step Hunt reported'), t = SRC_TOTALS; body.innerHTML = html`${t ? html`<p class="muted src-total">Hunt can look in ${Number(t.total).toLocaleString('en-US')} places: ${Object.entries(t.counts || {}).map(([k, n]) => `${Number(n).toLocaleString('en-US')} ${k}`).join(', ')}.</p>` : ''}<ol class="trail">${S.log.map(l => html`<li><time>${ANGLE[l.mode] || 'Hunt'} · ${new Date(l.at).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', second: '2-digit' })}</time>${l.text}</li>`)}</ol>`.s; },
  'check-again': el => busy(el, async () => { const slug = S.slug, { job } = await A.search(slug, {}); const at = `#/case/${encodeURIComponent(slug)}/check${job ? `/${encodeURIComponent(job)}` : ''}`; if (location.hash === at) window.dispatchEvent(new HashChangeEvent('hashchange')); else location.hash = at; }, 'Starting…'),
  'check-down': () => { const d = $('#check-more'); if (!d) return; d.showModal(); d.querySelector('.sheet-head .icon-btn')?.blur(); }, // opened by a click: no focus ring left sitting on Close
  'check-tab': el => { const d = $('#check-more'); d.dataset.tab = el.dataset.t; $$('[role=tab]', d).forEach(b => b.setAttribute('aria-selected', String(b === el))); d.querySelector('.sheet-body').scrollTop = 0; },
  'check-stop': async el => { if (!S.job || el.disabled) return; el.disabled = true; el.textContent = 'Stopping…'; // stays that way until the job itself reports it has stopped, not just until the request returns
    try { await A.stop(S.job); } catch (e) { el.disabled = false; el.textContent = 'Stop'; toast(e.message); } },
  'check-all': el => { S.all.add(el.dataset.k); draw(false); },
  'check-collect': el => busy(el, async () => { const { job } = await A.collect(S.slug); location.hash = `#/case/${encodeURIComponent(S.slug)}/reel${job ? `/${encodeURIComponent(job)}` : ''}`; }, 'Starting…'),
  'check-trail': () => { const body = modal('How we found them'); load(body, 'Getting the steps', () => A.trail(S.slug), t => { body.innerHTML = (t?.length ? html`<ol class="trail">${t.map(x => html`<li><time>${when(x.ts)}</time>${x.text}</li>`)}</ol>` : html`<p class="muted">Hunt hasn’t written down the steps for this case yet. They show up here during a search.</p>`).s; }); },
  'check-details': el => {
    const box = $('#check-details'), open = box.hidden; box.hidden = !open; el.setAttribute('aria-expanded', String(open)); if (!open) return;
    load(box, 'Getting the details', async () => ({ live: await A.live(S.slug).catch(() => null) }), ({ live }) => {
      const rows = (live?.sources || []).map(s => `${s.source || s.label}: ${s.count ?? s.status ?? ''}`).concat(S.details);
      box.innerHTML = html`<div class="card details"><h3>What Hunt checked</h3>${rows.length ? html`<ul>${rows.map(r => html`<li>${r}</li>`)}</ul>` : html`<p class="muted">Nothing to show yet.</p>`}</div>`.s;
    });
  },
});
