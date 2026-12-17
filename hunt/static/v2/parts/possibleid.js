// "Possible ID": one public licence or ID the ids session locked in for the case, as one calm sentence with its source.
// GET /api/cases/{slug}/possible-id → {} when there is none, else the case's meta public_id, the one shape the report
// reads too: {identifier, type, issuer, state, name, city?, issued?, expires?, status?, url, checked_at, screenshot?}
// (dates YYYY-MM-DD). The card states what the record says and
// where it is; it never says the record is the subject's. shortcut: the shape is the report's proposal, which
// the ids session adopted (branch ids 6287577): one object, never a list; `name` is as the record writes it.
import { html } from '../core.js';
import { icon } from '../icons/index.js';
import { A } from '../api.js';

export const STATES = { AL: 'Alabama', AK: 'Alaska', AZ: 'Arizona', AR: 'Arkansas', CA: 'California', CO: 'Colorado', CT: 'Connecticut', DE: 'Delaware', DC: 'District of Columbia', FL: 'Florida', GA: 'Georgia', HI: 'Hawaii', ID: 'Idaho', IL: 'Illinois', IN: 'Indiana', IA: 'Iowa', KS: 'Kansas', KY: 'Kentucky', LA: 'Louisiana', ME: 'Maine', MD: 'Maryland', MA: 'Massachusetts', MI: 'Michigan', MN: 'Minnesota', MS: 'Mississippi', MO: 'Missouri', MT: 'Montana', NE: 'Nebraska', NV: 'Nevada', NH: 'New Hampshire', NJ: 'New Jersey', NM: 'New Mexico', NY: 'New York', NC: 'North Carolina', ND: 'North Dakota', OH: 'Ohio', OK: 'Oklahoma', OR: 'Oregon', PA: 'Pennsylvania', RI: 'Rhode Island', SC: 'South Carolina', SD: 'South Dakota', TN: 'Tennessee', TX: 'Texas', UT: 'Utah', VT: 'Vermont', VA: 'Virginia', WA: 'Washington', WV: 'West Virginia', WI: 'Wisconsin', WY: 'Wyoming' };
// a whole date with its year, from YYYY-MM-DD (no time zone shift); anything else is shown as it came
export const fullDate = d => { if (/T\d\d:/.test(d || '') && !isNaN(new Date(d))) return new Date(d).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' }); /* a time stamp (checked_at is UTC): her own day, not UTC's, which read a day ahead in the evening */
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d || ''); return m ? new Date(+m[1], +m[2] - 1, +m[3]).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' }) : d || ''; };
// "A public record: Florida nursing license RN 1234567, Dana Mercer, Tampa, issued March 3, 2019"
export const sentence = d => `A public record: ${[[STATES[d.state] || d.state, d.type, d.identifier].filter(Boolean).join(' '), d.name, d.city, d.issued && `issued ${fullDate(d.issued)}`].filter(Boolean).join(', ')}`;

// The quiet extras, from GET /api/cases/{slug}/id: other records the search turned up (candidates, up to 5).
// No list of lookups for her to do by hand: a board Hunt can't read just isn't searched.
// Shown on the case itself, under the card, folded: something to look at when she is done, not an interruption.
const extras = x => { const others = (x?.candidates || []).filter(c => c?.identifier).slice(0, 5);
  return html`${others.length ? html`<details class="pid-more"><summary>Other records<span>${others.length}</span></summary><ul>${others.map(c => html`<li><span><b>${[c.kind, c.identifier].filter(Boolean).join(' ')}</b>${[c.fullname, c.location, c.site].filter(Boolean).join(' · ')}${(c.agreed || []).filter(a => a !== 'name').length ? html`<small>Agrees with the subject on: ${c.agreed.filter(a => a !== 'name').join(', ')}</small>` : ''}</span>${c.url ? html`<a href="${c.url}" target="_blank" rel="noopener noreferrer">Open ${icon('external-link', { size: 14 })}</a>` : ''}</li>`)}</ul></details>` : ''}`; };

const place = st => st === 'US' ? 'Nationwide' : STATES[st] || st || ''; // US: a lookup that covers every state
export function mount(el, slug, { more = false } = {}) {
  if (!el) return;
  el.innerHTML = '<div></div><div class="pid-extras" hidden></div>'; const [cardEl, moreEl] = el.children; // two homes, so whichever answer comes second never wipes the first
  if (more) A.idExtras(slug).then(x => { if (!el.isConnected) return; const h = extras(x).s.trim(); if (h) { moreEl.innerHTML = h; moreEl.hidden = false; } }).catch(() => {});
  A.possibleId(slug).then(d => {
    if (!el.isConnected || !d?.identifier) return; // none found: no card, and no empty box
    const agreed = (Array.isArray(d.agreed) ? d.agreed : []).filter(x => x && x !== 'name').map(x => x === 'her own call' ? 'your own call' : x); // she is the reader here (the report keeps the engine's words); what the record and the file share, when the server sends it (the report prints the same line)
    const more = [d.status && `Status: ${d.status}`, d.expires && `expires ${fullDate(d.expires)}`, d.issuer, d.checked_at && `checked ${fullDate(d.checked_at)}`].filter(Boolean).join(' · ');
    cardEl.innerHTML = html`<div class="card pid"><span class="pid-ic">${icon('file-text', { size: 22 })}</span>
      <div class="pid-what"><h2 class="sr">Possible ID</h2><p>${sentence(d)}</p>${more ? html`<small>${more}</small>` : ''}${agreed.length ? html`<small>Agrees with the subject on: ${agreed.join(', ')}</small>` : ''}</div>
      ${d.url ? html`<a class="btn" href="${d.url}" target="_blank" rel="noopener noreferrer">Open the record ${icon('external-link', { size: 16 })}</a>` : ''}</div>`.s;
  }).catch(() => {}); // not built on this server yet: the case looks as it did
}
