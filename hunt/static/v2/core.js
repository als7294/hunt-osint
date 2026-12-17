import { pulse } from './parts/dither.js';
// Shared by every screen. Anything from a profile, post or file is untrusted: it only reaches the page through
// html`…`, which escapes every interpolated value. No inline handlers (the CSP blocks them): use data-act.
export class Raw { constructor(s) { this.s = s; } }
export const raw = s => new Raw(String(s));
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export const fmt = v => v instanceof Raw ? v.s : Array.isArray(v) ? v.map(fmt).join('') : v == null || v === false ? '' : esc(v);
export const html = (strs, ...vals) => raw(strs.reduce((o, s, i) => o + s + (i < vals.length ? fmt(vals[i]) : ''), ''));
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export const mount = content => { document.getElementById('app').innerHTML = content.s; };

// what a bare HTTP status means, in words
const PLAIN = { 401: 'Sign in again to keep going.', 403: 'Hunt isn’t allowed to do that.', 404: 'That isn’t there any more.', 413: 'That file is too big.',
  429: 'Too many at once. Try again in a minute.', 500: 'Something broke on Hunt’s side. Try again.', 502: 'Hunt is restarting. Try again in a moment.',
  503: 'Hunt is restarting. Try again in a moment.', 504: 'Hunt took too long to answer. Try again.' };
export async function api(path, { method = 'GET', body, form } = {}) {
  const opts = { method, credentials: 'same-origin', headers: {} };
  if (form) opts.body = form;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers['Content-Type'] = 'application/json'; }
  let r; try { r = await fetch(path, opts); } catch { throw Object.assign(new Error('Hunt isn’t answering right now. It may be restarting; your work is saved.'), { status: 0 }); } // no answer at all: the server is down or the connection is
  const data = (r.headers.get('content-type') || '').includes('json') ? await r.json() : await r.text();
  const said = data?.error || data?.detail || '';
  if (!r.ok) throw Object.assign(new Error(/not signed in/i.test(said) ? 'You’re signed out. Open Hunt again from your sign-in link.' : said || PLAIN[r.status] || `Something went wrong (${r.status}). Try again.`), { status: r.status, signedOut: /not signed in/i.test(said) });
  return data;
}

// A job's events, replayed from the start and then live. The stream is closed on done/error, when the screen changes
// (leave()), and after a few failed reconnects, so a finished or vanished job never reconnects forever.
const open = new Set();
export function follow(url, onEvent, onerror, { keep = false } = {}) { // keep: outlives the screen (the live panel)
  const es = new EventSource(url); let fails = 0; if (!keep) open.add(es);
  const stop = () => { es.close(); open.delete(es); };
  es.onmessage = e => { fails = 0; try { const ev = JSON.parse(e.data); onEvent(ev); if (ev.type === 'done' || ev.type === 'error') stop(); } catch (err) { console.error(err); } };
  es.onerror = () => { if (++fails >= 3 || es.readyState === 2) { stop(); onerror?.(); } };
  return { close: stop };
}
export const leave = () => { open.forEach(es => es.close()); open.clear(); };

export function toast(msg, ms = 3200) {
  const t = document.createElement('div'); t.className = 'toast'; t.setAttribute('role', 'status'); t.textContent = msg;
  t.style.bottom = `${[...document.querySelectorAll('.toast')].reduce((y, o) => y + o.offsetHeight + 10, 28)}px`; // above any still showing
  document.body.appendChild(t); setTimeout(() => t.remove(), ms);
}
export const fail = e => { console.error(e); toast(e.message || String(e)); };

// load(el, 'Getting the posts', fetcher, draw): a progress line while it loads (with the seconds it has taken), then
// draw(data); on failure a plain message and Retry. Replaces every bare "Loading…".
export async function load(el, what, fetcher, draw) {
  const t0 = Date.now();
  el.innerHTML = html`<div class="loading" role="status"><div class="bar"><i></i></div><span>${what}…</span></div>`.s;
  const tick = setInterval(() => { const s = el.querySelector('.loading span'); if (s) s.textContent = `${what}… ${Math.round((Date.now() - t0) / 1000)} s`; else clearInterval(tick); }, 1000);
  try { const data = await fetcher(); clearInterval(tick); if (el.isConnected) draw(data); return data; }
  catch (e) {
    clearInterval(tick); console.error(e);
    if (!el.isConnected) return;
    el.innerHTML = html`<div class="oops"><p>${e.status === 404 ? 'This part isn’t ready yet.' : 'Hunt couldn’t get this.'} <span>${e.message}</span></p><button class="btn" type="button">Try again</button></div>`.s;
    el.querySelector('button').addEventListener('click', () => load(el, what, fetcher, draw));
  }
}

// busy(button, work): the button is disabled, with a label, until its request ends. Stops double-fires.
export async function busy(btn, work, label) {
  if (btn.disabled) return;
  const was = btn.innerHTML; btn.disabled = true; btn.setAttribute('aria-busy', 'true');
  if (label) btn.textContent = label;
  try { return await work(); } catch (e) { fail(e); } finally { if (btn.isConnected) { btn.disabled = false; btn.removeAttribute('aria-busy'); btn.innerHTML = was; } }
}

// Clicks: an element with data-act="name" calls actions.name(el, event). Prefix names with the screen.
export const actions = {};
document.addEventListener('click', e => {
  const el = e.target.closest('[data-act]'); if (!el) return;
  const fn = actions[el.dataset.act]; if (fn) { if (el.tagName === 'BUTTON') e.preventDefault(); fn(el, e); }
});

// Re-order animation (FLIP): call before a redraw, run the returned function after it.
export function flip(root, sel = '[data-key]') {
  const before = new Map($$(sel, root).map(n => [n.dataset.key, n.getBoundingClientRect().top]));
  return () => $$(sel, root).forEach(n => {
    const was = before.get(n.dataset.key); if (was == null) return;
    const dy = was - n.getBoundingClientRect().top; if (!dy) return;
    n.animate([{ transform: `translateY(${dy}px)` }, { transform: 'none' }], { duration: 420, easing: 'cubic-bezier(.16,1,.3,1)' });
  });
}
export const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

// A headline whose words rise in one after another: the one orchestrated moment a screen gets when it opens
export const words = text => raw(String(text).split(/\s+/).filter(Boolean).map((w, i) => `<span class="w"><span style="--i:${i}">${esc(w)}</span></span>`).join(' '));
// A number that counts up to its new value instead of jumping (a hidden tab or reduced motion: it just shows the value)
export function countTo(el, to, ms = 600) {
  if (!el) return; const from = +(el.dataset.n || 0), show = v => { el.textContent = Math.round(v).toLocaleString('en-US'); };
  el.dataset.n = to;
  if (from === to || document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) return show(to);
  const t0 = performance.now(), step = t => { const k = Math.min(1, (t - t0) / ms); show(from + (to - from) * (1 - (1 - k) ** 3)); if (k < 1 && el.isConnected && +el.dataset.n === to) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
// A status line that just changed: the new words resolve into place left to right through a few placeholder marks
export function decode(el, text, ms = 420) {
  if (!el || el.dataset.txt === text) return; el.dataset.txt = text;
  if (document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) { el.textContent = text; return; }
  const marks = '·:+/×', t0 = performance.now(), step = t => {
    if (el.dataset.txt !== text || !el.isConnected) return;
    const k = Math.min(1, (t - t0) / ms), n = Math.floor(text.length * k);
    el.textContent = k < 1 ? text.slice(0, n) + [...text.slice(n, n + 5)].map(c => c === ' ' ? ' ' : marks[Math.random() * marks.length | 0]).join('') : text;
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
// Hunt found a clue worth following and is changing course: one line at the top of the screen for a moment, a ring
// through the background, and the `turning` class on whichever live view is showing so its own lines react.
// `text` says what the clue is, in the server's or her own words; nothing here guesses at what it will find.
let turnT = 0;
export function turn(text) {
  document.querySelector('.turn')?.remove(); clearTimeout(turnT);
  const el = document.createElement('div'); el.className = 'turn'; el.setAttribute('role', 'status');
  el.innerHTML = html`<span class="turn-arrow" aria-hidden="true"></span><span>${text}</span>`.s; document.body.appendChild(el);
  for (const v of document.querySelectorAll('.hunt-stage:not([hidden]), .stage:not([hidden])')) { v.classList.remove('turning'); void v.offsetWidth; v.classList.add('turning'); }
  pulse(); turnT = setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 400); }, 2600);
}

// A video moment is shown as its clip on a loop, silent: never a still frame (only the report keeps stills). `clip` is
// the kept clip itself, or the saved video with a #t=start,end fragment; `loop` ignores that end, so past it the clip
// is sent back to its start. clipTag(m, cls, more): the tag. lazy clips (the small ones in a list) play only on screen.
const span = v => { const m = /#t=([\d.]+)(?:,([\d.]+))?/.exec(v.getAttribute('src') || ''); return m ? [+m[1], m[2] ? +m[2] : Infinity] : null; };
document.addEventListener('timeupdate', e => { const v = e.target; if (!v.matches?.('video[data-clip]')) return;
  const s = span(v); if (s && (v.currentTime >= s[1] || v.currentTime < s[0] - .3)) { v.currentTime = s[0]; v.play().catch(() => {}); } }, true);
export const clipTag = (m, cls = '', more = '') => html`<video class="${cls}" data-clip src="${m.clip}" poster="${m.thumb || ''}" muted loop playsinline ${raw(more)}></video>`;
const onScreen = typeof IntersectionObserver === 'undefined' ? null : new IntersectionObserver(es => { for (const e of es) e.isIntersecting ? e.target.play().catch(() => {}) : e.target.pause(); }, { rootMargin: '80px' });
export const watchClips = root => { for (const v of root?.querySelectorAll('video[data-clip][preload="none"]') || []) onScreen?.observe(v); };
