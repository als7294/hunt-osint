// The identity graph on the case: the person in the middle, their possible accounts around them, relatives outside, and a
// line for each tie, labelled in plain words ("Same photo", "Birthday post"); ties against are dashed. Built only from
// what the case already holds (the Check screen's accounts and ties, the People tab's relatives): no new lookups.
import { html } from '../core.js';
import { brand } from '../icons/index.js';
import { ranked, shortlist, ties } from '../state.js';

const LABEL = { photo: 'Same photo', face: 'Same face', post: 'Same post', birthday: 'Birthday post', circle: 'Relative among friends',
  email: 'Same email', phone: 'Same phone', work: 'Same employer', place: 'Same city', name: 'Same name', handle: 'Same handle',
  age: 'Age fits', yes: 'You chose it', relative: 'Relative among friends', dob: 'Birth date', employer: 'Same employer' };
const MAX_ACCOUNTS = 8, MAX_PEOPLE = 6;
const flat = s => String(s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
const cut = (s, n = 34) => (s = String(s || '')).length > n ? `${s.slice(0, n - 1)}…` : s;

export function label(t) {
  if (t.kind === 'link') return /\bbio\b/i.test(t.text || '') ? 'Names each other in bio' : 'Linked';
  return LABEL[t.kind] || cut(t.short || t.text, 26);
}

// {nodes, edges}: what to draw, before any geometry. Exported for the offline test.
export function shape(data, circle) {
  const { anchors, set, top } = shortlist(data.platforms, data.subject), all = ranked(data.platforms);
  const accts = [...new Map([...anchors, ...set, ...top].map(c => [c.url, c])).values()].slice(0, MAX_ACCOUNTS);
  const shown = new Set(accts.map(c => c.url)), edges = [], people = (circle?.people || []).filter(p => p.name).slice(0, MAX_PEOPLE);
  for (const c of accts) {
    const ts = ties(c, anchors, data.subject), pro = ts.filter(t => t.for), con = ts.filter(t => t.for === false);
    const best = pro.find(t => t.strong) || pro.find(t => t.kind !== 'none') || null;
    if (best || !con.length) edges.push({ a: 'me', b: c.url, text: best ? label(best) : c.confirmed ? 'You chose it' : 'Came up in the search', against: false, weak: !best });
    if (con.length) edges.push({ a: 'me', b: c.url, text: `Against: ${cut(con[0].short || con[0].text, 28)}`, against: true });
    for (const t of pro) if (t.to && t.to !== c.url && shown.has(t.to) && !edges.some(e => e.a === t.to && e.b === c.url && e.text === label(t)))
      edges.push({ a: c.url, b: t.to, text: label(t), against: false });
    for (const p of people) { // a relative the account's own tie names
      const words = flat(p.name);
      if (words && ts.some(t => t.for && ['circle', 'relative'].includes(t.kind) && flat(t.text).includes(words))) edges.push({ a: p.name, b: c.url, text: 'Relative among friends', against: false });
    }
  }
  for (const p of people) if (!edges.some(e => e.a === p.name)) edges.push({ a: p.name, b: 'me', text: p.relation || 'Relative', against: false, weak: true });
  return { subject: data.subject || 'The person', accounts: accts, people, edges, more: all.length - accts.length };
}

// Points on an ellipse, starting at the top, evenly spread.
const ring = (n, cx, cy, rx, ry, turn = 0) => Array.from({ length: n }, (_, i) => {
  const a = -Math.PI / 2 + turn + (2 * Math.PI * i) / Math.max(n, 1);
  return [cx + rx * Math.cos(a), cy + ry * Math.sin(a)];
});

export function drawGraph(el, data, circle, onOpen) {
  const g = shape(data, circle), w = Math.max(640, el.clientWidth || 1000), h = Math.max(360, Math.min(520, Math.round(w * 0.46)));
  const cx = w / 2, cy = h / 2, at = { me: [cx, cy] };
  ring(g.accounts.length, cx, cy, w * 0.27, h * 0.34).forEach((p, i) => { at[g.accounts[i].url] = p; });
  const gaps = Math.max(g.accounts.length, 2); // relatives sit in the gaps between accounts, further out, never on top of one
  g.people.forEach((p, i) => {
    const a = -Math.PI / 2 + (2 * Math.PI * ((i % gaps) + 0.5)) / gaps, r = i < gaps ? 1 : 0.8;
    at[p.name] = [cx + w * 0.42 * r * Math.cos(a), cy + h * 0.42 * r * Math.sin(a)];
  });
  const lines = g.edges.filter(e => at[e.a] && at[e.b]).map((e, i) => {
    const [x1, y1] = at[e.a], [x2, y2] = at[e.b], mx = (x1 + x2) / 2, my = (y1 + y2) / 2 + (e.against ? 14 : 0);
    const near = Math.hypot(x2 - x1, y2 - y1) < 150; // a short line has no room for its words: they sat on top of the names at its ends
    return html`<g class="gl ${e.against ? 'against' : ''} ${e.weak ? 'weak' : ''}"><line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}">${near ? html`<title>${e.text}</title>` : ''}</line>
      ${(e.weak && !e.against) || near ? '' : html`<foreignObject x="${mx - 130}" y="${my - 13}" width="260" height="26"><span class="gl-tag" title="${e.text}">${e.text}</span></foreignObject>`}</g>`;
  });
  const node = (key, inner, name, sub, cls, { url = '', href = '', label = name } = {}) => {
    const [x, y] = at[key], off = !url && !href;
    return html`<button type="button" class="gn ${cls}" style="left:${x}px;top:${y}px" data-url="${url}" data-href="${href}" aria-label="${label}" ${off ? 'disabled' : ''}>${inner}<b>${cut(name, 22)}</b>${sub ? html`<span>${cut(sub, 24)}</span>` : ''}</button>`;
  };
  el.innerHTML = html`<div class="graph" style="height:${h}px">
      <svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true">${lines}</svg>
      ${node('me', html`<i class="gn-dot me">${(g.subject[0] || '?').toUpperCase()}</i>`, g.subject, '', 'me')}
      ${g.accounts.map(c => node(c.url, html`<i class="gn-dot ${c.confirmed ? 'chosen' : ''}">${brand(String(c.platformName || c.platform).split('.')[0], { size: 22 })}</i>`,
        c.handle ? `@${c.handle}` : c.name || c.platformName, c.confirmed ? 'Chosen' : 'Possible account', 'acct', { url: c.url, label: `Open ${c.platformName} ${c.handle ? `@${c.handle}` : ''}` }))}
      ${g.people.map(p => node(p.name, html`<i class="gn-dot kin">${p.name[0].toUpperCase()}</i>`, p.name, p.relation, 'kin', { href: p.url || '' }))}
    </div>
    <p class="muted graph-key"><span class="k solid"></span> ties for <span class="k dash"></span> ties against${g.more > 0 ? ` · ${g.more} more on the Accounts screen` : ''}</p>`.s;
  el.querySelectorAll('.gn.acct').forEach(b => b.addEventListener('click', () => onOpen(b.dataset.url)));
  el.querySelectorAll('.gn.kin:not(:disabled)').forEach(b => b.addEventListener('click', () => window.open(b.dataset.href, '_blank', 'noopener')));
  return g;
}
