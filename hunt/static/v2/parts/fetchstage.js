// Fetch, while it runs: one dark stage that shows the work as it really happens. A lane per account (the job's
// `source` events: listing posts, pictures saved, done), all moving at once. A contact sheet of the pictures and video
// covers Hunt has saved so far, each at its own shape, newest first. GET /posts is a heavy call (every post and
// hit), so it is re-read only when the job says pictures came in, and at most once every 15 seconds. Scan
// beams over the ones in review (the job's `scan` counts: the share is real, which pictures it falls on is not known
// here). The sheet stays faded; a flagged moment (`hit`) comes out of it as one bright card in the middle, its picture
// with the sentence the server wrote for it, holds a moment and goes to the count. One card at a time. Nothing here
// is a guess at time left or at what a picture shows.
import { $, countTo, html, turn } from '../core.js';
import { brand, hasBrand, icon } from '../icons/index.js';
import { A, MOCK } from '../api.js';
import { profile, when } from '../state.js';
import { pulse } from './dither.js';

const MAX = 60, PER_READ = 24, SLOTS = 4, EVERY = MOCK ? 1500 : 15000; // tiles kept on the sheet, added per re-read, beams at once, least time between re-reads
export const markup = () => html`<div class="stage" id="case-live" hidden>
  <div class="stage-head"><p class="stage-now" id="case-live-text"></p>
    <p class="stage-sub" id="st-sub"></p><p class="stage-nums"><span><b id="st-saved">0</b>posts saved</span><span><b id="st-seen">0</b>reviewed</span><span class="found"><b id="st-found">0</b>moments</span></p></div>
  <ul class="lanes" id="st-lanes"></ul>
  <div class="sheet" id="st-sheet"></div>
  <div class="pop" id="st-pop" aria-live="polite"></div>
  <div class="progress"><i id="st-bar"></i></div></div>`;

export function start(root, { slug, thumbOf, fileUrl }) {
  const lanes = new Map(), tiles = new Map(), known = new Set(), sheet = $('#st-sheet', root), lanesEl = $('#st-lanes', root), popEl = $('#st-pop', root), queue = [];
  for (const old of document.querySelectorAll('body > .pop')) old.remove();
  document.body.append(popEl); // over the whole screen, not just the stage
  let found = 0, share = 0, busy = false, stopped = false, lastRead = 0, due = 0; const t0 = Date.now();
  lanesEl.innerHTML = sheet.innerHTML = popEl.innerHTML = '';

  function lane(ev) { // one account's line: its own words from the server (the note), and how far its pictures are
    const key = ev.source; if (!key) return;
    if (!lanes.has(key)) {
      const p = ev.seed ? profile(ev.seed) : null, site = p?.site || String(key).split(/[\s:@/]/)[0];
      lanesEl.insertAdjacentHTML('beforeend', html`<li class="lane"><span class="lane-ic">${hasBrand(site) ? brand(site, { size: 18 }) : icon('globe', { size: 18 })}</span><b>${p?.handle ? `@${p.handle}` : key}</b><span class="lane-note"></span><div class="lane-bar"><i></i></div></li>`.s);
      lanes.set(key, lanesEl.lastElementChild);
      if (Date.now() - t0 > 4000) turn(`Also reading ${p?.handle ? `@${p.handle}` : key}`); // an account that joined after the start
    }
    const el = lanes.get(key), failed = ev.status === 'failed', done = !!ev.status && ev.status !== 'running';
    el.className = `lane ${failed ? 'failed' : done ? 'done' : ev.total ? 'on' : 'on wait'}`;
    el.querySelector('.lane-note').textContent = failed ? 'Couldn’t be read' : ev.note ? ev.note.replace(/^./, c => c.toUpperCase()) : done ? 'Done' : '';
    el.querySelector('i').style.width = `${Math.round((done && !failed ? 1 : ev.total ? ev.saved / ev.total : 0) * 100)}%`;
  }
  function add(src, first) { // a picture onto the sheet, at its own shape once it has loaded
    if (!src) return null; if (tiles.has(src)) return tiles.get(src);
    const el = document.createElement('figure'), img = new Image(); el.className = 'tile-m'; img.alt = ''; img.decoding = 'async';
    img.addEventListener('load', () => { el.style.aspectRatio = `${img.naturalWidth} / ${img.naturalHeight}`; el.classList.add('in'); });
    img.addEventListener('error', () => { tiles.delete(src); el.remove(); });
    img.src = src; el.append(img); tiles.set(src, el); known.add(src);
    first ? sheet.prepend(el) : sheet.append(el);
    while (sheet.children.length > MAX) { const old = sheet.lastElementChild; old.remove(); for (const [k, v] of tiles) if (v === old) { tiles.delete(k); break; } }
    return el;
  }
  let popping = false;
  function pop() { // the next found moment, as one card: in, a hold (shorter when more are waiting), then away
    if (!root.isConnected) { popEl.remove(); return; }
    if (!$('#desk[hidden]')) { found += queue.length; queue.length = 0; countTo($('#st-found', root), found, 400); return; } // the card is for the wait before there's anything to look at; once she is in the list or the report it is only counted
    if (popping || popEl.firstChild || !queue.length) return;
    const { src, text, clip, what, site, date } = queue.shift(), hold = queue.length > 2 ? 900 : clip ? 3600 : 2200; popping = true;
    const size = (nw, nh) => { const k = Math.min(Math.min(520, innerWidth * .46) / (nw || 1), Math.min(innerHeight * .62, 560) / (nh || 1)); return [Math.round(nw * k), Math.round(nh * k)]; };
    const show = (pic, w, h, video) => { popping = false; // the card is the picture's own shape: sized from the picture itself, as large as fits
      popEl.innerHTML = html`<figure class="pop-card">${video ? html`<span class="shine"><video data-clip src="${clip}" poster="${src || ''}" muted loop autoplay playsinline width="${w}" height="${h}"></video></span>` : pic ? html`<span class="shine"><img src="${pic}" alt="" width="${w}" height="${h}"></span>` : ''}${text || what ? html`<figcaption>${text ? html`<p class="pop-say">${text}</p>` : ''}${what ? html`<p class="pop-what">${what}</p>` : ''}${site || date ? html`<p class="pop-meta">${site ? html`${brand(site, { size: 16 })}<span>${site}</span>` : ''}${date ? html`<time>${when(date)}</time>` : ''}</p>` : ''}</figcaption>` : ''}</figure>`.s;
      const card = popEl.firstChild;
      setTimeout(() => { card.classList.add('out'); setTimeout(() => { card.remove(); countTo($('#st-found', root), ++found, 400); $('#st-found', root).parentElement.classList.add('bump'); setTimeout(() => $('#st-found', root)?.parentElement.classList.remove('bump'), 500); pop(); }, 450); }, hold); };
    const still = () => { if (!src) return show('', 0, 0); const im = new Image(); im.onerror = () => show('', 0, 0); im.onload = () => show(src, ...size(im.naturalWidth, im.naturalHeight)); im.src = src; };
    if (!clip) return still(); // a video moment comes out as its clip, looping; a clip that won't load falls back to the picture
    const v = document.createElement('video'); v.muted = true; v.preload = 'metadata'; v.onerror = still; v.onloadedmetadata = () => show(src, ...size(v.videoWidth, v.videoHeight), true); v.src = clip;
  }
  function beams() { // the reviewed share of the sheet dimmed; the next few under a beam
    const n = Math.round(sheet.children.length * share);
    [...sheet.children].forEach((el, i) => { el.classList.toggle('seen', i < n); el.classList.toggle('scanning', share < 1 && share > 0 && i >= n && i < n + SLOTS); });
  }
  async function read() {
    if (busy || stopped || !root.isConnected) return; busy = true; lastRead = Date.now();
    try { let added = 0; for (const p of (await A.posts(slug)).posts || []) { const src = thumbOf(p); if (!src || known.has(src)) continue; if (added++ < PER_READ) add(src, true); else known.add(src); } beams(); }
    catch { /* the next read tries again */ } finally { busy = false; }
  }
  const readSoon = () => { if (!due && !stopped) due = setTimeout(() => { due = 0; read(); }, Math.max(0, lastRead + EVERY - Date.now())); }; // the job's events ask; this spaces the reads out
  read();

  return {
    event(ev) {
      if (ev.type === 'source') { lane(ev); if (ev.covers != null || ev.saved != null) readSoon(); }
      else if (ev.type === 'account') readSoon();
      else if (ev.type === 'lead' && ev.status !== 'nothing') turn(ev.text ? `New lead: ${ev.text}` : 'New lead from their posts');
      else if (ev.type === 'move' && ev.status === 'running') turn(`New lead: ${ev.text}`);
      else if (ev.type === 'scan' && ev.total) { share = Math.min(1, ev.checked / ev.total); beams(); }
      else if (ev.type === 'hit') {
        const src = ev.file ? fileUrl(ev.file) : ev.thumb, said = ev.said || (ev.quotes || [])[0]?.text, text = said ? `“${said}”` : ev.what || ev.sentence || '';
        add(src, true)?.classList.add('hit'); pulse(); queue.push({ src, text, clip: ev.clip || '', what: said ? ev.what || ev.sentence || '' : '', site: ev.platform || '', date: ev.posted_at || '' }); pop();
      }
      else if (ev.type === 'done' || ev.type === 'error') this.stop(ev.type === 'done');
    },
    stop(ok) { stopped = true; clearTimeout(due); if (ok) { share = 1; beams(); } else [...sheet.children].forEach(el => el.classList.remove('scanning')); },
  };
}
