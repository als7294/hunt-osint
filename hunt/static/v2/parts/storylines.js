// "What we know" from their own posts (lead, 2026-12-05): the work, school, vehicle, hometown and area lines the
// profile report prints, on her screen too, each with her call: That's right / Not right. GET /profile-lines gives
// {kind: [{id, text, decision}], rejected: [{id, kind, text}]}; a line is "Possible" until she says it's right, and one
// she says is not right leaves the list (and the report) but stays under "You said not right" for her undo.
import { busy, html } from '../core.js';
import { A } from '../api.js';

const GROUPS = [['area', 'Current area'], ['hometown', 'Hometown'], ['work', 'Work'], ['school', 'School'], ['vehicles', 'Vehicles']];

// "Sentence (https://…)." → the sentence as the link. Never a LinkedIn link: opening it shows her as a viewer.
export function line(text) {
  const m = String(text).match(/^(.*?)\s*\((https?:\/\/[^\s)]+)\)\.?$/s);
  return m && !/linkedin\./i.test(m[2]) ? html`<a href="${m[2]}" target="_blank" rel="noopener noreferrer">${m[1]}</a>` : html`${m ? m[1] : text}`;
}
const call = (id, d, label, cls = '') => html`<button class="btn ${cls}" type="button" data-fact="${id}" data-d="${d}">${label}</button>`;
const row = x => html`<li><p><b>${x.decision === 'right' ? 'Confirmed' : 'Possible'}</b> ${line(x.text)}</p>
  <p class="cand-actions">${x.decision === 'right' ? call(x.id, '', 'Undo', 'ghost') : html`${call(x.id, 'right', 'That’s right', 'primary')}${call(x.id, 'not right', 'Not right')}`}</p></li>`;

// Draws the groups that have lines into `el` (first: before what is there), and redraws after each call of hers.
export async function mount(el, slug, first) {
  const d = await A.profileLines(slug).catch(() => null), groups = GROUPS.filter(([k]) => (d?.[k] || []).length), no = d?.rejected || [];
  if (!el.isConnected) return;
  el.querySelector('.story-lines')?.remove();
  if (!groups.length && !no.length) return;
  el.insertAdjacentHTML(first ? 'afterbegin' : 'beforeend', html`<div class="story-lines"><h3 class="h3">From their own posts</h3><div class="info-grid">${groups.map(([k, title]) =>
    html`<div class="card info"><h3>${title}</h3><ul>${d[k].map(row)}</ul></div>`)}</div>
    ${no.length ? html`<details class="card info"><summary>You said not right (${no.length})</summary><ul>${no.map(x => html`<li><p>${line(x.text)}</p><p class="cand-actions">${call(x.id, '', 'Undo', 'ghost')}</p></li>`)}</ul></details>` : ''}</div>`.s);
  el.querySelector('.story-lines').addEventListener('click', e => { const b = e.target.closest('[data-fact]'); if (!b) return;
    busy(b, async () => { await A.factCall(slug, b.dataset.fact, b.dataset.d || null); await mount(el, slug, first); }); });
}
