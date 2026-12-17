// MediaPuller (#/tool/media, then #/tool/media/{slug}/{job}): profile links or @handles in, one start date, one button.
// Hunt reads every post since that date (POST /api/pull), shows each photo and video as a still with its platform, handle
// and full date, she ticks what she wants, and "Make the document" turns the ticked ones into the same court-style report
// and zip as Download (the picked posts are saved first: POST /api/cases/{slug}/picked).
import { $, $$, actions, busy, html, mount, toast, words } from '../core.js';
import { page } from '../shell.js';
import { brand, icon } from '../icons/index.js';
import { A, MOCK, follow } from '../api.js';
import { many } from '../state.js';

const SITES = [['tiktok', 'TikTok'], ['instagram', 'Instagram'], ['facebook', 'Facebook'], ['youtube', 'YouTube'], ['threads', 'Threads'], ['x', 'X (needs a login)']];  // X reads nothing logged out: last, and says so
const HOSTS = { 'tiktok.com': 'tiktok', 'instagram.com': 'instagram', 'facebook.com': 'facebook', 'fb.com': 'facebook', 'x.com': 'x',
  'twitter.com': 'x', 'youtube.com': 'youtube', 'threads.net': 'threads', 'threads.com': 'threads' };
const PROFILE = { tiktok: h => `https://www.tiktok.com/@${h}`, instagram: h => `https://www.instagram.com/${h}/`, facebook: h => `https://www.facebook.com/${h}`,
  x: h => `https://x.com/${h}`, youtube: h => `https://www.youtube.com/@${h}`, threads: h => `https://www.threads.net/@${h}` };
const NAME = Object.fromEntries(SITES);

let items = [], since = '', state = null; // items: [{site, handle}]; state: the pull once started

// One thing she typed or pasted: a profile link (its site from the address) or a handle (site unknown until she picks).
function parse(tok) {
  const t = tok.trim().replace(/[,;]+$/, ''); if (!t) return null;
  if (/\.[a-z]{2,}\//i.test(t) || /^https?:/i.test(t)) {
    try {
      const u = new URL(/^https?:/i.test(t) ? t : `https://${t}`), host = u.hostname.replace(/^(www|m|mobile)\./, '');
      const site = Object.entries(HOSTS).find(([h]) => host === h || host.endsWith(`.${h}`))?.[1] || null;
      const handle = u.pathname.split('/').filter(Boolean)[0]?.replace(/^@/, '') || '';
      return handle ? { site, handle, link: u.href } : null;
    } catch { return null; }
  }
  const handle = t.replace(/^[@＠]/, '');
  return /^[\w.-]{1,60}$/.test(handle) ? { site: null, handle } : null;
}
const add = text => {
  const got = String(text).split(/[\s,;]+/).map(parse).filter(Boolean);
  for (const g of got) if (!items.some(i => i.handle.toLowerCase() === g.handle.toLowerCase() && i.site === g.site)) items.push(g);
  return got.length;
};
const urlOf = i => i.link && i.site ? i.link : i.site ? PROFILE[i.site](i.handle) : null;

export async function render({ slug, job, stale }) {
  if (stale()) return;
  if (slug) return pulled(slug, job);
  mount(page(html`<section class="who start toolpage media-start">
    <h1 class="title">${words('MediaPuller')}</h1>
    <p class="facts">As many accounts as you like.</p>
    <p class="m-sites-row">${['instagram', 'tiktok', 'facebook', 'youtube', 'threads'].map(k => brand(k, { size: 18 }))}<span class="site-off">${brand('x', { size: 18 })}<small>(needs a login)</small></span></p>
    <form class="hunt-form" data-media-form novalidate><div class="ask">
      <div class="chip-box media-box" id="m-box"><span id="m-chips"></span>
        <input name="add" placeholder="${items.length ? 'Add another' : 'Paste links or @handles'}" autocomplete="off" aria-label="Profile links or @handles"></div>
      <div class="ask-row"><div class="quiet-acts"><label class="quiet-act since-act">${icon('clock', { size: 17 })}<span class="t">Since</span><input type="date" name="since" value="${since}" required aria-label="Start from"></label></div>
        <button class="btn primary go big" type="submit">Pull media</button></div></div>
    </form><div class="m-recent" id="m-recent"></div></section>`, { back: '#/fetch' }));
  paint(); recent();
  const box = $('[data-media-form] [name=add]');
  // A space, comma or semicolon ends a chip however it got into the box (typed, dictated, inserted by a tool): everything
  // before the last separator becomes chips, what follows it stays to keep typing. Enter commits the rest.
  box.addEventListener('input', () => { const m = box.value.match(/^([\s\S]*[\s,;])([^\s,;]*)$/);
    if (m) { if (m[1].trim()) { add(m[1]); paint(); } box.value = m[2]; } }); // a lone separator is dropped
  box.addEventListener('keydown', e => { if (e.key === 'Enter' && box.value.trim()) { e.preventDefault(); if (add(box.value)) { box.value = ''; paint(); } }
    if (e.key === 'Backspace' && !box.value && items.length) { items.pop(); paint(); } });
  box.addEventListener('paste', e => { const t = e.clipboardData.getData('text'); if (add(t)) { e.preventDefault(); paint(); } });
  box.addEventListener('blur', () => { if (box.value.trim() && add(box.value)) { box.value = ''; paint(); } });
  $('[data-media-form] [name=since]').addEventListener('change', e => { since = e.target.value; });
  $('[data-media-form]').addEventListener('submit', e => { e.preventDefault(); start(e.submitter || $('[data-media-form] [type=submit]')); });
}

function paint() {
  $('#m-chips').innerHTML = items.map((i, n) => html`<span class="vchip mchip ${i.site ? '' : 'no-site'}">${i.site ? brand(i.site, { size: 18 }) : icon('at-sign', { size: 16, opacity: .6 })}<b>@${i.handle}</b>
    ${i.site ? '' : html`<span class="which">Which site?${SITES.map(([k, label]) => html`<button type="button" class="site-pick" data-act="media-site" data-i="${n}" data-k="${k}" aria-label="${label}" title="${label}">${brand(k, { size: 18 })}</button>`)}</span>`}
    <button type="button" data-act="media-drop" data-i="${n}" aria-label="Remove @${i.handle}">${icon('x', { size: 14 })}</button></span>`).map(c => c.s).join('');
  const box = $('[data-media-form] [name=add]'); if (box) box.placeholder = items.length ? 'Add another' : 'Paste links or @handles';
}

async function start(btn) {
  const box = $('[data-media-form] [name=add]'); if (box.value.trim()) { add(box.value); box.value = ''; paint(); }
  since = $('[data-media-form] [name=since]').value;
  if (!items.length) { toast('Add at least one profile link or @handle.'); return box.focus(); }
  if (items.some(i => !i.site)) { toast('Pick a site for each @handle.'); return $('.mchip.no-site .site-pick')?.focus(); }
  if (!since) { toast('Pick the date Hunt starts from.'); return $('[data-media-form] [name=since]').focus(); }
  await busy(btn, async () => {
    const r = await A.pull({ links: items.map(urlOf), since });
    if (r.skipped?.length) toast(`Skipped ${r.skipped.length === 1 ? 'one link' : `${r.skipped.length} links`} Hunt can’t read: ${r.skipped.join(', ')}`);
    items = [];
    location.hash = `#/tool/media/${encodeURIComponent(r.slug)}${r.job ? `/${encodeURIComponent(r.job)}` : ''}`;
  }, 'Starting…');
}

// --- After the button: the stills, as they come in ------------------------------------------------------------------
const evidence = (slug, f) => f ? `/evidence/${encodeURIComponent(slug)}/${encodeURIComponent(String(f).replace(/\\/g, '/').split('/').pop())}` : '';
const fullDate = d => d ? new Date(d).toLocaleString('en-US', { weekday: 'short', month: 'long', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : 'Date not shown';
const longDay = d => new Date(`${d}T12:00:00`).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' });

async function pulled(slug, job) {
  state = { slug, job, posts: [], picked: new Set(), live: job && !MOCK ? 'Reading their posts…' : '', done: !job, made: null, pdf: null, since: '' };
  mount(page(html`<section class="media media-out">
    <h1 class="title m-home"><a href="#/tool/media" title="A new pull">${words('MediaPuller')}</a></h1>
    <div class="m-who-row" id="m-who-row"></div>
    <p class="lead" id="m-sub"></p>
    <div class="media-bar"><span id="m-count" class="m-count"></span>
      <button class="btn" type="button" data-act="media-all">Select all</button><button class="btn" type="button" data-act="media-none">Select none</button>
      <span class="grow"></span><span id="m-made"></span>
      <button class="btn primary big" type="button" data-act="media-make" id="m-make">${icon('file-text', { size: 18 })} Make the document</button></div>
    <div id="m-grid" class="m-grid" aria-live="polite"></div></section>`, { back: '#/tool/media' }));
  try { const p = await A.picked(slug); state.since = p.since || ''; if (p.posts) state.picked = new Set(p.posts.map(([id, i]) => `${id}:${i}`)); } catch { /* a case from before this tool */ }
  await refresh();
  if (job && (!MOCK || /^mock-pull-/.test(job))) {
    let last = 0;
    follow(job, ev => {
      if (ev.type === 'source' && ev.status === 'private') { const pr = ev.profile || ev; (state.priv ||= []).push({ site: ev.source || '', handle: pr.handle || ev.handle || ev.seed || '', name: pr.name || '', bio: pr.bio || '', photo: pr.photo || pr.picture || pr.avatar || '', note: ev.note || '' }); state.live = ''; refresh(); return; } // posts only for people it accepts, and Hunt never follows anyone
      if (ev.type === 'source' && ev.note) { state.live = `${ev.source}: ${ev.note}`; state.liveAt = Date.now(); }
      if (ev.type === 'stage' && ev.stage === 'done') { state.done = true; state.live = ''; }
      if (ev.type === 'error') { state.done = true; state.live = ev.message || 'The read stopped.'; }
      if (Date.now() - last > 2500 || state.done) { last = Date.now(); refresh(); } else sub();
    }, () => { state.done = true; refresh(); });
  } else { state.done = true; sub(); }
}

// One tile per photo or video (GET /api/cases/{slug}/stills): a post of several gives one per item, each ticked on its own.
const key = t => `${t.post_id}:${t.item}`;
async function refresh() {
  let failed = ''; // a read that failed is not "no photos": it gets its own message and a way to try again
  const d = await A.stills(state.slug).catch(e => { failed = e.status === 404 ? '' : e.message || 'Hunt couldn’t get these.'; return { stills: [] }; }); state.failed = failed;
  const fresh = !state.posts.length;
  state.since = d.since || state.since; state.accounts = d.accounts || state.accounts || [];
  state.posts = (d.stills || []).sort((a, b) => String(b.posted_at || '').localeCompare(String(a.posted_at || '')) || a.item - b.item);
  if (fresh && !state.picked.size) state.picked = new Set(state.posts.map(key)); // everything ticked to start: she unticks
  draw();
}

function sub() {
  const who = $('#m-who-row'), sig = JSON.stringify(state.accounts || []); if (who && who.dataset.sig !== sig) { who.dataset.sig = sig; who.innerHTML = (state.accounts || []).map(a => html`<span class="m-acct"><span class="m-acct-pic">${a.pic ? html`<img src="${a.pic}" alt="">` : (a.handle || '?').slice(0, 1).toUpperCase()}</span><b>@${a.handle}</b>${a.last_before ? html` <span class="muted">last update ${longDay(a.last_before)}, before your start date</span>` : ''}</span>`.s).join(''); } /* an account with nothing since her date: its newest post's date */
  const accounts = [...new Set(state.posts.map(t => `@${t.handle}`))].join(' · ');
  const live = state.posts.length || state.done ? state.live : ''; // while only the wait line shows, it already says this
  $('#m-sub').textContent = [accounts, state.since && `since ${longDay(state.since)}`, live].filter(Boolean).join('  ·  ');
  $('#m-count').textContent = `${state.picked.size} of ${many(state.posts.length, 'item')} selected`;
  const make = $('#m-make'); if (make) { make.disabled = !state.picked.size; make.title = ''; } // saved media is enough
}

// While she waits: one centred line that changes (Hunt's own news first, then on-brand lines) over a bar that creeps
// toward the end and fills when the read is done
const LINES = ['Picking up the trail…', 'Sniffing out their posts…', 'Following the tracks…', 'Pulling photos and videos…', 'Lining them up by date…', 'Almost there…'];
let ticker = null, began = 0;
function tick() {
  const bar = $('#m-bar'); if (!bar) { clearInterval(ticker); ticker = null; return; }
  if (!began) began = Date.now();
  const step = () => { const b = $('#m-bar'), l = $('#m-load-line'); if (!b) { clearInterval(ticker); ticker = null; return; }
    const s = (Date.now() - began) / 1000; b.parentElement.classList.toggle('waiting', !state.done); b.style.width = state.done ? '100%' : ''; // nothing in yet: the bar only moves, it never claims to be nearly full
    const news = state.live && !/^Reading their posts/.test(state.live) ? state.live.replace(/^(\w+): /, '$1 · ') : '';
    const want = s > 40 ? (news ? `Still waiting · ${news}` : 'Still waiting for their posts. Some sites answer slowly.') : news || LINES[Math.floor(s / 3.5) % LINES.length];
    if (l && l.textContent !== want) { l.classList.remove('in'); void l.offsetWidth; l.textContent = want; l.classList.add('in'); } };
  step(); ticker ||= setInterval(step, 400);
}
// Nothing visible on an account: said as what was seen, never as a finding about the account
// alleged, so it is never called private), with the public bits kept (picture, name, bio) and a way back
const privateNote = () => html`<div class="m-private" role="alert">${state.priv.map(p => html`<div class="m-priv-who"><span class="m-priv-pic">${p.photo ? html`<img src="${p.photo}" alt="">` : brand(p.site, { size: 34, opacity: .5 })}</span>
    <span><b>${p.name || `@${p.handle}`}</b>${p.name && p.handle ? html`<small>@${p.handle}${p.site ? ` on ${p.site}` : ''}</small>` : ''}${p.bio ? html`<small class="m-priv-bio">${p.bio}</small>` : ''}</span></div>`)}
  <h2>No visible content is available, which may be due to privacy settings.</h2>
  <a class="btn big" href="#/tool/media">${icon('arrow-left', { size: 18 })} Back</a></div>`;
const mmss = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;
function draw() {
  sub();
  $('#m-grid').innerHTML = (state.posts.length ? state.posts.map(t => {
    const still = t.thumb || evidence(state.slug, t.file), on = state.picked.has(key(t)), clip = t.clip || evidence(state.slug, t.video);
    const label = `the ${t.kind}${t.of > 1 ? ` ${t.item + 1} of ${t.of}` : ''} posted ${fullDate(t.posted_at)}`;
    return html`<div class="m-tile ${on ? 'on' : ''}">
      <label class="m-check"><input type="checkbox" ${on ? 'checked' : ''} data-act="media-tick" data-k="${key(t)}" aria-label="Select ${label}"></label>
      <button type="button" class="m-still" data-act="${clip ? 'media-open' : 'media-flip'}" data-k="${key(t)}" aria-label="${clip ? `Play ${label} and choose its frame` : `Select ${label}`}">
        ${clip ? html`<video class="m-vid" muted loop playsinline preload="none" poster="${still}" data-src="${clip}"></video>`
          : still ? html`<img src="${still}" alt="" loading="lazy">` : html`<span class="m-none">${brand(t.platform, { size: 34, opacity: .4 })}<small>No still for this ${t.kind}</small></span>`}
        ${t.kind === 'video' ? html`<span class="m-play">${icon('video', { size: 18 })}</span>` : ''}${t.of > 1 ? html`<span class="m-of">${t.item + 1} of ${t.of}</span>` : ''}</button>
      <span class="m-meta"><span class="m-who">${brand(t.platform, { size: 16 })}@${t.handle}</span><time>${fullDate(t.posted_at)}</time>
        ${t.frame != null ? html`<span class="m-frame">Frame at ${mmss(t.frame)}</span>` : ''}</span></div>`.s;
  }).join('') : state.priv?.length ? privateNote().s : state.failed ? html`<div class="oops" role="alert"><p>Hunt couldn’t get these. <span>${state.failed}</span></p><button class="btn" type="button" data-act="media-again">Try again</button></div>`.s : state.done ? html`<div class="empty">No photos or videos since that date.</div>`.s : html`<div class="m-load" role="status">
      <div class="m-load-line" id="m-load-line">${state.live || LINES[0]}</div><div class="m-bar"><i id="m-bar"></i></div></div>`.s);
  $('.media-out')?.classList.toggle('loading', !state.done && !state.posts.length && !state.priv?.length);
  if (state.posts.length && state.priv?.length && !$('#m-priv')) $('#m-grid').insertAdjacentHTML('beforebegin', html`<p class="m-priv-line" id="m-priv" role="status">${state.priv.map(p => `@${p.handle}`).join(', ')}: no visible content is available, which may be due to privacy settings.</p>`.s);
  playOnScreen(); tick();
}

// Video tiles loop, muted, only while on screen and at most PLAYING at once, loaded only when first seen (her laptop)
const PLAYING = 6;
let seen = null;
function playOnScreen() {
  if (seen) seen.disconnect();
  seen = new IntersectionObserver(entries => {
    for (const e of entries) {
      const v = e.target;
      if (e.isIntersecting && $$('.m-vid').filter(x => !x.paused).length < PLAYING) { if (!v.src) v.src = v.dataset.src; v.play().catch(() => {}); }
      else if (!e.isIntersecting) v.pause();
    }
  }, { threshold: .4 });
  $$('.m-vid').forEach(v => seen.observe(v));
}

// One video big over a filmstrip of its frames, like the iPhone's trim view: drag anywhere on the strip and the white
// playhead and the picture follow; arrow keys step a frame. "Use this frame" sets the document's picture.
function openVideo(t) {
  const old = $('#m-view'); if (old) old.close();
  const src = t.clip || evidence(state.slug, t.video);
  document.body.insertAdjacentHTML('beforeend', html`<dialog class="m-view" id="m-view" aria-label="Choose the frame">
    <div class="m-stage"><video id="m-big" muted playsinline preload="auto" src="${src}"></video><span class="m-wait" id="m-wait">Getting the video ready…</span></div>
    <div class="m-film" id="m-film"><canvas id="m-strip"></canvas><span class="m-head" id="m-head"></span>
      <input id="m-t" class="m-range" type="range" min="0" max="1" step="0.04" value="${t.frame || 0}" aria-label="Time in the video"></div>
    <p class="m-when"><b id="m-at">${mmss(t.frame || 0)}</b><span id="m-len"></span> · ${brand(t.platform, { size: 15 })} @${t.handle} · ${fullDate(t.posted_at)}</p>
    <div class="m-acts"><button class="btn big" type="button" data-act="media-close">Cancel</button>
      <button class="btn primary go big" type="button" data-act="media-use" data-k="${key(t)}">Use this frame</button></div></dialog>`.s);
  const d = $('#m-view'), v = $('#m-big'), r = $('#m-t'), film = $('#m-film'), head = $('#m-head');
  let dur = 0;
  const show = at => { at = Math.max(0, Math.min(dur || 0, at)); r.value = at; head.style.left = `${dur ? at / dur * 100 : 0}%`; $('#m-at').textContent = mmss(at);
    if (dur) { v.pause(); v.fastSeek && Math.abs(v.currentTime - at) > 1 ? v.fastSeek(at) : (v.currentTime = at); } };
  const ready = () => { if (dur || !isFinite(v.duration) || !v.duration) return; dur = v.duration; r.max = dur.toFixed(2); $('#m-len').textContent = ` / ${mmss(dur)}`;
    $('#m-wait').remove(); film.classList.add('ready'); show(t.frame || 0); strip(src, dur); };
  v.addEventListener('loadedmetadata', ready); v.addEventListener('durationchange', ready);
  v.addEventListener('error', () => { const w = $('#m-wait'); if (w) w.textContent = 'This video won’t play here. Try again in a minute.'; });
  const at = e => { const b = film.getBoundingClientRect(); return (e.clientX - b.left) / b.width * dur; };
  film.addEventListener('pointerdown', e => { if (!dur) return; film.setPointerCapture(e.pointerId); film.classList.add('drag'); show(at(e)); });
  film.addEventListener('pointermove', e => { if (film.hasPointerCapture(e.pointerId)) show(at(e)); });
  film.addEventListener('pointerup', () => film.classList.remove('drag'));
  r.addEventListener('input', () => show(+r.value));
  d.addEventListener('close', () => d.parentNode && d.parentNode.removeChild(d));
  d.showModal(); r.focus();
}
// the strip's pictures: a second, hidden copy of the clip seeks to evenly spaced times and each frame is drawn in turn
async function strip(src, dur) {
  const cv = $('#m-strip'); if (!cv) return;
  const w = cv.clientWidth, h = cv.clientHeight, dpr = devicePixelRatio || 1; cv.width = w * dpr; cv.height = h * dpr;
  const g = cv.getContext('2d'), s = Object.assign(document.createElement('video'), { muted: true, preload: 'auto', src, playsInline: true });
  await new Promise(ok => { s.addEventListener('loadeddata', ok, { once: true }); s.addEventListener('error', ok, { once: true }); });
  if (!s.videoWidth) return;
  const tw = h * s.videoWidth / s.videoHeight, n = Math.max(4, Math.ceil(w / tw));
  for (let i = 0; i < n; i++) {
    if (!cv.isConnected) return;
    await new Promise(ok => { s.addEventListener('seeked', ok, { once: true }); s.currentTime = Math.min(dur - .05, (i + .5) * dur / n); });
    g.drawImage(s, i * w / n * dpr, 0, (w / n + 1) * dpr, h * dpr);
  }
  s.removeAttribute('src'); s.load();
}

Object.assign(actions, {
  'media-ai': el => busy(el, async () => { const { job } = await A.investigate(el.dataset.slug); // the review starts; she lands on its moments
    location.hash = `#/case/${encodeURIComponent(el.dataset.slug)}/reel${job ? `/${encodeURIComponent(job)}` : ''}`; }, 'Starting…'),
  'media-remove': el => { if (!el.classList.contains('sure')) { el.classList.add('sure'); el.innerHTML = 'Remove'; return; } // a second click removes: to the Trash, restorable
    busy(el, async () => { await A.removeCase(el.dataset.slug); toast('Removed.'); recent(); }, '…'); },
  'media-site': el => { const i = items[+el.dataset.i]; if (i) { i.site = el.dataset.k; paint(); } },
  'media-drop': el => { items.splice(+el.dataset.i, 1); paint(); $('[data-media-form] [name=add]')?.focus(); },
  'media-flip': el => { const box = el.closest('.m-tile').querySelector('input'); box.checked = !box.checked; actions['media-tick'](box); },
  'media-open': el => { const t = state.posts.find(x => key(x) === el.dataset.k); if (t) openVideo(t); },
  'media-again': () => { state.failed = ''; refresh(); },
  'media-close': () => { const d = $('#m-view'); if (d) d.close(); },
  'media-use': el => busy(el, async () => {
    const t = state.posts.find(x => key(x) === el.dataset.k), at = +$('#m-t').value;
    await A.frame(state.slug, { post_id: t.post_id, item: t.item, t: at });
    t.frame = at; state.picked.add(key(t)); $('#m-view').close(); draw();
    toast(`The document shows this ${t.kind} at ${mmss(at)}`);
  }),
  'media-tick': el => { const k = el.dataset.k; el.checked ? state.picked.add(k) : state.picked.delete(k); el.closest('.m-tile').classList.toggle('on', el.checked); sub(); },
  'media-all': () => { state.picked = new Set(state.posts.map(key)); draw(); },
  'media-none': () => { state.picked = new Set(); draw(); },
  'media-make': el => busy(el, async () => {
    await A.picked(state.slug, [...state.picked].map(k => k.split(':').map(Number)));
    let started; try { started = await A.startDownload(state.slug); } catch (e) { if (e.status !== 409) throw e; toast('Hunt is still saving their media. Try again in a moment.'); return; } // the engine takes one job per case at a time
    const { job } = started, wait = making();
    try {
      await new Promise((ok, no) => follow(job, ev => {
        if (ev.type === 'stage' && ev.stage === 'pdf' && ev.url) { state.pdf = ev.url; wait.close(); openDoc(); } // the PDF first, the zip packs behind it
        else if (ev.type === 'stage' && ev.text && ev.stage !== 'ready') wait.say(ev.text);
        if (ev.type === 'stage' && ev.stage === 'ready') { state.made = ev.url; zipReady(); ok(); }
        if (ev.type === 'error') no(new Error(ev.message || 'The document didn’t finish.'));
      }, no));
    } finally { wait.close(); }
    $('#m-made').innerHTML = html`<button class="btn primary go big" type="button" data-act="media-doc">${icon('file-text', { size: 18 })} Open the document</button>
      <a class="btn big" href="${state.made}" download>${icon('download', { size: 18 })} Original photos and videos</a>`.s;
    el.remove(); // the document takes its place
  }, 'Starting…'),
  'media-doc': () => openDoc(),
  'media-doc-close': () => $('#m-doc')?.close(),
});
export { NAME, parse };

// While the document is made: the pull's own wait look over the whole screen, one line from the job's stage over a pink
// bar that creeps forward
function making() { // a quick document (screenshots shot ahead) never flashes it: it fades in only after a moment, fills and fades out
  document.body.insertAdjacentHTML('beforeend', html`<div class="m-making" id="m-making" role="status" aria-live="polite"><div class="m-load">
    <div class="m-load-line" id="m-make-line">Making the document…</div><div class="m-bar"><i id="m-make-bar"></i></div></div></div>`.s);
  const box = $('#m-making'), t0 = Date.now(), show = setTimeout(() => box?.classList.add('on'), 700);
  const bar = setInterval(() => { const b = $('#m-make-bar'); if (b) b.style.width = `${Math.min(92, 100 * (1 - Math.exp(-(Date.now() - t0) / 8000)))}%`; }, 300);
  return {
    say: text => { const l = $('#m-make-line'); if (l && l.textContent !== text) { l.classList.remove('in'); void l.offsetWidth; l.textContent = text; l.classList.add('in'); } },
    close: () => { clearTimeout(show); clearInterval(bar); if (!box?.isConnected) return;
      if (!box.classList.contains('on')) return box.remove();
      const b = $('#m-make-bar'); if (b) b.style.width = '100%'; box.classList.add('out'); setTimeout(() => box.remove(), 350); },
  };
}
// The finished document, big, the moment its PDF is printed: Download PDF at once, the zip once it's packed
function openDoc() {
  $('#m-doc')?.close();
  document.body.insertAdjacentHTML('beforeend', html`<dialog class="m-doc" id="m-doc" aria-label="The document">
    <iframe src="${MOCK ? state.pdf : `${state.pdf}?view=1#view=FitH`}" title="The document"></iframe>
    <button class="icon-btn m-doc-x" type="button" data-act="media-doc-close" aria-label="Close">${icon('x', { size: 20 })}</button>
    <div class="m-doc-bar"><a class="btn primary go big m-doc-get" href="${state.pdf}" download>${icon('download', { size: 22 })} Download PDF</a>
      <span id="m-doc-zip">${zipLink()}</span></div></dialog>`.s);
  const d = $('#m-doc'); d.addEventListener('close', () => { d.remove(); ($('[data-act="media-doc"]') || $('[data-act="media-make"]:not(:disabled)') || $('#main'))?.focus({ preventScroll: true }); }); d.showModal(); // closing puts the keyboard back on the button that opens it (the make button is disabled while the zip packs: it can't take focus)
}
const zipLink = () => state.made != null ? html`<a class="btn big" href="${state.made}" download>${icon('download', { size: 18 })} Original photos and videos (zip)</a>`
  : html`<button class="btn big" type="button" disabled>${icon('download', { size: 18 })} Packing the photos and videos…</button>`;
function zipReady() { const z = $('#m-doc-zip'); if (z) z.innerHTML = zipLink().s; }

// Under the box: her last three pulls, with what each got, to open, remove, or hand to the AI Investigator
async function recent() {
  const el = $('#m-recent'); if (!el) return;
  const mine = ((await A.cases().catch(() => [])) || []).filter(c => c.type === 'media').sort((a, b) => (b.created || '').localeCompare(a.created || '')).slice(0, 3);
  const got = await Promise.all(mine.map(c => A.stills(c.slug).then(d => d.stills || []).catch(() => [])));
  if (!$('#m-recent')) return;
  const count = (n, one) => `${n.toLocaleString('en-US')} ${one}${n === 1 ? '' : 's'}`;
  el.innerHTML = mine.length ? html`<h2>Recent pulls</h2>${mine.map((c, i) => { const s = got[i], v = s.filter(x => x.kind === 'video').length;
    const sites = [...new Set(s.map(x => x.platform).filter(Boolean))];
    return html`<div class="m-pull">${c.pics?.length ? html`<span class="hc-pics">${c.pics.slice(0, 3).map(src => html`<img src="${src}" alt="" loading="lazy">`)}</span>` : html`<span class="hc-pics"><i>${icon('user', { size: 18 })}</i></span>`}
      <a class="m-pull-main" href="#/tool/media/${encodeURIComponent(c.slug)}"><b>${c.label}<span class="m-sites">${sites.map(k => brand(k, { size: 15 }))}</span></b>
      <span>${count(s.length - v, 'photo')} · ${count(v, 'video')}${c.created ? ` · ${new Date(`${c.created.slice(0, 10)}T12:00`).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' })}` : ''}</span></a>
      <button class="btn m-ai" type="button" data-act="media-ai" data-slug="${c.slug}" title="Send to the AI Investigator">${icon('sparkles', { size: 14 })} AI</button>
      <button class="m-x" type="button" data-act="media-remove" data-slug="${c.slug}" aria-label="Remove ${c.label}" title="Remove">${icon('x', { size: 18 })}</button></div>`; })}`.s : '';
}
