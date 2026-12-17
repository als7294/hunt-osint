// What a people-search page she captured with the extension gave, in plain words (lead, 2026-12-05). The engine reads
// the page with the same age-and-town rule as its own (recordsmap.address.from_page) and answers
// people_search: {addresses, relatives, possible, seeds}; the capture feed (GET /captures) carries it.
import { html } from '../core.js';
import { A } from '../api.js';

const count = (k, one, many) => `${k} ${k === 1 ? one : many}`;

// How many sources list the same address (ids 67a1373: agreed, agreed_by are the possible address's sources, else the
// best-agreed address on this page). "sources", not "sites": a property roll or a public record counts too.
const agree = ps => { const n = ps.agreed || 0, by = (ps.agreed_by || []).length ? ` (${ps.agreed_by.join(', ')})` : '';
  return ps.possible ? (n >= 2 ? `${n} sources now agree${by}: possible address ${ps.possible}.` : `Possible address: ${ps.possible}.`)
    : n >= 2 ? `${n} sources list the same address${by}.` : 'No second source agrees yet.'; };

// One capture's line. Describes only: what the page lists, and whether another site lists the same address.
export function said(ps) {
  if (!ps?.addresses) return 'No listing here fits their age and town.';
  const more = [ps.relatives ? count(ps.relatives, 'possible relative', 'possible relatives') + ' named' : '', ps.seeds ? count(ps.seeds, 'detail', 'details') + ' added to the search' : ''].filter(Boolean).join(', ');
  return `This page lists ${count(ps.addresses, 'address that fits', 'addresses that fit')} (age and town). `
    + agree(ps) + (more ? ` Also ${more}.` : '');
}

// The People tab: the people-search pages she captured, newest first. Nothing is drawn when there are none.
export async function mount(el, slug) {
  const rows = ((await A.captures(slug).catch(() => null))?.captures || []).filter(c => c.people_search).slice(0, 8);
  if (!rows.length || !el.isConnected) return;
  el.insertAdjacentHTML('beforeend', html`<div class="card info"><h3>People-search pages you captured</h3>
    <ul>${rows.map(c => html`<li><b>${c.platform}</b>: ${said(c.people_search)}</li>`)}</ul></div>`.s);
}

// self-check, mock only: the three shapes read right
if (new URLSearchParams(location.search).has('mock')) {
  console.assert(said({ addresses: 0 }) === 'No listing here fits their age and town.');
  console.assert(said({ addresses: 1, possible: '1 A St', agreed: 2, agreed_by: ['A', 'B'] }) === 'This page lists 1 address that fits (age and town). 2 sources now agree (A, B): possible address 1 A St.');
  console.assert(said({ addresses: 2, relatives: 1, seeds: 2 }).endsWith('No second source agrees yet. Also 1 possible relative named, 2 details added to the search.'));
}
