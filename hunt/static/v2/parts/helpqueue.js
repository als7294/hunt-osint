// "Help Hunt": the sites waiting on her. When a site shows a CAPTCHA or a "are you human" check (any job's needs_human,
// e.g. the detective's source-finder; hunt/browser.py human_check), Hunt pauses that site and waits; it never solves
// the check. Here they are one small list on the case: one tap opens that page in the Hunt browser (the live panel) for
// her to clear, and the site drops off the list once Hunt sees the page clear (GET /api/browser/tabs → paused).
import { html, toast } from '../core.js';
import { icon } from '../icons/index.js';
import { A } from '../api.js';
import { NAMES } from '../state.js';
import * as livepanel from './livepanel.js';

const waiting = new Map(); // site → {platform, reason, tab}
const shown = new Set(); // the boxes on screen now
let timer = 0;
// platform is a site key ('whitepages') or, from the source-finder, 'site:<host>' with a plain name in site (circle)
const nice = (p, site) => site || NAMES[p] || (/^site:/.test(p || '') ? p.slice(5).replace(/^www\d*\./, '') : p ? p[0].toUpperCase() + p.slice(1) : 'A site');

function draw() {
  for (const el of [...shown]) {
    if (!el.isConnected) { shown.delete(el); continue; }
    const list = [...waiting.values()];
    el.innerHTML = list.length ? html`<div class="card help-q"><p class="help-q-head">${icon('shield-alert', { size: 20 })}
        <b>${list.length === 1 ? `${nice(list[0].platform, list[0].site)} wants a quick check` : `${list.length} sites want a quick check`}</b></p>
      <ul>${list.map(w => html`<li><span><b>${nice(w.platform, w.site)}</b> ${w.reason ? html`<span class="muted">${w.reason}</span>` : ''}</span>
        <button class="btn primary big" type="button" data-help="${w.platform}">Help Hunt</button></li>`)}</ul></div>`.s : '';
    el.querySelectorAll('[data-help]').forEach(b => b.addEventListener('click', () => {
      const w = waiting.get(b.dataset.help); if (!w) return;
      livepanel.open({ platform: w.platform, tab: w.tab, note: `${nice(w.platform, w.site)} wants a quick check. Clear it here and Hunt carries on.`, onClose: sync });
    }));
  }
  clearTimeout(timer);
  if (waiting.size && shown.size) timer = setTimeout(sync, 5000); // until each page clears
}

// What the server says is still waiting: the source of truth (a site cleared elsewhere drops off here too)
export async function sync() {
  try {
    const d = await A.browserTabs();
    const paused = d?.paused || {};
    for (const k of [...waiting.keys()]) if (!paused[k]) waiting.delete(k);
    for (const [k, p] of Object.entries(paused)) waiting.set(k, { ...waiting.get(k), platform: k, reason: p.reason, tab: p.tab });
  } catch { /* the browser isn't running here: keep what the events said */ }
  draw();
}

// A job's needs_human: onto the list, with a quiet word, instead of a pop-up in the middle of her work
// human_cleared: off the list (Hunt picks that site back up by itself)
export function add(ev) {
  if (!ev?.platform) return;
  if (ev.type === 'human_cleared') { waiting.delete(ev.platform); draw(); return; }
  const known = waiting.has(ev.platform);
  waiting.set(ev.platform, { platform: ev.platform, reason: ev.reason, tab: ev.tab, site: ev.site, url: ev.url });
  if (!known && !document.querySelector('.hunt-stage')) toast(`${nice(ev.platform, ev.site)} wants a quick check: tap Help Hunt`); // not over the hunt: there it waits in Everything Hunt found
  draw();
}

// Where the list shows (the case, Are these them)
export function mount(el) {
  if (!el) return;
  shown.add(el);
  sync();
}
