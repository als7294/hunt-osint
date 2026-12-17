// The case: Reel · Posts · People · What we know · Report, under one header and a slim live bar while posts are saved and footage
// reviewed. Switching tabs redraws only the tab, so the header and the live bar stay put.
import { $, $$, actions, busy, clipTag, countTo, debounce, decode, fail, html, load, mount, raw, toast, watchClips } from '../core.js';
import { page, setStep } from '../shell.js';
import { brand, icon } from '../icons/index.js';
import { nextCard } from '../parts/next.js';
import { drawGraph } from '../parts/graph.js';
import * as helpq from '../parts/helpqueue.js';
import * as possibleid from '../parts/possibleid.js';
import * as fetchstage from '../parts/fetchstage.js';
import * as captured from '../parts/captured.js';
import * as storylines from '../parts/storylines.js';
import { openAccount } from './check.js';
import { A, MOCK, follow } from '../api.js';
import { REEL_FILTERS, byDay, clock, daysAfter, freshLive, inFilter, liveLine, many, ranked, reduceLive, reelCounts, when } from '../state.js';

const TABS = [['reel', 'Moments'], ['posts', 'Posts'], ['mentions', 'Mentions'], ['people', 'People'], ['known', 'What we know'], ['report', 'Report']];
let S = { slug: '', info: null, reel: [], q: '', live: null, job: '', pixelate: false, posts: null, filt: { platform: '', after: false, others: false } };
const enc = encodeURIComponent;

export async function render({ slug, tab, job, stale }) {
  if (!TABS.some(t => t[0] === tab) && tab !== 'who') tab = 'reel'; // who: the case's own facts, reached from the Who step
  const same = $('#case')?.dataset.slug === slug;
  if (!same) {
    S = { slug, info: null, reel: [], q: '', live: null, job: '', pixelate: false, posts: null, filt: { platform: '', after: false, others: false } };
    mount(page(html`<section class="case" id="case" data-slug="${slug}">
      ${fetchstage.markup()}
      <div id="case-id"></div>
      <div id="case-help"></div>
      <div class="tabs-row"><nav class="tabs" role="tablist" id="case-tabs"></nav></div>
      <div id="case-body"></div>
      <details class="fold" id="case-notes"><summary>${icon('file-text', { size: 20 })}<b>What Hunt did</b>${icon('chevron-down', { size: 18 })}</summary><div id="case-next"></div></details>
      <div class="recheck" id="case-recheck"></div></section>`, { back: '#/', slug, step: stepOf(tab) }));
    $('#case-name')?.after($('#case-tabs')); // the view switcher sits beside the name, not on a row of its own
    possibleid.mount($('#case-id'), slug, { more: true }); // the case itself also lists other records and the lookups that need her
    A.caseInfo(slug).then(head).catch(() => head({ details: { label: slug } }));
    A.settings().then(s => { S.pixelate = s.pixelate_children === true; /* off unless she turned it on */ }).catch(() => {});
    A.watch(slug).then(drawRecheck).catch(() => {}); // a server without /watch: no control
    A.next(slug).then(n => { if ($('#case-next')) $('#case-next').innerHTML = nextCard(n).s || ''; }).catch(() => {});
    A.watchSeen(slug).catch(() => {}); // she opened the case: its news on the first screen is seen
    helpq.mount($('#case-help')); // sites waiting on her (a CAPTCHA or check): Help Hunt
    new ResizeObserver(() => fitMedia($('#reel-view')?.querySelector('video.thumb, .thumb img:not(.bg)'))).observe($('#case-help')); // the strip coming or going: the moment refits, Keep / Skip stay on screen
  }
  if (job && S.job !== job) watch(job);
  setStep(stepOf(tab)); $('#case-tabs').hidden = true; // no view switcher: it made no sense next to the name // Report is its own step in the guide, not a tab
  $('#case-tabs').innerHTML = TABS.filter(t => t[0] !== 'report').map(([k, label]) => html`<a role="tab" class="tab ${k === tab ? 'on' : ''}" aria-selected="${String(k === tab)}" href="#/case/${enc(slug)}/${k}${S.job && !S.live?.done ? `/${enc(S.job)}` : ''}">${label}</a>`.s).join('');
  if (stale()) return;
  ({ reel, posts, mentions, people, known, report, who })[tab]($('#case-body'));
}

function head(info) {
  // a MediaPuller case lives in MediaPuller: its stills and download, never Moments or a review
  if (info.type === 'media' && !/\/report(\/|$)/.test(location.hash)) return location.replace(`#/tool/media/${enc(info.slug)}`);
  S.info = info; const d = info.details || {};
  $('#case-name') && ($('#case-name').textContent = d.label || info.label || 'Case');
  document.title = `${d.label || info.label || 'Case'} · Hunt`; // the name arrives after the screen is drawn
  const facts = [d.injury_date && `Injured ${when(d.injury_date)}`, d.limits, d.reference && `Claim ${d.reference}`].filter(Boolean);
  $('#case-name') && ($('#case-name').title = facts.join(' · ')); // the claim's facts: on the name, for when she wants them (and in What we know)
}

// Monitoring: the investigator goes back into some cases once a month or once every three months (POST /watch {on, every_days})
const RECHECK = [[30, 'Monthly'], [90, 'Every 3 months'], [0, 'Off']];
function drawRecheck(w) {
  const box = $('#case-recheck'); if (!box) return; const on = w?.on ? w.every_days : 0;
  box.innerHTML = html`<span>Look for new posts</span><div class="segmented small" role="group" aria-label="Check this case again" title="${w?.on && w.next ? `Next check ${when(w.next)}` : 'Hunt can look at this case again on a schedule'}">${RECHECK.map(([d, label]) => html`<button type="button" class="${d === on ? 'on' : ''}" aria-pressed="${String(d === on)}" data-act="case-recheck" data-d="${d}">${label}</button>`)}</div>`.s;
}

// A stop she can act on, in plain words: a missing model or setup step is the computer's, not hers to fix
const plainStop = e => /model|hunt setup|not downloaded|isn.t downloaded/i.test(e) ? 'This computer can’t review pictures yet. The posts saved so far are kept; the owner can finish the setup.'
  : e.replace(/^\w+Error: /, '');

function watch(job) {
  S.job = job; S.live = freshLive();
  const bar = $('#case-live'); bar.hidden = false;
  // Real counts only, no overall percentage: the bar is the step in hand (posts saved, then footage reviewed)
  const stage = fetchstage.start(bar, { slug: S.slug, thumbOf: p => normPost(p).thumb, fileUrl: saved });
  bar.classList.remove('done', 'stopped', 'leaving');
  const leave = () => setTimeout(() => { if (!bar.isConnected || !S.live?.done) return; bar.classList.add('leaving'); setTimeout(() => { bar.hidden = true; bar.classList.remove('leaving'); }, 500); }, 3500);
  const paint = () => {
    const L = S.live, ok = L.done && !L.error, reviewing = !!L.scanTotal;
    decode($('#case-live-text'), L.error ? `Stopped: ${plainStop(L.error)}` : ok ? 'All saved and reviewed' : reviewing ? 'Reviewing the footage' : L.total || L.saved ? 'Saving their posts' : liveLine(L));
    countTo($('#st-saved'), L.saved || 0, 400); countTo($('#st-seen'), L.scanned || 0, 400);
    $('#st-bar').style.width = `${Math.round((ok ? 1 : reviewing ? L.scanned / L.scanTotal : L.total ? L.saved / L.total : 0) * 100)}%`;
    bar.classList.toggle('done', ok); bar.classList.toggle('stopped', !!L.error);
    // one quiet line instead of three counters and the collector's log
    const posts = S.status?.saved || L.saved || L.total || 0;
    $('#st-sub').textContent = L.error || ok ? '' : reviewing ? `${Math.round(100 * L.scanned / L.scanTotal)}% of ${many(posts, 'post')}` : L.total ? `${L.saved || 0} of ${many(L.total, 'post')}` : '';
    const wait = !L.done && !S.reel.length; // nothing to search or list yet: the bar above says it all
    for (const el of [$('.reel-bar'), $('#desk')]) if (el) el.hidden = wait;
    if (!S.reel.length && !S.q && $('.tab.on')?.textContent === 'Moments') drawReel();
  };
  paint();
  const fresh = debounce(() => { // moments arrive while the scan runs: redraw the Reel quietly, no loading line
    if ($('.tab.on')?.textContent !== 'Moments' || S.q) return;
    A.reel(S.slug).then(items => { if (S.slug && !S.q) { S.reel = items || []; drawReel(); } }).catch(() => {});
  }, 2500);
  follow(job, ev => {
    // a source event's `checked` is posts found, not saved: count it as the total until saved/total arrive
    if (ev.type === 'source' && ev.saved == null) { S.live.total = Math.max(S.live.total, ev.checked || ev.found || 0); ev = { ...ev, checked: 0 }; }
    stage.event(ev); reduceLive(S.live, ev); paint();
    if (ev.type === 'hit') fresh();
    if (ev.type === 'error' && $('.tab.on')?.textContent === 'Moments' && !S.q) drawReel();
    if (ev.type === 'done') { leave(); if ($('.tab.on')?.textContent === 'Moments') reel($('#case-body')); }
  }, () => { S.live.done = true; stage.stop(false); paint(); leave(); });
}

// --- Reel: moments to look at, most relevant first -------------------------------------------------------------
// GET /reel can take many seconds while the GPU is busy, so nothing waits on it: the live bar and a true status line
// (posts saved, a job running, reviewed or not) show first, and the moments fill in when it answers.
function reel(el) {
  el.innerHTML = html`<div class="reel-bar"><div class="filterbar" id="reel-filters" role="group" aria-label="Show"></div>
    <label class="searchbox small">${icon('search', { size: 18, opacity: .55 })}<input id="reel-q" type="search" placeholder="Search the footage" value="${S.q}" autocomplete="off" aria-label="Search the footage: ladder, lifting, boat"></label></div><div class="desk" id="desk"><div class="desk-list" id="reel-list"></div><aside class="viewer" id="reel-view" aria-live="polite"></aside></div>`.s;
  el.insertAdjacentHTML('beforeend', html`<div class="review-bar" id="review-bar" hidden></div>`.s);
  S.ready = false; S.err = null; drawReel(); status();
  if (!S.accts) A.keepAccounts(S.slug).then(r => { S.accts = r; bar(); }).catch(() => {});
  const run = () => { S.ready = false; S.err = null; drawReel(); const q = S.q;
    A.reel(S.slug, q).then(items => { if (q !== S.q) return; S.reel = items || []; S.ready = true; drawReel(); })
      .catch(e => { if (q !== S.q) return; S.err = e; S.ready = true; drawReel(); }); };
  $('#reel-q').addEventListener('input', debounce(e => { S.q = e.target.value.trim(); run(); }, 350));
  run(); filling(S.slug, run);
}
// Instagram's full post list can fill in the background after a search (collect.fill_later): while an account is
// filling, ask once a minute; when one finishes, the reel reloads with the posts it added.
async function filling(slug, reload, was = -1) {
  if (MOCK) return;
  const r = await A.collectState(slug).catch(() => null), now = (r?.accounts || []).filter(a => a.filling).length;
  if (slug !== S.slug) return;
  if (was > now) { toast('More Instagram posts came in.'); reload(); }
  if (now) setTimeout(() => filling(slug, reload, now), 60000);
}
const FOOTAGE_JOBS = new Set(['collect', 'scan', 'recheck']); // hunt/app.py and api2 _new_job kinds
async function status() { // what's true about the case's footage, from fast calls: posts saved, a job running, accounts confirmed
  const [posts, live, info] = await Promise.all([A.posts(S.slug).catch(() => null), A.live(S.slug).catch(() => null), A.caseInfo(S.slug).catch(() => null)]);
  S.status = { saved: posts ? (posts.posts || []).length : null, confirmed: info?.steps ? info.steps.identity === 'done' : (live?.confirmed ?? 1) > 0 }; // identity: an account marked theirs
  // only a job that saves or reviews posts: a search still following a lead is not "saving their posts"
  const job = live?.job; if (job?.id && job.state !== 'done' && !S.job && (!job.kind || FOOTAGE_JOBS.has(job.kind))) watch(job.id);
  drawReel();
}
function emptyLine() {
  const st = S.status || {}, saved = st.saved ? many(st.saved, 'post') + ' saved' : '';
  const pct = S.live?.scanTotal ? Math.round(100 * S.live.scanned / S.live.scanTotal) : null;
  if (S.live && !S.live.done) return html`<div class="empty"><span class="spinner"></span> ${pct != null ? `${saved || 'Posts saved'}. Hunt is going through the videos: ${pct}%` : `Hunt is saving their posts${S.live.total ? `: ${S.live.saved.toLocaleString('en-US')} of ${S.live.total.toLocaleString('en-US')}` : ''}.`} Moments to look at show up here as it goes.</div>`;
  if (S.live?.error) return html`<div class="empty">Hunt stopped before it had any moments to show. The reason is in the bar above.</div>`;
  if (!S.ready) return html`<div class="empty"><span class="spinner"></span> ${saved ? `${saved}. ` : ''}Checking the footage…</div>`;
  if (S.err) return html`<div class="oops"><p>Hunt couldn’t get the moments. <span>${S.err.message}</span></p><button class="btn" type="button" data-act="case-reel-again">Try again</button></div>`;
  if (S.q) return html`<div class="empty">${S.reel.indexed === 0 ? 'Searching the footage works once Hunt has gone through the saved videos and photos.' : `Nothing in the footage matches “${S.q}”.`}</div>`;
  if (S.status && !st.confirmed) return html`<div class="empty">No account is chosen yet. Choose the possible accounts to look at, and Hunt saves the posts on them.<p><a class="btn primary" href="#/case/${enc(S.slug)}/check">Possible accounts</a></p></div>`;
  if (S.reel.indexed === 0 && st.saved) return html`<div class="empty">${saved}, not reviewed yet.<p><button class="btn primary big" type="button" data-act="case-review">Review the footage</button></p></div>`;
  if (S.status && !st.saved) return html`<div class="empty">No posts saved yet.<p><button class="btn primary big" type="button" data-act="case-collect">Fetch their posts</button></p></div>`;
  return html`<div class="empty">${saved ? `${saved}. ` : ''}Hunt went through the footage and has no moments to show for what it looks for. Try a search above.</div>`;
}
// A long account is a scroll of days: filter chips with counts, then each day under a quiet dated heading with
// "Keep all on this day", its moments in the server's order. Everything is described as shown, never concluded.
function drawReel() {
  const list = $('#reel-list'); if (!list) return; list.setAttribute('aria-label', 'Moments. Arrow keys move, K keeps, S skips, O opens the post.');
  queueMicrotask(() => watchClips(list)); // once the rows are in: their clips play while on screen
  $('#desk')?.classList.toggle('empty', !S.reel.length);
  if (!S.reel.length) { list.innerHTML = emptyLine().s; if ($('#reel-filters')) $('#reel-filters').innerHTML = ''; if ($('#reel-view')) $('#reel-view').innerHTML = ''; return; }
  // The list opens on what she asked Hunt to look for: Activity when she picked anything physical (lifting, sport, driving…),
  // Talking when she picked nothing physical. Her own click on a filter always wins (S.chose).
  if (S.looksFor !== S.slug) { S.looksFor = S.slug; const slug = S.slug; A.caseInfo(slug).then(i => { if (S.slug !== slug) return; S.physical = (i?.details?.look_for || []).some(k => LOOKS.has(k) && k !== 'injury'); if (!S.chose) { S.filter = null; drawReel(); } }).catch(() => {}); }
  const counts = reelCounts(S.reel), f = counts[S.filter ?? ''] ? S.filter : (S.filter = S.physical && counts.activity ? 'activity' : counts.talks ? 'talks' : 'all');
  const days = byDay(S.reel.filter(m => inFilter(m, f)));
  $('#reel-filters').innerHTML = html`${REEL_FILTERS.map(([k, label]) => counts[k] || k === 'all' ? html`<button type="button" class="fchip ${f === k ? 'on' : ''}" aria-pressed="${String(f === k)}" data-act="case-filter" data-k="${k}">${label}<span class="n">${counts[k].toLocaleString('en-US')}</span></button>` : '')}`.s;
  list.innerHTML = html`
    ${days.map(d => html`<section class="day"><div class="day-head"><h3 title="${d.label}">${String(d.label).replace(/^[A-Z][a-z]+day, /, '')}${d.key && d.days_after != null ? html`<span>${daysAfter(d.days_after)}</span>` : ''}</h3>
      ${d.items.some(m => m.id != null && !inReport(m)) ? html`<button class="btn ghost" type="button" data-act="case-keep-day" data-day="${d.key}">Keep all</button>` : ''}</div>
      <div class="reel">${d.items.map(moment)}</div></section>`)}`.s;
  S.seen ||= new Set(); for (const m of S.reel) S.seen.add(key(m)); // a moment's entrance plays once, when it first arrives
  const vis = shown(); if (!vis.some(m => key(m) === S.cur)) S.cur = key(vis.find(m => m.id != null && undecided(m)) || vis[0]); mark(); bar();
}

// --- Reviewing at speed -------------------------------------------
// One moment is current. Down/Right next, Up/Left back, K or Enter keeps it (in the report), S skips, O opens the post,
// Space plays. Keep and Skip change only that card at once and save in the background; the next picture is preloaded.
const key = m => (m ? String(m.key ?? m.id) : null);
const undecided = m => !m.status || m.status === 'new'; // undecided: the server says 'new'
const inReport = m => m.status === 'kept' || m.status === 'in report';
const shown = () => byDay(S.reel.filter(m => inFilter(m, S.filter || 'all'))).flatMap(d => d.items);
function mark(scroll) {
  const inList = !!document.activeElement?.closest?.('#reel-list .moment'); // the keyboard is in the list: focus moves with the current moment
  $$('.moment.cur').forEach(e => { e.classList.remove('cur'); e.tabIndex = -1; e.removeAttribute('aria-current'); });
  const el = S.cur && $(`.moment[data-key="${CSS.escape(S.cur)}"]`); if (!el) return;
  el.classList.add('cur'); el.tabIndex = 0; el.setAttribute('aria-current', 'true'); if (inList) el.focus({ preventScroll: true });
  if (scroll) el.scrollIntoView({ block: 'nearest' }); drawView();
  const vis = shown(), i = vis.findIndex(m => key(m) === S.cur), nx = vis[i + 1];
  if (nx?.thumb) new Image().src = nx.thumb; // the next picture is ready before she gets there
}
function step(d) { const vis = shown(), i = vis.findIndex(m => key(m) === S.cur), nx = vis[Math.max(0, Math.min(vis.length - 1, i + d))]; if (nx) { S.cur = key(nx); mark(true); } }
function decide(m, status, advance) {
  if (!m || m.id == null) return;
  const was = m.status; if (advance) step(1); if (was === status || (status === 'kept' && inReport(m))) return; // never downgrade 'in report'
  (S.undo ||= []).push({ id: m.id, was }); if (S.undo.length > 100) S.undo.shift();
  set(m, status, was);
}
function set(m, status, was) {
  m.status = status; redraw(m); bar();
  A.hit(S.slug, m.id, status || 'new').catch(e => { m.status = was; redraw(m); bar(); toast(`That wasn’t saved: ${e.message}`); });
}
// U or Ctrl+Z takes the last call back (to what it was, undecided if it was new) and goes back to that moment
function undo() {
  const u = S.undo?.pop(), m = u && S.reel.find(x => x.id === u.id); if (!m) { toast('Nothing to undo.'); return; }
  set(m, undecided({ status: u.was }) ? null : u.was, m.status); S.cur = key(m); mark(true);
}
function redraw(m) { const el = $(`.moment[data-key="${CSS.escape(key(m))}"]`); if (el) el.outerHTML = moment(m).s; if (key(m) === S.cur) drawView(); }
function bar() {
  const el = $('#review-bar'); if (!el) return;
  const vis = shown().filter(m => m.id != null), kept = S.reel.filter(inReport).length, left = vis.filter(undecided).length;
  el.hidden = !vis.length; if (!vis.length) return;
  const accts = (S.accts?.accounts || []), from = S.accts?.from_default || '';
  el.innerHTML = html`<span class="rb-count"><b>${kept.toLocaleString('en-US')}</b> in the report · <b>${left.toLocaleString('en-US')}</b> still to decide</span>
    ${accts.length ? html`<details class="rb-more"><summary>Keep everything since a date</summary><span class="rb-from"><label>Keep all from <input type="date" id="rb-date" value="${from}" aria-label="Keep every saved post on or after this date"></label>
      ${accts.length > 1 ? html`<select id="rb-acct" aria-label="Which account">${accts.map(a => html`<option value="${a.url}">${a.site || ''} @${a.handle}</option>`)}</select>` : ''}
      <button class="btn" type="button" data-act="case-rb-from">Keep them all</button></span></details>` : ''}`.s;
}
document.addEventListener('keydown', e => {
  const typing = e.target.closest?.('input, textarea, select, [contenteditable]');
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z' && !e.shiftKey && $('#reel-list') && S.undo?.length && !typing && !$('dialog[open]')) { e.preventDefault(); undo(); return; }
  if (!$('#reel-list') || !S.reel.length || e.metaKey || e.ctrlKey || e.altKey || e.target.closest?.('input, textarea, select, [contenteditable]') || $('dialog[open]')) return;
  const m = S.reel.find(x => key(x) === S.cur), k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
  const go = { ArrowDown: () => step(1), ArrowRight: () => step(1), ArrowUp: () => step(-1), ArrowLeft: () => step(-1), k: () => decide(m, 'kept', true), Enter: () => decide(m, 'kept', true),
    s: () => decide(m, 'not relevant', true), u: undo, o: () => m?.url && window.open(m.url, '_blank', 'noopener,noreferrer'), ' ': () => { const v = $('#reel-view video'); v ? (v.paused ? v.play() : v.pause()) : $('#reel-view [data-act="case-play"]')?.click(); } }[k];
  if (!go || ((k === 'Enter' || k === ' ') && e.target.closest?.('button, a, summary'))) return; // a focused button takes its own Enter and Space (Space was playing the video instead of pressing Skip)
  e.preventDefault(); go();
});
document.addEventListener('click', e => { const card = e.target.closest?.('#reel-list .moment'); if (card && card.dataset.key !== S.cur) { S.cur = card.dataset.key; mark(); } });
// Their own words, exactly as transcribed or written: every line that says it (first three), each with its time in the
// video and, for another language, the English beside it marked as a translation, never in its place
const LANG = s => s ? s[0].toUpperCase() + s.slice(1) : '';
function quoteLines(m) {
  const lines = (m.quotes?.length ? m.quotes : [{ t: m.quote_t, text: m.quote, translation: m.quote_translation }]).filter(q => q.text), more = lines.length - 3;
  return html`${lines.slice(0, 3).map((q, i) => html`<p class="sentence quote ${i ? 'more-quote' : ''}">“${q.text}”</p>
    ${q.translation ? html`<p class="translation"><b>Translation${m.lang && m.lang !== 'english' ? ` from ${LANG(m.lang)}` : ''}:</b> “${q.translation}”</p>` : ''}
    ${q.t != null ? (m.clip ? html`<button class="when play-line" type="button" data-act="case-play" data-id="${m.key ?? m.id}" data-t="${q.t}" data-end="${q.end ?? ''}" aria-label="Play this line, said at ${clock(q.t)}">${icon('play', { size: 14 })} Said at ${clock(q.t)} in the video</button>` : html`<p class="when">Said at ${clock(q.t)} in the video</p>`)
      : m.kind === 'caption' ? html`<p class="when">Written in the caption</p>` : ''}`)}
    ${more > 0 ? html`<p class="when">${many(more, 'more line')} like this in the video</p>` : ''}`;
}
// Their own words about the case, written rather than said: the card shows the whole caption once, never a cut of it
const written = m => !m.quote && m.kind === 'caption' && (m.categories || []).includes('about_case') && m.caption;
// A row in the list: a small picture, the first line, and a mark once she has decided. The whole frame, their words in
// full and the buttons are in the viewer beside it.
const moment = m => html`<article class="moment ${S.seen?.has(String(m.key ?? m.id)) ? '' : 'enter'} ${inReport(m) ? 'kept' : ''} ${m.status === 'not relevant' ? 'skipped' : ''} ${String(m.key ?? m.id) === S.cur ? 'cur' : ''}" data-key="${m.key ?? m.id}" tabindex="${String(m.key ?? m.id) === S.cur ? 0 : -1}" ${String(m.key ?? m.id) === S.cur ? raw('aria-current="true"') : ''}>
  <span class="row-thumb ${m.child_faces && S.pixelate ? 'blurred' : ''}">${m.clip ? clipTag(m, '', 'preload="none"') : m.thumb ? html`<img src="${m.thumb}" alt="" loading="lazy">` : ''}</span>
  <span class="row-text">${m.quote ? `“${m.quote}”` : written(m) ? m.caption : m.sentence}</span>
  <span class="row-state">${inReport(m) ? html`${icon('check', { size: 16 })}<span class="sr">In the report</span>` : m.status === 'not relevant' ? html`${icon('x', { size: 16 })}<span class="sr">Skipped</span>` : ''}</span></article>`;
// The viewer: the current moment with the whole frame showing, what was said or what the picture shows (exactly as the
// server wrote it), where and when it was posted, and Keep or Skip, which move on to the next one.
// The moment's picture or clip at its own shape, as large as fits beside the list: no box round it, no bars
function fitMedia(el) {
  if (!el) return; const box = $('#reel-view'), vid = el.tagName === 'VIDEO';
  const fit = () => { const nw = vid ? el.videoWidth : el.naturalWidth, nh = vid ? el.videoHeight : el.naturalHeight; if (!nw || !nh || !box) return;
    const top = box.getBoundingClientRect().top + scrollY; /* where the view starts: lower when a strip (quick check, possible ID) shows above it */
    const k = Math.min(box.clientWidth / nw, Math.max(160, Math.min(innerHeight - top - 230, 620)) / nh); /* leaves room for the words and Skip / Keep under it, on screen at 768 tall */ el.style.width = `${Math.round(nw * k)}px`; el.style.height = `${Math.round(nh * k)}px`; };
  (vid ? el.readyState >= 1 : el.complete && el.naturalWidth) ? fit() : el.addEventListener(vid ? 'loadedmetadata' : 'load', fit, { once: true });
}
function drawView() {
  const box = $('#reel-view'); if (!box) return;
  const m = S.reel.find(x => key(x) === S.cur); if (!m) { box.innerHTML = ''; return; }
  const vis = shown(), i = vis.findIndex(x => key(x) === S.cur);
  box.innerHTML = html`${m.clip ? clipTag(m, `thumb ${m.child_faces && S.pixelate ? 'blurred' : ''}`, 'autoplay controls') // a video moment: the clip itself, looping, silent until she turns the sound on
    : html`<button class="thumb ${m.child_faces && S.pixelate ? 'blurred' : ''}" type="button" data-act="case-play" data-id="${m.key ?? m.id}" aria-label="Open this post">
      ${m.thumb ? html`<img class="bg" src="${m.thumb}" alt=""><img src="${m.thumb}" alt="">` : ''}</button>`}
    <div class="view-body">
      ${m.quote ? quoteLines(m) : written(m) ? html`<p class="sentence quote written ${m.caption.length > 280 ? 'more-quote' : ''}">${m.caption}</p><p class="when">Written in the caption</p>` : html`<p class="sentence">${m.sentence}</p>`}
      ${m.caption && m.caption !== m.sentence && !written(m) && !(m.kind === 'caption' && m.caption === m.quote) ? html`<p class="caption">${m.caption}</p>` : ''}
      <p class="meta"><span class="src">${brand(m.platform || '', { size: 16 })}${m.platform || ''}</span><time>${when(m.posted_at)}</time>${m.who_text ? html`<span>Face ${m.who_text}</span>` : m.who === 'other' ? html`<span>Posted by someone else</span>` : ''}${m.url ? html`<a href="${m.url}" target="_blank" rel="noopener noreferrer">Open post</a>` : ''}</p>
      ${m.id == null ? '' : html`<div class="view-acts">
        <button class="btn big ${m.status === 'not relevant' ? 'dim' : ''}" type="button" data-act="case-hit" data-id="${m.id}" data-s="not relevant" data-next="1" aria-pressed="${String(m.status === 'not relevant')}">Skip<kbd>S</kbd></button>
        <button class="btn big primary" type="button" data-act="case-hit" data-id="${m.id}" data-s="kept" data-next="1" aria-pressed="${String(inReport(m))}">${icon('check', { size: 18 })}${inReport(m) ? 'In the report' : 'Keep'}<kbd>K</kbd></button>
        <span class="view-at">${(i + 1).toLocaleString('en-US')} of ${vis.length.toLocaleString('en-US')}</span></div>`}</div>`.s;
  fitMedia(box.querySelector('video.thumb, .thumb img:not(.bg)'));
}

// --- Posts: everything collected ------------------------------------------------------------------------------------
function posts(el) {
  load(el, 'Getting the posts', () => A.posts(S.slug), d => { S.posts = (d.posts || []).map(normPost); drawPosts(el); });
}
const normPost = p => ({ ...p, platform: p.platform || p.source || p.site || (p.account_url ? new URL(p.account_url).hostname.replace(/^www\./, '').split('.')[0] : ''),
  thumb: p.thumb || saved(p.extra?.thumbnail) || (Array.isArray(p.media) && p.media.map(m => Array.isArray(m) ? m : [m.kind, saved(m.file) || m.url || m.path]).find(([k]) => /photo|image/.test(k))?.[1]) || '' });
const saved = f => f ? `/evidence/${encodeURIComponent(S.slug)}/${encodeURIComponent(String(f).split('/').pop())}` : ''; // a file Hunt kept: served from this origin
function drawPosts(el) {
  const injured = S.info?.details?.injury_date ? new Date(S.info.details.injury_date) : null, f = S.filt;
  const plats = [...new Set(S.posts.map(p => p.platform).filter(Boolean))].sort();
  const shown = S.posts.filter(p => (!f.platform || p.platform === f.platform) && (!f.after || (injured && new Date(p.posted_at) >= injured)) && (!f.others || p.by_others));
  el.innerHTML = html`<div class="filters" role="group" aria-label="Filter posts">
      <button class="pill ${!f.platform ? 'on' : ''}" type="button" data-act="case-filt" data-k="platform" data-v="">All sites</button>
      ${plats.map(p => html`<button class="pill ${f.platform === p ? 'on' : ''}" type="button" data-act="case-filt" data-k="platform" data-v="${p}">${brand(p, { size: 16 })}${p}</button>`)}
      <span class="sep"></span>
      ${injured ? html`<button class="pill ${f.after ? 'on' : ''}" type="button" data-act="case-filt" data-k="after" aria-pressed="${String(f.after)}">After the injury</button>` : ''}
      <button class="pill ${f.others ? 'on' : ''}" type="button" data-act="case-filt" data-k="others" aria-pressed="${String(f.others)}">Posted by others</button>
    </div>
    <p class="muted count">${many(shown.length, 'post')}</p>
    ${shown.length ? html`<div class="posts">${shown.map(p => html`<a class="post" href="${p.url}" target="_blank" rel="noopener noreferrer">
      <div class="post-img">${p.thumb ? html`<img src="${p.thumb}" alt="" loading="lazy">` : brand(p.platform, { size: 34, opacity: .35 })}</div>
      <div class="post-body"><p>${(p.text || '').slice(0, 140) || 'No caption'}</p>
        <small>${brand(p.platform, { size: 14 })}${when(p.posted_at)}${p.date_confidence && p.date_confidence !== 'exact' ? html` <span class="chip amber">Date ${p.date_confidence === 'approx' ? 'approximate' : 'unknown'}</span>` : ''}${p.by_others ? html` <span class="chip">By someone else</span>` : ''}</small></div></a>`)}</div>`
      : html`<div class="empty">No posts ${S.posts.length ? 'match these filters' : 'saved yet. Mark their accounts under Accounts, then press Fetch their posts'}.</div>`}`.s;
}

// --- Mentions: pages beyond their accounts that name the person (circle's Internet Mining finder) --------------------
// Only the mentions tied to the person by more than the name are shown; the rest are folded under one line. Each row:
// where, the date with its year, the snippet exactly as written, the link, and in a few words what ties it.
function mentions(el) {
  el.innerHTML = html`<div id="mentions-kind"></div><div class="mentions-top"><button class="btn primary big" type="button" data-act="case-mentions-run">${icon('search', { size: 18 })} Search the internet for mentions</button><span id="mentions-live" class="muted"></span></div><div id="mentions-list"></div>`.s;
  A.reportKind(S.slug).then(r => { const box = $('#mentions-kind'); if (box && r?.kind === 'social')
    box.innerHTML = html`<p class="quiet-note">Kept mentions go into the Internet Mining Search report. This case is set to a Social Media Investigation; you can change that on the Report tab.</p>`.s; }).catch(() => {});
  load($('#mentions-list'), 'Getting the mentions', () => A.mentions(S.slug), drawMentions);
}
const evidence = f => `/evidence/${encodeURIComponent(S.slug)}/${encodeURIComponent(String(f).replace(/\\/g, '/').split('/').pop())}`; // a case file, from this origin
const mentionDate = d => !d ? 'Date not shown' : /^\d{4}$/.test(d) ? d : when(d);
const ties = list => { const named = list.filter(t => t.kind !== 'matched').map(t => t.value), rec = list.some(t => t.kind === 'matched');
  return [named.length && `Also names ${named.join(' · ')}`, rec && 'A record matched to the person'].filter(Boolean).join(' · '); };
function drawMentions(d) {
  S.mentions = d || {};
  const box = $('#mentions-list'); if (!box) return;
  const run = $('[data-act=case-mentions-run]'); if (run && d?.ran_at) run.lastChild.textContent = ' Search again';
  if (!d?.ran_at) { box.innerHTML = html`<div class="empty">Hunt hasn’t searched the internet for this case yet. The search looks for pages that name the person beyond their own accounts: news, business filings, court records, obituaries and the like.</div>`.s; return; }
  const tied = d.mentions || [], apart = [...(d.name_and_city || []), ...(d.name_only || [])];
  const row = (m, keep = true) => html`<article class="mention ${m.keep === true ? 'kept' : ''} ${m.keep === false ? 'skipped' : ''}">
    <div class="mention-head"><b>${m.where || m.title}</b><span>${mentionDate(m.date || m.page_date)}</span></div>
    ${m.title && m.title !== m.where ? html`<p class="mention-title">${m.title}</p>` : ''}
    ${m.quote || m.text ? html`<p class="mention-text">“${m.quote || m.text}”</p>` : ''}
    ${m.tie_quote && m.tie_quote !== m.quote ? html`<p class="mention-tie">“${m.tie_quote}”</p>` : ''}
    ${m.read?.status && m.read.status !== 'read' && m.read.why ? html`<p class="muted mention-note">${m.read.why.replace(/^./, c => c.toUpperCase())}.</p>` : ''}
    <p class="meta">${(m.ties || []).length ? html`<span>${ties(m.ties)}</span>` : ''}<a href="${m.url}" target="_blank" rel="noopener noreferrer">Open the page</a>${m.saved?.png ? html` <a href="${evidence(m.saved.png)}" target="_blank" rel="noopener noreferrer">Saved copy</a>` : ''}</p>
    ${keep ? html`<div class="cand-actions"><button class="btn ${m.keep === true ? 'primary' : ''}" type="button" data-act="case-mention" data-url="${m.url}" data-k="true" aria-pressed="${String(m.keep === true)}">${icon('check', { size: 18 })} ${m.keep === true ? 'Kept' : 'Keep'}</button>
      <button class="btn ${m.keep === false ? 'dim' : ''}" type="button" data-act="case-mention" data-url="${m.url}" data-k="false" aria-pressed="${String(m.keep === false)}">Skip</button></div>` : ''}</article>`;
  box.innerHTML = html`<p class="muted count">${many(tied.length, 'mention')} tied to the person · searched ${when(d.ran_at)}</p>
    ${tied.length ? html`<div class="mentions">${tied.map(m => row(m))}</div>` : html`<div class="empty">No page found that names the person together with something else about them.</div>`}
    ${apart.length ? html`<details class="apart"><summary>${many(apart.length, 'other page')} with only this name${(d.name_and_city || []).length ? ' (or the name and city)' : ''}, set aside</summary><div class="mentions">${apart.map(m => row(m, false))}</div></details>` : ''}`.s;
}

// --- People: who's around them --------------------------------------------------------------------------------------
function people(el) {
  load(el, 'Getting the people around them', () => Promise.all([A.circle(S.slug), A.results(S.slug).catch(() => null)]), ([d, found]) => {
    const list = (v) => Array.isArray(v) ? v : v ? [v] : [];
    const line = x => typeof x === 'string' ? x : x.text || x.label || x.name || '';
    const section = (title, items) => items.length ? html`<div class="card info"><h3>${title}</h3><ul>${items.map(x => html`<li>${x.url ? html`<a href="${x.url}" target="_blank" rel="noopener noreferrer">${line(x)}</a>` : line(x)}</li>`)}</ul></div>` : '';
    const ppl = list(d.people);
    const accounts = found && ranked(found.platforms).length;
    // People they know (Beta): she starts it here. With names typed it searches from them; with none, from the relatives on file.
    const start = html`<form class="card circle-start" id="circle-start"><h3 class="h3 first">People they know <span class="chip grey">Beta</span></h3>
      <p class="muted">Looks for the people around them and what those people’s accounts show.</p>
      <div class="cs-row"><input name="known" autocomplete="off" placeholder="Names you know (optional): Jane Doe (wife); Tom Doe (brother)" aria-label="Names you know, optional. One or more, like Jane Doe (wife); Tom Doe (brother)">
        <button class="btn primary" type="submit">${icon('users', { size: 18 })} Search people they know</button></div><p class="cs-now" id="circle-now" role="status" hidden></p></form>`;
    el.innerHTML = html`${start}${accounts ? html`<div class="card graph-card"><h3 class="h3 first">How it connects</h3><div id="case-graph"></div></div>` : ''}
      ${ppl.length ? html`<div class="people">${ppl.map(p => html`<div class="person">${p.photo ? html`<img src="${p.photo}" alt="" loading="lazy">` : html`<span class="initial">${(p.name || '?')[0]}</span>`}
        <div><b>${p.name}</b><span>${[p.label || p.relation, p.how, p.found || p.why].filter(Boolean).join(' · ')}</span></div></div>`)}</div>` : ''}
      <div class="info-grid">${section('Posted by others', list(d.by_others))}${section('Where they show up', list(d.showing_up))}${section('Home area', list(d.home_area))}
        ${section('Routine', list(d.routine))}${section('Days', list(d.days))}${section('Side jobs', list(d.side_jobs))}</div>`.s;
    if (accounts) drawGraph($('#case-graph', el), { ...found, subject: found.subject || S.info?.details?.label }, d, url => openAccount(S.slug, found, url));
    if (!el.querySelector('.person, .info li, .graph')) el.insertAdjacentHTML('beforeend', html`<div class="empty">${d.ran ? 'Searched. Hunt found no one around them to show.' : 'Not searched yet. Press Search people they know above.'}</div>`.s);
    captured.mount(el, S.slug); /* people-search pages she captured: what each one gave */
    $('#circle-start', el).addEventListener('submit', e => { e.preventDefault(); const f = e.target, now = $('#circle-now', el), slug = S.slug;
      busy(f.querySelector('button'), async () => {
        const known = f.known.value.trim(), r = known ? await A.circleStart(slug, known) : await A.familyStart(slug);
        if (known && r?.job) try { sessionStorage.setItem(`hunt.replan.${slug}`, r.job); } catch { /* private mode: Accounts just won't show the re-plan */ }
        now.hidden = false; now.textContent = 'Starting…';
        if (r.job) await new Promise((done, failed) => follow(r.job, ev => { if (ev.type === 'done') done(); else if (ev.type === 'error') failed(new Error(ev.message || 'The search stopped.')); else if (ev.text || ev.message) now.textContent = ev.text || ev.message; }, () => done()));
        if (S.slug === slug && el.isConnected) people(el); // what it found, re-read
      }, 'Searching…'); });
  });
}

// --- Who: the case's own facts (what Hunt searches with, and the claim), to read and add to without leaving the case ---
const stepOf = tab => tab === 'report' ? 'report' : tab === 'who' ? 'who' : 'reel';
const FACTS = [['name', 'Name'], ['dob', 'Date of birth'], ['age', 'Age'], ['address', 'Address'], ['city', 'City'], ['username', 'Usernames'],
  ['email', 'Emails'], ['phone', 'Phones'], ['url', 'Profile links'], ['employer', 'Work'], ['location', 'Location']];
const LOOKS = new Set(['activity', 'lifting', 'sport', 'walks', 'travel', 'other_job', 'driving', 'injury']); // shortcut: the built-in keys as of 2026-12-05 (scan.CATEGORIES); a new key would show as her word until added here
function who(el) {
  load(el, 'Getting what Hunt knows about them', () => A.caseInfo(S.slug), info => {
    const d = info?.details || {}, seeds = info?.seeds || [];
    // look_for holds Hunt's built-in checks (short keys) and her own words: only her words are shown here, and saving keeps the built-in ones
    const builtIn = x => /^[a-z_]+$/.test(x) && LOOKS.has(x), custom = (d.look_for || []).filter(x => !builtIn(x)); S.looks = (d.look_for || []).filter(builtIn);
    const rows = [...FACTS, ...[...new Set(seeds.map(s => s.kind))].filter(k => !FACTS.some(f => f[0] === k)).map(k => [k, k.charAt(0).toUpperCase() + k.slice(1).replace(/_/g, ' ')])]
      .map(([k, label]) => [label, [...new Set(seeds.filter(s => s.kind === k).map(s => k === 'dob' ? when(s.value) : s.value))]]).filter(([, v]) => v.length);
    el.innerHTML = html`<div class="card who-facts"><h2 class="h3 first">What Hunt searches with</h2>
        ${rows.length ? html`<dl class="who-list">${rows.map(([label, v]) => html`<div><dt>${label}</dt><dd>${v.join(' · ')}</dd></div>`)}</dl>` : html`<p class="muted">Nothing yet.</p>`}
        <div class="steer"><form data-who-add>${icon('plus', { size: 20, opacity: .5 })}<input name="fact" placeholder="Add something new: a name, username, email, phone, city or link" autocomplete="off" aria-label="Something new about them">
          <button class="btn" type="submit">Add and search again</button></form></div></div>
      <div class="card who-claim"><h2 class="h3 first">The claim</h2>
        <label class="field"><span>Date of injury</span><input type="date" id="who-injury" value="${d.injury_date || ''}"></label>
        <label class="field"><span>What they say they can’t do</span><textarea id="who-limits" rows="3" placeholder="Lift more than 10 lb, kneel, drive far">${d.limits || ''}</textarea></label>
        <label class="field"><span>Also look for, in their photos and videos</span><input id="who-look" value="${custom.join(', ')}" placeholder="motorcycle, gym, ladder" autocomplete="off">
          <small class="muted">Your own words, with commas between. The next review of the footage looks for these too.</small></label>
        <p><button class="btn primary" type="button" data-act="case-who-save">Save</button></p></div>`.s;
    const f = el.querySelector('[data-who-add]');
    f.addEventListener('submit', e => { e.preventDefault(); const v = f.fact.value.trim(); if (!v) return f.fact.focus();
      busy(f.querySelector('button'), async () => { await A.addSeeds(S.slug, [v]); const { job } = await A.search(S.slug, {});
        location.hash = `#/case/${enc(S.slug)}/check/${enc(job)}`; }, 'Starting…'); });
  });
}

// --- What we know: the subject file from the TLO drop, and one-tap looks at each address --------------------------------
function known(el) {
  load(el, 'Getting what the report said', () => A.known(S.slug), f => {
    if (!f || !Object.keys(f).some(k => !['source', 'saved'].includes(k))) {
      el.innerHTML = html`<div class="empty">Nothing from a TLO report on this case yet. Drop the report on the first screen when you start a case.</div>`.s;
      storylines.mount(el, S.slug, true); return; /* what their own posts say still shows, above that note */
    }
    const L = v => Array.isArray(v) ? v : [], years = x => [x.from, x.to].filter(Boolean).map(d => (m => m ? `${['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][+m[1] - 1] || ''} ${m[2]}`.trim() : String(d))(String(d).match(/^(\d{1,2})\/(\d{4})$/))).join(' – ');
    const cap = s => String(s || '').toLowerCase().replace(/\b[a-z]/g, c => c.toUpperCase()).replace(/\b(Llc|Inc|Llp|Lp|Pa|Pc)\b/g, w => w.toUpperCase());
    const phone = p => (m => m ? `(${m[1]}) ${m[2]}-${m[3]}` : p)(String(p).match(/^\+1(\d{3})(\d{3})(\d{4})$/));
    const name = f.name_parts?.full || [f.name_parts?.first, f.name_parts?.middle, f.name_parts?.last].filter(Boolean).join(' ');
    const ph = f.physical || {}, body = [ph.sex, ph.height, ph.weight, ph.eyes && `${ph.eyes} eyes`, ph.hair && `${ph.hair} hair`].filter(Boolean).join(' · ');
    const list = (title, items) => items.length ? html`<div class="card info"><h3>${title}</h3><ul>${items.map(x => html`<li>${x}</li>`)}</ul></div>` : '';
    el.innerHTML = html`<div class="known-head card"><h2>${name || 'From the report'}</h2>
        <p>${[f.dob && `Born ${when(f.dob)}`, body].filter(Boolean).join(' · ')}</p>
        ${L(f.aliases).length ? html`<p class="muted">Also known as ${L(f.aliases).join(', ')}</p>` : ''}</div>
      ${L(f.addresses).length ? html`<div class="card"><h3 class="h3 first">Where they’ve lived</h3><div class="places">${L(f.addresses).map((a, i) => html`<div class="place">
        <div><b>${a.address || a}</b><span>${years(a)}</span></div><div class="place-links" id="place-${i}"><a class="btn" href="https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(a.address || a)}" target="_blank" rel="noopener noreferrer">${icon('map-pin', { size: 16 })} Map</a></div><div class="place-saw" id="place-saw-${i}" hidden></div><div class="place-saw place-air" id="place-air-${i}" hidden></div></div>`)}</div></div>` : ''}
      <div class="info-grid">
        ${list('Phones', L(f.phones).map(phone))}${list('Emails', L(f.emails))}
        ${list('Relatives', L(f.relatives).map(p => [p.name, p.relation, p.age && `${p.age}`, [p.city, p.state].filter(Boolean).join(', ')].filter(Boolean).join(' · ')))}
        ${list('Work', L(f.employers).map(e => [cap(e.name), e.title, [e.city, e.state].filter(Boolean).join(', '), years(e)].filter(Boolean).join(' · ')))}
        ${list('Vehicles', L(f.vehicles).map(v => [[v.year, v.make, v.model].filter(Boolean).join(' '), v.colour, v.plate && `${v.plate_state || ''} ${v.plate}`.trim()].filter(Boolean).join(' · ')))}
      </div>`.s;
    storylines.mount(el, S.slug); /* what their own posts say, under what the report said */
    // Aerial photographs: one button per address fetches the dated views and keeps them on the case (the report prints them
    // under PROFILE on its own). What is already kept shows at once. A copy without the aerial reader answers 501: no button.
    const air = A.aerials(S.slug).then(r => L(r?.views || r), e => e.status === 501 ? null : []);
    const airView = v => html`<a href="${/^(data:|https?:|\/)/.test(v.file) ? v.file : saved(v.file)}" target="_blank" rel="noopener noreferrer" title="${[v.source, v.quote].filter(Boolean).join(': ')}"><img src="${/^(data:|https?:|\/)/.test(v.file) ? v.file : saved(v.file)}" width="150" loading="lazy" alt="Aerial photograph of ${v.address} dated ${when(v.date)}"><br><span>${when(v.date)}</span></a>`;
    const airShow = (i, views) => { const el = $(`#place-air-${i}`); if (!el || !views.length) return; el.hidden = false; el.innerHTML = html`<div class="place-links">${views.map(airView)}</div>`.s; };
    A.places(S.slug).then(r => L(r.addresses).forEach((p, i) => { const box = $(`#place-${i}`); if (!box) return;
      air.then(kept => { if (kept === null || !$(`#place-${i}`)) return; airShow(i, kept.filter(v => v.address === p.address));
        box.insertAdjacentHTML('beforeend', html`<button class="btn" type="button" data-air="${i}">${icon('image', { size: 16 })} Aerial photos</button>`.s);
        box.querySelector('[data-air]').addEventListener('click', e => busy(e.currentTarget, async () => { const got = await A.aerial(S.slug, p.address); if (L(got.views).length) airShow(i, got.views); else toast('No dated aerial photographs were found for this address.'); }, 'Getting…')); });
      // Opening any look at the address is recorded (once, with the time); then one line of her own for what she saw.
      // The report only says a map search was made of an address she really opened.
      const saw = $(`#place-saw-${i}`), ask = v => { if (!saw.hidden) return; saw.hidden = false;
        saw.innerHTML = html`<input type="text" maxlength="500" value="${v?.her_words || ''}" placeholder="What did you see there? One line, in your words" aria-label="What you saw at ${p.address}">`.s;
        saw.firstChild.addEventListener('change', e => A.placeViewed(S.slug, { address: p.address, her_words: e.target.value }).then(() => toast('Saved')).catch(fail)); };
      if (p.viewed) ask(p.viewed);
      box.addEventListener('click', e => { if (e.target.closest('a') && !e.target.closest('.place-air')) A.placeViewed(S.slug, { address: p.address }).then(ask).catch(fail); });
      box.innerHTML = html`${p.street_view ? html`<a class="btn" href="${p.street_view}" target="_blank" rel="noopener noreferrer">${icon('eye', { size: 16 })} Street View</a>` : html`<a class="btn" href="${p.map}" target="_blank" rel="noopener noreferrer">${icon('map-pin', { size: 16 })} Map</a>`}
        ${L(p.aerial).slice(0, 1).map(x => html`<a class="btn" href="${x.url}" target="_blank" rel="noopener noreferrer" title="${x.name}">${icon('globe', { size: 16 })} ${p.county} County aerial</a>`)}`.s;
    })).catch(() => {}); // the map links stay
  });
}

// --- Report: kept moments in order, a live preview, one Download ----------------------------------------------------
function report(el) {
  el.innerHTML = html`<div id="report-kind"></div><div class="report-grid"><div><div class="report-top"><h2 class="h2">In the report</h2>
      <div class="report-btns"><button class="btn big" type="button" data-act="case-summary" title="A finished report from the chosen accounts alone: no screenshots, no writing">${icon('users', { size: 18 })} Accounts summary</button>
      <button class="btn primary big" id="case-dl" type="button" data-act="case-download">${icon('download', { size: 18 })} Download full report</button></div></div>
      <div id="report-opts"></div><div id="report-accounts"></div><div id="report-kept"></div></div>
    <div class="card preview"><div class="preview-head"><b>Preview</b><button class="btn ghost" type="button" data-act="case-preview">Refresh</button></div>
      <iframe id="report-frame" sandbox title="Report preview" ${MOCK ? '' : html`src="${A.reportUrl(S.slug)}"`}></iframe></div></div>`.s;
  if (MOCK) fetch(A.reportUrl()).then(r => r.text()).then(t => { const f = $('#report-frame'); if (f) f.srcdoc = t; }); // the app's own pages can't be framed
  A.reportKind(S.slug).then(r => { S.kinds = r; drawKind(r); }).catch(() => {}); // not every server has kinds yet: the tab works without
  A.reportOptions(S.slug).then(drawOpts).catch(() => {}); // the same for the options and the per-account Keep all: hidden until the server has them
  A.keepAccounts(S.slug).then(drawAccounts).catch(() => {});
  load($('#report-kept'), 'Getting the kept moments', () => A.kept(S.slug), drawKept);
}
function drawKept(items) {
    S.reel = items || []; const kept = S.reel.filter(m => m.status === 'kept' || m.status === 'in report').sort((a, b) => String(a.posted_at).localeCompare(String(b.posted_at)));
    $('#report-kept').innerHTML = (kept.length ? html`<ol class="kept-list">${kept.map(m => html`<li><img src="${m.thumb || ''}" alt="" class="${m.child_faces && S.pixelate ? 'blurred' : ''}">
        <div><textarea data-id="${m.id}" rows="2" aria-label="What this shows">${m.sentence}</textarea><small>${daysAfter(m.days_after)} · ${m.platform || ''} ${when(m.posted_at)}</small></div></li>`)}</ol>`
      : html`<div class="empty">Nothing kept yet. Press Keep on moments in the Reel and they show up here, in date order.</div>`).s;
    $$('#report-kept textarea').forEach(t => {
      const was = t.value;
      t.addEventListener('change', () => A.sentence(S.slug, t.dataset.id, t.value.trim()).then(() => { toast('Saved'); reloadPreview(); }).catch(e => { t.value = was; fail(e); }));
    });
}

// Which report this case gets (the report session's kinds, e.g. social media or a records search): one tap, the preview follows
function drawKind(r) {
  const box = $('#report-kind'); if (!box || !(r?.kinds || []).length) return;
  box.innerHTML = html`<div class="segmented" role="tablist" aria-label="Which report">${r.kinds.map(k => html`<button type="button" role="tab" class="${r.kind === k.id ? 'on' : ''}" aria-selected="${String(r.kind === k.id)}" data-act="case-kind" data-k="${k.id}">${k.title}</button>`)}</div>`.s;
}
// Report options: keep the videos themselves (not just a frame), and what the report calls the person
function drawOpts(o) {
  const box = $('#report-opts'); if (!box || !o) return;
  box.innerHTML = html`<div class="card report-opts">
    <label class="switch"><input type="checkbox" id="opt-videos" ${o.preserve_videos ? 'checked' : ''}><span class="knob"></span><span>Preserve videos<small>The download keeps the videos themselves, not just a frame.</small>${o.videos?.line ? html`<small class="note">${o.videos.line}</small>` : ''}</span></label>
    <label class="field"><span>In the report, the person is called</span><input id="opt-word" value="${o.person_word || 'the subject'}" placeholder="the subject" autocomplete="off"></label></div>`.s;
  $('#opt-videos').addEventListener('change', e => A.reportOptions(S.slug, { preserve_videos: e.target.checked }).then(() => { toast(e.target.checked ? 'Videos will be kept in the download' : 'The download keeps a frame from each video'); reloadPreview(); }).catch(err => { e.target.checked = !e.target.checked; fail(err); }));
  let word = o.person_word || 'the subject'; // the server refuses a word that judges the person: put the last good one back
  $('#opt-word').addEventListener('change', e => { const v = e.target.value.trim();
    A.reportOptions(S.slug, { person_word: v }).then(r => { word = e.target.value = r.person_word || v || 'the subject'; toast(`The report says “${word}”`); reloadPreview(); })
      .catch(err => { e.target.value = word; fail(err); }); });
}
// Keep all from [date] first, Keep all from this account beside it. The server reads a missing `from`
// as the date of loss, so the whole account is from: "all".
const WHOLE = 'all';
function drawAccounts(r) {
  const box = $('#report-accounts'), list = (r?.accounts || []); if (!box || !list.length) return;
  box.innerHTML = html`<div class="card report-accts"><h3 class="h3 first">Chosen accounts</h3>${list.map(a => html`<div class="acct-row">${brand(a.site || '', { size: 22 })}
      <div><b>${a.handle ? `@${String(a.handle).replace(/^@/, '')}` : a.site || (a.url || '').replace(/^https?:\/\/(www\.)?/, '').slice(0, 48)}</b><span>${many(a.posts || 0, 'saved post')}</span>
        ${a.hidden ? html`<small class="hid">${a.site || 'The site'} hid this profile’s posts. <a href="#/settings">Signing in</a> may show them.</small>` : ''}</div>
      <div class="acct-btns">${a.keep ? html`<button class="btn primary" type="button" data-act="case-keep-all" data-url="${a.url}" data-keep="false" aria-pressed="true">${icon('check', { size: 16 })} ${/^\d{4}-\d{2}-\d{2}$/.test(a.from || '') && a.from > '1900-01-01' ? `In the report from ${when(a.from)}` : 'All in the report'}</button>`
        : html`<label class="from-date"><span>Keep all from</span><input type="date" value="${r.from_default || keepFrom()}" aria-label="Keep everything posted on or after this date"></label>
          <button class="btn primary" type="button" data-act="case-keep-from" data-url="${a.url}">Keep from this date</button>
          <button class="btn ghost" type="button" data-act="case-keep-all" data-url="${a.url}" data-keep="true">Keep all from this account</button>`}</div></div>`)}</div>`.s;
}
// The date box starts at the server's from_default (date of loss, else six months back); this is the same rule for a
// server that doesn't send it
function keepFrom() {
  const loss = S.info?.details?.injury_date; if (/^\d{4}-\d{2}-\d{2}$/.test(loss || '')) return loss;
  const d = new Date(); d.setMonth(d.getMonth() - 6); return d.toISOString().slice(0, 10);
}

function reloadPreview() { const f = $('#report-frame'); if (f?.getAttribute('src')) f.src = f.getAttribute('src'); }

// The deliverable: POST /download runs a job whose stage events name each step and end with {stage: 'ready', url};
// the browser then saves it natively. Before that route exists: fetch download.zip, else report.pdf.
// Accounts summary: the paid tool's whole value to her, a finished report from the accounts she chose, with no kept posts.
// She does the full report only when a profile shows something worth documenting.
async function summary(btn) {
  let r; try { r = await A.startSummary(S.slug); } catch (e) { if (e.status === 404 || e.status === 405) { toast('The accounts summary isn’t ready yet.'); return; } throw e; }
  return download(btn, r);
}
async function download(btn, started) {
  const t0 = Date.now(); let step = 'Building the report';
  const say = $('#main .dl-say') || $('#main').appendChild(Object.assign(document.createElement('span'), { className: 'sr dl-say' })); say.setAttribute('role', 'status'); say.textContent = step; // at the end of the page, so the button row's own layout is untouched
  const tick = setInterval(() => { btn.textContent = `${step}… ${Math.round((Date.now() - t0) / 1000)} s`; }, 500);
  try {
    let job = null;
    if (started) job = started.job; else try { ({ job } = await A.startDownload(S.slug)); } catch (e) { if (e.status !== 404 && e.status !== 405) throw e; }
    if (job) {
      const ready = await new Promise((done, fail) => follow(job, ev => {
        if (ev.type === 'stage' && ev.stage === 'ready') done(ev); else if (ev.type === 'stage' && ev.text) say.textContent = step = ev.text;
        else if (ev.type === 'error') fail(new Error(ev.message)); else if (ev.type === 'done') done(null);
      }, () => fail(new Error('Lost touch with Hunt while building the report'))));
      if (ready?.url) { const a = document.createElement('a'); a.href = ready.url; a.download = ready.file || ''; a.click(); }
      toast(ready?.url ? `Saved the ${started ? 'accounts summary' : 'report'}${ready.files && !started ? ` and ${many(ready.files, 'file')}` : ''}. It’s in your Downloads folder.` : 'In the real app this saves the report and media.');
      return;
    }
    if (started) { // the summary never falls back to the full download
      if (started.url) { const a = document.createElement('a'); a.href = started.url; a.download = started.file || ''; a.click(); toast('Saved the accounts summary. It’s in your Downloads folder.'); }
      else toast('The accounts summary isn’t ready yet.');
      return;
    }
    let r;
    for (const url of A.downloads(S.slug)) { r = await fetch(url, { credentials: 'same-origin' }); if (r.status !== 404) break; }
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `${r.status} ${r.statusText}`);
    clearInterval(tick);
    const size = +r.headers.get('content-length') || 0, reader = r.body.getReader(), parts = []; let got = 0;
    for (;;) { const { done, value } = await reader.read(); if (done) break; parts.push(value); got += value.length; btn.textContent = `Downloading ${(got / 1e6).toFixed(1)}${size ? ` of ${(size / 1e6).toFixed(1)}` : ''} MB`; }
    const name = (r.headers.get('content-disposition') || '').match(/filename="?([^"]+)"?/)?.[1] || `${S.slug}-report`;
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob(parts)); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    toast('Downloaded. It’s in your Downloads folder.');
  } finally { clearInterval(tick); }
}

Object.assign(actions, {
  'case-who-save': el => busy(el, async () => { const saved = await A.saveDetails(S.slug, { injury_date: $('#who-injury').value || null, limits: $('#who-limits').value.trim(),
      look_for: [...(S.looks || []), ...new Set($('#who-look').value.split(/[,;\n]+/).map(x => x.trim().slice(0, 100)).filter(Boolean))].slice(0, 20) });
    toast(saved?.job ? 'Saved. Hunt is searching again with what you changed.' : 'Saved.'); A.caseInfo(S.slug).then(head).catch(() => {}); }, 'Saving…'),
  'case-reel-again': () => reel($('#case-body')),
  'case-review': el => busy(el, async () => { const { job } = await A.collect(S.slug); /* gets what's missing, then reviews, in one job */ if (job) { watch(job); history.replaceState(null, '', `#/case/${enc(S.slug)}/reel/${enc(job)}`); } drawReel(); }, 'Starting…'),
  'case-collect': el => busy(el, async () => { const { job } = await A.collect(S.slug); if (job) { watch(job); history.replaceState(null, '', `#/case/${enc(S.slug)}/reel/${enc(job)}`); } drawReel(); }, 'Starting…'),
  'case-hit': el => { const m = S.reel.find(x => String(x.id) === el.dataset.id); S.cur = key(m); decide(m, el.dataset.s, !!el.dataset.next); mark(!!el.dataset.next); },
  'case-rb-from': el => busy(el, async () => {
    const from = $('#rb-date')?.value, url = $('#rb-acct')?.value || S.accts?.accounts?.[0]?.url; if (!from || !url) { toast('Pick a date first.'); return; }
    const r = await A.keepAccount(S.slug, url, true, from); toast(`${r?.kept != null ? many(r.kept, 'post') : 'Every post'} from ${when(from)} on ${r?.kept === 1 ? 'is' : 'are'} in the report`);
  }, 'Keeping…'),
  'case-play': el => {
    const m = S.reel.find(x => String(x.key ?? x.id) === el.dataset.id); if (!m) return;
    if (!m.clip) { if (m.url) window.open(m.url, '_blank', 'noopener,noreferrer'); else toast('This clip isn’t saved yet.'); return; }
    const line = el.dataset.t, t = line ?? m.quote_t; // a quote's own line plays just that line: a second before it to a second after
    const src = t != null ? `${m.clip.split('#')[0]}#t=${Math.max(0, t - 1)}${line && el.dataset.end ? `,${+el.dataset.end + 1}` : ''}` : m.clip.includes('#') ? m.clip : `${m.clip}#t=${m.t0 || 0},${m.t1 || ''}`;
    ($('#reel-view .thumb') || el.closest('.moment')?.querySelector('.thumb') || el).outerHTML = html`<video class="thumb" data-clip src="${src}" muted loop autoplay controls playsinline></video>`.s;
    fitMedia($('#reel-view video.thumb'));
  },
  'case-filt': el => { const k = el.dataset.k; S.filt[k] = k === 'platform' ? el.dataset.v : !S.filt[k]; drawPosts($('#case-body')); },
  'case-preview': reloadPreview,
  'case-mentions-run': el => busy(el, async () => {
    const { job } = await A.mentionsRun(S.slug), live = $('#mentions-live'), t0 = Date.now();
    const tick = setInterval(() => { if (live) live.textContent = `Searching the internet… ${Math.round((Date.now() - t0) / 1000)} s`; }, 1000);
    try { await new Promise((done, failed) => follow(job, ev => { if (ev.type === 'done') done(); else if (ev.type === 'error') failed(new Error(ev.message)); }, () => done())); }
    finally { clearInterval(tick); if (live) live.textContent = ''; }
    load($('#mentions-list'), 'Getting the mentions', () => A.mentions(S.slug), drawMentions);
  }, 'Searching…'),
  'case-mention': el => busy(el, async () => {
    const m = (S.mentions?.mentions || []).find(x => x.url === el.dataset.url); if (!m) return;
    const keep = el.dataset.k === 'true', next = m.keep === keep ? null : keep;
    await A.mentionKeep(S.slug, m.url, next); m.keep = next; drawMentions(S.mentions);
  }),
  'case-filter': el => { S.filter = el.dataset.k; S.chose = true; drawReel(); },
  'case-keep-day': el => busy(el, async () => {
    const todo = byDay(S.reel.filter(m => inFilter(m, S.filter || 'all'))).find(d => d.key === el.dataset.day)?.items.filter(m => m.id != null && !inReport(m)) || [];
    for (const m of todo) { await A.hit(S.slug, m.id, 'kept'); m.status = 'kept'; } // one at a time: gentle on the case file
    toast(`Kept ${many(todo.length, 'moment')}`); drawReel();
  }, 'Keeping…'),
  'case-keep-from': el => busy(el, async () => {
    const from = el.parentElement.querySelector('input[type=date]').value; if (!from) { toast('Pick a date first.'); return; }
    const r = await A.keepAccount(S.slug, el.dataset.url, true, from);
    drawAccounts(await A.keepAccounts(S.slug)); toast(`${r?.kept != null ? many(r.kept, 'post') : 'Everything'} from ${when(from)} on ${r?.kept === 1 ? 'is' : 'are'} in the report`); reloadPreview();
    load($('#report-kept'), 'Getting the kept moments', () => A.kept(S.slug), drawKept); }, 'Keeping…'),
  'case-keep-all': el => busy(el, async () => { const keep = el.dataset.keep === 'true'; await A.keepAccount(S.slug, el.dataset.url, keep, keep ? WHOLE : undefined);
    drawAccounts(await A.keepAccounts(S.slug)); toast(keep ? 'Every saved post from that account is in the report' : 'Those posts are out of the report again'); reloadPreview();
    load($('#report-kept'), 'Getting the kept moments', () => A.kept(S.slug), drawKept); }),
  'case-recheck': el => busy(el, async () => {
    const d = +el.dataset.d;
    try { drawRecheck(await A.setWatch(S.slug, d)); }
    catch (e) { if (e.status === 400) { toast('Monthly checks aren’t ready yet.'); return; } if (e.status === 409) { toast('Choose at least one of their accounts first.'); return; } throw e; }
    toast(d ? `Hunt will check this case again ${d === 30 ? 'every month' : 'every 3 months'}` : 'No more checks on this case');
  }),
  'case-kind': el => busy(el, async () => { const r = await A.reportKind(S.slug, el.dataset.k); S.kinds = { ...S.kinds, ...r, kind: r.kind || el.dataset.k }; drawKind(S.kinds); reloadPreview(); }),
  'case-download': el => busy(el, () => download(el)),
  'case-summary': el => busy(el, () => summary(el)),
});
