// History: every case, newest first, in a section per tool that made it, with a box to find one across all of them. A watched case with news since she last looked comes
// first and says what changed (GET /api/watch/due). Opening a Hunt case goes back to the screen she last had it on (main.js
// keeps that per case, in this browser); every card can be run again or deleted (to the Trash).
import { $, actions, busy, html, load, mount, toast, words } from '../core.js';
import { page } from '../shell.js';
import { icon } from '../icons/index.js';
import { A } from '../api.js';
import { many, when } from '../state.js';

const TYPES = [{ k: 'hunt', name: 'Hunt', icon: 'search' }, { k: 'media', name: 'MediaPuller', icon: 'image' }, { k: 'detective', name: 'AI Investigator', icon: 'sparkles' }]; // GET /api/cases `type`

let rows = [], draw = () => {};
// shortcut: the last place is kept in this browser only (localStorage), upgrade to the case's meta if she needs it across computers
const last = slug => { try { return localStorage.getItem(`hunt.at.${slug}`); } catch { return null; } };

export async function render({ stale }) {
  if (stale()) return;
  mount(page(html`<section class="history">
    <h1 class="title">${words('History')}</h1>
    <div class="searchbox">${icon('search', { size: 20, opacity: .55 })}<input id="hist-q" type="search" placeholder="Find a case by name" autocomplete="off" aria-label="Find a case by name"></div>
    <div id="hist-list"></div></section>`));
  rows = [];
  draw = () => {
    const q = $('#hist-q').value.trim().toLowerCase(), shown = rows.filter(c => !q || `${c.label} ${c.headline || ''}`.toLowerCase().includes(q));
    let i = 0; // one rise order across all sections
    const card = c => html`<article class="hc ${c.news.length ? 'news' : ''}" style="--i:${Math.min(i++, 12)}">
        <a class="hc-open" href="${c.type === 'media' ? `#/tool/media/${encodeURIComponent(c.slug)}` : last(c.slug) || `#/case/${encodeURIComponent(c.slug)}`}">
        <b>${c.pics?.length ? html`<span class="hc-pics">${c.pics.slice(0, 3).map(src => html`<img src="${src}" alt="" loading="lazy">`)}</span>` : ''}${c.label}</b>${c.news.length ? html`<ul class="tile-news">${c.news.slice(0, 3).map(n => html`<li>${n.replace(/^./, x => x.toUpperCase())}</li>`)}${c.news.length > 3 ? html`<li class="more">and ${c.news.length - 3} more</li>` : ''}</ul>` : c.type === 'media' && c.photos != null ? html`<span>${many(c.photos, 'photo')} · ${many(c.videos, 'video')}${c.accounts > 1 ? html` <i class="hc-acc">${c.accounts} accounts</i>` : ''}</span>` : html`<span>${c.headline || 'Not searched yet'}</span>`}</a>
        <span class="hc-foot"><time>${when(c.updated || c.created)}</time>${c.news.length ? html`<span class="chip amber">Changed</span>` : ''}
          <span class="hc-acts"><button type="button" data-act="hist-rerun" data-slug="${c.slug}" data-type="${c.type || 'hunt'}" aria-label="Run ${c.label} again" title="Run again">${icon('rotate-ccw', { size: 17 })}</button>
            <button type="button" class="del" data-act="hist-delete" data-slug="${c.slug}" aria-label="Delete ${c.label}" title="Delete">${icon('x', { size: 18 })}</button></span></span></article>`;
    $('#hist-list').innerHTML = (shown.length ? html`${TYPES.map(t => { const mine = shown.filter(c => (TYPES.some(x => x.k === c.type) ? c.type : 'hunt') === t.k);
        return mine.length ? html`<section class="hsec" data-type="${t.k}"><h2><i>${icon(t.icon, { size: 20 })}</i>${t.name}<span>${mine.length}</span></h2><div class="hgrid">${mine.map(card)}</div></section>` : ''; })}`
      : html`<div class="empty">${rows.length ? `No case matches “${$('#hist-q').value.trim()}”.` : 'No cases yet.'}<p><a class="btn primary" href="#/">Start a hunt</a></p></div>`).s;
  };
  $('#hist-q').addEventListener('input', draw);
  load($('#hist-list'), 'Getting your cases', () => Promise.all([A.cases(), A.watchDue().catch(() => ({ cases: [] }))]), ([cases, watched]) => {
    const by = new Map((watched.cases || []).map(w => [w.slug, w]));
    rows = cases.map(c => ({ ...c, news: (by.get(c.slug)?.changed && by.get(c.slug).news) || [] })).sort((a, b) => (b.news.length > 0) - (a.news.length > 0)); // changed cases first, the rest in the server's order
    draw();
  });
}

const E = encodeURIComponent;
Object.assign(actions, {
  // Run again, each the way its tool runs: a Hunt case searches again, MediaPuller reads the same accounts from the same date, the AI Investigator fetches and reviews again
  'hist-rerun': el => busy(el, async () => { const s = el.dataset.slug, t = el.dataset.type, job = j => j ? `/${E(j)}` : '';
    if (t === 'media') location.hash = `#/tool/media/${E(s)}${job((await A.repull(s)).job)}`;
    else if (t === 'detective') location.hash = `#/case/${E(s)}/reel${job((await A.collect(s)).job)}`;
    else location.hash = `#/case/${E(s)}/check${job((await A.search(s, {})).job)}`; }),
  'hist-delete': el => busy(el, async () => { const s = el.dataset.slug; await A.removeCase(s); // the server moves the folder to the Trash: it can be put back
    try { localStorage.removeItem(`hunt.at.${s}`); } catch { /* nothing kept */ }
    rows = rows.filter(c => c.slug !== s); draw(); toast('Moved to the Trash'); }),
});
