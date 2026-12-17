// Hunt app: hash router + one render function per screen, against the project notes.
// Everything that came from a profile, post or file is untrusted: it only reaches the page
// through html`…`, which escapes every interpolated value.
import { siteColor } from './cluster.js';

/* ---------- utilities ---------- */
class Raw { constructor(s) { this.s = s; } }
const raw = s => new Raw(String(s));
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = v => v instanceof Raw ? v.s : Array.isArray(v) ? v.map(fmt).join('') : v == null || v === false ? '' : esc(v);
const html = (strs, ...vals) => raw(strs.reduce((o, s, i) => o + s + (i < vals.length ? fmt(vals[i]) : ''), ''));
const $ = (sel, root = document) => root.querySelector(sel);
const app = () => document.getElementById('app');

async function api(path, { method = 'GET', body, form } = {}) {
  const opts = { method, credentials: 'same-origin', headers: {} };
  if (form) opts.body = form;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers['Content-Type'] = 'application/json'; }
  const r = await fetch(path, opts);
  const data = (r.headers.get('content-type') || '').includes('json') ? await r.json() : await r.text();
  if (r.status === 403 && /not signed in/.test(data?.error || '')) signedOut();
  if (!r.ok) throw Object.assign(new Error(data?.error || `${r.status} ${r.statusText}`), { status: r.status });
  return data;
}
function signedOut() { // usually Hunt restarted: each start has its own sign-in link
  if (document.getElementById('signed-out')) return;
  const d = document.createElement('div'); d.id = 'signed-out'; d.className = 'toast err'; d.style.bottom = 'auto'; d.style.top = '16px';
  d.textContent = 'This tab lost its sign-in to Hunt, usually because Hunt restarted. Open Hunt again from the Dock, or from the link “hunt app” printed.';
  document.body.appendChild(d);
}
function follow(job, onEvent) {
  const es = new EventSource(`/api/jobs/${encodeURIComponent(job)}/events`);
  es.onmessage = e => { try { onEvent(JSON.parse(e.data)); } catch (err) { console.error(err); } };
  return es;
}
function toast(msg, err = false) {
  document.querySelectorAll('.toast').forEach(t => t.remove());
  const t = document.createElement('div'); t.className = 'toast' + (err ? ' err' : ''); t.textContent = msg; document.body.appendChild(t);
  setTimeout(() => t.remove(), 4200);
}
const fail = e => toast(e.message || String(e), true);
// A bare YYYY-MM-DD is a calendar day, not UTC midnight (which would show as the day before west of Greenwich).
const asDate = iso => /^\d{4}-\d{2}-\d{2}$/.test(iso) ? new Date(...iso.split('-').map((n, i) => +n - (i === 1))) : new Date(iso);
const day = iso => { if (!iso) return ''; const d = asDate(iso); return isNaN(d) ? '' : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }); };
const ago = iso => { if (!iso) return ''; const d = asDate(iso), n = (Date.now() - d) / 864e5; return n < 1 ? 'Today' : n < 2 ? 'Yesterday' : n < 7 ? d.toLocaleDateString('en-GB', { weekday: 'short' }) : day(iso); };
const evidenceUrl = (slug, file) => file ? `/evidence/${encodeURIComponent(slug)}/${encodeURIComponent(String(file).split('/').pop())}` : '';
const pct = p => p == null ? '' : `${Math.round(p * 100)}%`;
const VERDICT_COLOR = { 'almost certain': 'var(--gr)', 'very likely': 'var(--gr)', likely: 'var(--gr)', 'roughly even chance': 'var(--am)', unlikely: 'var(--mu)', 'very unlikely': 'var(--dim)', 'almost no chance': 'var(--dim)' };
const capped = v => ['almost certain', 'very likely'].includes(v) ? 'likely' : v; // a machine verdict never reads stronger than "likely"
const LOGIN_ONLY = /instagram|facebook|tiktok|strava|twitter|^x$|linkedin|snapchat|threads/i; // posts need a login: investigator adds them

/* ---------- seeds (mirrors hunt/seed.py detect(), for pill colours only; the server decides) ---------- */
const KINDS = ['username', 'email', 'phone', 'name', 'url', 'address', 'location', 'dob', 'age', 'employer'];
const DOB = /^(?:(?:dob|d\.o\.b\.?|born|birthday|birth ?date|b\.)\s*:?\s*)?(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2} [A-Za-z]{3,9},? \d{4}|[A-Za-z]{3,9} \d{1,2},? \d{4})$/i;
function seedKind(raw) {
  const s = raw.trim(), [k, ...rest] = s.split(':');
  if (rest.length && KINDS.includes(k)) return k;
  if (DOB.test(s)) return 'dob';
  if (/^(?:age|aged)\s*:?\s*\d{1,3}$|^\d{1,3}\s*(?:years? old|y\/?o)$/i.test(s)) return 'age';
  if (/^[^@\s:]+@[^@\s]+\.[^@\s]+$/.test(s)) return 'email';
  if (/^https?:\/\//i.test(s)) return 'url';
  if (/^\+?[\d\s().-]{7,}$/.test(s)) return 'phone';
  if (/^[\p{L}]+(?:[ .'-]+[\p{L}]+)+$/u.test(s)) return 'name';
  return s.includes(' ') ? 'address' : 'username';
}
const SEED_LABEL = { name: 'NAME', email: 'EMAIL', phone: 'PHONE', username: 'USER', url: 'LINK', address: 'ADDRESS', location: 'PLACE' };
const unprefixed = v => { const [k, ...rest] = v.split(':'); return rest.length && KINDS.includes(k) ? rest.join(':').trim() : v; };
const shown = (v, kind) => kind === 'dob' || kind === 'age' ? unprefixed(v).replace(/^(?:dob|d\.o\.b\.?|born|birthday|birth ?date|b\.|age|aged)\s*:?\s*/i, '') : unprefixed(v);
const seedPill = (value, kind, removable) => html`<span class="seed ${kind}"><b>${SEED_LABEL[kind] || kind.toUpperCase()}</b><span>${shown(value, kind)}</span>${removable ? html`<button class="x" data-act="seed-remove" data-value="${value}" aria-label="Remove">×</button>` : ''}</span>`;

/* ---------- chrome ---------- */
const brand = html`<a class="brand" href="#/"><span class="logo"></span>Hunt</a>`;
let status = { proxy: false };
function topHome() {
  return html`<header class="top">${brand}<div class="top-right">
    <a class="chip-btn" href="#/connect" title="Sign in to platforms in the Hunt Browser">Accounts</a>
    <a class="chip-btn" href="#/keys" title="Optional free keys that unlock more from some sources">Keys</a>
    <a class="chip-btn" href="#/settings" title="Your firm, licence and logo, for the report">Report settings</a>
    ${proxyChip()}
  </div></header>`;
}
const proxyChip = () => html`<span class="chip-btn" id="proxy-chip" title="${status.proxy ? 'All traffic goes through your proxy (HUNT_PROXY)' : 'No proxy set: sites see this computer’s address'}"><span class="dot ${status.proxy ? 'ok' : 'warn'}"></span>${status.proxy ? 'Proxy on' : 'Proxy off'}</span>`;
const STEP_DEFS = [['search', 'Search'], ['identity', 'Is it them?'], ['posts', 'Posts'], ['report', 'Report']];
function topCase(c, now) {
  const steps = c?.steps || {}, idx = STEP_DEFS.findIndex(([k]) => k === now);
  return html`<header class="top">${brand}<div class="sep"></div>
    <a class="tool on" href="#/case/${c.slug}/search"><span class="ic">⌕</span>Find a person</a>
    <span class="tool soon" aria-disabled="true" title="Coming soon"><span class="ic" style="box-shadow:inset 0 0 0 1.5px var(--teal);color:var(--teal);border-radius:50%">◎</span>Locate a photo</span>
    <nav class="steps">${STEP_DEFS.map(([k, label], i) => {
      const done = steps[k] === 'done' && i !== idx, on = i === idx;
      return html`${i ? html`<div class="step-link ${i <= idx ? 'done' : ''}"></div>` : ''}<a class="step ${on ? 'now' : done ? 'done' : ''}" href="#/case/${c.slug}/${k}"><span class="n">${done ? '✓' : i + 1}</span>${label}${k === 'posts' && c.counts?.flagged ? html` <span class="count">${c.counts.flagged}</span>` : ''}</a>`;
    })}</nav>
    <button class="chip-btn" data-act="note-open" data-about="case" data-title="Case notes" style="margin-right:8px" title="Case notes: what you saw, did or decided">Notes</button>${caseMenu(c)}
  </header>${closedBar(c)}`;
}
// The case pill opens the case menu: where the case stands, and closing, holding or deleting it
const lifeLine = st => [st.closed ? `Closed ${longDay(st.closed)}` : 'Open', st.legal_hold ? `on legal hold since ${longDay(st.legal_hold)}`
  : st.retention_due ? 'past its 90 days: hold it or delete it' : st.retention_ends ? `kept until ${longDay(st.retention_ends)}` : ''].filter(Boolean).join(' · ');
function caseMenu(c) {
  const st = c.status || {}, slug = c.slug, item = (act, mode, label, cls = '') => html`<button class="menu-item ${cls}" data-act="${act}" data-mode="${mode}" data-slug="${slug}">${label}</button>`;
  return html`<details class="menu"><summary class="chip-btn" title="Case menu"><span class="dot ${st.closed ? '' : 'ok'}"></span><span class="case-name">${c.details?.label || slug}</span>${st.closed ? html`<span class="muted pill-extra">· closed</span>` : ''}${st.legal_hold ? html`<span class="tag hold pill-extra">Hold</span>` : ''}<span class="muted">▾</span></summary>
    <div class="menu-pop panel"><div class="muted" style="font-size:13.5px;padding:4px 10px 8px">${lifeLine(st)}</div>
      <a class="menu-item" href="#/">All cases</a>
      <div class="life" style="display:flex;flex-direction:column;gap:2px">
        ${st.closed ? item('life-do', 'reopen', 'Reopen the case') : item('life-ask', 'close', 'Close the case…')}
        ${st.legal_hold ? item('life-do', 'unhold', 'Lift the legal hold') : item('life-ask', 'hold', 'Put on legal hold…')}
        ${st.retention_due ? item('mini-ask', '', 'Remove unused media…') : ''}
        ${item('life-ask', 'pack', 'Move to another computer…')}
        ${st.legal_hold ? '' : c.demo ? item('demo-delete', '', 'Delete the demo', 'bad') : item('life-ask', 'delete', 'Move to the Trash…', 'bad')}</div></div></details>`;
}
const closedBar = c => c.demo ? demoBar(c) : !c.status?.closed && c.blocked ? html`<div style="margin:0 20px 8px;padding:10px 12px 10px 16px;border-radius:var(--r);background:var(--am-bg);display:flex;gap:12px;align-items:center;font-size:14.5px;flex:none;flex-wrap:wrap">
  <span class="dot" style="background:var(--am)"></span><span class="t2" style="flex:1;min-width:240px">Nothing new can run: ${c.blocked}.</span>
  <button class="btn ghost sm" data-act="details-edit-go" data-slug="${c.slug}">Edit the case details</button></div>` : c.status?.closed ? html`<div style="margin:0 20px 8px;padding:10px 12px 10px 16px;border-radius:var(--r);background:var(--raise);display:flex;gap:12px;align-items:center;font-size:14.5px;flex:none">
  <span class="dot"></span><span class="t2">Closed on ${longDay(c.status.closed)}. Searches, scans, checks and watching are off; the report and evidence stay as they are.</span>
  <button class="btn ghost sm" style="margin-left:auto" data-act="life-do" data-mode="reopen" data-slug="${c.slug}">Reopen</button></div>` : '';
// The demo says so on every step ; rebuilding it is the reset
const demoBar = c => html`<div class="life" style="margin:0 20px 8px;padding:10px 12px 10px 16px;border-radius:var(--r);background:var(--am-bg);display:flex;gap:12px;align-items:center;font-size:14.5px;flex:none;flex-wrap:wrap">
  <span class="dot" style="background:var(--am)"></span><span class="t2">DEMO: everything here is fictional.${c.status?.closed ? ' Searches, scans, checks and watching are off.' : ''}</span>
  <span style="margin-left:auto;display:flex;gap:6px"><button class="btn ghost sm" data-act="demo-rebuild">Rebuild the demo</button>
  ${c.status?.closed ? html`<button class="btn ghost sm" data-act="life-do" data-mode="reopen" data-slug="${c.slug}">Reopen</button>` : ''}</span></div>`;
const demoCard = () => html`<div class="row" style="gap:14px;flex-wrap:wrap"><span class="tile-ic" style="background:var(--am-bg);color:var(--am)">▶</span>
  <div style="flex:1;min-width:220px"><div style="font-size:16px;font-weight:500">See what Hunt does</div><div class="muted" style="font-size:14px">A finished, fictional investigation, to see what Hunt does. It’s marked DEMO everywhere and can’t be changed by a search.</div></div>
  <button class="btn" data-act="demo-open">Open the demo case</button></div>`;
const glows = (...specs) => raw(specs.map(([l, t, s, col]) => `<div class="glow" style="left:${l};top:${t};width:${s}px;height:${s}px;background:radial-gradient(circle,${col},transparent 65%)"></div>`).join(''));
function mount(content) { app().innerHTML = content.s; }

/* ---------- screens ---------- */
const screens = {};

screens.startup = async () => {
  mount(html`<div class="screen" style="background:var(--bg-deep);flex-direction:row;align-items:stretch">
    ${glows(['-140px', '40px', 720, 'rgba(163,181,242,.22)'], ['calc(100% - 360px)', '-220px', 520, 'rgba(127,212,217,.10)'])}
    <div style="position:relative;flex:1;min-width:0"><fetch-hound mode="sit" pins="true" angle="-40" color="#CDD6F6" accent="#EDBE62" style="position:absolute;inset:0;display:block"></fetch-hound></div>
    <div style="position:relative;width:440px;padding:56px 52px 40px 0;display:flex;flex-direction:column;gap:26px">
      <div class="brand" style="font-size:30px;gap:12px"><span class="logo lg"></span>Hunt</div>
      <div><div class="h2">Getting things ready</div><div class="muted" style="font-size:15.5px;margin-top:8px">Hang tight — this takes a few seconds. <span id="boot-version" class="dim"></span></div></div>
      <div id="boot" style="display:flex;flex-direction:column;gap:12px"></div>
      <div style="margin-top:auto;display:flex;flex-direction:column;gap:10px">
        <div class="bar"><i id="boot-bar"></i></div>
        <div style="display:flex;justify-content:space-between;font-size:14px" class="muted"><span id="boot-pct">0%</span><span style="color:var(--gr)">● Photos and videos never leave this Mac</span></div>
      </div>
    </div></div>`);
  if (!customElements.get('fetch-hound')) { const s = document.createElement('script'); s.src = 'hound.js'; document.head.appendChild(s); }
  let checks, keys = [], setup = null;
  try { const [r, k, su] = await Promise.all([api('/api/startup'), api('/api/keys').catch(() => ({ keys: [] })), api('/api/setup').catch(() => null)]);
    status = { proxy: r.proxy, checked: true }; checks = r.checks; keys = k.keys; setup = su; $('#boot-version').textContent = `Hunt ${r.version}`;
    checks.splice(checks.findIndex(c => c.id === 'retention'), 0, ...setupRows(su)); }
  catch (e) { checks = [{ id: 'server', label: 'Starting Hunt', ok: false, detail: e.message }]; }
  const box = $('#boot');
  for (let i = 0; i < checks.length; i++) {
    if (!box?.isConnected) return; // she left the startup screen while the checks were still appearing
    box.insertAdjacentHTML('beforeend', bootRow(checks[i], keys).s);
    $('#boot-bar').style.transform = `scaleX(${(i + 1) / checks.length})`; $('#boot-pct').textContent = `${Math.round((i + 1) / checks.length * 100)}%`;
    await new Promise(r => setTimeout(r, 380));
  }
  sessionStorage.setItem('hunt-booted', '1');
  const firstBoot = (() => { try { return !localStorage.getItem('hunt-connect-seen'); } catch { return false; } })();
  const next = () => { if (['', '#/', '#/startup'].includes(location.hash)) { const to = firstBoot ? '#/connect' : '#/'; if (location.hash === to) render(); else location.hash = to; } };
  if (!box?.isConnected) return;
  // Cases past retention wait for a decision; otherwise carry on by itself
  if (checks.some(c => ((c.id === 'retention' || c.id === 'downloads') && c.items?.length) || Object.keys(c.stopped || {}).length)) box.insertAdjacentHTML('beforeend', html`<a class="btn primary sm" href="#/" style="align-self:flex-start;margin-top:6px">Continue →</a>`.s);
  else setTimeout(next, checks.every(c => c.ok) ? 500 : 2500);
};

const SIGNIN = { signed_in: 'signed in', signed_out: 'not signed in', unknown: 'not checked yet' };
const stopsBlock = stopped => Object.entries(stopped || {}).map(([pf, x]) => html`<div class="reason bad" style="flex-direction:column;align-items:stretch;gap:8px">
  <div style="display:flex;gap:12px;align-items:flex-start"><span class="ic">!</span><div><b style="font-weight:600">${x.message}</b>
    <div class="muted" style="font-size:13px;overflow-wrap:anywhere">${when(x.ts)}${x.url ? ` · ${x.url}` : ''}</div></div></div>
  <div class="life" style="padding-left:40px"><button class="btn ghost sm" data-act="resume-ask" data-platform="${pf}">Resume ${pf}…</button></div></div>`);
// `hunt doctor`'s findings the other rows don't already cover, and the downloads still missing (GET /api/setup)
const COVERED = ['ollama', 'model', 'chromium', 'python', 'uv', 'hunt'];
const setupRows = su => !su ? [] : [...su.doctor.filter(d => !d.ok && !COVERED.includes(d.id)).map(d => ({ id: `doctor-${d.id}`, label: d.label, ok: false, detail: [d.detail, d.fix && `To fix: ${d.fix}`].filter(Boolean).join(' · ') })),
  ...(su.items.length ? [{ id: 'downloads', label: 'Downloads', ok: false, detail: 'Hunt needs these; nothing downloads until you say so', items: su.items }] : [])];
const skipped = () => { try { return JSON.parse(localStorage.getItem('hunt-skipped') || '[]'); } catch { return []; } }; // platforms skipped on Connect your accounts
function bootRow(c, keys = []) {
  const extra = c.id === 'sources' ? html`${(c.items || []).filter(x => x.reachable === false).map(x => html`<span class="muted" style="font-size:13px">${x.source}: can’t be reached (${x.detail})</span>`)}
      ${keys.length ? html`<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px">${keys.map(k => html`<a class="acct" href="#/keys" style="font-size:13px;${k.set ? '' : k.required ? 'color:var(--am)' : 'color:var(--mu)'}">${k.set ? html`${k.label} <span style="color:var(--gr)">✓</span>` : `${k.label} · ${k.required ? 'key needed' : k.url ? 'free key available' : 'not set'}`}</a>`)}</div>` : ''}`
    : c.id === 'browser' && c.items ? html`${Object.keys(c.stopped || {}).length ? html`<div style="display:flex;flex-direction:column;gap:6px;margin-top:8px">${stopsBlock(c.stopped)}</div>` : ''}<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px">${c.items.map(x => html`<span class="acct" style="font-size:13px" title="${x.label}: ${SIGNIN[x.state]}">${x.label}${x.state === 'signed_in' ? html` <span style="color:var(--gr)">✓</span>` : skipped().includes(x.platform) ? html` <span class="dim">skipped</span>` : html` <button data-act="browser-open" data-url="${x.url}" style="color:var(--ac)">Sign in</button>`}</span>`)}</div>
      ${c.checked_at ? html`<span class="dim" style="font-size:12.5px">checked ${ago(c.checked_at).toLowerCase()}</span>` : ''}`
    : c.id === 'downloads' ? html`<div style="display:flex;flex-direction:column;gap:6px;margin-top:6px">${c.items.map(x => html`<div class="card" style="padding:10px 12px;display:flex;flex-direction:column;gap:6px">
        <div style="display:flex;justify-content:space-between;gap:8px"><b style="font-weight:500">${x.label}</b><span class="muted" style="font-size:13px">${x.size ? size(x.size) : ''}</span></div>
        ${x.detail ? html`<span class="muted" style="font-size:13px">${x.detail}</span>` : ''}
        <div id="dl-${x.id}">${x.installable ? html`<button class="btn sm" data-act="setup-get" data-id="${x.id}" data-size="${x.size}">Download ${size(x.size)}</button>` : ''}</div></div>`)}</div>`
    : c.id === 'retention' && c.items?.length ? html`<div style="display:flex;flex-direction:column;gap:8px;margin-top:8px">${c.items.map(x => html`<div class="card" style="padding:10px 12px;display:flex;flex-direction:column;gap:6px">
        <div style="display:flex;justify-content:space-between;gap:8px;align-items:baseline"><a href="#/case/${x.slug}/report" style="font-weight:500">${x.label || x.slug}</a><span class="muted" style="font-size:13px">opened ${longDay(x.created)}</span></div>
        <div class="life" id="life-${x.slug}" style="display:flex;gap:6px;flex-wrap:wrap">${x.demo ? html`<button class="btn ghost sm" data-act="demo-delete" data-slug="${x.slug}">Delete the demo</button>`
          : html`<button class="btn ghost sm" data-act="life-ask" data-mode="hold" data-slug="${x.slug}">Keep: legal hold</button><button class="btn ghost sm" data-act="life-ask" data-mode="delete" data-slug="${x.slug}">Move to Trash</button>
          <button class="btn ghost sm" data-act="mini-ask" data-slug="${x.slug}">Remove unused media</button>`}</div></div>`)}</div>` : '';
  return html`<div style="display:flex;align-items:flex-start;gap:13px">
    <span style="width:24px;height:24px;border-radius:50%;flex:none;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;background:${c.ok ? 'var(--gr-bg)' : 'var(--am-bg)'};color:${c.ok ? 'var(--gr)' : 'var(--am)'}">${c.ok ? '✓' : '!'}</span>
    <div style="display:flex;flex-direction:column;gap:1px;min-width:0;flex:1"><span style="font-size:16px">${c.label}</span><span style="font-size:13.5px;color:${c.ok ? 'var(--gr)' : 'var(--am)'}">${c.detail || ''}</span>${extra}</div></div>`;
}

/* Case lifecycle: close, reopen, legal hold, delete to the Trash . The forms open in place. */
const LIFE = {
  close: { label: 'Why it’s closed (optional)', hint: 'e.g. Claim settled', button: 'Close the case', note: 'Searches, scans and watching stop until you reopen it. The report says when it was closed.' },
  hold: { label: 'Why it’s on hold', hint: 'e.g. Litigation pending', button: 'Put on legal hold', note: 'Kept past the 90-day retention period, and can’t be deleted until the hold is lifted.' },
  delete: { label: 'Type the case name to confirm', hint: '', button: 'Move to the Trash', note: 'The whole case folder goes to the Trash; Finder’s Put Back restores it. It’s logged in ~/Hunt/deleted-cases.log.' },
};
const LIFE_DONE = { close: 'Case closed. Watching stopped.', reopen: 'Case reopened. Watching doesn’t restart by itself.', hold: 'On legal hold.', unhold: 'Legal hold lifted.', delete: 'Moved to the Trash.' };
const lifeForm = (slug, mode) => { const f = LIFE[mode]; return html`<div style="display:flex;flex-direction:column;gap:8px;width:100%">
  <label class="field"><span class="label">${f.label}${mode === 'delete' ? html`: <b class="mono" style="color:var(--t2)">${slug}</b>` : ''}</span><input class="input" style="font-size:14.5px" placeholder="${f.hint}" aria-label="${f.label}"></label>
  <span class="muted" style="font-size:13px">${f.note}</span>
  <div style="display:flex;gap:6px"><button class="btn sm ${mode === 'delete' ? '' : 'primary'}" style="${mode === 'delete' ? 'background:var(--rd-bg);color:var(--rd)' : ''}" data-act="life-do" data-mode="${mode}" data-slug="${slug}">${f.button}</button><button class="btn ghost sm" data-act="life-cancel">Cancel</button></div></div>`; };

function toolCard(kind) {
  const person = kind === 'person', col = person ? 'var(--ac)' : 'var(--teal)', hex = person ? '#A3B5F2' : '#7FD4D9';
  return html`<div class="${person ? '' : 'soon-wrap'}" style="position:relative;overflow:hidden;padding:30px;border-radius:26px;background:linear-gradient(160deg,${person ? '#232C47' : '#173236'},#1B1D23 65%);box-shadow:inset 0 0 0 1px ${hex}44,0 30px 60px -34px ${hex}99;display:flex;flex-direction:column;gap:16px;min-height:270px">
    <div style="position:absolute;right:-60px;top:-60px;width:240px;height:240px;border-radius:50%;border:1px solid ${hex}33"></div><div style="position:absolute;right:-10px;top:-10px;width:140px;height:140px;border-radius:50%;border:1px solid ${hex}55"></div><div style="position:absolute;right:52px;top:52px;width:16px;height:16px;border-radius:50%;background:${col};box-shadow:0 0 24px ${col}"></div>
    <div class="${person ? '' : 'soon'}" style="display:flex;flex-direction:column;gap:16px;flex:1">
      <span style="width:56px;height:56px;border-radius:16.8px;background:${col};color:var(--ink);display:flex;align-items:center;justify-content:center;font-size:25px;font-weight:600">${person ? '⌕' : '◎'}</span>
      <div class="h2" style="font-size:32px;margin-top:8px">${person ? 'Find a person' : 'Locate a photo'}</div>
      <div style="font-size:17px;color:var(--t2);line-height:1.5;max-width:420px">${person
        ? 'Start with a name, email, phone or username. Hunt finds their accounts, checks it’s really them, and pulls out the posts that matter.'
        : 'Drop in a photo. Hunt reads signs, landscape and light, and suggests where it was taken — with how sure it is.'}</div>
      <div style="margin-top:auto">${person ? html`<a class="btn primary" href="#/new">Find a person →</a>` : html`<span class="btn teal" aria-disabled="true">Locate a photo →</span>`}</div>
    </div>
    ${person ? '' : html`<span class="soon-tag" style="position:absolute;left:30px;top:30px;transform:translate(64px,14px)">Coming soon</span>`}
  </div>`;
}
const KIND_LABEL = { insurance: 'Insurance claim', background: 'Background check', diligence: 'Due diligence', journalism: 'Journalism' };
const caseRow = c => html`<a class="row" href="#/case/${c.slug}/search">
  <span class="tile-ic">⌕</span>
  <div style="flex:1;min-width:0"><div style="font-size:16.5px;font-weight:500">${c.label || c.slug}${c.demo ? html` <span class="tag" style="background:var(--am-bg);color:var(--am);vertical-align:2px">DEMO</span>` : ''}</div><div style="font-size:14px" class="muted">${[KIND_LABEL[c.kind], c.reference].filter(Boolean).join(' · ') || 'Case'}</div></div>
  <div style="text-align:right;display:flex;flex-direction:column;align-items:flex-end;gap:2px"><div style="font-size:14px;color:${c.closed ? 'var(--mu)' : 'var(--am)'}">${c.headline || ''}</div>
    <div style="display:flex;gap:6px;align-items:center">${c.closed ? html`<span class="tag">Closed</span>` : ''}${c.legal_hold ? html`<span class="tag hold">Legal hold</span>` : c.retention_due ? html`<span class="tag warn" title="Opened over 90 days ago: hold it or delete it">Past 90 days</span>` : ''}<span style="font-size:13px" class="dim">${ago(c.updated || c.created)}</span></div></div></a>`;

screens.home = async () => {
  let cases = [];
  try { cases = await api('/api/cases'); } catch (e) { fail(e); }
  if (!status.checked) api('/api/startup').then(s => { status = { proxy: s.proxy, checked: true }; if ($('#proxy-chip')) $('#proxy-chip').outerHTML = proxyChip().s; }).catch(() => {}); // slow (it probes every source): never holds the page
  mount(html`${glows(['calc(50% - 550px)', '-320px', 1100, 'rgba(163,181,242,.12)'])}${topHome()}
  <main class="screen" style="align-items:center;gap:34px;padding:40px 24px 48px">
    <div style="text-align:center"><div class="h1">What do you need to find?</div><div class="sub" style="font-size:18px;margin-top:8px">Your cases, photos and videos stay on this Mac.</div></div>
    <div class="two-up" style="width:min(1080px,100%);gap:20px">${toolCard('person')}${toolCard('photo')}</div>
    <div style="width:min(1080px,100%);display:flex;flex-direction:column;gap:10px">
      <div style="display:flex;justify-content:space-between;align-items:baseline;gap:16px"><span style="font-weight:600;font-size:19px">Recent cases</span>
        <span style="display:flex;gap:16px"><button class="muted" style="font-size:15px" data-act="bring-open">Bring a case in…</button>${cases.length > 4 ? html`<a href="#/cases" class="muted" style="font-size:15px">See all</a>` : ''}</span></div>
      <div id="bring" class="hidden"></div>
      ${cases.length ? html`<div class="two-up" style="gap:10px">${cases.slice(0, 4).map(caseRow)}</div>`
        : html`<div class="empty">No cases yet. Start one with <b>Find a person</b>.</div>`}
      ${cases.length ? '' : demoCard()}
    </div>
  </main>`);
};
screens.cases = async () => {
  let cases = []; try { cases = await api('/api/cases'); } catch (e) { fail(e); }
  mount(html`${topHome()}<main class="screen" style="align-items:center;padding:24px"><div style="width:min(1080px,100%);display:flex;flex-direction:column;gap:10px">
    <div style="display:flex;justify-content:space-between;align-items:baseline;margin-bottom:12px"><div class="h2">All cases</div><button class="muted" style="font-size:15px" data-act="bring-open">Bring a case in…</button></div>
    <div id="bring" class="hidden"></div>${cases.length ? cases.map(caseRow) : html`<div class="empty">No cases yet.</div>`}</div></main>`);
};

/* New case wizard: Who, Why, Tool on one page, as in the design */
const LOOK_FOR = [['activity', 'Physical activity', true], ['lifting', 'Lifting or carrying', true], ['sport', 'Sport and gym', true], ['walks', 'Long walks or hikes', true],
  ['travel', 'Travel', true], ['other_job', 'Working another job', false], ['driving', 'Driving', false], ['injury', 'Mentions of the injury', true]];
const lookLabel = k => LOOK_FOR.find(l => l[0] === k)?.[1] || k;
const KIND_CHOICES = [['insurance', 'Insurance claim', '⛨', 'var(--am)', 'rgba(0,0,0,.2)'], ['background', 'Background', '◉', 'var(--ac)', 'var(--ac-bg)'],
  ['diligence', 'Diligence', '▤', 'var(--violet)', 'var(--violet-bg)'], ['journalism', 'Journalism', '✎', 'var(--teal)', 'var(--teal-bg)']];
let wiz;
const WIZ_HEADER = ['client', 'adjuster', 'file_number', 'assignment_date', 'subject_dob']; // optional, for the report header
const newWizard = () => ({ seeds: [], kind: 'insurance', look_for: LOOK_FOR.filter(l => l[2]).map(l => l[0]), custom: [], purpose: '', reference: '', injury_date: '', limits: '',
  ...Object.fromEntries(WIZ_HEADER.map(k => [k, ''])), country: '', state: '', faceOn: false, faceBasis: '', faceFiles: [], gate: null });
screens.new = () => { wiz ??= newWizard(); drawWizard(); };
function drawWizard() {
  const w = wiz, step = wizStep();
  mount(html`<div class="screen" style="background:#121318">
    ${glows(['-160px', '-200px', 700, 'rgba(163,181,242,.18)'], ['calc(100% - 640px)', 'calc(100% - 520px)', 760, 'rgba(127,212,217,.12)'])}
    <header class="top" style="gap:18px">${brand}<a href="#/" data-act="wiz-cancel" class="muted" style="margin-left:auto;font-size:15px">Cancel</a></header>
    <form id="wiz" class="wiz-grid" autocomplete="off">
      <div style="display:flex;flex-direction:column;gap:22px;padding-top:4px">
        <div id="wiz-steps" style="display:flex;gap:8px">${wizPills(step)}</div>
        <div class="h1" style="font-size:48px;line-height:1">Who are you<br><span class="grad">looking into?</span></div>
        <label style="padding:14px 14px 14px 20px;border-radius:20px;background:rgba(27,29,35,.85);box-shadow:0 0 0 1.5px #3A4466,0 24px 50px -24px rgba(163,181,242,.45);display:flex;flex-wrap:wrap;gap:8px;align-items:center;cursor:text">
          <span id="seed-pills" style="display:contents">${w.seeds.map(s => seedPill(s, seedKind(s), true))}</span>
          <input id="seed-in" class="input" style="flex:1;min-width:220px;background:none;padding:6px 4px" placeholder="${w.seeds.length ? 'Add another…' : 'Paste anything… a name, email, phone, username, profile link, date of birth or address'}" aria-label="Who are you looking into">
        </label>
        <span id="seed-hint" class="muted" style="font-size:14px;margin-top:-12px">${placeHint()}</span>
        <div style="display:flex;flex-direction:column;gap:12px">
          <span class="t2">What’s it for?</span>
          <div style="display:flex;gap:10px;flex-wrap:wrap">${KIND_CHOICES.map(([k, label, ic, col, bg]) => html`<button type="button" class="choice ${w.kind === k ? 'on' : ''}" data-act="wiz-kind" data-kind="${k}"><span class="ic" style="background:${bg};color:${col}">${ic}</span>${label}</button>`)}</div>
          <div class="field"><span class="label">Who asked, and why it’s lawful <span style="color:var(--am)">· required</span></span>
            <input class="input" name="purpose" value="${w.purpose}" placeholder="e.g. Northgate Mutual, claim WC-88412: disputed injury claim, permissible purpose on file">
            <span class="dim" style="font-size:12.5px">${NO_PRETEXT}</span></div>
          <div class="field"><span class="label">Claim or reference number</span><input class="input" name="reference" value="${w.reference}" placeholder="e.g. WC-88412"></div>
          <details id="wiz-header" ${w.headerOpen || WIZ_HEADER.some(k => w[k]) ? 'open' : ''} style="border-radius:14px;background:rgba(255,255,255,.02);padding:4px 12px">
            <summary class="muted" style="cursor:pointer;padding:8px 4px">For the report header <span class="dim">· optional, and can be filled in later</span></summary>
            <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px;padding:6px 0 12px">
              ${DETAIL_FIELDS.filter(([k]) => WIZ_HEADER.includes(k)).map(([k, label, hint]) => html`<label class="field"><span class="label">${label}</span><input class="input" name="${k}" ${hint === 'date' ? raw('type="date"') : ''} value="${w[k]}" placeholder="${hint === 'date' ? '' : hint}"></label>`)}</div></details>
          ${faceStep(w)}
          ${w.kind === 'insurance' ? html`<div style="padding:18px;border-radius:18px;background:linear-gradient(160deg,rgba(51,41,26,.7),rgba(27,29,35,.9) 70%);box-shadow:inset 0 0 0 1px rgba(237,190,98,.3);display:flex;flex-direction:column;gap:14px">
            <div style="display:grid;grid-template-columns:200px 1fr;gap:10px">
              <div class="field"><span class="label">Injury date</span><input class="input" type="date" name="injury_date" value="${w.injury_date}"></div>
              <div class="field"><span class="label">What they say they can’t do</span><input class="input" name="limits" value="${w.limits}" placeholder="e.g. Lift over 5 kg, walk far, drive long distances"></div>
            </div>
            ${lookFor(w)}</div>` : lookFor(w)}
        </div>
      </div>
      <div style="display:flex;flex-direction:column;gap:14px;padding-top:56px">
        <span class="t2">Pick a tool</span>
        <div style="padding:22px;border-radius:22px;background:linear-gradient(160deg,#232C47,#1B1D23 70%);box-shadow:inset 0 0 0 2px var(--ac),0 24px 50px -26px #A3B5F288;display:flex;flex-direction:column;gap:12px">
          <div style="display:flex;align-items:center;justify-content:space-between"><span style="width:48px;height:48px;border-radius:14.4px;background:var(--ac);color:var(--ink);display:flex;align-items:center;justify-content:center;font-size:21.6px;font-weight:600">⌕</span><span style="width:24px;height:24px;border-radius:50%;background:var(--ac);color:var(--ink);display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:700">✓</span></div>
          <div class="h3">Find a person</div><div style="font-size:15px;color:var(--t2);line-height:1.45">Find their accounts, check it’s really them, and pull out the posts that matter.</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px">${['Social accounts', 'Posts', 'Same-name check'].map(t => html`<span style="padding:4px 10px;border-radius:999px;background:rgba(255,255,255,.05);font-size:13px;color:var(--t2)">${t}</span>`)}<span style="padding:4px 10px;border-radius:999px;background:rgba(255,255,255,.05);font-size:13px;color:var(--t2)">Public records</span></div>
        </div>
        <div style="position:relative;padding:22px;border-radius:22px;background:var(--panel);box-shadow:inset 0 0 0 1px var(--edge)">
          <div class="soon" style="display:flex;flex-direction:column;gap:12px">
            <span style="width:48px;height:48px;border-radius:14.4px;background:var(--teal-bg);color:var(--teal);display:flex;align-items:center;justify-content:center;font-size:21.6px;font-weight:600">◎</span>
            <div class="h3">Locate a photo</div><div style="font-size:15px;color:var(--t2);line-height:1.45">Work out where a photo was taken from the clues in it.</div>
          </div><span class="soon-tag" style="position:absolute;right:22px;top:22px">Coming soon</span>
        </div>
        <div style="display:flex;gap:16px;flex-wrap:wrap;font-size:14px" class="t2">
          <span><span style="color:var(--gr)">●</span> Public posts only</span><span><span style="color:var(--gr)">●</span> Blurs photos that may show children</span><span><span style="color:var(--gr)">●</span> Asks before keeping past 90 days</span>
        </div>
        <div id="wiz-seen"></div>
        <button class="btn primary" data-act="wiz-start" ${step < 3 ? 'disabled' : ''} style="align-self:flex-start;margin-top:6px">Start searching →</button>
        <span id="wiz-hint" class="muted" style="font-size:14px">${wizHint(step)}</span>
      </div>
    </form></div>`);
  const input = $('#seed-in');
  input.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); addSeeds(input.value); } else if (e.key === 'Backspace' && !input.value && w.seeds.length) { w.seeds.pop(); refreshSeeds(); } });
  input.addEventListener('paste', e => { const t = e.clipboardData.getData('text'); if (/[\n,;]/.test(t)) { e.preventDefault(); addSeeds(t); } });
  input.addEventListener('blur', () => input.value.trim() && addSeeds(input.value));
  $('#wiz').addEventListener('input', e => { if (e.target.name) { w[e.target.name] = e.target.value; if (['purpose', 'faceBasis'].includes(e.target.name)) refreshStart(); } });
  if (w.seeds.length) input.placeholder = 'Add another…';
  $('#wiz').addEventListener('submit', e => e.preventDefault());
  if (document.activeElement === document.body) input.focus();
  wizSeen();
}
/* Face comparison with a reference photo : optional, off by default, allowed only where the
   subject lives permits it. The rule that decides is shown as the server words it. */
const US_STATES = 'AL Alabama|AK Alaska|AZ Arizona|AR Arkansas|CA California|CO Colorado|CT Connecticut|DE Delaware|DC District of Columbia|FL Florida|GA Georgia|HI Hawaii|ID Idaho|IL Illinois|IN Indiana|IA Iowa|KS Kansas|KY Kentucky|LA Louisiana|ME Maine|MD Maryland|MA Massachusetts|MI Michigan|MN Minnesota|MS Mississippi|MO Missouri|MT Montana|NE Nebraska|NV Nevada|NH New Hampshire|NJ New Jersey|NM New Mexico|NY New York|NC North Carolina|ND North Dakota|OH Ohio|OK Oklahoma|OR Oregon|PA Pennsylvania|RI Rhode Island|SC South Carolina|SD South Dakota|TN Tennessee|TX Texas|UT Utah|VT Vermont|VA Virginia|WA Washington|WV West Virginia|WI Wisconsin|WY Wyoming'.split('|').map(x => [x.slice(0, 2), x.slice(3)]);
let countries = null; // [[ISO code, name]]: the server's list (case.COUNTRIES; test_app keeps them equal), named by the browser
const ISO_COUNTRIES = 'AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS XK YE YT ZA ZM ZW'.split(' ');
const countryList = () => countries ??= (() => { const dn = new Intl.DisplayNames(['en'], { type: 'region' });
  return ISO_COUNTRIES.map(code => [code, dn.of(code) || code]).sort((x, y) => x[1].localeCompare(y[1])); })();
const residenceOf = w => w.country === 'US' ? (w.state ? `US-${w.state}` : 'US') : w.country;
function faceStep(w) {
  const r = residenceOf(w), g = w.gate;
  return html`<details id="wiz-face" ${w.faceOpen || w.country ? 'open' : ''} style="border-radius:14px;background:rgba(255,255,255,.02);padding:4px 12px">
    <summary class="muted" style="cursor:pointer;padding:8px 4px">Where they live, and comparing faces <span class="dim">· optional, off by default</span></summary>
    <div style="display:flex;flex-direction:column;gap:10px;padding:6px 0 12px">
      <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px">
        <label class="field"><span class="label">Country they live in</span><select class="input" id="wiz-country"><option value="">Not known</option><option value="US" ${w.country === 'US' ? 'selected' : ''}>United States</option>
          ${countryList().filter(([c]) => c !== 'US').map(([c, n]) => html`<option value="${c}" ${w.country === c ? 'selected' : ''}>${n}</option>`)}</select></label>
        ${w.country === 'US' ? html`<label class="field"><span class="label">State</span><select class="input" id="wiz-state"><option value="">Not known</option>${US_STATES.map(([c, n]) => html`<option value="${c}" ${w.state === c ? 'selected' : ''}>${n}</option>`)}</select></label>` : ''}</div>
      ${!r ? html`<span class="muted" style="font-size:13.5px">Face comparison needs to know where the subject lives: several states and countries forbid it without written consent.</span>`
        : !g ? html`<span class="muted" style="font-size:13.5px">Checking the rules for ${r}…</span>`
        : !g.allowed ? html`<div class="reason warn" style="font-size:14px"><span class="ic">!</span><span>Face comparison isn’t available for this subject: ${g.rule}.</span></div>`
        : html`<div class="reason" style="font-size:14px"><span class="ic">✓</span><span>Allowed where they live (${g.rule}). It stays off unless you turn it on.</span></div>
          <label style="display:flex;gap:10px;align-items:center;cursor:pointer"><input type="checkbox" id="wiz-face-on" ${w.faceOn ? 'checked' : ''} style="width:18px;height:18px;accent-color:var(--ac)"><b>Compare faces with a reference photo</b></label>
          ${w.faceOn ? html`<label class="field"><span class="label">Your legal basis <span style="color:var(--am)">· required</span></span><input class="input" name="faceBasis" value="${w.faceBasis}" placeholder="e.g. claimant signed the consent form, file 4521"></label>
            <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><label class="btn sm" for="wiz-ref" style="cursor:pointer">Choose reference photos</label>
              <span class="muted" style="font-size:13.5px">${w.faceFiles.length ? w.faceFiles.map(f => f.name).join(', ') : 'A clear, recent, front-facing photo of the subject'}</span></div>
            <input type="file" id="wiz-ref" accept="image/jpeg,image/png,.heic" multiple hidden>
            <span class="dim" style="font-size:12.5px">Hunt compares faces on this Mac, one photo at a time, and keeps the reference photo as case evidence, never a face template. A match is a lead to check, never proof on its own.</span>` : ''}`}
    </div></details>`;
}
async function wizGate() { // the rule for where they live, as the server words it
  const r = residenceOf(wiz); wiz.gate = null; if (!r) return;
  try { const g = await api(`/api/face/gate?residence=${encodeURIComponent(r)}`); if (residenceOf(wiz) === r) { wiz.gate = g; if (!g.allowed) wiz.faceOn = false; drawWizard(); } } catch (e) { fail(e); }
}
const lookFor = w => html`<div style="display:flex;flex-direction:column;gap:8px"><span style="font-size:15px;font-weight:500">What should Hunt look for in their posts?</span>
  <div style="display:flex;flex-wrap:wrap;gap:7px">${LOOK_FOR.map(([k, label]) => html`<button type="button" class="tick ${w.look_for.includes(k) ? 'on' : ''}" data-act="wiz-look" data-key="${k}">${w.look_for.includes(k) ? '✓ ' : ''}${label}</button>`)}
  ${w.custom.map(c => html`<button type="button" class="tick on" data-act="wiz-custom-remove" data-value="${c}">✓ ${c} ×</button>`)}
  <input class="tick add" id="custom-in" placeholder="+ Add your own" style="width:150px;outline:0" aria-label="Add your own thing to look for"></div></div>`;
const wizStep = () => !wiz.seeds.length ? 1 : !wiz.purpose.trim() ? 2 : wiz.faceOn && (!wiz.faceBasis.trim() || !wiz.faceFiles.length) ? 2.5 : 3;
const wizHint = step => step === 1 ? 'Add at least one thing you know about them.' : step === 2 ? 'Say who asked and why it’s lawful.'
  : step === 2.5 ? 'Comparing faces needs your legal basis and a reference photo, or turn it off.' : '';
const wizPills = step => [[1, 'Who', 'var(--ac)'], [2, 'Why', 'var(--violet)'], [3, 'Tool', 'var(--teal)']].map(([n, label, col]) =>
  html`<span class="step ${step === n ? 'now' : step > n ? 'done' : ''}" style="padding:7px 14px 7px 7px"><span class="n" style="${step >= n ? `background:${col};color:var(--ink);box-shadow:none` : ''}">${n}</span>${label}</span>`);
// Seeds and the start state refresh in place: re-rendering the form would steal focus from the field being typed in.
function addSeeds(text) {
  const parts = text.split(/[\n,;]+/).map(s => s.trim()).filter(Boolean);
  for (const p of parts) if (!wiz.seeds.includes(p)) wiz.seeds.push(p);
  const input = $('#seed-in'); if (input) input.value = '';
  refreshSeeds();
}
// A name alone matches namesakes in public records; the place they live tells them apart
const placeHint = () => wiz.seeds.some(x => seedKind(x) === 'name') && !wiz.seeds.some(x => ['location', 'address'].includes(seedKind(x)))
  ? 'Add the city or state they live in, e.g. location: Springfield, IL. It tells them apart from others with the same name in public records.' : '';
function refreshSeeds() {
  wizSeen(); $('#seed-hint').textContent = placeHint();
  $('#seed-pills').innerHTML = fmt(wiz.seeds.map(s => seedPill(s, seedKind(s), true)));
  $('#seed-in').placeholder = wiz.seeds.length ? 'Add another…' : 'Paste anything… a name, email, phone, username, profile link, date of birth or address';
  refreshStart();
}
function refreshStart() {
  const step = wizStep(), b = $('[data-act="wiz-start"]');
  if (b) b.disabled = step < 3;
  $('#wiz-steps').innerHTML = fmt(wizPills(step)); $('#wiz-hint').textContent = wizHint(step);
}
// An evidence picture that no longer loads (removed at retention, the project notes point 21) shows as such, not as a broken image
document.addEventListener('error', e => {
  const el = e.target; if (el.tagName !== 'IMG' || !/\/evidence\//.test(el.src)) return;
  const box = document.createElement('span'); box.className = 'thumb gone'; box.style.cssText = el.style.cssText; box.title = 'This file is no longer in the case; the case log says when and why';
  box.textContent = 'Removed from the case'; el.replaceWith(box);
}, true);
const keepOpen = new Set(); // sections she opened stay open when the screen redraws after a decision
document.addEventListener('toggle', e => {
  if (['acct-details', 'rej-details', 'ns-more'].includes(e.target.id)) keepOpen[e.target.open ? 'add' : 'delete'](e.target.id);
  if (e.target.id === 'wiz-header' && wiz) wiz.headerOpen = e.target.open;
  if (e.target.id === 'wiz-face' && wiz) wiz.faceOpen = e.target.open;
  if (e.target.id === 'alerts' && e.target.open) api(`/api/cases/${encodeURIComponent(e.target.dataset.slug)}/alerts/seen`, { method: 'POST', body: {} }).catch(() => {});
}, true);
document.addEventListener('keydown', e => { if (e.target.id === 'note-text' && e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); saveNote(); } });
document.addEventListener('keydown', e => { if (e.target.id === 'me-add' && e.key === 'Enter') { e.preventDefault(); actions['me-add']($('[data-act="me-add"]')); } });
document.addEventListener('keydown', e => {
  if (e.target.id === 'custom-in' && e.key === 'Enter') { e.preventDefault(); const v = e.target.value.trim(); if (v && !wiz.custom.includes(v)) wiz.custom.push(v); drawWizard(); $('#custom-in')?.focus(); }
});

/* Find a person, 1: search */
let live = { es: null };
function stopLive() { live.es?.close(); live = { es: null }; }
const loadCase = slug => api(`/api/cases/${encodeURIComponent(slug)}`);
const handleOf = url => { try { const p = new URL(url).pathname.split('/').filter(Boolean); return p.length ? '@' + p[p.length - 1].replace(/^@/, '') : new URL(url).hostname; } catch { return ''; } };

screens.search = async slug => {
  const c = await loadCase(slug);
  mount(html`${topCase(c, 'search')}<main class="screen" style="align-items:center;padding:8px 16px 16px;gap:14px">
    <div style="width:min(920px,100%);display:flex;align-items:center;gap:8px;padding:10px 10px 10px 18px;border-radius:18px;background:var(--panel);box-shadow:0 0 0 1px var(--edge),0 20px 40px -24px rgba(163,181,242,.35)">
      <span style="color:var(--ac);font-size:18px">⌕</span>
      <div style="flex:1;display:flex;gap:6px;flex-wrap:wrap;align-items:center">${c.seeds.map(s => seedPill(s.value, s.kind, false))}
        <input id="more-seeds" class="input" style="flex:1;min-width:160px;background:none;padding:6px" placeholder="Add more…" aria-label="Add more to search"></div>
      <button class="btn primary" style="padding:11px 22px" data-act="search-run" data-slug="${slug}">Search</button>
    </div>
    <div id="placing" class="hidden" style="width:min(920px,100%);display:flex;flex-direction:column;gap:6px;padding:0 6px" role="status" aria-live="polite">
      <span class="t2" style="font-size:14px"></span><div class="bar" style="height:3px"><i></i></div></div>
    <div style="position:relative;width:100%;flex:1;min-height:420px;border-radius:22px;background:var(--bg);box-shadow:inset 0 0 0 1px var(--edge);overflow:hidden">
      <hunt-cluster id="cluster" style="position:absolute;inset:0"></hunt-cluster>
      <div style="position:absolute;right:20px;bottom:18px;display:flex;align-items:center;gap:14px;padding:12px 12px 12px 20px;border-radius:16px;background:rgba(27,29,35,.9)">
        <span id="search-note" class="t2" style="font-size:15px">${c.steps.search === 'done' ? 'Search finished' : 'When it’s done'}</span>
        <a id="to-identity" class="btn primary sm" href="#/case/${slug}/identity" ${c.steps.search === 'done' ? '' : raw('aria-disabled="true" tabindex="-1" style="pointer-events:none;opacity:.45"')}>Check it’s them →</a>
      </div>
    </div>
    <div id="more-leads" style="width:min(920px,100%)"></div></main>`);
  const cl = $('#cluster'); cl.update({ label: c.details.label });
  if (c.steps.search === 'done' && !c.active_job) return showResults(slug, cl);
  if (c.active_job?.kind === 'search') watchSearch(slug, c.active_job.id, cl);
};
async function showResults(slug, cl) {
  try {
    const p = await api(`/api/cases/${encodeURIComponent(slug)}/person`);
    const accounts = p.accounts.map(a => ({ ...a, handle: a.handle || handleOf(a.url) }));
    cl.update({ stage: 'done', accounts, namesakes: p.namesakes.map(n => ({ label: n.label, why: n.why?.[0] })),
      badges: p.summary.map(s => s.text), headline: accounts.length ? `${accounts.length} account${accounts.length > 1 ? 's' : ''}, each ${capped(p.weakest_verdict) || 'likely'} or better` : 'No likely accounts yet' });
    moreLeads(slug);
  } catch (e) { fail(e); }
}
/* More to search (pivot.suggestions): what the likely accounts list. She picks; nothing is searched until she says so */
let leadPicks = new Set(), leadFrom = {}; // leadFrom: pick -> the account it came from (never counted for that account)
async function moreLeads(slug) {
  const { suggestions: s } = await api(`/api/cases/${encodeURIComponent(slug)}/suggestions`).catch(() => ({ suggestions: [] }));
  const box = $('#more-leads'); if (!box) return;
  leadPicks = new Set(s.map(x => `${x.kind}:${x.value}`));
  leadFrom = Object.fromEntries(s.filter(x => x.source_url).map(x => [`${x.kind}:${x.value}`, x.source_url]));
  box.innerHTML = s.length ? html`<div class="panel" style="padding:16px 18px;display:flex;flex-direction:column;gap:10px">
    <div><b>Found on the accounts that look like them</b> <span class="muted" style="font-size:14px">· search these too? Each came from an account Hunt thinks is theirs.</span></div>
    <div style="display:flex;flex-wrap:wrap;gap:7px">${s.map(x => html`<button type="button" class="tick on" data-act="lead-pick" data-key="${x.kind}:${x.value}" title="${x.why}">✓ ${x.value}</button>`)}</div>
    <div style="display:flex;align-items:center;gap:12px"><button class="btn primary sm" data-act="leads-search" data-slug="${slug}">Search the ${s.length} ticked</button><span class="dim" style="font-size:12.5px">Hover one to see where it came from.</span></div></div>`.s : '';
}
// Places not in the town table on this Mac (geo.py) go to OpenStreetMap at one request a second, so a big case can take minutes: say how far it's got
function placing(ev) {
  const box = $('#placing'); if (!box) return;
  box.classList.toggle('hidden', !ev || ev.done >= ev.total);
  if (!ev) return;
  const left = ev.left_s >= 90 ? `, about ${Math.round(ev.left_s / 60)} min left` : ev.left_s >= 45 ? ', about a minute left' : ev.left_s > 0 ? ', under a minute left' : '';
  box.querySelector('span').textContent = `Placing locations: ${ev.done} of ${ev.total}${left} (those not known on this Mac go to OpenStreetMap, one a second)`;
  box.querySelector('i').style.transform = `scaleX(${ev.total ? ev.done / ev.total : 0})`;
}
function watchSearch(slug, job, cl) {
  stopLive();
  const sources = new Map(), accounts = new Map();
  live.es = follow(job, ev => {
    if (ev.type === 'stage') { cl.update({ stage: ev.stage === 'done' ? 'checking' : ev.stage }); if (ev.stage !== 'finding') placing(null); }
    if (ev.type === 'places') placing(ev);
    if (ev.type === 'source') {
      sources.set(`${ev.source}:${ev.seed}`, ev);
      const all = [...sources.values()], running = all.filter(s => s.status === 'running').length, checked = all.reduce((n, s) => n + (s.checked || 0), 0);
      cl.update({ sites: { checked, total: checked + running * 500, found: all.reduce((n, s) => n + (s.found || 0), 0) } }); // ponytail: ~500 checks per running source until it reports
    }
    if (ev.type === 'account') { accounts.set(ev.url, { ...ev, handle: handleOf(ev.url) }); cl.update({ accounts: [...accounts.values()].sort((a, b) => b.probability - a.probability) }); }
    if (ev.type === 'error') { fail(new Error(ev.message)); }
    if (ev.type === 'done') {
      stopLive(); $('#search-note').textContent = 'Search finished';
      const b = $('#to-identity'); b.removeAttribute('aria-disabled'); b.removeAttribute('style'); b.removeAttribute('tabindex');
      showResults(slug, cl);
    }
  });
}

/* Find a person, 2: is it them? */
screens.identity = async slug => {
  const [c, p] = await Promise.all([loadCase(slug), api(`/api/cases/${encodeURIComponent(slug)}/person`)]);
  const accts = p.accounts, n = accts.length, weakest = p.weakest_verdict, low = Math.min(...accts.map(a => a.probability ?? 1));
  const avatar = accts.find(a => a.avatar)?.avatar;
  mount(html`${topCase(c, 'identity')}<main class="screen" style="align-items:center;padding:6px 16px 32px;gap:18px">
    ${identityTabs(slug, 'identity')}
    <div style="text-align:center;display:flex;flex-direction:column;gap:8px"><div class="h2">Is this them?</div>
      <div class="sub">${n ? `We found ${n} account${n > 1 ? 's' : ''} that look like the same person.` : 'No account looks likely enough yet. Add more of what you know and search again.'}</div></div>
    ${personSummary(c, p)}
    ${n ? html`<div style="width:min(880px,100%);background:linear-gradient(180deg,#1E2230,#1B1D23 40%);border-radius:24px;padding:28px;box-shadow:inset 0 0 0 1px var(--edge);display:flex;flex-direction:column;gap:20px">
      <div style="display:flex;align-items:center;gap:24px">
        <div style="width:96px;height:96px;border-radius:50%;overflow:hidden;flex:none;box-shadow:0 0 0 3px var(--raise)">${avatar ? html`<img src="${avatar}" alt="" style="width:100%;height:100%;object-fit:cover">` : html`<div class="thumb" style="height:96px;display:flex;align-items:center;justify-content:center;color:var(--mu);font-size:13px">photo</div>`}</div>
        <div style="flex:1;min-width:0"><div class="h2" style="font-size:30px">${c.details.label}</div><div class="sub" style="margin-top:4px">${n} account${n > 1 ? 's' : ''}</div>
          <div style="display:flex;gap:6px;margin-top:12px;flex-wrap:wrap">${accts.map(a => html`<span class="acct"><span class="dot" style="background:${siteColor(a.site)}"></span>${a.site}</span>`)}</div></div>
        <div class="ring" style="--p:${Math.round(low * 100)}"><div><span style="font-weight:600;font-size:30px">${n}</span><span class="verdict">each ${capped(weakest) || 'likely'}<br>or better</span></div></div>
      </div>
      <div style="display:flex;flex-direction:column;gap:8px">${p.summary.map(s => html`<div class="reason"><span class="ic">✓</span><span>${s.text}</span></div>`)}</div>
      <details id="acct-details" ${keepOpen.has('acct-details') ? 'open' : ''} style="border-radius:14px;background:rgba(255,255,255,.02);padding:4px 12px"><summary class="muted" style="cursor:pointer;padding:8px 4px">Each account, with its own reasons</summary>
        <div style="display:flex;flex-direction:column;gap:6px;padding:6px 0 10px">${accts.map(a => html`<div style="display:flex;gap:12px;align-items:flex-start;padding:10px;border-radius:12px;background:var(--panel)">
          <span class="dot" style="margin-top:7px;background:${siteColor(a.site)}"></span>
          <div style="flex:1;min-width:0"><div><b>${a.site}</b> <span class="muted">${a.handle || handleOf(a.url)}</span> · <span style="color:${VERDICT_COLOR[a.verdict] || 'var(--t2)'}">${pct(a.probability)} ${capped(a.verdict)}</span>${a.decision ? html` · <span class="muted">you said: ${a.decision === 'him' ? 'them' : a.decision === 'not him' ? 'not them' : 'unsure'}</span>` : ''}</div>
            <div class="muted" style="font-size:13.5px">${a.reasons.join(' · ')}</div></div>
          <button class="btn ghost sm" data-act="note-open" data-about="account" data-ref="${a.url}" data-title="Notes on the ${a.site} account">Note</button>
          <button class="btn ghost sm" data-act="decide" data-url="${a.url}" data-decision="not him">Not them</button></div>`)}</div></details>
      <div style="display:flex;gap:10px">
        <button class="btn good" data-act="decide-all" data-decision="him">Yes, it’s them</button>
        <button class="btn ghost" data-act="decide-all" data-decision="unsure">Not sure yet</button>
        <button class="btn ghost" data-act="decide-all" data-decision="not him">No</button>
        ${p.decision ? html`<span class="muted" style="align-self:center;margin-left:8px">You said: ${p.decision === 'him' ? 'yes' : p.decision === 'not him' ? 'no' : 'not sure'}</span>` : ''}
      </div>
    </div>` : ''}
    ${faceRows(p)}
    ${possibleBlock(p)}
    ${recordsPanel(p)}
    ${peopleSearch(slug, p)}
    ${p.namesakes.length ? html`<div style="width:min(880px,100%);display:flex;flex-direction:column;gap:10px">
      <div style="display:flex;justify-content:space-between;align-items:baseline"><span style="font-weight:600;font-size:19px">Others with the same name</span><span class="muted" style="font-size:14.5px">We’ll mention these in the report</span></div>
      ${p.namesakes.slice(0, 10).map(namesakeRow)}
      ${p.namesakes.length > 10 ? html`<details id="ns-more" ${keepOpen.has('ns-more') ? 'open' : ''}><summary class="muted" style="cursor:pointer;padding:6px 2px">Show all ${p.namesakes.length} with the same name</summary>
        <div style="display:flex;flex-direction:column;gap:10px;padding-top:6px">${p.namesakes.slice(10).map(namesakeRow)}</div></details>` : ''}
    </div>` : ''}
    <div id="rejected" style="width:min(880px,100%)"></div>
    <div id="person-browse" style="width:min(880px,100%)"></div>
    <div id="seen-here" style="width:min(880px,100%)"></div>
  </main>`);
  if (p.decision === 'him' || accts.some(a => a.decision === 'him')) api(`/api/cases/${encodeURIComponent(slug)}/checklist`).then(cl => {
    if ($('#person-browse') && cl.accounts.length) $('#person-browse').innerHTML = html`<a class="panel row" href="#/case/${slug}/worklist" style="padding:18px;gap:16px"><span class="tile-ic">▤</span>
      <div style="flex:1"><b>Next: the worklist</b><div class="muted" style="font-size:14px">${cl.accounts.map(a => a.platform).join(', ')}: open each in the Hunt Browser and scroll; Hunt records and scans what loads.</div></div><span style="color:var(--ac)">Open →</span></a>`.s; }).catch(() => {});
  api(`/api/cases/${encodeURIComponent(slug)}/case.json`).then(cj => { // what she ruled out stays visible, and can be taken back
    const out = cj.candidates.filter(x => x.decision === 'not him' && !p.namesakes.some(n => n.url === x.url));
    if (out.length && $('#rejected')) $('#rejected').innerHTML = html`<details id="rej-details" ${keepOpen.has('rej-details') ? 'open' : ''} class="panel" style="padding:4px 16px"><summary class="muted" style="cursor:pointer;padding:12px 0">You said not them (${out.length})</summary>
      <div style="display:flex;flex-direction:column;gap:6px;padding-bottom:12px">${out.map(x => html`<div class="row" style="padding:10px 12px;background:var(--panel-2)"><span class="dot" style="background:${siteColor(x.site)}"></span>
        <div style="flex:1;min-width:0"><b style="font-weight:500">${x.site}</b> <span class="muted">${handleOf(x.url)}</span></div>
        <button class="btn ghost sm" data-act="decide" data-url="${x.url}" data-decision="unsure" title="Takes back “not them”: logged as unsure">Undo</button></div>`)}</div></details>`.s;
  }).catch(() => {});
  api(`/api/cases/${encodeURIComponent(slug)}/seen-before`).then(r => { if ($('#seen-here')) $("#seen-here").innerHTML = fmt(seenBox(r, slug)); }).catch(() => {});
  if (document.querySelector('[data-links]')) api(`/api/cases/${encodeURIComponent(slug)}/records/links`).then(recordLinks).catch(() => {});
  if ($('#pc-relatives') && c.details.kind !== 'background') api(`/api/cases/${encodeURIComponent(slug)}/people`).then(r => {
    const xs = r.people.filter(x => !x.hidden).map(x => ({ value: x.minor ? 'a child' : x.name || `${x.labels[0]}, not named`, note: x.minor || !x.name ? '' : x.labels[0],
      sources: x.cites.map(ct => `${SOURCE_WORD[ct.kind] || ct.kind}${/^https?:\/\//.test(ct.url || '') ? ` on ${new URL(ct.url).hostname.replace(/^www\./, '')}` : ''}`) }));
    if (xs.length && $('#pc-relatives')) $('#pc-relatives').outerHTML = factCol('Possible relatives and associates', xs, x => factLine(x, x.note)).s;
  }).catch(() => {});
};

/* The person as a people-search result (GET /person's profile): only what the accounts and records judged to be them
   show, each fact with how many sources show it and, on hover, which. Relatives are filled in from People around. */
const factLine = (f, note = '') => html`<span title="${f.sources.join('\n')}" style="display:flex;gap:6px;align-items:baseline;min-width:0">
  <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${f.value}</span><span class="dim" style="font-size:12px;white-space:nowrap">${note ? `${note} · ` : ''}${f.sources.length} source${f.sources.length > 1 ? 's' : ''}</span></span>`;
const factCol = (title, xs, line = x => factLine(x)) => xs?.length ? html`<div style="display:flex;flex-direction:column;gap:4px;min-width:0">
  <div class="dim" style="font-size:12px;text-transform:uppercase;letter-spacing:.06em">${title}</div>${xs.slice(0, 6).map(line)}
  ${xs.length > 6 ? html`<span class="dim" style="font-size:12.5px" title="${xs.slice(6).map(x => x.value).join('\n')}">and ${xs.length - 6} more</span>` : ''}</div>` : '';
const monthOf = iso => { const d = asDate(iso); return iso && !isNaN(d) ? d.toLocaleDateString('en-GB', { month: 'short', year: 'numeric' }) : ''; };
function personSummary(c, p) {
  const f = p.profile || {}, names = f.names || [], born = f.born || [], year = new Date().getFullYear();
  if (!['names', 'born', 'places', 'phones', 'emails', 'usernames'].some(k => f[k]?.length)) return '';
  return html`<div id="person-summary" class="panel" style="width:min(880px,100%);padding:18px 20px;display:flex;flex-direction:column;gap:14px">
    <div style="display:flex;gap:6px 12px;align-items:baseline;flex-wrap:wrap">
      <span style="font-weight:600;font-size:22px" title="${names[0]?.sources.join('\n') || 'The case’s name: no account or record judged to be them gives one'}">${names[0]?.value || c.details.label}</span>
      ${born.length ? html`<span class="t2" title="${born[0].sources.join('\n')}">age ${year - born[0].value - 1} or ${year - born[0].value}, born ${born[0].value}</span>` : ''}
      ${born.length > 1 ? html`<span class="tag warn" title="${born.slice(1).map(b => `${b.value}: ${b.sources.join(', ')}`).join('\n')}">another source says ${born.slice(1).map(b => b.value).join(' or ')}</span>` : ''}
      ${names.length > 1 ? html`<span class="muted" style="font-size:14px">also ${names.slice(1, 5).map((x, i) => html`${i ? ', ' : ''}<span title="${x.sources.join('\n')}">${x.value}</span>`)}${names.length > 5 ? ` and ${names.length - 5} more` : ''}</span>` : ''}</div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px 24px">
      ${factCol('Places, newest first', f.places, x => factLine(x, monthOf(x.as_of)))}${factCol('Phones', f.phones)}${factCol('Emails', f.emails)}${factCol('Usernames', f.usernames)}
      <div id="pc-relatives"></div></div>
    <div class="dim" style="font-size:12.5px">Only from the accounts and records judged to be them. Hover a fact for its sources.</div></div>`;
}
// People-search sites (GET /person's people_search; legal.md P1–P5): prefilled buttons, opened only by her click, never previewed
const peopleSearch = (slug, p) => {
  const by = Object.entries((p.people_search || []).reduce((g, l) => ((g[l.label] ||= []).push(l), g), {}));
  return by.length ? html`<div class="panel" style="width:min(880px,100%);padding:16px 18px;display:flex;flex-direction:column;gap:10px">
    <div><b>People-search sites</b> <span class="muted" style="font-size:13.5px">· search by hand in the Hunt Browser; Hunt never opens or reads them itself</span></div>
    <div class="reason warn"><span class="ic">!</span><span>Lead only: confirm in a primary record, and cite that record. Not for employment or tenant screening.
      Hunt Capture doesn’t record these sites, so write down the lead by hand. A paid Whitepages account is preferred: its licence covers business use.</span></div>
    ${by.map(([label, ls]) => html`<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="t2" style="flex:1;min-width:180px;font-size:14px">${label}</span>
      ${ls.map(l => html`<button class="btn ghost sm" data-act="browser-open" data-url="${l.url}" data-case="${slug}" title="Opens ${l.url} in the Hunt Browser">${l.site}</button>`)}</div>`)}</div>` : '';
};

/* Possibly theirs: 0.2 ≤ p < 0.55, usually a handle-only match capped at "roughly even" until a second identifier
   agrees. Grouped by the handle they share; each confirmed or ruled out by hand. */
const possibleBlock = p => {
  const xs = p.possible || [];
  if (!xs.length) return '';
  const byHandle = list => Object.entries(list.reduce((g, x) => ((g[x.handle || handleOf(x.url)] ||= []).push(x), g), {}));
  const all = Object.fromEntries(byHandle(xs)), whose = 'theirs';
  const row = x => html`<div class="row" style="padding:10px 12px"><span class="dot" style="background:${siteColor(x.site)}"></span>
    <div style="flex:1;min-width:0"><div><b style="font-weight:500">${x.site}</b> <span class="muted">${pct(x.probability)} ${capped(x.verdict)}</span></div>
      <div class="muted" style="font-size:13.5px">${x.why}${x.why === 'only the username agrees' ? `: confirm it’s theirs` : ''}</div></div>
    <a class="btn ghost sm" href="${x.url}" target="_blank" rel="noopener noreferrer" title="Check the account before deciding">Open ↗</a>
    <button class="btn ghost sm" data-act="decide" data-url="${x.url}" data-decision="him">${x.decision === 'him' ? '✓ ' : ''}Theirs</button>
    <button class="btn ghost sm" data-act="decide" data-url="${x.url}" data-decision="not him">Not them</button></div>`;
  // The bulk buttons sit on a group's first header only, and cover the whole group (also the rows behind Show all)
  const bulk = h => { const urls = all[h].map(x => x.url).join(' '), n = all[h].length; return html`
    <button class="btn ghost sm" data-act="decide-group" data-urls="${urls}" data-decision="him"
      data-ask="Mark all ${n} accounts with the username ${h} as ${whose}? Each is logged in the case.">All ${n} are ${whose}</button>
    <button class="btn ghost sm" data-act="decide-group" data-urls="${urls}" data-decision="not him"
      data-ask="Mark none of the ${n} accounts with the username ${h} as ${whose}? Each is logged as not them.">None are</button>`; };
  const groups = list => byHandle(list).map(([h, l]) => html`<div style="display:flex;flex-direction:column;gap:6px">
    <div style="display:flex;align-items:center;gap:8px;padding:2px"><span class="muted" style="font-size:14px;flex:1">${h} · ${all[h].length} account${all[h].length > 1 ? 's' : ''} with this username</span>
      ${l[0] === all[h][0] && all[h].length > 1 ? bulk(h) : ''}</div>${l.map(row)}</div>`);
  return html`<div style="width:min(880px,100%);display:flex;flex-direction:column;gap:10px">
    <div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px"><span style="font-weight:600;font-size:19px">Possibly theirs</span>
      <span class="muted" style="font-size:14.5px">Usually only the username agrees: confirm or rule out each</span></div>
    ${groups(xs.slice(0, 10))}
    ${xs.length > 10 ? html`<details id="pos-more" ${keepOpen.has('pos-more') ? 'open' : ''}><summary class="muted" style="cursor:pointer;padding:6px 2px">Show all ${xs.length}</summary>
      <div style="display:flex;flex-direction:column;gap:10px;padding-top:6px">${groups(xs.slice(10))}</div></details>` : ''}
  </div>`;
};

const namesakeRow = ns => html`<div class="row"><span class="tile-ic" style="background:var(--raise);color:var(--mu)">${(ns.label || '?').slice(0, 2).toUpperCase()}</span>
  <div style="flex:1;min-width:0"><div style="font-weight:500">${ns.label}</div><div class="muted" style="font-size:14px">${[ns.site, ...(ns.why || [])].filter(Boolean).join(' · ')}</div></div>
  <button class="btn ghost sm" data-act="decide" data-url="${ns.url}" data-decision="not him">${ns.decision === 'not him' ? '✓ Not them' : 'Not them'}</button></div>`;

/* Public records on Is it them? : grouped by what they show */
const RECORD_GROUPS = [['Working', ['licences', 'businesses', 'npi'], 'Licensed, trading or employed somewhere?'], ['Driving', ['fmcsa'], 'Runs or drives for a carrier?'],
  ['Courts', ['courtlistener', 'courts'], 'Earlier suits, claims, judgments or hearings?'], ['Sport and competition', ['activity'], 'Competing after the injury date?'],
  ['Money and politics', ['fec', 'edgar'], 'Where were they, and with whom, when they donated or filed?']];
const RECORD_NAME = { fec: 'FEC', edgar: 'SEC EDGAR', npi: 'NPI registry', courtlistener: 'CourtListener', courts: 'Court open data', licences: 'Licences', businesses: 'Business registries', fmcsa: 'FMCSA', activity: 'OpenPowerlifting' };
const BY_HAND = { courtlistener: 'courts', activity: 'activity' }; // the group's portals Hunt can't query, filled in by recordLinks
const ID_KEYS = [['licence_number', 'licence'], ['npi', 'NPI'], ['usdot', 'USDOT'], ['cik', 'CIK'], ['dos_id', 'NY DOS'], ['ubi', 'UBI'], ['docket_number', 'docket'], ['year_of_birth', 'born']];
const WHEN_KEYS = ['issued', 'expires', 'registered', 'formed', 'last_update', 'filed', 'terminated'];
const activeNow = a => { const st = String(a.status || '').toLowerCase();
  if (a.expires && asDate(a.expires) < new Date()) return ['expired', 'warn'];
  return /^(active|current|clear|valid)/.test(st) ? ['active now', 'ok'] : st ? [st, ''] : null; };
function recordCard(x) {
  const a = x.attrs, badge = activeNow(a), said = x.summary.toLowerCase();
  const facts = [a.county && `${a.county} County`, ...ID_KEYS.filter(([k]) => a[k]).map(([k, l]) => `${l} ${a[k]}`), ...WHEN_KEYS.filter(k => a[k]).map(k => `${k.replace('_', ' ')} ${a[k]}`)]
    .filter(f => f && !said.includes(String(f).toLowerCase()));
  const onFile = ['address', 'phone', 'email'].filter(k => a[k]).map(k => a[k]);
  return html`<div class="card" style="padding:12px 14px;background:var(--panel-2);display:flex;flex-direction:column;gap:4px">
    <div style="display:flex;gap:8px;align-items:baseline;flex-wrap:wrap"><b title="The name as the record writes it">${a.fullname || a.name || x.site}</b>${a.roles?.length ? html`<span class="muted" style="font-size:13.5px">${a.roles.join(', ')}</span>` : ''}
      ${badge ? html`<span class="tag ${badge[1] === 'warn' ? 'warn' : ''}" style="${badge[1] === 'ok' ? 'background:var(--gr-bg);color:var(--gr)' : ''}">${badge[0]}</span>` : ''}
      <span style="margin-left:auto;font-size:13px;color:${x.name_only ? 'var(--am)' : VERDICT_COLOR[x.verdict] || 'var(--t2)'}" title="${x.reasons.join(' · ')}">${x.name_only ? 'name only: could be someone else' : capped(x.verdict)}</span></div>
    <div class="t2" style="font-size:14px">${x.summary}</div>
    ${facts.length ? html`<div class="muted" style="font-size:13px">${facts.join(' · ')}</div>` : ''}
    <div class="muted" style="font-size:13px">${x.site} · <a href="${/^https?:\/\//.test(x.url) ? x.url : '#'}" target="_blank" rel="noopener noreferrer" style="color:var(--ac)">record page ↗</a>${x.fetched ? ` · fetched ${when(x.fetched)}` : ''}</div>
    ${onFile.length ? html`<details><summary class="dim" style="cursor:pointer;font-size:12.5px">Street address and contact on file</summary><div class="muted" style="font-size:13px">${onFile.join(' · ')}</div></details>` : ''}
    ${a.household?.length ? html`<div class="muted" style="font-size:13px">Also registered at this address: ${a.household.join(', ')}</div>` : ''}
    ${a.meets?.length > 1 ? html`<details><summary class="dim" style="cursor:pointer;font-size:12.5px">Every meet (${a.meets.length})</summary><div class="muted" style="font-size:13px;display:flex;flex-direction:column;gap:2px;padding-top:4px">
      ${[...a.meets].reverse().map(m => html`<span>${longDay(m.date)} · ${m.meet || 'a meet'}${m.location ? ` · ${m.location}` : ''}${m.total_kg ? ` · total ${m.total_kg} kg` : ''}${m.place ? ` · place ${m.place}` : ''}</span>`)}</div></details>` : ''}
    <div style="display:flex;gap:6px;margin-top:4px;align-items:center"><button class="btn ghost sm" data-act="decide" data-url="${x.url}" data-decision="him">${x.decision === 'him' ? '✓ Theirs' : 'Theirs'}</button>
      <button class="btn ghost sm" data-act="decide" data-url="${x.url}" data-decision="not him">${x.decision === 'not him' ? '✓ Not them' : 'Not them'}</button>
      <button class="btn ghost sm" data-act="note-open" data-about="account" data-ref="${x.url}" data-title="Notes on this record">Note</button></div></div>`;
}
function recordsPanel(p) {
  if (!p.records?.length && !p.coverage?.length) return '';
  return html`<div style="width:min(880px,100%);display:flex;flex-direction:column;gap:10px">
    <div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap"><span style="font-weight:600;font-size:19px">Public records</span><span class="muted" style="font-size:14.5px">Check each name as the record writes it</span></div>
    ${RECORD_GROUPS.map(([title, srcs, q]) => { const rs = p.records.filter(r => srcs.includes(r.source)), cov = p.coverage.filter(r => srcs.includes(r.source));
      return rs.length || cov.length ? html`<div class="panel" style="padding:16px 18px;display:flex;flex-direction:column;gap:8px"><div><b>${title}</b> <span class="muted" style="font-size:13.5px">· ${q}</span></div>
        ${rs.length ? rs.map(recordCard) : html`<div class="muted" style="font-size:14px">Nothing found that looks like them in what was searched:</div>`}
        ${cov.map(r => html`<div class="dim" style="font-size:12.5px">${RECORD_NAME[r.source] || r.source}: ${r.note || r.status}</div>`)}
        ${srcs.filter(s => BY_HAND[s]).map(s => html`<div data-links="${BY_HAND[s]}"></div>`)}</div>` : ''; })}</div>`;
}
// Filled in after the screen draws: the portals and results sites to open by hand, and the one-time powerlifting load
function recordLinks(r) {
  const list = (links, title) => html`<details><summary class="muted" style="cursor:pointer;font-size:13.5px">${title} (${links.length})</summary>
    <div style="display:flex;flex-direction:column;gap:4px;padding:6px 0">${links.map(l => html`<a href="${/^https:\/\//.test(l.url) ? l.url : '#'}" target="_blank" rel="noopener noreferrer" style="color:var(--ac);font-size:13.5px">${l.label}${l.state ? ` (${l.state})` : ''} ↗</a>`)}</div></details>`;
  const pl = r.powerlifting || {}, el = k => document.querySelector(`[data-links="${k}"]`);
  if (el('courts') && r.courts.length) el('courts').innerHTML = list(r.courts, 'Court portals to search by hand: Hunt can’t query them').s;
  if (el('activity')) el('activity').innerHTML = html`${!pl.loaded && pl.size ? html`<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:4px 0">
      <button class="btn sm" data-act="opl-load" data-size="${pl.size}">Load powerlifting results (${Math.round(pl.size / 2 ** 20)} MB, once)</button>
      <span class="muted" style="font-size:13px">Every published powerlifting meet, public domain. Then search again to look the name up.</span></div>` : ''}
    ${r.activity.length ? list(r.activity, 'Race results to search by hand') : ''}`.s;
}

// Face comparison results beside the photos they came from: a lead, one reason among the others, never the verdict
const FACE_CHIP = { yes: ['Same face', 'var(--gr)', 'var(--gr-bg)'], no: ['Different face', 'var(--rd)', 'var(--rd-bg)'], unclear: ['Couldn’t compare', 'var(--am)', 'var(--am-bg)'] };
const faceWhy = why => String(why || '').replace(/\(?[0-9a-f]{64}\.\w+: /g, '').replace(/\)$/, ''); // reasons name files by hash
function faceRows(p) {
  const rows = p.accounts.filter(a => a.face), ref = p.reference?.[0];
  if (!rows.length) return '';
  if (rows.every(a => /^no usable reference photo/.test(a.face.why))) return html`<div class="panel" style="width:min(880px,100%);padding:18px;display:flex;flex-direction:column;gap:10px">
    <b>Face comparison with your reference photo</b>
    <div class="reason warn"><span class="ic">!</span><span>Your reference photo can’t be used: ${faceWhy(rows[0].face.why).replace(/^no usable reference photo ?/, '') || 'no usable face'}. Nothing was compared.</span></div>
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><label class="btn sm" for="face-ref-add" style="cursor:pointer">Add a reference photo</label>
      <span class="muted" style="font-size:13.5px">A clear, recent, front-facing photo of the subject. Then search again to compare.</span></div>
    <input type="file" id="face-ref-add" accept="image/jpeg,image/png,.heic" multiple hidden></div>`;
  return html`<div class="panel" style="width:min(880px,100%);padding:18px;display:flex;flex-direction:column;gap:12px">
    <div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap"><b>Face comparison with your reference photo</b>
      <span class="muted" style="font-size:13.5px">Face comparison is one reason among the others; it can’t confirm an account on its own.</span></div>
    ${rows.map(a => { const [label, col, bg] = FACE_CHIP[a.face.match] || FACE_CHIP.unclear;
      return html`<div class="row" style="background:var(--panel-2);gap:16px;flex-wrap:wrap">
        <div style="display:flex;gap:8px;align-items:center">${[[ref, 'Your reference photo'], [a.avatar, `${a.site}’s profile photo`]].map(([src, alt]) => src ? html`<img class="thumb" src="${src}" alt="${alt}" title="${alt}" style="width:64px;height:64px;flex:none">` : html`<span class="thumb" style="width:64px;height:64px"></span>`)}</div>
        <div style="flex:1;min-width:200px"><b style="font-weight:500">${a.site}</b> <span class="muted">${a.handle || handleOf(a.url)}</span>
          <div class="muted" style="font-size:13px">${faceWhy(a.face.why)}</div></div>
        <span class="tag" style="background:${bg};color:${col}">${label}${a.face.match === 'unclear' ? '' : ` · ${(+a.face.score).toFixed(2)}`}</span></div>`; })}</div>`;
}

// The scan's own sources as they report (posts.collect, the public collectors): one row each
const SOURCE_DOT = { running: 'var(--am)', found: 'var(--gr)', 'nothing found': 'var(--dim)', failed: 'var(--rd)' };
const TECHNICAL = /^[A-Z]\w*(Error|Exception)\b|Traceback|\[SSL|ssl\.c:/; // a raw exception: said plainly, kept on hover
const sourceRows = rows => html`${rows.map(r => { const url = /^https?:/.test(r.seed || '') ? r.seed : null, host = url && new URL(url).hostname.replace(/^www\./, ''), raw = TECHNICAL.test(r.note || '');
  return html`<div style="display:flex;gap:10px;align-items:baseline;font-size:13.5px;min-width:0">
  <span class="dot" style="background:${SOURCE_DOT[r.status] || 'var(--dim)'};align-self:center"></span><b style="font-weight:500;white-space:nowrap">${r.source}</b>
  <span class="muted" style="white-space:nowrap">${url ? handleOf(url) : r.seed}${host && !r.source.toLowerCase().includes(host) ? html` <span class="dim">on ${host}</span>` : ''}</span>
  <span class="t2" style="white-space:nowrap">${r.status === 'running' ? 'reading…' : r.status === 'failed' ? 'couldn’t read' : r.status === 'skipped' ? 'skipped' : `${r.found ?? 0} found`}</span>
  ${r.note ? html`<span class="dim" style="font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${r.note}">${raw ? 'the site didn’t answer as expected (details on hover)' : r.note}</span>` : ''}</div>`; })}`;

/* People around the subject : only what the case already holds, by name and
   citation. Nothing about them is searched; "Open as a new case…" starts the wizard with its own purpose. */
const identityTabs = (slug, now) => html`<nav style="display:flex;gap:6px;align-self:center">${[['identity', 'Accounts'], ['people', 'People around the subject']].map(([k, label]) =>
  html`<a class="step ${k === now ? 'now' : ''}" href="#/case/${slug}/${k}" style="padding:7px 14px">${label}</a>`)}</nav>`;
const sureness = c => c >= 0.9 ? 'stated' : c >= 0.6 ? 'likely' : 'a hint';
const SOURCE_WORD = { post: 'a post', comment: 'a comment on their post', bio: 'a profile bio', record: 'a public record', 'family record': 'a memorial or announcement', photo: 'your mark on a kept photo', name: 'the name' };
// "withheld" only for a possible minor; someone a record puts at the subject's address stays unnamed (AN6)
const personTitle = x => x.name || (x.minor ? `${x.labels[0]} (name withheld)` : x.types.includes('same address') ? x.labels[0] : `${x.labels[0]}, not named`);
const citeLine = ct => ct.kind !== 'record' ? `“${ct.quote}”` : ct.type === 'same address' ? `at the subject’s address in ${ct.quote}`
  : ct.type === 'co-officer' ? `an officer with the subject in ${ct.quote}` : `“${ct.quote}”`; // the address itself is never shown (A2)
function personCard(slug, x) {
  return html`<div class="panel" style="padding:16px 18px;display:flex;flex-direction:column;gap:8px;${x.hidden ? 'opacity:.55' : ''}">
    <div style="display:flex;gap:10px;align-items:baseline;flex-wrap:wrap"><b style="font-size:16.5px">${personTitle(x)}</b>
      ${x.types.map(t => html`<span class="tag">${t}</span>`)}<span class="muted" style="font-size:13px">${sureness(x.confidence)}</span>
      ${x.minor ? html`<span class="tag warn" title="Minors are never named, searched or face-compared">possible minor</span>` : ''}</div>
    ${x.minor || !x.name ? '' : html`<div style="font-size:14px">${x.labels.join(' · ')}</div>`}
    <div style="display:flex;flex-direction:column;gap:4px">${x.cites.map(ct => html`<div style="font-size:14px" class="t2">
      <span class="muted">${SOURCE_WORD[ct.kind] || ct.kind}:</span> ${citeLine(ct)} <span class="dim" style="font-size:12.5px">${sureness(ct.confidence)}</span>
      ${/^https?:\/\//.test(ct.url || '') ? html` <a href="${ct.url}" target="_blank" rel="noopener noreferrer" style="color:var(--ac);font-size:13px">the ${ct.kind === 'post' ? 'post' : ct.kind === 'comment' ? 'comment' : ct.kind === 'record' || ct.kind === 'family record' ? 'record' : 'profile'} ↗</a>` : ''}</div>`)}</div>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <button class="btn ghost sm" data-act="person-hide" data-id="${x.id}" data-hidden="${x.hidden ? '' : '1'}">${x.hidden ? 'Show again' : 'Not relevant'}</button>
      ${!x.minor && x.name ? html`<button class="btn ghost sm" data-act="person-case" data-name="${x.name}" title="A new case about this person, with its own purpose. Nothing else is carried over">Open as a new case…</button>` : ''}</div></div>`;
}
/* The family tree: a generation only where the wording names one (graph.TREE: "my dad", "Dad to …", "love you son");
   family wording that names none, or two, a shared surname, a record at the subject's address or co-tags at family events
   sit apart as possible relatives, each saying why. Sources show on hover. */
function familyTree(xs) {
  const fam = xs.filter(x => x.tree);
  if (!fam.length) return '';
  const node = (x, me) => html`<div title="${me ? '' : x.cites.map(ct => `${SOURCE_WORD[ct.kind] || ct.kind}: ${citeLine(ct)} (${sureness(ct.confidence)})`).join('\n')}"
    style="padding:8px 12px;border-radius:var(--r);background:var(--panel-2);text-align:center;max-width:260px;${me ? 'box-shadow:inset 0 0 0 1.5px var(--am)' : ''}">
    <b style="font-size:14.5px">${me ? 'The subject' : personTitle(x)}</b>${me ? '' : html`<div class="muted" style="font-size:12.5px">${x.minor ? 'possible minor · '
      : x.name ? `${x.labels[0]}${x.labels.length > 1 ? ` +${x.labels.length - 1}` : ''} · ` : ''}${sureness(x.confidence)}</div>`}</div>`;
  const group = (title, kind) => { const ns = fam.filter(x => x.tree === kind).map(x => node(x));
    return ns.length ? html`<div style="display:flex;flex-direction:column;align-items:center;gap:6px">
      <span class="dim" style="font-size:11.5px;text-transform:uppercase;letter-spacing:.06em">${title}</span>
      <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap">${ns}</div></div>` : ''; };
  const line = html`<div style="width:1.5px;height:16px;background:var(--line-2);margin:4px auto"></div>`;
  const rows = [group('Grandparents', 'grandparent'), group('Parents', 'parent'),
    html`<div style="display:flex;gap:16px;justify-content:center;flex-wrap:wrap;align-items:flex-end">${group('Siblings', 'sibling')}${node(null, true)}${group('Spouse or partner', 'partner')}</div>`,
    group('Children', 'child'), group('Grandchildren', 'grandchild')].filter(Boolean);
  const apart = group('Possible relatives, no generation named', 'relative');
  return html`<div class="panel" style="padding:16px 18px;display:flex;flex-direction:column;gap:0">
    <div style="display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;margin-bottom:12px"><b style="font-size:16.5px">Family tree</b>
      <span class="muted" style="font-size:13px">a generation only where the words say so (“my dad”, “Dad to …”, “love you son”); hover a name for its sources</span></div>
    ${rows.flatMap((r, i) => i ? [line, r] : [r])}
    ${apart ? html`<div style="margin-top:18px">${apart}</div>` : ''}</div>`;
}
screens.people = async slug => {
  const [c, r] = await Promise.all([loadCase(slug), api(`/api/cases/${encodeURIComponent(slug)}/people`)]);
  const shown = r.people.filter(x => !x.hidden), hidden = r.people.filter(x => x.hidden);
  mount(html`${topCase(c, 'identity')}<main class="screen" style="align-items:center;padding:6px 16px 32px;gap:16px">
    ${identityTabs(slug, 'people')}
    <div style="width:min(880px,100%);display:flex;flex-direction:column;gap:8px"><div class="h2" style="text-align:center">People around the subject</div>
      <div class="sub" style="text-align:center">${r.notice}</div></div>
    <div style="width:min(880px,100%);display:flex;flex-direction:column;gap:10px">
      ${c.details.kind === 'background' ? '' : shown.length ? [familyTree(shown), ...shown.map(x => personCard(slug, x))] : html`<div class="empty">Nobody else is named in the subject’s posts, bios or records yet${hidden.length ? ' (apart from those you marked not relevant)' : ''}.</div>`}
      ${hidden.length ? html`<details><summary class="muted" style="cursor:pointer;padding:6px 0">Marked not relevant (${hidden.length})</summary><div style="display:flex;flex-direction:column;gap:10px;margin-top:8px">${hidden.map(x => personCard(slug, x))}</div></details>` : ''}
      <span class="dim" style="font-size:12.5px">“Possible relative” is this screen’s reading, saying why; the report quotes only what was observed, with its source, and never states a relationship. Children are never named. Employment screening reports leave this section out.</span></div>
  </main>`);
};

/* Find a person, 3a: analysing photos and videos. Starts by itself once the investigator confirms it's them */
let queuedScan = null; // a case whose new files arrived while its scan was running
async function startScan(slug) {
  try { return (await api(`/api/cases/${encodeURIComponent(slug)}/scan`, { method: 'POST', body: {} })).job; }
  catch (e) { if (e.status === 409 && /running/.test(e.message)) queuedScan = slug; else fail(e); }
}
screens.scan = async slug => {
  const c = await loadCase(slug); let data = { hits: [], posts: [], counts: {} };
  try { data = await api(`/api/cases/${encodeURIComponent(slug)}/posts`); } catch (e) { /* no posts yet */ }
  let job = c.active_job?.kind === 'scan' ? c.active_job.id : null;
  if (!job && c.steps.identity === 'done' && c.steps.posts === 'todo') job = await startScan(slug);
  const fresh = data.hits.filter(h => h.status === 'new').at(-1);
  mount(html`${topCase(c, 'posts')}<main class="screen" style="padding:8px 24px 24px;gap:18px">
    <div><div class="h2">Going through their photos and videos</div>
      <div class="sub" style="margin-top:6px">Hunt only stops you when it spots something you asked about. Everything is checked on this Mac.</div></div>
    <div style="display:flex;gap:28px;align-items:baseline;flex-wrap:wrap" id="scan-stats">${job ? scanStats({ checked: 0, total: 0, found: data.hits.length }) : html`<span><b style="font-size:28px;font-weight:600">${data.counts.read_automatically ?? 0}</b> <span class="muted">posts read automatically</span></span>
      <span><b style="font-size:22px">${data.counts.added_by_you ?? 0}</b> <span class="muted">added by you</span></span><span><b style="font-size:22px;color:var(--am)">${data.hits.length}</b> <span class="muted">found</span></span>`}</div>
    ${job ? html`<div class="bar"><i id="scan-bar"></i></div><div id="scan-sources" style="display:flex;flex-direction:column;gap:4px"></div>` : ''}
    <div class="split" style="--side:420px">
      <div class="panel" style="padding:18px;display:flex;flex-direction:column;min-height:0;overflow:auto">
        <div id="tiles">${tiles(slug, data.posts, !!job)}</div>
        <div id="pop">${fresh ? pop(slug, fresh) : ''}</div>
      </div>
      <div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:12px;min-height:0">
        <div style="display:flex;justify-content:space-between;align-items:baseline"><span style="font-weight:600;font-size:18px">Found so far</span><span class="muted" style="font-size:14px">newest first</span></div>
        <div id="hit-list" style="flex:1;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:10px">${data.hits.length ? [...data.hits].reverse().map(h => hitCard(slug, h)) : html`<div class="empty" id="no-hits">Nothing yet.</div>`}</div>
        <div class="muted" style="font-size:14px">You can keep working. Everything you keep goes to <b>Posts</b>.</div>
        <div style="display:flex;gap:8px"><a class="btn" href="#/case/${slug}/posts">See posts so far</a>${job ? html`<button class="btn ghost" data-act="scan-pause" data-job="${job}">Pause</button>` : ''}</div>
      </div>
    </div></main>`);
  if (job) watchScan(slug, job);
};
// ponytail: the newest 60 files only; page them if cases routinely have more
function tiles(slug, posts, running) {
  const media = posts.flatMap(p => p.media).slice(0, 60);
  if (!media.length) return !running ? html`<div class="empty">${posts.length ? `Hunt read ${posts.length} public post${posts.length === 1 ? '' : 's'} from the accounts you confirmed; none has a photo or video to check.`
      : 'None of the accounts you confirmed post anywhere Hunt can read without logging in.'}
    Instagram, Facebook, TikTok and Strava need a login, so save the posts you need there and add them on the <a href="#/case/${slug}/posts" style="color:var(--ac)">Posts</a> page.</div>`
    : html`<div class="empty">Reading public posts from the accounts you confirmed…</div>`;
  return html`<div class="tiles">${media.map(m => { const src = evidenceUrl(slug, m.file);
    return html`<div class="tile" data-media="${m.id}">${m.kind === 'video' ? html`<video src="${src}#t=0.5" muted preload="metadata"></video><span class="play">▶</span>` : html`<img src="${src}" alt="" loading="lazy">`}</div>`; })}</div>`;
}
const pop = (slug, h) => html`<div class="pop"><div style="display:flex;justify-content:space-between;font-size:14px"><span style="color:var(--am);font-weight:600">● Found something</span><span class="muted">${h.source || ''}</span></div>${hitCard(slug, h)}</div>`;
const scanStats = s => html`<span><b style="font-size:28px;font-weight:600">${s.checked}</b> <span class="muted">of ${s.total || '…'} checked</span></span>
  ${s.eta_s != null ? html`<span><span class="muted">about</span> <b style="font-size:22px">${Math.max(1, Math.round(s.eta_s / 60))}</b> <span class="muted">min left</span></span>` : ''}
  <span><b style="font-size:22px">${s.photos ?? 0}</b> <span class="muted">photos</span></span><span><b style="font-size:22px">${s.videos ?? 0}</b> <span class="muted">videos</span></span>
  <span><b style="font-size:22px;color:var(--am)">${s.found ?? 0}</b> <span class="muted">found</span></span>`;
const dropZone = slug => html`<label class="drop" for="up-files" style="display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;padding:28px;border-radius:18px;border:1.5px dashed var(--line);text-align:center;cursor:pointer">
  <span style="font-size:22px;color:var(--ac)">⤓</span><span style="font-weight:500">Drop saved posts, photos or videos here</span><span class="muted" style="font-size:14px">or choose files · JPG, PNG, HEIC, MP4, MOV</span></label>
  <input type="file" id="up-files" multiple accept="image/*,video/*,.heic" hidden data-slug="${slug}">
  <div style="display:flex;gap:8px;flex-wrap:wrap">
    <input class="input" id="up-link" placeholder="Post link (optional)" aria-label="Post link" style="flex:1;min-width:220px">
    <select class="input" id="up-platform" style="width:auto" aria-label="Platform"><option value="">Platform…</option>${['Instagram', 'Facebook', 'TikTok', 'Strava', 'Other'].map(p => html`<option>${p}</option>`)}</select>
    <input class="input" id="up-date" type="date" style="width:auto" aria-label="Posted on"></div>
  <div class="muted" id="up-note" style="font-size:13px"></div>`;
const utc = iso => new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'UTC' }) + ' UTC';
const unfurl = url => /^https?:\/\//.test(url) ? api(`/api/unfurl?url=${encodeURIComponent(url)}`).catch(() => null) : Promise.resolve(null);

/* From Downloads : files the investigator saved, filed into the case under clean names */
const SAID = { 'file name': 'from the file name', 'where from': 'from your browser’s download record', 'post id': 'read from the post’s ID', link: 'from the link' };
let inbox = null; // the listing on screen: {slug, folder, days, files, links: {id: post link}}
async function openInbox(slug, folder, days = 7) {
  $('#add-posts').classList.add('hidden'); const box = $('#inbox'); box.classList.remove('hidden');
  box.innerHTML = html`<div class="panel muted" style="padding:18px">Looking in ${folder || 'Downloads'}…</div>`.s;
  try { const q = new URLSearchParams({ days }); if (folder) q.set('folder', folder);
    inbox = { slug, links: {}, ...(await api(`/api/cases/${encodeURIComponent(slug)}/inbox?${q}`)) }; drawInbox();
  } catch (e) { box.classList.add('hidden'); fail(e); }
}
const chips = f => [['platform', f.platform], ['handle', f.handle && '@' + f.handle], ['posted_at', f.posted_at && 'Posted ' + utc(f.posted_at)]].filter(([, v]) => v).map(([k, v]) => {
  const guess = f.from?.[k] === 'case';
  return html`<span class="seed" style="font-size:13.5px;${guess ? 'background:var(--am-bg)' : ''}">${v} <span style="font-size:12px;color:${guess ? 'var(--am)' : 'var(--mu)'}">${guess ? `guess: the subject’s ${f.platform || ''} account. Check it’s theirs` : SAID[f.from?.[k]] || ''}</span></span>`; });
function drawInbox(results) {
  const { slug, folder, days, files, links } = inbox, done = Object.fromEntries((results || []).map(r => [r.id, r]));
  $('#inbox').innerHTML = html`<div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:12px">
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><b>From Downloads</b>
      <input class="input mono" id="inbox-folder" value="${folder}" aria-label="Folder" style="flex:1;min-width:220px;font-size:13px">
      <select class="input" id="inbox-days" aria-label="Saved in" style="width:auto">${[[1, 'Last day'], [7, 'Last 7 days'], [30, 'Last 30 days']].map(([d, l]) => html`<option value="${d}" ${+days === d ? 'selected' : ''}>${l}</option>`)}</select></div>
    ${files.length ? files.map(f => { const r = done[f.id]; return html`<div class="row" style="align-items:flex-start;gap:12px;${f.in_case && !r ? 'opacity:.55' : ''}">
      ${results ? '' : html`<input type="checkbox" class="inbox-pick" data-id="${f.id}" checked aria-label="File ${f.name}" style="margin-top:3px;width:16px;height:16px;accent-color:var(--ac)">`}
      <div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:6px">
        <div><span style="font-weight:500;overflow-wrap:anywhere">${f.name}</span> <span class="muted" style="font-size:13px">${size(f.size)} · saved ${when(f.saved)}</span></div>
        <div style="font-size:14px">${r ? html`${r.result === 'added' ? html`Added as <span class="mono">${r.exhibit}</span>` : r.result}${r.trashed === true ? ' · original in the Trash' : r.trashed ? ` · ${r.trashed}` : ''}`
          : f.in_case ? 'Already in this case' : html`→ <span class="mono">${f.exhibit}</span>`}</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap" id="chips-${f.id}">${chips(r || f)}</div>
        ${results || f.in_case ? '' : html`<input class="input inbox-link" data-id="${f.id}" value="${links[f.id] || ''}" placeholder="Post link (optional): fills in the platform, account and date" aria-label="Post link for ${f.name}" style="font-size:14px">`}
      </div></div>`; })
    : html`<div class="empty">Nothing saved here in the ${+days === 1 ? 'last day' : `last ${days} days`}. Save the post’s video or screenshot first; Hunt never downloads from Instagram, TikTok or Facebook for you.</div>`}
    ${results ? html`<div class="muted" style="font-size:14px">${results.some(r => r.result === 'added') ? html`Checking them now · <a href="#/case/${slug}/scan" style="color:var(--ac)">see the scan →</a>` : 'Nothing new to check.'}</div>`
      : files.length ? html`<div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">
      <label style="display:flex;gap:8px;align-items:center;flex:1;min-width:240px"><input type="checkbox" id="inbox-trash" checked style="width:16px;height:16px;accent-color:var(--ac)"><span>Move the originals to the Trash afterwards <span class="muted" style="font-size:13px">· you can put them back from the Trash</span></span></label>
      <button class="btn primary" data-act="inbox-take">File ${files.length} into this case</button></div>` : ''}
  </div>`.s;
}

function hitCard(slug, h) {
  const flagged = h.status !== 'not relevant', src = evidenceUrl(slug, h.file), blur = h.blur || h.child_visible;
  const range = h.t0 == null ? '' : h.t1 != null && h.t1 !== h.t0 ? `${mmss(h.t0)}–${mmss(h.t1)}` : `at ${mmss(h.t0)}`;
  return html`<div class="card" style="padding:12px;display:flex;gap:12px;${h.status === 'not relevant' ? 'opacity:.45' : ''}" data-hit="${h.id}">
    ${src ? html`<img class="thumb ${blur ? 'blur' : ''}" src="${src}" alt="" style="width:84px;height:84px;flex:none">` : html`<span class="tile-ic" style="font-size:22px" title="Found in the post’s words">“</span>`}
    <div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:3px">
      <div class="muted" style="font-size:13px">${[lookLabel(h.category), h.source, h.posted_at ? 'posted ' + day(h.posted_at) : '', range].filter(Boolean).join(' · ')}</div>
      <div style="font-weight:500">${h.what}</div>
      <div style="font-size:13.5px;color:${h.timing === 'after' ? 'var(--am)' : 'var(--mu)'}">${h.days_after != null ? (h.days_after >= 0 ? `${h.days_after} days after the injury` : `${-h.days_after} days before the injury`) + ' · ' : ''}${h.verdict}${blur ? ' · blurred: may show a child' : ''}</div>
      ${flagged ? html`<div style="display:flex;gap:6px;margin-top:6px">
        <button class="btn sm ${h.status === 'kept' || h.status === 'in report' ? 'good' : ''}" data-act="hit" data-slug="${slug}" data-id="${h.id}" data-status="kept">${h.status === 'in report' ? '✓ In the report' : h.status === 'kept' ? '✓ Kept' : 'Keep it'}</button>
        <button class="btn ghost sm" data-act="hit" data-slug="${slug}" data-id="${h.id}" data-status="not relevant">Not relevant</button></div>` : ''}
    </div></div>`;
}
const mmss = s => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;
function watchScan(slug, job) {
  stopLive();
  const sources = new Map();
  live.es = follow(job, async ev => {
    if (ev.type === 'source' && $('#scan-sources')) { sources.set(`${ev.source}:${ev.seed}`, ev); $('#scan-sources').innerHTML = sourceRows([...sources.values()]).s; }
    if (ev.type === 'scan') {
      $('#scan-stats').innerHTML = scanStats(ev).s; $('#scan-bar').style.transform = `scaleX(${ev.total ? ev.checked / ev.total : 0})`;
      const cur = $('.tile.on'), next = ev.media_id != null && $(`.tile[data-media="${ev.media_id}"]`);
      if (next && cur !== next) { cur?.classList.replace('on', 'done'); next.classList.add('on'); }
    }
    if (ev.type === 'hit') { $('#no-hits')?.remove(); $('#hit-list').insertAdjacentHTML('afterbegin', hitCard(slug, ev).s); $('#pop').innerHTML = pop(slug, ev).s; }
    if (ev.type === 'stage' && ev.stage === 'collecting') $('#scan-stats').innerHTML = html`<span class="muted">Reading public posts from the accounts you confirmed…</span>`.s;
    if (ev.type === 'stage' && ev.stage === 'scanning') { const d = await api(`/api/cases/${encodeURIComponent(slug)}/posts`).catch(() => null); if (d && $('#tiles')) $('#tiles').innerHTML = tiles(slug, d.posts, true).s; }
    if (ev.type === 'error') fail(new Error(ev.message));
    if (ev.type === 'done') { stopLive(); toast('Scan finished'); if (queuedScan === slug) { queuedScan = null; await startScan(slug); } render(); }
  });
}

/* Keeping watch : Check again, and Watch this subject */
const RECHECK_STAGE = { rechecking: 'Looking at profiles again', collecting: 'Reading posts again', capturing: 'Taking new screenshots', scanning: 'Checking new photos and videos' };
const WATCH_STATUS = { 'waiting: on battery': 'Waiting until the Mac is plugged in', 'waiting: the Mac is busy': 'Waiting until the Mac is less busy', 'waiting: the Mac is in use': 'Waiting until you step away' };
const ALERT_IC = { flagged: '●', 'posts gone': '!', 'no posts': '!', 'account gone': '!' };
const platformOf = url => { try { const u = new URL(url), h = u.hostname.replace(/^(www|m)\./, '');
  return { 'bsky.app': 'Bluesky', 'youtube.com': 'YouTube', 'facebook.com': 'Facebook', 'instagram.com': 'Instagram', 'tiktok.com': 'TikTok', 'x.com': 'X', 'twitter.com': 'X', 'linkedin.com': 'LinkedIn' }[h] || (/^\/@/.test(u.pathname) ? 'Mastodon' : h); } catch { return url; } };
const when = iso => iso ? new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '';
let rescan = null; // a case whose re-check found new posts, offered "Scan new posts"
function changeLine(slug, x) {
  const p = platformOf(x.account), n = x.posts?.length || 0, warn = (x.change === 'posts gone' && x.none_left) || x.change === 'account gone';
  const lastSeen = x.posts && day(x.posts.map(q => q.last_seen).sort().at(-1));
  const text = x.change === 'posts gone' ? (x.none_left ? `${p} shows no posts any more: made private, or emptied` : `${n} post${n > 1 ? 's' : ''} on ${p} ${n > 1 ? 'are' : 'is'} gone, last seen ${lastSeen}`)
    : x.change === 'profile changed' ? (x.field === 'profile photo' ? `Profile photo on ${p} changed` : `${x.field[0].toUpperCase() + x.field.slice(1)} on ${p} changed: ‘${x.before ?? ''}’ → ‘${x.after ?? ''}’`)
    : x.change === 'account gone' ? `The ${p} account can’t be found at its address any more (last seen ${day(x.last_seen)})`
    : x.change === 'account back' ? `The ${p} account can be found again (missing on ${day(x.missing_on)})`
    : x.change === 'post back' ? `A post on ${p} that was gone is back` : x.change;
  return html`<div class="reason ${warn ? 'warn' : ''}" style="align-items:flex-start;gap:12px"><span class="ic">${warn ? '!' : '•'}</span>
    <div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:4px"><span>${text}</span>
      ${x.change === 'profile changed' && x.field !== 'profile photo' && x.before_seen ? html`<span class="muted" style="font-size:13px">was ‘${x.before ?? ''}’ on ${day(x.before_seen)}</span>` : ''}
      ${x.field === 'profile photo' ? html`<div style="display:flex;gap:8px;align-items:center">${[x.before_sha256, x.after_sha256].map((sha, i) => sha ? html`<img class="thumb" src="/evidence/${encodeURIComponent(slug)}/${sha}.img" alt="${i ? 'After' : 'Before'}" style="width:56px;height:56px">` : html`<span class="thumb" style="width:56px;height:56px"></span>`)}<span class="muted" style="font-size:13px">before · after</span></div>` : ''}
      ${x.change === 'posts gone' && n ? html`<details><summary class="muted" style="cursor:pointer;font-size:13px">Each post (still kept in the case)</summary>${x.posts.map(q => html`<div style="font-size:13px" class="t2">${day(q.posted_at)} · last seen ${day(q.last_seen)} · ${/^https?:\/\//.test(q.url || '') ? html`<a href="${q.url}" target="_blank" rel="noopener noreferrer" style="color:var(--ac)">the post</a>` : 'no link'}</div>`)}</details>` : ''}
      <span class="dim" style="font-size:12.5px">${when(x.ts)} · ${x.cite}</span></div>
    <button class="btn ghost sm" data-act="note-open" data-about="account" data-ref="${x.account}" data-title="Notes on the ${p} account">Note</button></div>`;
}
function recheckCard(slug, ch) {
  const last = ch.checks[0];
  return html`<div class="panel" id="recheck" style="padding:18px;display:flex;flex-direction:column;gap:10px">
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px"><div><b>Check again</b><div class="muted" style="font-size:13.5px;margin-top:2px">Look at the subject’s confirmed accounts again: new posts, deleted posts, profile changes.</div></div>
      <button class="btn sm" data-act="recheck" data-slug="${slug}">Check again</button></div>
    <div id="recheck-state" class="t2" style="font-size:14px">${last ? html`Last checked ${when(last.ts)}: ${last.new_posts} new post${last.new_posts === 1 ? '' : 's'}, ${last.changes} change${last.changes === 1 ? '' : 's'}` : html`<span class="muted">Not checked again yet</span>`}
      ${rescan === slug ? html` · <button data-act="scan-new" data-slug="${slug}" style="color:var(--ac)">Scan new posts →</button>` : ''}
      ${last?.worklist ? html`<div style="margin-top:4px"><a href="#/case/${slug}/worklist" style="color:var(--ac)">${last.worklist} account${last.worklist === 1 ? '' : 's'} on Instagram, Facebook, TikTok, X or LinkedIn ${last.worklist === 1 ? 'is' : 'are'} yours to open: the worklist →</a></div>` : ''}</div>
    <div id="recheck-bar" class="bar hidden"><i></i></div>
    <div id="changes" style="display:flex;flex-direction:column;gap:6px">${ch.changes.slice(0, 4).map(x => changeLine(slug, x))}
      ${ch.changes.length > 4 ? html`<details><summary class="muted" style="cursor:pointer;font-size:13.5px">${ch.changes.length - 4} earlier changes</summary><div style="display:flex;flex-direction:column;gap:6px;margin-top:6px">${ch.changes.slice(4).map(x => changeLine(slug, x))}</div></details>` : ''}
      ${last && !ch.changes.some(x => x.ts >= last.ts) ? html`<span class="muted" style="font-size:13.5px">Nothing changed at the last check.</span>` : ''}</div>
    ${last ? html`<span class="dim" style="font-size:12.5px">Instagram, TikTok, Facebook and X can’t be read logged out. Hunt took a new dated screenshot of each to compare.</span>` : ''}</div>`;
}
function watchCard(slug, w, al) {
  const unseen = al.alerts.filter(a => !a.seen).length;
  const line = w.on ? [w.last ? `Last checked ${when(w.last)}` : 'Not checked yet', w.next ? `next ${day(w.next)}` : ''].filter(Boolean).join(' · ')
    : w.stopped && w.why && w.why !== 'turned off' ? `Stopped: ${w.why}` : '';
  const st = w.on && w.status && w.status !== 'ok' ? (WATCH_STATUS[w.status] || (/^failed/.test(w.status) ? 'The last check failed; trying again within the hour' : w.status)) : '';
  return html`<div class="panel" id="watch" style="padding:18px;display:flex;flex-direction:column;gap:10px">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
      <label style="display:flex;gap:10px;align-items:center;cursor:pointer"><input type="checkbox" id="watch-on" data-slug="${slug}" ${w.on ? 'checked' : ''} style="width:18px;height:18px;accent-color:var(--ac)"><b>Watch this subject</b></label>
      <select class="input" id="watch-every" data-slug="${slug}" style="width:auto;padding:7px 10px;font-size:14px" aria-label="How often">${[[1, 'Every day'], [3, 'Every 3 days'], [7, 'Every week']].map(([d, l]) => html`<option value="${d}" ${(w.every_days || 7) === d ? 'selected' : ''}>${l}</option>`)}</select></div>
    <div class="muted" style="font-size:13.5px">Hunt checks the subject’s accounts again, scans what’s new and tells you when something changes.</div>
    ${line || st ? html`<div style="font-size:14px" class="t2">${line}${st ? html`<div style="color:var(--am)" title="${w.status}">${st}</div>` : ''}</div>` : ''}
    <label style="display:flex;gap:10px;align-items:flex-start;cursor:pointer;font-size:14px"><input type="checkbox" id="watch-bg" ${w.background ? 'checked' : ''} style="width:16px;height:16px;margin-top:2px;accent-color:var(--ac)">
      <span>Keep watching when Hunt is closed<br><span class="muted" style="font-size:13px">Runs hourly in the background at low priority, only when the Mac is plugged in and idle. Applies to every watched case. Turn off to remove it completely.</span></span></label>
    ${al.alerts.length ? html`<details id="alerts" data-slug="${slug}" ${unseen ? '' : ''}><summary style="cursor:pointer;font-size:14.5px">Alerts${unseen ? html` <span class="tag warn">${unseen} new</span>` : html` <span class="muted">(${al.alerts.length})</span>`}</summary>
      <div style="display:flex;flex-direction:column;gap:6px;margin-top:8px">${al.alerts.map(a => html`<a class="reason ${a.kind === 'flagged' ? '' : 'warn'}" href="${a.kind === 'flagged' ? `#/case/${slug}/posts` : '#recheck'}" data-act="${a.kind === 'flagged' ? '' : 'jump'}" data-id="recheck" style="${a.seen ? '' : 'box-shadow:inset 0 0 0 1px var(--am)'}"><span class="ic">${ALERT_IC[a.kind] || '•'}</span><span style="flex:1">${a.text} <span class="dim" style="font-size:12.5px">${when(a.ts)} · ${a.cite}</span></span></a>`)}</div></details>` : ''}
    <span class="dim" style="font-size:12.5px">Notifications show counts only, never what was posted. To hide them on the lock screen: System Settings → Notifications → Show previews: When unlocked.</span></div>`;
}
function watchRecheck(slug, job, label) {
  stopLive();
  const state = $('#recheck-state'), bar = $('#recheck-bar');
  bar?.classList.remove('hidden'); if (state) state.textContent = label || 'Starting…';
  let fresh = 0;
  live.es = follow(job, ev => {
    if (ev.type === 'stage' && RECHECK_STAGE[ev.stage] && state) { state.textContent = (label ? label + ': ' : '') + RECHECK_STAGE[ev.stage]; bar.firstElementChild.style.transform = `scaleX(${({ rechecking: .2, collecting: .5, capturing: .8, scanning: .9 })[ev.stage]})`; }
    if (ev.type === 'change') { fresh++; $('#changes')?.insertAdjacentHTML('afterbegin', changeLine(slug, { ...ev, ts: new Date().toISOString(), cite: `M-a${ev.audit}` }).s); }
    if (ev.type === 'log') console.info(ev.message);
    if (ev.type === 'error') fail(new Error(ev.message));
    if (ev.type === 'done') { stopLive(); api(`/api/cases/${encodeURIComponent(slug)}/changes`).then(ch => { const last = ch.checks[0]; if (last?.new_posts) rescan = slug;
      toast(last ? `Checked again: ${last.new_posts} new post${last.new_posts === 1 ? '' : 's'}, ${last.changes} change${last.changes === 1 ? '' : 's'}` : 'Checked again'); render(); }).catch(() => render()); }
  });
}

/* Notes : append-only. A correction is a new note that replaces an earlier one, which stays. */
let notesFor = null; // {slug, about, ref, title, replaces}
async function openNotes(slug, about = 'case', ref = null, title = 'Case notes', prefill = '') {
  notesFor = { slug, about, ref, title, replaces: null };
  let d = $('#notes'); if (!d) { d = document.createElement('aside'); d.id = 'notes'; d.className = 'drawer panel'; d.setAttribute('aria-label', 'Notes'); document.body.appendChild(d); }
  d.innerHTML = html`<div class="muted">Loading notes…</div>`.s;
  const q = about === 'case' ? '' : '?' + new URLSearchParams({ about, ref });
  let list = []; try { list = (await api(`/api/cases/${encodeURIComponent(slug)}/notes${q}`)).notes; } catch (e) { fail(e); }
  const byId = new Map(list.map(n => [n.id, n])), earlier = n => { const out = []; for (let x = byId.get(n.replaces); x; x = byId.get(x.replaces)) out.push(x); return out; };
  d.innerHTML = html`<div style="display:flex;justify-content:space-between;align-items:center"><b style="font-size:17px">${title}</b><button class="btn ghost sm" data-act="notes-close" aria-label="Close notes">×</button></div>
    <div style="flex:1;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:8px">${list.filter(n => !n.replaced_by).map(n => html`<div class="card" style="padding:12px;background:var(--panel-2);display:flex;flex-direction:column;gap:6px">
      <div style="display:flex;justify-content:space-between;gap:8px;font-size:13px"><span><span class="mono" style="color:var(--ac)">${n.cite}</span> <span class="muted">${when(n.ts)}${about === 'case' && n.about !== 'case' ? ` · on a${n.about === 'account' ? 'n' : ''} ${n.about}` : ''}</span></span><button data-act="notes-correct" data-id="${n.id}" style="color:var(--ac);font-size:13px">Correct</button></div>
      <div style="white-space:pre-wrap;overflow-wrap:anywhere">${n.text}</div>
      ${earlier(n).map(x => html`<details><summary class="dim" style="cursor:pointer;font-size:12.5px">Earlier version · ${x.cite}</summary><div class="muted" style="white-space:pre-wrap;text-decoration:line-through;font-size:13.5px">${x.text}</div></details>`)}</div>`)}
      ${list.length ? '' : html`<div class="muted" style="font-size:14px">No notes yet.</div>`}</div>
    <div id="note-replacing" class="muted hidden" style="font-size:13px"></div>
    <textarea class="input" id="note-text" rows="4" style="resize:vertical" placeholder="What you saw, did or decided, and why. Keep what you saw apart from what you think it means.">${prefill}</textarea>
    <div style="display:flex;gap:8px;align-items:center"><button class="btn primary sm" data-act="notes-save">Save</button><span class="dim" style="font-size:12.5px">⌘↩</span></div>
    <span class="dim" style="font-size:12.5px">Notes can’t be deleted; correct one instead. They’re part of the case record.</span>`.s;
  d.querySelector('#note-text').focus(); window.__notes = byId;
}
async function saveNote() {
  const { slug, about, ref, replaces, title } = notesFor, text = $('#note-text').value;
  try { await api(`/api/cases/${encodeURIComponent(slug)}/notes`, { method: 'POST', body: replaces ? { text, replaces } : about === 'case' ? { text } : { text, about, ref } });
    toast('Note saved. It’s in the case log.'); openNotes(slug, about, ref, title); refreshNoteCounts(slug); } catch (e) { fail(e); }
}
async function refreshNoteCounts(slug) { // the "Note" buttons on hits show how many there are
  const btns = document.querySelectorAll('[data-act="note-open"][data-about="hit"]'); if (!btns.length) return;
  const all = await api(`/api/cases/${encodeURIComponent(slug)}/notes`).catch(() => ({ notes: [] }));
  btns.forEach(b => { const n = all.notes.filter(x => x.about === 'hit' && x.ref === b.dataset.ref && !x.replaced_by).length; b.textContent = n ? `${n} note${n > 1 ? 's' : ''}` : 'Note'; });
}

/* Move a case between computers : an encrypted disk image, written and read by Hunt itself;
   the archive and the passphrase never travel anywhere else */
const size = n => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;
const fingerprint = sha => html`<span class="mono" title="${sha}">${sha.slice(0, 4)}…${sha.slice(-2)}</span>`;
const archiveCase = name => name.replace(/-\d{8}-\d{6}Z\.hunt-case\.dmg$/, '');
const packForm = slug => html`<div style="display:flex;flex-direction:column;gap:8px;width:100%">
  <label class="field"><span class="label">Passphrase</span><input class="input" type="password" id="pack-pass" autocomplete="new-password" style="font-size:14.5px"></label>
  <label class="field"><span class="label">Again</span><input class="input" type="password" id="pack-again" autocomplete="new-password" style="font-size:14.5px"></label>
  <span class="muted" style="font-size:13px">12 or more characters; a few words works well. Hunt can’t recover it.</span>
  <label class="field"><span class="label">Save to <span class="dim">· a folder’s full path; empty means Downloads</span></span><input class="input mono" id="pack-folder" placeholder="~/Downloads" style="font-size:13px"></label>
  <div style="display:flex;gap:6px"><button class="btn primary sm" data-act="pack-do" data-slug="${slug}">Pack case</button><button class="btn ghost sm" data-act="life-cancel">Cancel</button></div>
  <div id="pack-out" class="t2" style="font-size:13.5px"></div></div>`;
let bring = null, bringAsked = 0; // the archive listing on screen: {folder, files, slugs}; the latest listing asked for
async function openBring(folder) {
  const box = $('#bring'), asked = ++bringAsked; box.classList.remove('hidden'); box.innerHTML = html`<div class="panel muted" style="padding:18px">Looking for Hunt case archives…</div>`.s;
  try { const [r, cases] = await Promise.all([api(`/api/case-archives${folder ? '?' + new URLSearchParams({ folder }) : ''}`), api('/api/cases')]);
    if (asked === bringAsked) { bring = { ...r, slugs: cases.map(c => c.slug) }; drawBring(); } } // a slower, older listing never overwrites a newer one
  catch (e) { if (asked === bringAsked) { box.classList.add('hidden'); fail(e); } }
}
function drawBring(ask) {
  const { folder, files } = bring;
  $('#bring').innerHTML = html`<div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:10px">
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><b>Bring a case in</b><input class="input mono" id="bring-folder" value="${folder}" aria-label="Folder" style="flex:1;min-width:220px;font-size:13px"></div>
    ${files.length ? files.map((f, i) => html`<label class="row" style="cursor:pointer;gap:12px"><input type="radio" name="bring-pick" value="${f.name}" data-folder="${f.folder}" ${i ? '' : 'checked'} style="accent-color:var(--ac)">
      <span style="flex:1;min-width:0;overflow-wrap:anywhere" class="mono">${f.name}</span><span class="muted" style="font-size:13px;white-space:nowrap">${size(f.size)} · saved ${when(f.saved)}</span></label>`)
      : html`<div class="empty" style="padding:16px">No .hunt-case.dmg files in this folder.</div>`}
    ${files.length ? html`<label class="field"><span class="label">Passphrase</span><input class="input" type="password" id="bring-pass" autocomplete="off" style="max-width:360px"></label>
      ${ask ? html`<div class="reason warn" style="flex-direction:column;align-items:flex-start;gap:8px">${ask === 'replace' ? html`<span>The case <b>${archiveCase(bring.pick)}</b> on this computer goes to the Trash. You can put it back from there.</span>
          <div style="display:flex;gap:6px"><button class="btn sm" style="background:var(--rd-bg);color:var(--rd)" data-act="bring-do" data-replace="1">Replace it</button><button class="btn ghost sm" data-act="bring-do" data-skip-ask="1">Keep both instead</button></div>`
        : html`<span>A case named <b>${archiveCase(bring.pick)}</b> is already here. Hunt never merges cases.</span>
          <div style="display:flex;gap:6px"><button class="btn sm" data-act="bring-do" data-skip-ask="1">Add it as a second case</button><button class="btn ghost sm" data-act="bring-replace">Replace the one here instead</button></div>`}</div>`
      : html`<div><button class="btn primary sm" data-act="bring-do">Unpack</button></div>`}` : ''}
    <div id="bring-out" class="t2" style="font-size:14px"></div></div>`.s;
}

/* Logged-in platforms : the Hunt Browser, the checklist, the capture feed,
   and Facebook pages the investigator saved. Hunt never logs in; she browses as herself and Hunt records. */
let poller = null; // the one screen-level poll (sign-ins, pairing, captures); cleared on every render
const poll = (fn, ms) => { clearInterval(poller); poller = setInterval(fn, ms); };
const CAPTURE_KIND = { view: 'screenshot', manual: 'screenshot', frame: 'video frame', page: 'page', recording: 'recording' };
const sectionRows = (slug, a) => html`<div style="display:flex;flex-direction:column;padding:4px 0">${a.platform === 'LinkedIn' ? html`<div class="muted" style="font-size:13px;padding:2px 0 6px">Save each page by hand (File › Save Page As); Hunt Capture doesn’t record LinkedIn.</div>` : ''}${a.sections.map(x => html`<div style="display:flex;align-items:center;gap:10px;font-size:14px;padding:3px 0">
  <span style="width:18px;height:18px;border-radius:50%;flex:none;display:flex;align-items:center;justify-content:center;font-size:11px;${x.seen ? 'background:var(--gr-bg);color:var(--gr)' : 'box-shadow:inset 0 0 0 1.5px var(--line)'}">${x.seen ? '✓' : ''}</span>
  <span style="flex:1">${x.label} ${x.seen ? html`<span class="muted" style="font-size:12.5px">· ${when(x.seen_at)}${x.evidence ? html` · <a href="${evidenceUrl(slug, x.evidence)}" target="_blank" rel="noopener" style="color:var(--ac)">saved</a>` : ''}</span>` : html`<span class="dim" style="font-size:12.5px">· not opened yet</span>`}</span>
  <button data-act="browser-open" data-url="${x.url}" data-case="${slug}" style="color:var(--ac);font-size:13.5px">Open</button></div>`)}</div>`;
const captureRows = (slug, caps) => caps.length ? caps.slice(0, 30).map(x => html`<div class="row" style="padding:10px 12px;align-items:flex-start">
    ${x.file && !/\.(mhtml|webm|mp4)$/i.test(x.file) ? html`<img class="thumb" src="${evidenceUrl(slug, x.file)}" alt="" style="width:48px;height:48px;flex:none">` : html`<span class="tile-ic" style="width:48px;height:48px">${x.kind === 'recording' ? '▶' : '▤'}</span>`}
    <div style="flex:1;min-width:0;font-size:14px"><div>${x.platform || ''} · ${CAPTURE_KIND[x.kind] || x.kind}${x.kind === 'page' && x.posts != null ? html` · <span class="t2">${x.posts} posts read, ${x.added} new</span>` : ''}</div>
      <div class="muted" style="font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${x.where || x.url}</div><div class="dim" style="font-size:12px">${when(x.viewed_at || x.ts)}${x.viewed_as ? ` · ${x.viewed_as}` : ''}</div></div>
    ${x.file ? html`<a class="btn ghost sm" href="${evidenceUrl(slug, x.file)}" target="_blank" rel="noopener">View</a>` : ''}</div>`)
  : html`<div class="empty" style="padding:16px">Nothing captured yet. Start capturing, then browse in the Hunt Browser.</div>`;
function facebookTile(slug, links, note) {
  return html`<div style="display:flex;flex-direction:column;gap:10px"><div style="display:flex;align-items:center;gap:8px"><span class="dot" style="background:${siteColor('Facebook')}"></span><b>Facebook</b></div>
    <div class="t2" style="font-size:14.5px">Facebook shows almost nothing logged out. Browse it yourself, save what you find, and Hunt reads it.</div>
    ${note ? html`<div class="muted" style="font-size:13px">Hunt’s own look: ${note}</div>` : ''}
    <div style="display:flex;gap:8px;flex-wrap:wrap"><label class="btn sm" for="fb-files" style="cursor:pointer">Add saved pages or screenshots</label><label class="btn ghost sm" for="fb-folder" style="cursor:pointer">Add a saved-page folder</label></div>
    <input type="file" id="fb-files" data-slug="${slug}" multiple accept=".html,.htm,.mhtml,.mht,.webarchive,.png,.jpg,.jpeg,.heic" hidden>
    <input type="file" id="fb-folder" data-slug="${slug}" webkitdirectory hidden>
    <div class="muted" style="font-size:13px">Chrome: File › Save Page As › Webpage, Single File. Safari: File › Save As › Web Archive. Or take screenshots. Scroll and open “See more” first.</div>
    <div id="fb-result" class="t2" style="font-size:13.5px"></div>
    ${links.length ? html`<details><summary class="muted" style="cursor:pointer;font-size:14px">Searches to run on Facebook (${links.length})</summary>
      <div style="display:flex;flex-direction:column;gap:2px;margin-top:6px">${links.map(l => html`<div style="display:flex;gap:10px;align-items:center;font-size:13.5px;padding:3px 0"><span style="flex:1;min-width:0">${l.label}</span>
        <button data-act="browser-open" data-url="${l.url}" data-case="${slug}" style="color:var(--ac)">Hunt Browser</button><a href="${l.url}" target="_blank" rel="noopener noreferrer" style="color:var(--ac)">Your browser ↗</a></div>`)}</div>
      <div class="dim" style="font-size:12.5px;margin-top:4px">These open under your own Facebook account. Hunt doesn’t visit them.</div></details>` : ''}</div>`;
}
/* Worklist : the subject's confirmed accounts on login-walled platforms.
   She opens each one in the Hunt Browser and scrolls; Hunt records and scans what loads. Hunt opens nothing itself. */
const PREVIEWABLE = ['Instagram', 'Facebook', 'TikTok']; // "Read public preview", on her click (§4.4)
const pathKey = u => { try { const x = new URL(u); return (x.hostname.replace(/^(www|m)\./, '') + x.pathname.replace(/\/+$/, '')).toLowerCase(); } catch { return String(u).toLowerCase(); } };
// The extension's coverage counter and "open these" list, once the project notes defines them on each checklist account:
// progress {grid_seen, grid_total, flagged, opened, videos, played}, todo [{url, kind: "post"|"video", file, why}].
// Until then the line and the list come from what the checklist and the case's hits already say.
const progressLine = (a, mine) => a.progress ? `grid ${a.progress.grid_seen}${a.progress.grid_total ? `/${a.progress.grid_total}` : ''} · flagged ${a.progress.flagged} · opened ${a.progress.opened} of ${a.progress.flagged} · videos ${a.progress.videos}, played ${a.progress.played}`
  : `${a.sections.filter(x => x.seen).length} of ${a.sections.length} sections opened · ${mine.posts} post${mine.posts === 1 ? '' : 's'} in the case · ${mine.hits.length} flagged`;
const todoOf = (a, mine) => a.todo || mine.hits.filter(h => h.status === 'new' && /^https?:\/\//.test(h.url || '')).map(h => ({ url: h.url, kind: 'post', file: h.file, why: h.what, blur: h.blur || h.child_visible }));
const fromGrid = (h, post) => !!(h.from_grid || post?.extra?.from === 'grid' || post?.extra?.grid);
const previews = {}; // account → what Read public preview said, kept across refreshes
let wlSig = '';
function worklistCard(slug, a, mine, changes, w) { // w: the account's row in GET /worklist (login-walled platforms)
  const todo = todoOf(a, mine), seen = a.sections.filter(x => x.seen).length, last = w?.last_opened || mine.last;
  return html`<div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:12px">
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap"><span class="dot" style="background:${siteColor(a.platform)}"></span><b style="font-size:17px">${a.platform}</b><span class="muted">${handleOf(a.account)}</span>
      <span class="muted" style="font-size:13px;margin-left:auto">${last ? `last opened ${when(last)}` : 'not opened yet'}</span></div>
    ${w?.warning ? html`<div class="reason warn" style="font-size:14px"><span class="ic">!</span><span>${w.warning}</span></div>` : ''}
    <div class="life" style="display:flex;gap:8px;flex-wrap:wrap">${w ? html`<button class="btn primary sm" data-act="wl-open" data-account="${a.account}" data-slug="${slug}">Open in Hunt Browser</button>`
      : html`<button class="btn primary sm" data-act="browser-open" data-url="${a.account}" data-case="${slug}">Open in Hunt Browser</button>`}
      ${PREVIEWABLE.includes(a.platform) ? html`<button class="btn ghost sm" data-act="preview" data-url="${a.account}" data-slug="${slug}" title="What the account shows logged out, read once">Read public preview</button>` : ''}</div>
    ${previews[a.account] ? html`<div class="t2" style="font-size:14px">${previews[a.account]}</div>` : ''}
    <div class="t2" style="font-size:14px">${progressLine(a, mine)}</div>
    ${todo.length ? html`<div style="display:flex;flex-direction:column;gap:6px"><span class="muted" style="font-size:13.5px">Open these (${todo.length})</span>
      <div class="tiles">${todo.map(t => html`<button class="tile clear" data-act="browser-open" data-url="${t.url}" data-case="${slug}" title="${t.why || 'Open it in the Hunt Browser'}">${t.file ? html`<img class="${t.blur ? 'blur' : ''}" src="${evidenceUrl(slug, t.file)}" alt="${t.why || ''}">` : ''}${t.kind === 'video' ? html`<span class="play">▶</span>` : ''}</button>`)}</div></div>` : ''}
    <details data-account="${a.account}"><summary class="muted" style="cursor:pointer;font-size:14px">Sections: ${seen} of ${a.sections.length} opened</summary>${sectionRows(slug, a)}</details>
    ${changes.length ? html`<div style="display:flex;flex-direction:column;gap:6px"><span class="muted" style="font-size:13.5px">Since it was last checked</span>${changes.slice(0, 3).map(x => changeLine(slug, x))}</div>` : ''}</div>`;
}
screens.worklist = async slug => {
  const c = await loadCase(slug);
  mount(html`${topCase(c, 'posts')}<main class="screen" style="padding:8px 24px 24px;gap:16px">
    <div style="display:flex;align-items:flex-end;gap:24px;flex-wrap:wrap"><div style="flex:1;min-width:300px"><div class="h2">Worklist</div>
      <div class="sub" style="margin-top:6px">Open each account in the Hunt Browser and scroll as you normally would. Hunt records and scans what loads; it never opens, scrolls or clicks anything itself.</div></div>
      <a class="btn ghost sm" href="#/case/${slug}/posts">Posts →</a></div>
    <div class="split" style="--side:440px;flex:1 0 auto">
      <div style="display:flex;flex-direction:column;gap:14px"><div id="wl-capture" style="display:flex;flex-direction:column;gap:8px"></div><div id="wl-cards" style="display:flex;flex-direction:column;gap:14px"><div class="panel muted" style="padding:18px">Loading the worklist…</div></div><div id="wl-fb"></div></div>
      <div style="display:flex;flex-direction:column;gap:14px">
        <div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:10px"><div style="display:flex;justify-content:space-between;align-items:baseline"><b>Found so far</b><span class="muted" style="font-size:13.5px">newest first</span></div>
          <div id="wl-found" style="display:flex;flex-direction:column;gap:10px;max-height:640px;overflow:auto"></div></div>
        <div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:10px"><div style="display:flex;justify-content:space-between;align-items:baseline"><b>Captured while you browsed</b><a href="#/connect" class="muted" style="font-size:13.5px">Hunt Browser →</a></div>
          <div id="captures" style="display:flex;flex-direction:column;gap:6px;max-height:420px;overflow:auto"></div></div></div></div></main>`);
  wlSig = '';
  const [links, cj] = await Promise.all([api(`/api/cases/${encodeURIComponent(slug)}/facebook/links`).catch(() => ({ links: [] })), api(`/api/cases/${encodeURIComponent(slug)}/case.json`).catch(() => null)]);
  if ($('#wl-fb')) $('#wl-fb').innerHTML = html`<div class="panel" style="padding:18px">${facebookTile(slug, links.links, cj?.methodology?.filter(r => r.source === 'facebook').at(-1)?.note)}</div>`.s;
  await drawWorklist(slug);
  poll(() => route().name === 'worklist' ? drawWorklist(slug) : clearInterval(poller), 5000);
};
// Start / Stop capturing into this case (POST /api/browser/capture); the extension mirrors it at its next page load
function captureSwitch(slug, bs) {
  const cap = bs.capture || {}, here = cap.on && cap.case === slug, problem = (bs.problems || []).at(-1);
  if (!bs.browser?.available) return html`<div class="muted" style="font-size:14px">Install the Hunt Browser to capture: <span class="mono">uv run playwright install chromium</span></div>`;
  return html`<div class="panel" style="padding:14px 18px;display:flex;flex-direction:column;gap:6px">
    <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
      ${here ? html`<span class="dot" style="background:var(--rd);box-shadow:0 0 8px var(--rd)"></span><b>Recording into this case</b><span class="muted" style="font-size:13px">since ${when(cap.since)}</span>`
        : cap.on ? html`<span class="dot" style="background:var(--am)"></span><span>Recording into <b>${cap.case}</b>, not this case</span>`
        : html`<span class="dot"></span><span class="t2">Not capturing</span>`}
      <button class="btn sm ${here ? 'ghost' : 'primary'}" style="margin-left:auto" data-act="capture-set" data-slug="${slug}" data-on="${here ? '' : '1'}">${here ? 'Stop capturing' : cap.on ? 'Capture into this case instead' : 'Start capturing'}</button></div>
    ${bs.browser?.pinned === false ? html`<span class="muted" style="font-size:13px">Pin Hunt Capture to see its REC badge in the browser (puzzle icon → pin).</span>` : ''}
    ${problem ? html`<span style="font-size:13px;color:var(--am)">${problem.message}</span>` : ''}</div>`;
}
async function drawWorklist(slug) {
  const base = `/api/cases/${encodeURIComponent(slug)}`;
  const [cl, d, caps, ch, wl] = await Promise.all([api(`${base}/checklist`).catch(() => ({ accounts: [] })), api(`${base}/posts`).catch(() => ({ hits: [], posts: [] })),
    api(`${base}/captures`).catch(() => ({ captures: [] })), api(`${base}/changes`).catch(() => ({ changes: [] })), api(`${base}/worklist`).catch(() => ({ worklist: [], uncompared_captures: 0 }))]);
  const bs = await api('/api/browser/status').catch(() => null);
  if ($('#wl-capture') && bs) $('#wl-capture').innerHTML = fmt([captureSwitch(slug, bs), ...stopsBlock(bs.stopped)]);
  const sig = JSON.stringify([cl, d.hits, d.posts.length, caps.captures.length, ch.changes.length, wl, previews]);
  if (!$('#wl-cards') || sig === wlSig) return; // redraw only when something changed: open sections and scroll stay put
  wlSig = sig;
  const open = new Set([...document.querySelectorAll('#wl-cards details[open]')].map(x => x.dataset.account)), postOf = new Map(d.posts.map(p => [p.id, p]));
  $('#wl-cards').innerHTML = fmt(cl.accounts.length ? cl.accounts.map(a => {
    const key = pathKey(a.account), posts = d.posts.filter(p => pathKey(p.account_url || '') === key), ids = new Set(posts.map(p => p.id));
    const last = [...caps.captures.filter(x => pathKey(x.url || '').startsWith(key)).map(x => x.viewed_at || x.ts), ...a.sections.map(x => x.seen_at)].filter(Boolean).sort().at(-1);
    return worklistCard(slug, a, { posts: posts.length, hits: d.hits.filter(h => ids.has(h.post_id)), last }, ch.changes.filter(x => pathKey(x.account || '') === key),
      wl.worklist.find(w => pathKey(w.account) === key));
  }) : html`<div class="empty">Confirm the subject’s accounts on <a href="#/case/${slug}/identity" style="color:var(--ac)">Is it them?</a> to build the worklist.</div>`);
  if (wl.uncompared_captures) $('#wl-cards').insertAdjacentHTML('afterbegin', html`<div class="reason" style="justify-content:space-between"><span>${wl.uncompared_captures} capture${wl.uncompared_captures === 1 ? '' : 's'} not yet compared with the last visit</span>
    <button class="btn sm" data-act="wl-compare" data-slug="${slug}">Compare now</button></div>`.s);
  document.querySelectorAll('#wl-cards details').forEach(x => { if (open.has(x.dataset.account)) x.open = true; });
  $('#wl-found').innerHTML = fmt(d.hits.length ? [...d.hits].sort((x, y) => y.id - x.id).slice(0, 40).map(h => html`<div style="display:flex;flex-direction:column;gap:4px">
      ${fromGrid(h, postOf.get(h.post_id)) && h.status === 'new' ? html`<div style="display:flex;gap:8px;align-items:center;font-size:13px"><span class="tag warn">from a grid thumbnail; open the post to confirm</span>${/^https?:\/\//.test(h.url || '') ? html`<button data-act="browser-open" data-url="${h.url}" data-case="${slug}" style="color:var(--ac)">Open</button>` : ''}</div>` : ''}
      ${hitCard(slug, h)}</div>`) : html`<div class="empty" id="no-hits">Nothing yet. Hits appear here as what you browse is scanned.</div>`);
  $('#captures').innerHTML = fmt(captureRows(slug, caps.captures));
}
async function uploadFacebook(slug, files) {
  if (!files?.length) return;
  const form = new FormData(), newest = Math.max(...[...files].map(f => f.lastModified || 0));
  [...files].forEach(f => form.append('files[]', f, f.webkitRelativePath || f.name)); // keeps Page_files/ beside Page.html
  if (newest) form.append('saved_at', new Date(newest).toISOString());
  const out = $('#fb-result'); if (out) out.textContent = `Reading ${files.length} file${files.length > 1 ? 's' : ''}…`;
  try {
    const r = await api(`/api/cases/${encodeURIComponent(slug)}/facebook`, { method: 'POST', form });
    const said = `${r.posts} post${r.posts === 1 ? '' : 's'} read from ${r.pages} page${r.pages === 1 ? '' : 's'} and ${r.screenshots} screenshot${r.screenshots === 1 ? '' : 's'}; ${r.added} new.`;
    if (out) out.innerHTML = html`${said}${r.skipped?.length ? html` <span class="dim">Left out: ${r.skipped.slice(0, 5).join(', ')}${r.skipped.length > 5 ? ` and ${r.skipped.length - 5} more` : ''}</span>` : ''}`.s;
    if (r.added) { toast(`${said} Checking them now.`); if (await startScan(slug)) location.hash = `#/case/${slug}/scan`; }
  } catch (e) { if (out) out.textContent = ''; fail(e); }
}

/* Connect your accounts (first boot, and from Home): sign in once in the Hunt Browser; each platform can be skipped */
const setSkipped = list => { try { localStorage.setItem('hunt-skipped', JSON.stringify(list)); } catch { /* private window */ } };
// legal.md C3 and C5: her own real account, and no pretext, said where she signs in and where she opens a case
const OWN_ACCOUNT = 'Sign in only with your own real account (your work account, if your firm’s policy says so), never a made-up, shared or borrowed one. If a platform blocks it, stop and tell your firm; don’t sign in with another.';
const NO_PRETEXT = 'Never use a false name or a false reason with anyone, online or off (no pretexting).';
function connectRows(st) {
  if (!st.browser?.available) return html`<div class="reason warn"><span class="ic">!</span><span>Install the Hunt Browser first: <span class="mono">uv run playwright install chromium</span>, then come back here.</span></div>`;
  const sk = skipped();
  return html`${st.logins.map(l => { const state = st[l.platform] || 'unknown', isSkipped = sk.includes(l.platform) && state !== 'signed_in';
    return html`<div class="row" style="${isSkipped ? 'opacity:.55' : ''};flex-wrap:wrap"><span class="dot" style="background:${siteColor(l.label)}"></span><b style="flex:1">${l.label}${l.platform === 'linkedin' ? html`<br><span class="muted" style="font-weight:400;font-size:13px">LinkedIn can show members who viewed them: set profile viewing to private mode in LinkedIn’s settings, or browse logged out.</span>` : ''}</b>
      <span style="font-size:14px;color:${state === 'signed_in' ? 'var(--gr)' : 'var(--mu)'}">${isSkipped ? 'Skipped' : state === 'signed_in' ? '✓ Signed in' : SIGNIN[state]}</span>
      ${state === 'signed_in' ? '' : html`<button class="btn sm" data-act="browser-open" data-url="${l.url}">Sign in</button>`}
      ${state === 'signed_in' ? '' : html`<button class="btn ghost sm" data-act="connect-skip" data-platform="${l.platform}">${isSkipped ? 'Undo' : 'Skip'}</button>`}</div>`; })}
    ${st.checked_at ? html`<span class="dim" style="font-size:12.5px">Hunt Browser ${st.browser.version || ''} · checked ${ago(st.checked_at).toLowerCase()}</span>` : ''}`;
}
function pairingPanel(pr, code) {
  return pr.paired ? html`<div class="t2" style="font-size:14.5px">Paired with Hunt Capture${pr.name ? ` (${pr.name})` : ''} since ${when(pr.paired_at)}.</div>
      <div style="display:flex;gap:8px;align-items:center"><button class="btn ghost sm" data-act="pair-forget">Unpair</button><span class="muted" style="font-size:13px">If Hunt restarts, pair again (it moves to a new port).</span></div>`
    : code ? html`<div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap"><span class="mono" style="font-size:30px;letter-spacing:.06em">${code.code}</span><button class="btn ghost sm" data-act="pair-copy" data-code="${code.code}">Copy</button>
        <span class="muted" id="pair-left" style="font-size:13.5px"></span></div><span class="muted" style="font-size:13px">Type it into the Hunt Capture popup in that browser. Waiting for it…</span>`
    : html`<div class="t2" style="font-size:14.5px">The Hunt Browser comes with Hunt Capture already paired. To record from another Chromium browser instead, load the <span class="mono">extension</span> folder there (chrome://extensions → Developer mode → Load unpacked), then pair it.</div>
      <button class="btn sm" data-act="pair-new" style="align-self:flex-start">Pair a browser</button>`;
}
let pairCode = null; // {code, until}
screens.connect = async () => {
  const [st, pr, gd] = await Promise.all([api('/api/browser/status'), api('/api/pairing').catch(() => ({ paired: false })), api('/api/browser/guided').catch(() => ({ on: false }))]);
  try { localStorage.setItem('hunt-connect-seen', '1'); } catch { /* fine */ }
  mount(html`${topHome()}<main class="screen" style="align-items:center;padding:16px 24px 40px">
    <div style="width:min(720px,100%);display:flex;flex-direction:column;gap:18px">
      <div><a href="#/" data-act="back" class="muted" style="font-size:15px">← Back</a><div class="h2" style="margin-top:10px">Connect your accounts</div>
        <div class="sub" style="margin-top:6px">Sign in once, in the Hunt Browser, to the platforms you’ll look at. Hunt never sees your passwords, and nothing is recorded while you sign in. Skip any you don’t use.</div>
        <div class="reason" style="margin-top:10px"><span class="ic">!</span><span>${OWN_ACCOUNT} ${NO_PRETEXT}</span></div></div>
      ${Object.keys(st.stopped || {}).length ? html`<div style="display:flex;flex-direction:column;gap:8px">${stopsBlock(st.stopped)}</div>` : ''}
      ${st.problems?.length ? html`<div class="panel" style="padding:14px 18px;display:flex;flex-direction:column;gap:6px"><b>What the Hunt Browser reported</b>
        ${st.problems.slice(-5).reverse().map(p => html`<span class="t2" style="font-size:13.5px">${when(p.ts)} · ${p.message}</span>`)}</div>` : ''}
      <div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:8px" id="connect-rows">${connectRows(st)}</div>
      ${st.browser?.available ? html`<div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:10px"><b>Your accounts <span class="muted" style="font-weight:400;font-size:14px">(optional)</span></b>
        <span class="muted" style="font-size:13.5px">The handle you sign in with on each platform, so every capture reads “logged in as @handle” in the evidence.</span>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px">${st.logins.map(l => html`<label class="field"><span class="label">${l.label}</span>
          <input class="input acct-in" data-platform="${l.platform}" value="${(st.accounts || {})[l.platform] || ''}" placeholder="@handle" autocomplete="off" spellcheck="false"></label>`)}</div>
        <div><button class="btn sm" data-act="accounts-save">Save handles</button></div></div>` : ''}
      <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">${seenFlag('hunt-keys-seen') ? html`<a class="btn primary" href="#/">Done</a>` : html`<a class="btn primary" href="#/keys">Next: free keys (optional) →</a>`}
        ${st.browser?.profile ? html`<span class="life" style="margin-left:auto"><button class="btn ghost sm" data-act="signout-ask">Sign out of everything…</button></span>` : ''}</div>
      <div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:10px"><div style="display:flex;justify-content:space-between;gap:12px"><b>Guided mode</b><span class="${gd.on ? '' : 'muted'}" style="font-size:14px">${gd.on ? 'On' : 'Off'}</span></div>
        <span class="muted" style="font-size:13.5px">One key press in the Hunt Browser scrolls the subject’s own profile or opens their next post, so you capture without clicking through. It runs only on accounts you confirmed, and every press is logged. Some firms’ counsel prefer it off, so check with yours before using it on casework.</span>
        <div class="life" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">${gd.on ? html`<span class="t2" style="font-size:13.5px;flex:1;min-width:200px">${gd.note ? html`Your note: ${gd.note}` : 'You acknowledged the trade-off when you turned it on.'}</span><button class="btn ghost sm" data-act="guided-set" data-on="">Turn off</button>`
          : html`<label style="display:flex;gap:8px;align-items:center;font-size:14px;flex-basis:100%"><input type="checkbox" id="guided-ack" style="width:16px;height:16px;accent-color:var(--ac)"> I understand each press is my own input, it only steps through accounts I confirmed, and it’s logged.</label><input class="input" id="guided-note" placeholder="Note (optional), e.g. who you checked with" aria-label="Note" style="flex:1;min-width:220px;font-size:14px"><button class="btn sm" data-act="guided-set" data-on="1">Turn on</button>`}</div></div>
      <div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:10px"><b>Hunt Capture in another browser</b><div id="pairing" style="display:flex;flex-direction:column;gap:10px">${pairingPanel(pr, pairCode && pairCode.until > Date.now() ? pairCode : null)}</div></div>
    </div></main>`);
  poll(async () => {
    if (route().name !== 'connect') return clearInterval(poller);
    const s2 = await api('/api/browser/status').catch(() => null); if (s2 && $('#connect-rows')) $('#connect-rows').innerHTML = connectRows(s2).s;
    if (pairCode) { const left = Math.round((pairCode.until - Date.now()) / 1000);
      if (left <= 0) { pairCode = null; $('#pairing').innerHTML = html`<span class="muted" style="font-size:14px">That code expired; make a new one.</span>${pairingPanel({ paired: false }, null)}`.s; }
      else { const p2 = await api('/api/pairing').catch(() => null); if (p2?.paired) { pairCode = null; $('#pairing').innerHTML = pairingPanel(p2).s; toast('Paired.'); }
        else if ($('#pair-left')) $('#pair-left').textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} left`; } }
  }, 2000);
};

/* Connect free keys : optional, each only unlocks more; kept on this Mac */
const seenFlag = k => { try { return !!localStorage.getItem(k); } catch { return true; } };
const keyRow = k => html`<div class="row" style="align-items:flex-start;gap:14px">
  <span style="width:22px;height:22px;border-radius:50%;flex:none;margin-top:2px;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;${k.set ? 'background:var(--gr-bg);color:var(--gr)' : 'box-shadow:inset 0 0 0 1.5px var(--line)'}">${k.set ? '✓' : ''}</span>
  <div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:6px">
    <div style="display:flex;gap:8px;align-items:baseline;flex-wrap:wrap"><b>${k.label}</b>${k.required ? html`<span class="tag warn">needed for it to run</span>` : ''}<span class="dim mono" style="font-size:12px">${k.key}</span></div>
    ${k.free ? html`<div class="t2" style="font-size:14px">${k.free[0].toUpperCase() + k.free.slice(1)}</div>` : ''}
    ${k.where === 'environment' ? html`<div class="muted" style="font-size:13px">Set in the shell that started Hunt; change it there.</div>`
      : html`<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <input class="input key-in" ${k.key === 'HUNT_SEC_UA' ? '' : raw('type="password"')} data-key="${k.key}" autocomplete="off" spellcheck="false" aria-label="${k.label} key"
          placeholder="${k.set ? 'Saved. Paste a new one to replace it' : k.key === 'HUNT_SEC_UA' ? 'Your firm and a contact email' : 'Paste the key'}" style="flex:1;min-width:220px;font-size:14px">
        <button class="btn sm" data-act="key-save" data-key="${k.key}">Save</button>${k.set ? html`<button class="btn ghost sm" data-act="key-save" data-key="${k.key}" data-clear="1">Remove</button>` : ''}
        ${k.url ? html`<a href="${k.url}" target="_blank" rel="noopener noreferrer" style="color:var(--ac);font-size:14px" title="Opens in your own browser">Get a free key ↗</a>` : ''}</div>`}</div></div>`;
screens.keys = async () => {
  const { keys } = await api('/api/keys');
  try { localStorage.setItem('hunt-keys-seen', '1'); } catch { /* fine */ }
  mount(html`${topHome()}<main class="screen" style="align-items:center;padding:16px 24px 40px"><div style="width:min(760px,100%);display:flex;flex-direction:column;gap:18px">
    <div><a href="#/" data-act="back" class="muted" style="font-size:15px">← Back</a><div class="h2" style="margin-top:10px">Connect free keys <span class="muted" style="font-size:24px;font-weight:500">(optional)</span></div>
      <div class="sub" style="margin-top:6px">Hunt works fully without any of these. Each is free and only unlocks more: a bigger quota, or a source that needs one. Keys stay on this Mac, and Hunt never shows one again once it’s saved.</div></div>
    <div id="key-rows" style="display:flex;flex-direction:column;gap:8px">${keys.map(keyRow)}</div>
    <div><a class="btn primary" href="#/">Done</a></div></div></main>`);
};

/* Training answer key (hunt/profile.py, `hunt me`): you describe yourself once, and scripts/train_find.py uses it to
   grade how well Hunt finds you from a few bits. It never changes how any case is scored. Encrypted on this Mac, read by
   the local model, never searched or sent. What you wrote isn't shown again; what Hunt read from it is shown this once. */
const ME_EXAMPLE = 'For example: I’m Jordan Reyes, 34, and most people call me JR. I grew up in Tulsa, Oklahoma and have lived in Austin, Texas since 2016. I studied at Oklahoma State and I’m head baker at Lumen Bakery. I run marathons and post about sourdough. I’m jr_reyes91 on most sites.';
const ME_SHOW = [['names', 'Names you go by'], ['usernames', 'Usernames'], ['places', 'Places you’ve lived'], ['employers', 'Work'], ['titles', 'What you do'],
  ['schools', 'Schools'], ['interests', 'What you post about'], ['other', 'Other names'], ['emails', 'Emails'], ['phones', 'Phones'], ['websites', 'Sites']];
const ME_COUNT = { names: ['name', 'names'], usernames: ['username', 'usernames'], places: ['place', 'places'], employers: ['job', 'jobs'], titles: ['line of work', 'lines of work'],
  schools: ['school', 'schools'], interests: ['interest', 'interests'], other: ['other name', 'other names'], emails: ['email', 'emails'], phones: ['phone', 'phones'],
  websites: ['site', 'sites'], birth: ['birth date or age', 'birth date or age'] };
let meReplacing = false;
screens.me = async () => {
  const me = await api('/api/me'), locked = me.fingerprint && !meReplacing;
  mount(html`${topHome()}<main class="screen" style="align-items:center;padding:16px 24px 40px"><div style="width:min(720px,100%);display:flex;flex-direction:column;gap:18px">
    <div><a href="#/" data-act="back" class="muted" style="font-size:15px">← Back</a><div class="h2" style="margin-top:10px">Training answer key</div>
      <div class="sub" style="margin-top:6px">Describe yourself once. Hunt’s training feeds it a few bits about you, lets it search like it would for anyone, then uses this to grade what it found: which accounts really are yours, and which it got wrong. It never changes how Hunt scores anyone.</div></div>
    <div id="me-box">${locked ? meLocked(me) : meForm(me)}</div></div></main>`);
  const t = $('#me-text'); if (!t) return;
  const count = () => { const n = t.value.trim().length; $('#me-count').textContent = `${n.toLocaleString('en-US')} / 8,000`; $('[data-act="me-lock"]').disabled = n < 20 || !$('#me-attest').checked; };
  t.addEventListener('input', count); $('#me-attest').addEventListener('change', count);
  t.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !$('[data-act="me-lock"]').disabled) { e.preventDefault(); actions['me-lock']($('[data-act="me-lock"]')); } });
  t.focus();
};
const meForm = me => html`<form class="panel" style="padding:22px;display:flex;flex-direction:column;gap:14px" autocomplete="off">
    ${me.error ? html`<div class="reason warn"><span class="ic">!</span><span>${me.error}. Write it again to replace it.</span></div>`
      : me.exists ? html`<div class="reason warn"><span class="ic">!</span><span>This replaces the description you locked on ${longDay(me.saved)}.</span></div>` : ''}
    <label class="field"><span class="label">Describe yourself in your own words</span>
      <textarea class="input" id="me-text" rows="9" maxlength="8000" spellcheck="false" style="resize:vertical;line-height:1.55" placeholder="${ME_EXAMPLE}"></textarea></label>
    <div class="muted" style="font-size:14px;line-height:1.5">What grades best is what only you would say: the usernames and emails you use, places you’ve lived, schools, jobs and your own businesses, the year you were born, and what you post about.</div>
    <label style="display:flex;gap:10px;align-items:center;cursor:pointer;font-size:14.5px"><input type="checkbox" id="me-attest" style="width:18px;height:18px;accent-color:var(--ac);flex:none">This describes me, the person who uses this Mac account, and no one else.</label>
    <div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap">
      <button type="button" class="btn primary" data-act="me-lock" disabled>Lock it on this Mac</button>
      <span id="me-count" class="dim" style="font-size:13px">0 / 8,000</span>
      ${me.exists ? html`<a href="#/me" data-act="me-keep" class="muted" style="font-size:14px;margin-left:auto">Keep the one I have</a>` : ''}</div>
    <div class="dim" style="font-size:12.5px;line-height:1.5"><span style="color:var(--gr)">●</span> Encrypted on this Mac, with its key in your Keychain. Hunt reads it on this Mac and never sends it anywhere, and nothing in it is searched. Once it’s locked, it isn’t shown again.</div>
  </form>`;
const meLocked = (me, read) => html`<div class="panel" style="padding:22px;display:flex;flex-direction:column;gap:16px">
    <div style="display:flex;align-items:center;gap:14px"><span class="tile-ic" style="background:var(--gr-bg);color:var(--gr)">✓</span>
      <div style="min-width:0"><b style="font-size:17px">Locked on this Mac</b><div class="muted" style="font-size:14px">Saved ${longDay(me.saved)} · fingerprint <span class="mono">${me.fingerprint}</span></div></div></div>
    ${read ? meRead(read) : html`<div class="t2" style="font-size:15px;line-height:1.5">Training grades Hunt’s answers against ${meCounts(me.counts)}.</div>`}
    <div style="display:flex;gap:8px;align-items:center"><input class="input" id="me-add" maxlength="2000" placeholder="Add to it, e.g. I also lived in Denver, Colorado from 2015 to 2018" aria-label="Add to your description" style="flex:1;min-width:0">
      <button type="button" class="btn sm" data-act="me-add">Add</button></div>
    <div class="dim" style="font-size:12.5px">What you wrote isn’t shown again, here or anywhere. Add to it above, or write it again to start over.</div>
    <div style="display:flex;gap:10px;flex-wrap:wrap"><button class="btn ghost" data-act="me-replace">Write it again</button><button class="btn ghost" data-act="me-forget" style="margin-left:auto">Forget it</button></div></div>`;
const meCounts = counts => { const parts = Object.entries(ME_COUNT).filter(([k]) => counts?.[k]).map(([k, [one, many]]) => `${counts[k]} ${counts[k] > 1 ? many : one}`);
  return parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0] || 'what the rules could read from it'; };
function meRead(c) { // what Hunt read from it, shown this once so you can check it
  const place = p => [p.city, p.region ? p.region.replace(/^US-/, '') : p.country].filter(Boolean).join(', ');
  const born = c.birth_date ? `born ${longDay(c.birth_date)}` : c.birth_year ? `born ${c.birth_year}` : c.age ? `age ${c.age}` : '';
  const rows = [...ME_SHOW.filter(([k]) => c[k]?.length).map(([k, label]) => [label, c[k].map(v => k === 'places' ? place(v) : v)]), ...(born ? [['Birth', [born]]] : [])];
  return html`<div style="display:flex;flex-direction:column;gap:10px"><span class="t2" style="font-size:15px">Here’s what Hunt read. Training grades against these, and they won’t be shown again:</span>
    ${rows.length ? rows.map(([label, vals]) => html`<div style="display:flex;gap:12px;align-items:baseline;flex-wrap:wrap"><span class="muted" style="width:150px;flex:none;font-size:14px">${label}</span>
      <div style="display:flex;flex-wrap:wrap;gap:6px;flex:1;min-width:0">${vals.map(v => html`<span class="tag" style="font-size:13px;font-weight:500;padding:3px 10px">${v}</span>`)}</div></div>`)
      : html`<div class="reason warn"><span class="ic">!</span><span>Hunt couldn’t pick out anything to grade against. Write it again with usernames, places or jobs.</span></div>`}</div>`;
}

/* Have we seen this person before? : local, read-only, nothing merged or blocked */
const ON_WORDS = { username: 'the username', email: 'the email', phone: 'the phone', url: 'the link', address: 'the address', name: 'the name', file: 'the same photo or video' };
function seenBox(r, slug) {
  if (!r) return '';
  if (!r.checked) return html`<div class="muted" style="font-size:13.5px">${r.why}</div>`;
  if (!r.matches.length) return r.skipped_screenings ? html`<div class="dim" style="font-size:13px">${r.skipped_screenings} employment screening${r.skipped_screenings > 1 ? 's' : ''} on this computer ${r.skipped_screenings > 1 ? 'weren’t' : 'wasn’t'} looked at.</div>` : '';
  return html`<div style="padding:14px 16px;border-radius:var(--r-lg);background:var(--violet-bg);display:flex;flex-direction:column;gap:8px">
    <b style="font-size:15px">You may have looked into this person before</b>
    ${r.matches.map(m => html`<div style="display:flex;gap:10px;align-items:flex-start;${m.strong ? '' : 'opacity:.75'}"><div style="flex:1;min-width:0;font-size:14.5px">
      <a href="#/case/${m.case}/search" style="color:var(--violet);font-weight:500">${m.label || m.case}</a>${r.matches.filter(x => x.label === m.label).length > 1 ? html` <span class="dim mono" style="font-size:12px">${m.case}</span>` : ''} <span class="muted">(${(KIND_LABEL[m.kind] || m.kind || 'case').toLowerCase()}, opened ${longDay(m.created)})</span>
      <div class="t2" style="font-size:13.5px">${m.strong ? 'shares ' : ''}${m.on.map(o => o.kind === 'name' ? `same name only (${o.value}): could be someone else` : o.kind === 'file' ? ON_WORDS.file : `${ON_WORDS[o.kind] || o.kind} ${o.value}`).join('; ')}</div></div>
      ${slug ? html`<button class="btn ghost sm" data-act="note-open" data-about="case" data-prefill="Seen before in ${m.label || m.case}: " data-title="Case notes">Note</button>` : ''}</div>`)}
    <span class="muted" style="font-size:12.5px">Nothing is merged or blocked: you decide.${r.skipped_screenings ? ` ${r.skipped_screenings} employment screening${r.skipped_screenings > 1 ? 's' : ''} on this computer ${r.skipped_screenings > 1 ? 'weren’t' : 'wasn’t'} looked at.` : ''}</span></div>`;
}
let seenTimer;
function wizSeen() { // the new-case form, as seeds are added (debounced)
  clearTimeout(seenTimer); seenTimer = setTimeout(async () => {
    const box = $('#wiz-seen'); if (!box) return;
    if (!wiz.seeds.length) { box.innerHTML = ''; return; }
    try { box.innerHTML = fmt(seenBox(await api("/api/seen-before", { method: "POST", body: { seeds: wiz.seeds, kind: wiz.kind } }))); } catch (e) { box.innerHTML = ''; }
  }, 450);
}

/* Claim vs evidence : each restriction the claim states, and what after the injury bears on it.
   Leads are leads: facts only, each linked to its evidence; she keeps them or sets them aside. */
const postsTab = slug => { try { return sessionStorage.getItem(`hunt-posts-tab-${slug}`) || 'claim'; } catch { return 'claim'; } };
let claimFilter = null; // the restriction card she clicked, or null for all
const STRENGTH = c => c >= 0.7 ? ['strong', 'var(--gr)'] : c >= 0.5 ? ['moderate', 'var(--am)'] : ['weak', 'var(--mu)'];
const CAT_COLOR = { lifting: '#EDBE62', walks: '#7FD4D9', sport: '#A3B5F2', activity: '#C4A8F2', travel: '#86D3A4', other_job: '#E89383', driving: '#C2C6CD', injury: '#8E939C' };
const postIdOf = cites => { const e = (cites || []).find(x => /^E-\d+$/.test(x)); return e ? +e.slice(2) : null; }; // leads and the timeline cite posts as E-<post id>
function leadParts(x, d, records) { // the post, flag, picture and link behind a lead
  const pid = postIdOf(x.cites), post = d.posts.find(p => p.id === pid);
  const hit = x.kind === 'scan' ? d.hits.find(h => h.post_id === pid && h.status !== 'not relevant' && x.shows.includes(h.what)) || d.hits.find(h => h.post_id === pid && h.status !== 'not relevant') : null;
  const file = hit?.file || post?.media?.find(m => m.kind !== 'video')?.file || post?.media?.[0]?.file;
  const rec = x.cites.find(c => c.startsWith('A-')), href = file ? null : post?.url || records[rec] || null;
  return { post, hit, file, href, blur: hit?.blur || hit?.child_visible };
}
function leadCard(slug, x, d, records) {
  const { hit, file, href, blur } = leadParts(x, d, records), [word, col] = STRENGTH(x.confidence), aside = x.status === 'not relevant';
  const st = hit?.status || x.status; // "in report" is printed; "kept" stays with the case for her file (D4)
  return html`<div class="card" style="padding:14px;display:flex;gap:14px;background:var(--panel-2);${aside ? 'opacity:.55' : ''}">
    ${file ? html`<img class="thumb ${blur ? 'blur' : ''}" src="${evidenceUrl(slug, file)}" alt="" style="width:76px;height:76px;flex:none">`
      : html`<span class="tile-ic" style="width:76px;height:76px;font-size:22px">${x.kind === 'record' ? '▤' : '“'}</span>`}
    <div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:5px">
      <div style="font-size:14px"><span class="muted">Claim:</span> ${x.claim}</div>
      <div><span class="muted" style="font-size:14px">Evidence:</span> ${x.shows}</div>
      <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;font-size:13px"><span class="t2">${longDay(x.date)}${x.days_after != null ? ` · ${x.days_after} days after the injury` : ''}</span>
        <span style="color:${col}">${word}</span></div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:2px">
        ${aside ? html`<button class="btn ghost sm" data-act="lead-set" data-id="${x.id}" data-status="">Put back</button>` : html`
        <button class="btn sm ${st === 'in report' ? 'good' : 'primary'}" data-act="lead-set" data-id="${x.id}" data-hit="${hit?.id ?? ''}" data-status="in report">${st === 'in report' ? '✓ In the report' : 'Add to report'}</button>
        <button class="btn ghost sm ${st === 'kept' ? 'good' : ''}" data-act="lead-set" data-id="${x.id}" data-hit="${hit?.id ?? ''}" data-status="kept" title="Kept with the case, not printed in the report">${st === 'kept' ? '✓ Kept for the file' : 'Keep for the file'}</button>
        <button class="btn ghost sm" data-act="lead-set" data-id="${x.id}" data-hit="${hit?.id ?? ''}" data-status="not relevant">Not relevant</button>`}
        ${file ? html`<a class="btn ghost sm" href="${evidenceUrl(slug, file)}" target="_blank" rel="noopener">Open evidence</a>` : href && /^https?:\/\//.test(href) ? html`<a class="btn ghost sm" href="${href}" target="_blank" rel="noopener noreferrer">Open evidence ↗</a>` : ''}</div>
    </div></div>`;
}
function claimView(slug, c, d, ld, tl, records) {
  if (!ld.injury_date) return html`<div class="empty">${ld.note || 'Add the date of injury to set the evidence against the claim.'} <button data-act="details-edit-go" data-slug="${slug}" style="color:var(--ac)">Add it on the Report step →</button></div>`;
  const live = ld.leads.filter(x => x.status !== 'not relevant'), aside = ld.leads.filter(x => x.status === 'not relevant');
  const shown = claimFilter ? live.filter(x => x.restriction === claimFilter) : live;
  return html`<div class="claim-grid">
    <div class="claim-rs">${ld.restrictions.map(r => { const n = live.filter(x => x.restriction === r.key).length, on = claimFilter === r.key;
      return html`<button class="panel" data-act="claim-filter" data-key="${r.key}" style="padding:14px 16px;text-align:left;display:flex;flex-direction:column;gap:4px;${on ? 'box-shadow:inset 0 0 0 1.5px var(--ac)' : ''}">
        <span class="muted" style="font-size:12.5px">${r.stated ? 'The claim states' : 'The case asks about'}</span><b style="font-weight:500">${r.stated ? r.claim : r.claim.replace(/^The case asks about /, '')}</b>
        <span style="font-size:13.5px;color:${n ? 'var(--am)' : 'var(--mu)'}">${n ? `${n} lead${n === 1 ? '' : 's'}` : 'Nothing found that contradicts this'}</span></button>`; })}
      ${claimFilter ? html`<button class="muted" data-act="claim-filter" data-key="" style="font-size:13.5px;text-align:left">Show every restriction</button>` : ''}</div>
    <div style="display:flex;flex-direction:column;gap:10px;min-width:0">
      <div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap"><b style="font-size:17px">Evidence after the injury${claimFilter ? html` <span class="muted" style="font-weight:400">against “${ld.restrictions.find(r => r.key === claimFilter)?.claim.replace(/^The case asks about /, '') || claimFilter}”</span>` : ''}</b>
        <span class="muted" style="font-size:13px">Leads to check, most confident first. Only what you add to the report goes in it.</span></div>
      ${shown.length ? shown.map(x => leadCard(slug, x, d, records)) : html`<div class="empty">Nothing after ${longDay(ld.injury_date)} ${claimFilter ? 'bears on this' : 'bears on the claim'} yet.</div>`}
      ${aside.length ? html`<details><summary class="muted" style="cursor:pointer;padding:4px 0">Set aside (${aside.length})</summary><div style="display:flex;flex-direction:column;gap:8px;margin-top:8px">${aside.map(x => leadCard(slug, x, d, records))}</div></details>` : ''}
    </div></div>
    ${timelineStrip(slug, tl, d, records)}`;
}
// The subject over time: posts as dots (coloured by what the scan saw), records as squares, stated events as flags
function timelineStrip(slug, tl, d, records) {
  const ev = tl.events.filter(e => e.date && !isNaN(asDate(e.date)));
  if (ev.length < 2) return '';
  const t = e => asDate(e.date).getTime(), inj = ev.find(e => e.kind === 'injury'), t1 = Math.max(...ev.map(t)), W = 1000, H = 64;
  // around the injury: as much before it as after (two months at least), so an old record doesn't squash the months that matter
  const t0 = Math.max(Math.min(...ev.map(t)), inj ? t(inj) - Math.max(t1 - t(inj), 60 * 864e5) : -Infinity), earlier = ev.filter(e => t(e) < t0).length;
  const x = e => 20 + (t1 > t0 ? (Math.max(t(e), t0) - t0) / (t1 - t0) : .5) * (W - 40), link = e => { const pid = postIdOf(e.cites), post = d.posts.find(p => p.id === pid), f = post?.media?.[0]?.file;
    return f ? evidenceUrl(slug, f) : post?.url || records[(e.cites || []).find(c => c.startsWith('A-'))] || null; };
  const mark = e => { const X = x(e), col = CAT_COLOR[e.categories?.[0]] || '#5E636B', label = `${longDay(e.date)} · ${e.what}${e.categories?.length ? ` (${e.categories.join(', ')})` : ''}`;
    const shape = e.kind === 'record' ? `<rect x="${X - 6}" y="${H / 2 - 6}" width="12" height="12" rx="2" fill="#C4A8F2"/>` : e.kind === 'stated' ? `<path d="M${X} ${H / 2 + 10} V${H / 2 - 14} l12 5 l-12 5" stroke="#EDBE62" stroke-width="2" fill="#EDBE6255"/>`
      : `<circle cx="${X}" cy="${H / 2}" r="${e.categories?.length ? 7 : 5}" fill="${col}"/>`;
    const href = link(e);
    return href && /^(\/evidence\/|https?:)/.test(href) ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer"><title>${esc(label)}</title>${shape}</a>` : `<g><title>${esc(label)}</title>${shape}</g>`; };
  return html`<div class="panel" style="padding:14px 18px;display:flex;flex-direction:column;gap:6px">
    <div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap" class="muted"><span style="font-size:14px">Timeline</span>
      <span style="font-size:12.5px">● post (colour: what the scan saw) · ■ public record · ⚑ stated in a post · shaded: after the injury</span></div>
    <svg viewBox="0 0 ${W} ${H + 18}" style="width:100%;height:auto;display:block" role="img" aria-label="Posts, records and stated events over time, with the injury date marked">
      ${raw(inj ? `<rect x="${x(inj)}" y="0" width="${W - 20 - x(inj)}" height="${H}" fill="#EDBE6212"/><line x1="${x(inj)}" x2="${x(inj)}" y1="0" y2="${H}" stroke="#E89383" stroke-width="2" stroke-dasharray="4 4"/><text x="${x(inj) + (x(inj) > W - 160 ? -4 : 4)}" y="12" fill="#E89383" font-size="11" text-anchor="${x(inj) > W - 160 ? 'end' : 'start'}">injury ${esc(longDay(inj.date))}</text>` : '')}
      ${raw(`<line x1="20" x2="${W - 20}" y1="${H / 2}" y2="${H / 2}" stroke="#2D3139"/>`)}
      ${raw(ev.filter(e => e.kind !== 'injury').map(mark).join(''))}
      ${raw(`<text x="20" y="${H + 14}" fill="#8E939C" font-size="11">${esc(earlier ? `${longDay(new Date(t0))} (${earlier} earlier, at the left edge)` : longDay(ev[0].date))}</text><text x="${W - 20}" y="${H + 14}" fill="#8E939C" font-size="11" text-anchor="end">${esc(longDay(ev.at(-1).date))}</text>`)}
    </svg></div>`;
}

/* Find a person, 3b: posts */
let pickedHit = null; // the item open on the right: kept across redraws, so a decision doesn't lose her place
screens.posts = async slug => {
  const base = `/api/cases/${encodeURIComponent(slug)}`;
  const [c, d, ch, w, al, ld, tl] = await Promise.all([loadCase(slug), api(`${base}/posts`).catch(() => ({ hits: [], posts: [], weekly: [], counts: {} })),
    api(`${base}/changes`).catch(() => ({ checks: [], changes: [] })), api(`${base}/watch`).catch(() => ({})), api(`${base}/alerts`).catch(() => ({ alerts: [] })),
    api(`${base}/leads`).catch(() => ({ restrictions: [], leads: [] })), api(`${base}/timeline`).catch(() => ({ events: [] }))]);
  const claimable = ld.restrictions.length > 0 && (d.hits.length > 0 || ld.leads.length > 0), tab = claimable ? postsTab(slug) : 'flagged';
  const records = ld.leads.some(x => x.kind === 'record') || tl.events.some(e => e.kind === 'record')
    ? await api(`${base}/case.json`).then(j => Object.fromEntries(j.candidates.flatMap(x => x.finding_ids.map(id => [`A-${id}`, x.url])))).catch(() => ({})) : {};
  window.__posts = d.posts; // hitDetail reads it while the screen is built
  const hits = d.hits.filter(h => h.status !== 'not relevant'), sel = hits.find(h => h.id === pickedHit) || hits[0], look = [...(c.details.look_for || [])].map(k => lookLabel(k).toLowerCase());
  mount(html`${topCase(c, 'posts')}<main class="screen" style="padding:8px 24px 24px;gap:16px">
    <div style="display:flex;align-items:flex-end;gap:24px;flex-wrap:wrap">
      <div style="flex:1;min-width:300px"><div class="h2">What’s relevant in their posts</div><div class="sub" style="margin-top:6px">${look.length ? 'Looking for: ' + look.join(', ') : ''}</div></div>
      <div style="display:flex;gap:28px;align-items:baseline">
        <span><b style="font-size:26px">${d.counts.read_automatically ?? 0}</b> <span class="muted">read automatically</span></span>
        <span><b style="font-size:26px">${d.counts.added_by_you ?? 0}</b> <span class="muted">added by you</span></span>
        <button class="btn ghost sm" data-act="add-posts">Add saved posts</button><button class="btn ghost sm" data-act="inbox-open" data-slug="${slug}">From Downloads</button></div>
    </div>
    <div id="add-posts" class="hidden"><div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:12px">${dropZone(slug)}
      <div class="muted" style="font-size:14px">Instagram, Facebook, TikTok and Strava only show posts to logged-in users, and Hunt never logs in. Save the posts you need there (screenshots, photos, videos) and add them here; Hunt checks them straight away.</div></div></div>
    <div id="inbox" class="hidden"></div>
    ${claimable ? html`<nav style="display:flex;gap:6px">${[['claim', 'Claim vs evidence'], ['flagged', `All flagged posts (${hits.length})`]].map(([k, label]) =>
      html`<button class="step ${k === tab ? 'now' : ''}" data-act="posts-tab" data-tab="${k}" data-slug="${slug}" style="padding:7px 14px">${label}</button>`)}</nav>` : ''}
    ${tab === 'claim' ? claimView(slug, c, d, ld, tl, records) : html`${weeklyChart(d.weekly || [], c.details.injury_date)}
    <div class="split" style="--side:460px;flex:1 0 auto;min-height:460px">
      <div style="display:flex;flex-direction:column;gap:8px;overflow:auto">${hits.length ? hits.map(h => html`<button class="row" data-act="pick-hit" data-id="${h.id}" style="text-align:left;${sel && h.id === sel.id ? 'box-shadow:inset 0 0 0 1.5px var(--ac)' : ''}">
          <span class="dot" style="background:${siteColor(h.source)}"></span>
          <div style="flex:1;min-width:0"><div style="font-weight:500">${h.what}</div><div class="muted" style="font-size:13.5px">${[h.source, h.posted_at ? 'posted ' + day(h.posted_at) : ''].filter(Boolean).join(' · ')}${restricted(h) ? html` <span class="tag warn">${h.audience} only</span>` : ''}</div></div>
          <div style="text-align:right;font-size:13.5px"><div style="color:${h.timing === 'after' ? 'var(--am)' : 'var(--mu)'}">${h.days_after != null && h.days_after >= 0 ? `+${h.days_after} days` : ''}</div><div class="muted">${h.verdict}${h.status === 'in report' ? ' · in report' : h.status === 'kept' ? ' · kept' : ''}</div></div></button>`)
        : html`<div class="empty">Nothing flagged yet. <a href="#/case/${slug}/scan" style="color:var(--ac)">See the scan →</a></div>`}</div>
      <div id="hit-detail">${sel ? hitDetail(slug, c, sel) : ''}</div>
    </div>`}
    ${c.steps.identity === 'done' ? html`<div class="two-up" style="gap:16px;align-items:start">${recheckCard(slug, ch)}${watchCard(slug, w, al)}</div>` : ''}
    <a class="panel row" href="#/case/${slug}/worklist" style="flex:none;padding:18px;gap:16px"><span class="tile-ic">▤</span>
      <div style="flex:1"><b>Worklist: Instagram, Facebook, TikTok and the rest</b><div class="muted" style="font-size:14px">Open each confirmed account in the Hunt Browser; Hunt records and scans what you scroll past.</div></div><span style="color:var(--ac)">Open →</span></a></main>`);
  window.__hits = hits; window.__case = c;
  refreshNoteCounts(slug);
  if (['recheck', 'watch'].includes(c.active_job?.kind)) watchRecheck(slug, c.active_job.id, c.active_job.kind === 'watch' ? 'Checking again (watching)' : '');
};
// What other people wrote under the post, as the page showed it when it was captured (replies indented)
const commentsBlock = cs => !cs?.length ? '' : html`<details ${cs.length <= 5 ? 'open' : ''}><summary class="muted" style="cursor:pointer;font-size:13.5px">Comments shown with the post (${cs.length})</summary>
  <div style="display:flex;flex-direction:column;gap:8px;padding-top:8px">${cs.map(x => html`<div style="font-size:13.5px;${x.reply_to ? 'margin-left:18px;padding-left:10px;border-left:2px solid var(--raise)' : ''}">
    <b style="font-weight:500">${x.author || x.handle || 'Someone'}</b>${x.handle && x.author ? html` <span class="dim">${x.handle}</span>` : ''}
    <span class="dim">${[x.posted_at ? day(x.posted_at) : x.posted_at_text, x.likes ? `${x.likes} like${x.likes === 1 ? '' : 's'}` : ''].filter(Boolean).map(t => ` · ${t}`).join('')}</span>
    <div class="t2" style="overflow-wrap:anywhere">${x.text}</div></div>`)}
    <span class="dim" style="font-size:12.5px">Only the comments the page showed; others may be hidden or folded.</span></div></details>`;
const restricted = h => h.audience && h.audience !== 'Public'; // K3: held for counsel
function hitDetail(slug, c, h) {
  const src = evidenceUrl(slug, h.file), blur = h.blur || h.child_visible;
  return html`<div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:12px">
    <div style="font-weight:600;font-size:20px">${h.what}</div>
    <div class="muted" style="font-size:14px">${[lookLabel(h.category), h.source, h.posted_at ? 'Posted ' + day(h.posted_at) : '', h.days_after != null && h.days_after >= 0 ? `${h.days_after} days after the injury` : ''].filter(Boolean).join(' · ')}</div>
    ${src ? html`<img class="thumb ${blur ? 'blur' : ''}" src="${src}" alt="" style="width:100%;max-height:300px">` : ''}
    ${h.caption ? html`<div class="t2" style="font-size:14.5px">“${h.caption}”</div>` : ''}
    ${(x => x ? html`<div class="muted" style="font-size:13.5px">${[x.place && `at ${x.place}`, x.activity, x.life_event].filter(Boolean).join(' · ')}${x.posted_at_precision && x.posted_at_precision !== 'second' ? html`${x.place || x.activity || x.life_event ? ' · ' : ''}date to the ${x.posted_at_precision}${x.posted_at_text ? `, as Facebook showed it: “${x.posted_at_text}”` : ''}` : ''}</div>` : '')((window.__posts || []).find(p => p.id === h.post_id)?.extra)}
    ${commentsBlock((window.__posts || []).find(p => p.id === h.post_id)?.visible_comments)}
    ${(window.__posts || []).find(p => p.id === h.post_id)?.extra?.not_subject ? html`<div class="reason warn"><span class="ic">!</span>From a page that isn’t the subject’s. It goes in the report only with your note saying how it concerns the subject.</div>` : ''}
    ${restricted(h) ? html`<div class="reason ${h.counsel ? '' : 'warn'}" style="flex-direction:column;align-items:stretch;gap:8px">
      <div><span class="ic">${h.counsel ? '✓' : '!'}</span> Shown to <b>${h.audience}</b>, not the public. ${h.counsel ? 'Counsel approved its use: it can go in the report, which says so.' : 'It stays out of the report until counsel approves its use.'}</div>
      ${h.counsel ? '' : html`<div class="life" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center"><input class="input" id="counsel-by" placeholder="Counsel’s name" aria-label="Counsel’s name" style="flex:1;min-width:160px;font-size:14px">
        <input class="input" id="counsel-note" placeholder="Note (optional)" aria-label="Note" style="flex:2;min-width:160px;font-size:14px">
        <button class="btn sm" data-act="counsel-ok" data-slug="${slug}" data-id="${h.id}">Record approval</button></div>`}</div>` : ''}
    ${c.details.limits ? html`<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
      <div class="card" style="padding:12px;background:var(--panel-3)"><div class="label">The claim says</div><div>${c.details.limits}</div></div>
      <div class="card" style="padding:12px;background:var(--am-bg)"><div class="label" style="color:var(--am)">The post shows</div><div>${h.who === 'him' ? '' : 'A person: '}${h.what}</div></div></div>` : ''}
    <div class="muted" style="font-size:13px">Machine verdict: ${h.verdict}. Hunt doesn’t measure weights or recognise faces; you decide whether this is the subject.</div>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <button class="btn sm ${h.status === 'kept' ? 'good' : ''}" data-act="hit" data-slug="${slug}" data-id="${h.id}" data-status="kept" title="Kept with the case, not printed in the report">${h.status === 'kept' ? '✓ Kept for the file' : 'Keep for the file'}</button>
      <button class="btn primary sm" data-act="hit" data-slug="${slug}" data-id="${h.id}" data-status="in report">${h.status === 'in report' ? '✓ In the report' : 'Add to report'}</button>
      <button class="btn ghost sm" data-act="hit" data-slug="${slug}" data-id="${h.id}" data-status="not relevant">Not relevant</button>
      ${h.url ? html`<a class="btn ghost sm" href="${/^https?:\/\//.test(h.url) ? h.url : '#'}" target="_blank" rel="noopener noreferrer" title="Opens the live post in your own browser, not through Hunt’s proxy">Open the post</a>` : ''}
      <button class="btn ghost sm" data-act="note-open" data-about="hit" data-ref="${h.id}" data-title="Notes on this item">Note</button>
      <span class="btn ghost sm soon" aria-disabled="true" title="Coming soon">Locate this photo →</span></div>
    ${h.media_id && src && ['kept', 'in report'].includes(h.status) ? html`<div class="life" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
      <button class="btn ghost sm" data-act="mark-ask" data-media="${h.media_id}">Mark people in this photo</button>
      <span class="dim" style="font-size:12.5px">Your own words; the same words in several photos are one person. No face search.</span></div>` : ''}
  </div>`;
}
function weeklyChart(weeks, injury) {
  if (!weeks.length) return '';
  const W = 1000, H = 90, max = Math.max(1, ...weeks.map(w => w.posts)), bw = W / Math.max(weeks.length, 12); // a lone week stays one week wide
  const injWeek = injury ? isoWeek(asDate(injury)) : null, ii = weeks.findIndex(w => w.week === injWeek);
  return html`<div class="panel" style="padding:14px 18px"><div style="display:flex;justify-content:space-between" class="muted"><span style="font-size:14px">Posts per week</span><span style="font-size:13px"><span style="color:var(--am)">■</span> flagged ${injury ? '· line = injury' : ''}</span></div>
    <svg viewBox="0 0 ${W} ${H + 4}" preserveAspectRatio="none" style="width:100%;height:96px;display:block;margin-top:8px" role="img" aria-label="Posts per week, flagged posts highlighted">
      ${raw(weeks.map((w, i) => { const h = w.posts / max * H, f = w.flagged / max * H; return `<rect x="${i * bw + 2}" y="${H - h}" width="${bw - 4}" height="${h}" rx="2" fill="#2D3139"/><rect x="${i * bw + 2}" y="${H - f}" width="${bw - 4}" height="${f}" rx="2" fill="#EDBE62"/>`; }).join(''))}
      ${ii >= 0 ? raw(`<line x1="${ii * bw}" x2="${ii * bw}" y1="0" y2="${H}" stroke="#E89383" stroke-width="2" stroke-dasharray="4 4"/>`) : ''}
    </svg></div>`;
}
function isoWeek(d) { const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())); const n = t.getUTCDay() || 7; t.setUTCDate(t.getUTCDate() + 4 - n); const y = new Date(Date.UTC(t.getUTCFullYear(), 0, 1)); return `${t.getUTCFullYear()}-W${String(Math.ceil(((t - y) / 864e5 + 1) / 7)).padStart(2, '0')}`; }

/* Find a person, 4: report  */
const TODO = { summary: 'search', method: 'search', identity: 'identity', found: 'posts' }; // the step that writes each section
const TODO_LABEL = { search: 'Run the search', identity: 'Decide whether it’s them', posts: 'Review the flagged posts left' };
const MISSING = { client: 'Add the client', reference: 'Add the claim or reference number', assignment_date: 'Add the assignment date',
  investigator: 'Add your name in report settings', licence: 'Add your licence number in report settings',
  abroad_basis: 'Write down the lawful basis (the subject lives abroad)', no_notice: 'Write down why the subject wasn’t told',
  mhmda_basis: 'Write down the fraud basis (Washington subject)' };
const HEADER_ROWS = [['client', 'Client'], ['adjuster', 'Adjuster'], ['reference', 'Claim or reference no.'], ['file_number', 'Our file no.'], ['subject', 'Subject'],
  ['subject_dob', 'Date of birth'], ['injury_date', 'Date of injury or loss'], ['assignment_date', 'Assigned'], ['report_date', 'Report date']];
const DETAIL_FIELDS = [['client', 'Client', 'Carrier, TPA or law firm'], ['adjuster', 'Adjuster', ''], ['reference', 'Claim or reference no.', ''], ['file_number', 'Our file no.', 'Your own file number'],
  ['assignment_date', 'Assigned', 'date'], ['subject_dob', 'Subject’s date of birth', 'date'], ['injury_date', 'Date of injury or loss', 'date']];
const longDay = iso => { if (!iso) return ''; const d = asDate(iso); return isNaN(d) ? iso : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }); };
// A time as the report prints it: in the investigator's time zone, with the zone named. A bare date stays a date.
const stamp = (iso, tz) => !iso ? '' : /^\d{4}-\d{2}-\d{2}$/.test(iso) ? longDay(iso)
  : new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: tz || undefined, timeZoneName: 'short' });
// "Ex. 3", "Acct. 2", "Rec. 1", "Log 7": as the exports print them (report._cite_label), and where each one points.
function citeLabel(id, r) {
  const ex = r.exhibits.find(e => e.id === id); if (ex) return [`Ex. ${ex.no}`, `c-${id}`];
  const p = r.presence.find(x => x.id === id); if (p) return [`Acct. ${p.row}`, `p-${id}`];
  const rec = (r.records || []).find(x => x.id === id); if (rec) return [`Rec. ${rec.row}`, `r-${id}`];
  const i = r.log.findIndex(x => x.id === id); if (i >= 0) return [`Log ${i + 1}`, `l-${id}`];
  if (id.startsWith('N-')) return [`Note ${id.slice(2)}`, '']; // her note, printed with the item; in the bundle's notes.csv
  return [id, ''];
}
screens.report = async slug => {
  const screening = sessionStorage.getItem('hunt-screening') === '1';
  const [c, r] = await Promise.all([loadCase(slug), api(`/api/cases/${encodeURIComponent(slug)}/report?screening=${screening ? 1 : 0}`)]);
  const h = r.header, tz = h.timezone, bg = c.details.kind === 'background';
  const cite = id => { const [label, target] = citeLabel(id, r); return html`<button class="mono" data-act="cite" data-target="${target}" title="${id}" style="padding:1px 6px;border-radius:5px;background:var(--ac-bg);color:var(--ac);font-size:12.5px;white-space:nowrap">${label}</button>`; };
  const exChip = no => no ? cite(r.exhibits.find(e => e.no === no)?.id) : '';
  const para = list => html`<p style="margin:0;line-height:1.7;font-size:16px">${list.map(x => html`${x.text} ${x.cites.map(cite)} `)}</p>`;
  const link = url => /^https?:\/\//.test(url || '') ? html`<a href="${url}" target="_blank" rel="noopener noreferrer" title="Opens in your own browser">${url.replace(/^https?:\/\/(www\.)?/, '')}</a>` : url || '';
  const body = s => {
    const xs = r.sentences.filter(x => x.section === s.id), parts = [];
    if (s.id === 'people' && xs.length) { parts.push(para(xs.slice(0, 1))); xs.slice(1).forEach(x => parts.push(para([x]))); } // one person each
    else if (s.id === 'found') { const by = new Map(); xs.forEach(x => by.set(x.platform || '', [...(by.get(x.platform || '') || []), x]));
      by.forEach((list, platform) => parts.push(html`${platform ? html`<h4 style="margin:6px 0 4px;font-size:15px;color:var(--t2)">${platform}</h4>` : ''}${list.map(x => para([x]))}`)); } // one exhibit each
    else if (xs.length) parts.push(para(xs));
    if (s.id === 'presence' && r.presence.length) parts.push(html`<div style="overflow:auto"><table class="tbl"><tr><th>#</th><th>Platform</th><th>Username</th><th>URL</th><th>Public / private</th><th>Last activity</th><th>Relevant</th><th>Status</th><th>Exhibit</th></tr>
      ${r.presence.map(p => html`<tr id="p-${p.id}"><td>${p.row}</td><td>${p.platform}</td><td>${p.username || ''}</td><td>${link(p.url)}</td><td>${p.visibility}</td><td style="white-space:nowrap">${longDay(p.last_activity)}</td><td>${p.relevant}</td><td>${p.status}</td><td>${exChip(p.exhibit)}</td></tr>`)}</table></div>`);
    if (s.id === 'records' && r.records?.length) parts.push(html`<div style="overflow:auto"><table class="tbl"><tr><th>#</th><th>Record</th><th>What it says</th><th>URL</th><th>Status</th><th>Exhibit</th></tr>
      ${r.records.map(x => html`<tr id="r-${x.id}"><td>${x.row}</td><td>${x.site}</td><td>${x.summary}</td><td>${link(x.url)}</td><td>${x.status}</td><td>${exChip(x.exhibit)}</td></tr>`)}</table></div>`);
    if (s.id === 'couldnt_see' && r.couldnt_see?.length) parts.push(html`<ul class="t2" style="margin:0;padding-left:20px;line-height:1.6">${r.couldnt_see.map((x, i) => html`<li>${x} ${(r.couldnt_see_cites?.[i] || []).map(cite)}</li>`)}</ul>`);
    return parts.length ? parts : html`<p class="muted" style="margin:0">Nothing yet.</p>`;
  };
  const q = `?screening=${screening ? 1 : 0}`, base = `/api/cases/${encodeURIComponent(slug)}/report`;
  const todos = [...new Set(r.sections.filter(s => !s.done).map(s => TODO[s.id]).filter(Boolean))], missing = r.checks.missing || [];
  const ready = r.checks.every_sentence_cited && !r.checks.tampered?.length && r.sections.every(x => x.done) && !missing.length;
  mount(html`${topCase(c, 'report')}<main class="screen" style="padding:8px 24px 24px">
    <div class="report-grid">
      <nav class="panel" style="padding:12px;display:flex;flex-direction:column;gap:2px;position:sticky;top:0">${r.sections.map(s => html`<a href="#sec-${s.id}" data-act="jump" data-id="sec-${s.id}" style="display:flex;gap:10px;padding:9px 10px;border-radius:10px"><span style="color:${s.done ? 'var(--gr)' : 'var(--dim)'}">${s.done ? '✓' : '•'}</span>${s.title}</a>`)}
        ${r.exhibits.length ? html`<a href="#exhibits" data-act="jump" data-id="exhibits" style="display:flex;gap:10px;padding:9px 10px;border-radius:10px"><span class="dim">A</span>Exhibits</a>` : ''}<a href="#case-log" data-act="jump" data-id="case-log" style="display:flex;gap:10px;padding:9px 10px;border-radius:10px"><span class="dim">B</span>Case log</a></nav>
      <article class="panel" style="padding:28px 32px;display:flex;flex-direction:column;gap:22px">
        <div id="report-head" style="display:flex;flex-direction:column;gap:14px;padding-bottom:20px;border-bottom:1px solid var(--line)">${reportHeader(h)}</div>
        ${r.sections.map(s => html`<section id="sec-${s.id}" style="display:flex;flex-direction:column;gap:10px"><h3 style="margin:0;font-size:19px">${s.title}</h3>${body(s)}</section>`)}
        <section style="display:flex;flex-direction:column;gap:10px;padding:18px;border-radius:var(--r-lg);background:var(--panel-2)"><h3 style="margin:0;font-size:19px">Certification</h3>
          <p style="margin:0;line-height:1.7">${r.certification.text}</p>
          <div style="display:flex;gap:28px;flex-wrap:wrap;align-items:flex-end;margin-top:14px">
            <div style="min-width:220px;border-top:1px solid var(--mu);padding-top:6px"><div>${r.certification.investigator || html`<span class="dim">Investigator’s name</span>`}</div><div class="muted" style="font-size:13.5px">${[r.certification.licence && `Licence ${r.certification.licence}`, r.certification.firm].filter(Boolean).join(' · ')}</div></div>
            <div class="muted" style="font-size:14px">Date: ${longDay(r.certification.date)}</div></div></section>
        <div class="muted" style="font-size:13.5px">Every sentence links to saved evidence. Hunt won’t add a sentence without a source.</div>
        ${r.exhibits.length ? html`<section id="exhibits" style="display:flex;flex-direction:column;gap:6px"><h3 style="margin:0 0 4px;font-size:19px">Appendix A: Exhibits</h3>
          <div class="muted" style="font-size:13.5px;margin-bottom:4px">Each name is the file’s name in the evidence bundle.</div>
          ${r.exhibits.map(e => html`<div class="row" id="c-${e.id}" style="align-items:flex-start">
            <span class="mono" style="color:var(--ac);font-size:13px;width:52px;flex:none;padding-top:2px">Ex. ${e.no}</span>
            <div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:2px"><span>${e.description}</span>
              <span class="mono muted" style="font-size:12.5px;overflow-wrap:anywhere">${e.name}</span>
              <span class="muted" style="font-size:13px">${[e.platform, e.kind, e.posted_at && 'posted ' + stamp(e.posted_at, tz), e.captured && 'captured ' + stamp(e.captured, tz)].filter(Boolean).join(' · ')}</span></div>
            ${e.file ? html`<a class="btn ghost sm" href="${evidenceUrl(slug, e.file)}" target="_blank" rel="noopener">View</a>` : ''}</div>`)}</section>` : ''}
        <section id="case-log" style="display:flex;flex-direction:column;gap:6px"><h3 style="margin:0 0 4px;font-size:19px">Appendix B: Search and case log</h3>
          <div class="muted" style="font-size:13.5px;margin-bottom:4px">The number on the right is the entry’s id in the evidence bundle’s <span class="mono">audit-log.csv</span>.</div>
          <div style="overflow:auto"><table class="tbl">${r.log.map((x, i) => html`<tr id="l-${x.id}"><td class="mono" style="color:var(--ac);white-space:nowrap">Log ${i + 1}</td><td class="muted" style="white-space:nowrap">${x.when}</td><td>${x.what}</td><td class="mono dim">${x.audit_log_id ?? ''}</td></tr>`)}</table></div></section>
      </article>
      <aside style="display:flex;flex-direction:column;gap:14px;position:sticky;top:0">
        <div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:10px"><div style="font-weight:600">${ready ? 'Ready' : 'Almost ready'}</div>
          <div class="reason ${r.checks.every_sentence_cited ? '' : 'warn'}"><span class="ic">${r.checks.every_sentence_cited ? '✓' : '!'}</span>Every sentence has a source</div>
          <div class="reason ${r.checks.tampered?.length ? 'bad' : ''}"><span class="ic">${r.checks.tampered?.length ? '!' : '✓'}</span>${r.checks.tampered?.length ? `${r.checks.tampered.length} files changed since saved` : `All ${r.checks.files_checked} files unchanged`}</div>
          ${todos.map(step => html`<a class="reason warn" href="#/case/${slug}/${step}"><span class="ic">•</span>${TODO_LABEL[step]}</a>`)}
          ${missing.map(k => ['investigator', 'licence'].includes(k) ? html`<a class="reason warn" href="#/settings"><span class="ic">•</span>${MISSING[k] || k}</a>`
            : html`<button class="reason warn" data-act="details-edit" style="text-align:left"><span class="ic">•</span>${MISSING[k] || `Add ${k.replace('_', ' ')}`}</button>`)}</div>
        <label class="panel" style="padding:16px 18px;display:flex;gap:12px;align-items:center;cursor:pointer"><input type="checkbox" data-act="screening" ${screening || bg ? 'checked' : ''} ${bg ? 'disabled' : ''} style="width:18px;height:18px;accent-color:var(--ac)">
          <span><b>Job screening mode</b><br><span class="muted" style="font-size:13.5px">${bg ? 'Always on for a background check: only the accounts you confirmed, and no protected details or family' : 'Hides protected details (age, health, religion, family…)'}</span></span></label>
        <div class="panel" style="padding:18px;display:flex;flex-direction:column;gap:8px">
          ${r.checks.missing.includes('mhmda_basis') ? html`<div class="reason warn"><span class="ic">!</span>The subject lives in Washington: write down the fraud basis before exporting. <button data-act="details-edit" style="color:var(--ac)">Edit the case details →</button></div>`
            : bg && !r.presence.length ? html`<div class="reason warn"><span class="ic">!</span>A background report covers only accounts you confirmed. <a href="#/case/${slug}/identity" style="color:var(--ac)">Confirm one on Is it them? →</a></div>` : html`
          <a class="btn primary" href="${base}.pdf${q}">Export PDF</a><a class="btn" href="${base}.html${q}&view=1" target="_blank" rel="noopener" title="Opens in a new tab; print it from there">Web page</a><a class="btn ghost" href="${base}.json${q}">Data file</a>
          <a class="btn ghost" href="/api/cases/${encodeURIComponent(slug)}/evidence.zip" download>Evidence bundle (.zip)</a>
          <div class="muted" style="font-size:13px">Every evidence file under a readable name, with a SHA-256 manifest anyone can check with <span class="mono">shasum -c</span>.</div>`}</div>
        <div class="panel" style="padding:14px 18px;display:flex;flex-direction:column;gap:4px;font-size:14.5px">
          <button data-act="details-edit" style="text-align:left;color:var(--ac)">Edit the case details →</button>
          <a href="#/settings" style="color:var(--ac)">Your firm, licence and logo →</a></div>
      </aside>
    </div></main>`);
  window.__case = c; window.__header = h;
};
function reportHeader(h) {
  return html`<div style="display:flex;gap:18px;align-items:flex-start;justify-content:space-between">
      <div><div class="h3">${h.title}</div>
        <div class="t2" style="font-size:14.5px;margin-top:6px">${[h.firm, h.investigator, h.licence && `Licence ${h.licence}`].filter(Boolean).join(' · ') || html`<a href="#/settings" style="color:var(--am)">Add your firm, name and licence →</a>`}</div>
        ${h.contact ? html`<div class="muted" style="font-size:13.5px">${h.contact}</div>` : ''}</div>
      ${h.logo ? html`<img src="/api/settings/logo" alt="" style="max-height:56px;max-width:180px;object-fit:contain;flex:none">` : ''}</div>
    <dl class="kv">${HEADER_ROWS.filter(([k]) => h[k]).map(([k, l]) => html`<dt>${l}</dt><dd>${/date|dob/.test(k) ? longDay(h[k]) : h[k]}</dd>`)}</dl>
    <div style="display:flex;justify-content:space-between;gap:12px;align-items:baseline"><span class="dim" style="font-size:13px">${h.confidentiality}</span>
      <button class="btn ghost sm" data-act="details-edit">Edit details</button></div>`;
}
// The case's header fields, edited in place of the header block (POST /details; "" clears one)
function detailsForm(c) {
  const d = c.details;
  return html`<form id="details-form" style="display:flex;flex-direction:column;gap:12px"><div class="h3" style="font-size:19px">Case details for the report</div>
    <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px">${DETAIL_FIELDS.map(([k, label, hint]) => html`<label class="field"><span class="label">${label}</span>
      <input class="input" name="${k}" ${hint === 'date' ? raw('type="date"') : ''} value="${d[k] || ''}" placeholder="${hint === 'date' ? '' : hint}"></label>`)}</div>
    <label class="field" style="max-width:420px"><span class="label">Where the subject lives <span class="dim">· decides whether face comparison may run, and Washington’s health-data rules</span></span>
      <select class="input" name="subject_residence"><option value="unknown">Not known</option>
        ${US_STATES.map(([k, n]) => html`<option value="US-${k}" ${d.subject_residence === `US-${k}` ? 'selected' : ''}>${n}, United States</option>`)}
        ${countryList().map(([k, n]) => html`<option value="${k}" ${d.subject_residence === k ? 'selected' : ''}>${n}</option>`)}</select></label>
    ${d.subject_residence === 'US-WA' ? html`<label class="field"><span class="label">Fraud basis <span class="dim">· the subject lives in Washington: the My Health My Data Act allows this work to prevent or investigate fraud (RCW 19.373.100(3)); say how</span></span>
      <textarea class="input" name="mhmda_basis" rows="2" style="resize:vertical">${d.mhmda_basis || ''}</textarea></label>` : ''}
    ${c.abroad ? html`<label class="field"><span class="label">Lawful basis <span class="dim">· the subject lives in the UK, Canada or the EEA: e.g. legitimate interests in investigating a claim (GDPR Art. 6(1)(f))</span></span>
      <textarea class="input" name="abroad_basis" rows="2" style="resize:vertical">${d.abroad_basis || ''}</textarea></label>
      <label class="field"><span class="label">Why the subject wasn’t told <span class="dim">· e.g. telling them would seriously impair the investigation (Art. 14(5)(b))</span></span>
      <textarea class="input" name="no_notice" rows="2" style="resize:vertical">${d.no_notice || ''}</textarea></label>` : ''}
    <label class="field"><span class="label">Recommendations <span class="dim">· your own words, printed under “Conclusion and recommendations”</span></span>
      <textarea class="input" name="recommendations" rows="3" style="resize:vertical">${d.recommendations || ''}</textarea></label>
    <div style="display:flex;gap:8px"><button class="btn primary sm" data-act="details-save">Save</button><button class="btn ghost sm" data-act="details-cancel">Cancel</button>
      <span class="muted" style="font-size:13px;align-self:center">Every change goes in the case log.</span></div></form>`;
}

/* Report settings: once per investigator (GET/POST /api/settings) */
const SETTING_FIELDS = [['firm', 'Firm', 'e.g. Example Investigations LLC'], ['investigator', 'Investigator', 'Your name as it goes on the certification'],
  ['licence', 'Licence number', 'e.g. PI-000000'], ['contact', 'Contact line', 'Address · phone · email']];
screens.settings = async () => {
  const s = await api('/api/settings'), zones = Intl.supportedValuesOf?.('timeZone') || [s.timezone];
  mount(html`${topHome()}<main class="screen" style="align-items:center;padding:16px 24px 40px">
    <form id="settings-form" style="width:min(720px,100%);display:flex;flex-direction:column;gap:18px">
      <div><a href="#/" data-act="back" class="muted" style="font-size:15px">← Back</a><div class="h2" style="margin-top:10px">Report settings</div>
        <div class="sub" style="margin-top:6px">They go on the header and certification of every report from this Mac.</div></div>
      <div class="panel" style="padding:22px;display:flex;flex-direction:column;gap:14px">
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">${SETTING_FIELDS.map(([k, label, hint]) => html`<label class="field"><span class="label">${label}</span><input class="input" name="${k}" value="${s[k] || ''}" placeholder="${hint}" maxlength="500"></label>`)}</div>
        <label class="field"><span class="label">Time zone <span class="dim">· the report gives every time in it</span></span>
          <select class="input" name="timezone">${zones.map(z => html`<option ${z === s.timezone ? 'selected' : ''}>${z}</option>`)}</select></label>
        <label class="field"><span class="label">Confidentiality line <span class="dim">· printed at the foot of every page</span></span><textarea class="input" name="confidentiality" rows="2" maxlength="500" style="resize:vertical">${s.confidentiality || ''}</textarea></label>
        <div style="display:flex;gap:8px;align-items:center"><button class="btn primary sm" data-act="settings-save">Save</button><span id="settings-note" class="muted" style="font-size:13.5px"></span></div>
      </div>
      <div class="panel" style="padding:22px;display:flex;gap:18px;align-items:center;flex-wrap:wrap">
        <div style="width:180px;height:64px;border-radius:var(--r);background:var(--panel-3);display:flex;align-items:center;justify-content:center;overflow:hidden">${s.logo ? html`<img src="/api/settings/logo?v=${Date.now()}" alt="Your logo" style="max-width:100%;max-height:100%;object-fit:contain">` : html`<span class="dim" style="font-size:13px">No logo</span>`}</div>
        <div style="flex:1;min-width:220px;display:flex;flex-direction:column;gap:8px"><b>Logo</b><span class="muted" style="font-size:13.5px">PNG or JPEG, under 2 MB. Printed at the top of the report.</span>
          <div style="display:flex;gap:8px"><label class="btn sm" for="logo-file" style="cursor:pointer">${s.logo ? 'Replace' : 'Choose a file'}</label>${s.logo ? html`<button class="btn ghost sm" data-act="logo-remove">Remove</button>` : ''}</div>
          <input type="file" id="logo-file" accept="image/png,image/jpeg" hidden></div>
      </div>
    </form></main>`);
  $('#settings-form').addEventListener('submit', e => e.preventDefault());
};

/* ---------- actions (one delegated handler) ---------- */
const actions = {
  'seed-remove': el => { wiz.seeds = wiz.seeds.filter(s => s !== el.dataset.value); refreshSeeds(); },
  'wiz-kind': el => { wiz.kind = el.dataset.kind; drawWizard(); },
  'wiz-look': el => { const k = el.dataset.key; wiz.look_for = wiz.look_for.includes(k) ? wiz.look_for.filter(x => x !== k) : [...wiz.look_for, k]; drawWizard(); },
  'wiz-custom-remove': el => { wiz.custom = wiz.custom.filter(c => c !== el.dataset.value); drawWizard(); },
  'wiz-cancel': () => { wiz = null; },
  'me-lock': async el => {
    const t = $('#me-text'), text = t.value.trim(); if (text.length < 20 || el.disabled) return;
    el.disabled = t.disabled = true; el.classList.add('busy'); el.textContent = 'Reading it on this Mac… about 15 seconds';
    try { const r = await api('/api/me', { method: 'POST', body: { text, attest: $('#me-attest').checked } }); meReplacing = false; t.value = '';
      $('#me-box').innerHTML = meLocked(r, r.criteria).s; window.scrollTo({ top: 0, behavior: 'smooth' }); }
    catch (e) { el.disabled = t.disabled = false; el.classList.remove('busy'); el.textContent = 'Lock it on this Mac'; fail(e); }
  },
  'me-add': async el => {
    const t = $('#me-add'), text = t.value.trim(); if (!text || el.disabled) return;
    el.disabled = t.disabled = true; el.classList.add('busy'); el.textContent = 'Reading…';
    try { const r = await api('/api/me', { method: 'POST', body: { text, add: true } }); $('#me-box').innerHTML = meLocked(r, r.criteria).s; toast('Added and locked again.'); }
    catch (e) { el.disabled = t.disabled = false; el.classList.remove('busy'); el.textContent = 'Add'; fail(e); }
  },
  'me-replace': () => { meReplacing = true; render(); },
  'me-forget': async () => {
    if (!confirm('Forget your description? The file goes to the Trash and its key is deleted, so it can’t be read again. Cases aren’t affected.')) return;
    try { await api('/api/me', { method: 'DELETE', body: {} }); toast('Forgotten.'); render(); } catch (e) { fail(e); }
  },
  'me-keep': (el, e) => { e.preventDefault(); meReplacing = false; render(); },
  'wiz-start': async el => {
    el.disabled = true;
    const w = wiz, label = w.seeds.find(s => seedKind(s) === 'name') || w.seeds[0];
    try {
      const { slug } = await api('/api/cases', { method: 'POST', body: { label, seeds: w.seeds, kind: w.kind, reference: w.reference || null, purpose: w.purpose,
        injury_date: w.kind === 'insurance' && w.injury_date ? w.injury_date : null, limits: w.limits || null, look_for: [...w.look_for, ...w.custom], tool: 'person',
        ...Object.fromEntries(WIZ_HEADER.filter(k => w[k]).map(k => [k, w[k]])), subject_residence: residenceOf(w) || 'unknown' } });
      if (w.faceOn && w.gate?.allowed) try { // before the search, which compares the profile photos it finds
        const enc = encodeURIComponent(slug); await api(`/api/cases/${enc}/face`, { method: 'POST', body: { basis: w.faceBasis } });
        if (w.faceFiles.length) { const form = new FormData(); w.faceFiles.forEach(f => form.append('files[]', f)); await api(`/api/cases/${enc}/reference`, { method: 'POST', form }); }
      } catch (e) { toast(`Face comparison wasn’t turned on: ${e.message}`, true); }
      wiz = null; await api(`/api/cases/${encodeURIComponent(slug)}/search`, { method: 'POST', body: {} });
      location.hash = `#/case/${slug}/search`;
    } catch (e) { el.disabled = false; fail(e); }
  },
  'lead-pick': el => { const k = el.dataset.key, on = !leadPicks.has(k); leadPicks[on ? 'add' : 'delete'](k);
    el.classList.toggle('on', on); el.textContent = `${on ? '✓ ' : ''}${k.split(':').slice(1).join(':')}`;
    const b = $('[data-act="leads-search"]'); b.textContent = `Search the ${leadPicks.size} ticked`; b.disabled = !leadPicks.size; },
  'leads-search': async el => {
    const slug = el.dataset.slug; el.disabled = true;
    const from = Object.fromEntries([...leadPicks].filter(k => leadFrom[k]).map(k => [k, leadFrom[k]]));
    try { await api(`/api/cases/${encodeURIComponent(slug)}/seeds`, { method: 'POST', body: { seeds: [...leadPicks], from } });
      await api(`/api/cases/${encodeURIComponent(slug)}/search`, { method: 'POST', body: {} }); await render(); } catch (e) { el.disabled = false; fail(e); }
  },
  'search-run': async el => {
    const slug = el.dataset.slug, more = $('#more-seeds').value.split(/[\n,;]+/).map(s => s.trim()).filter(Boolean);
    try { if (more.length) await api(`/api/cases/${encodeURIComponent(slug)}/seeds`, { method: 'POST', body: { seeds: more } });
      await api(`/api/cases/${encodeURIComponent(slug)}/search`, { method: 'POST', body: {} }); await render(); } catch (e) { fail(e); } // render() subscribes to the new job
  },
  decide: async el => { const slug = route().slug; try { await api(`/api/cases/${encodeURIComponent(slug)}/decisions`, { method: 'POST', body: { url: el.dataset.url, decision: el.dataset.decision } }); render(); } catch (e) { fail(e); } },
  'decide-group': async el => { // a whole handle group in Possibly theirs: asked first, then one audited decision each
    const slug = route().slug, urls = el.dataset.urls.split(' ').filter(Boolean);
    if (!confirm(el.dataset.ask)) return;
    el.disabled = true;
    try { for (const url of urls) await api(`/api/cases/${encodeURIComponent(slug)}/decisions`, { method: 'POST', body: { url, decision: el.dataset.decision } }); }
    catch (e) { fail(e); }
    render();
  },
  'decide-all': async el => {
    const slug = route().slug;
    try { await api(`/api/cases/${encodeURIComponent(slug)}/decisions`, { method: 'POST', body: { decision: el.dataset.decision } });
      if (el.dataset.decision === 'him') location.hash = `#/case/${slug}/scan`; else render(); // the scan screen starts the scan
    } catch (e) { fail(e); }
  },
  'add-posts': () => { $('#inbox').classList.add('hidden'); $('#add-posts').classList.toggle('hidden'); },
  'inbox-open': el => $('#inbox').classList.contains('hidden') ? openInbox(el.dataset.slug) : $('#inbox').classList.add('hidden'),
  'inbox-take': async el => {
    const ids = [...document.querySelectorAll('.inbox-pick:checked')].map(c => c.dataset.id); if (!ids.length) return;
    el.disabled = true;
    try { const r = await api(`/api/cases/${encodeURIComponent(inbox.slug)}/inbox`, { method: 'POST', body: { folder: inbox.folder, days: +inbox.days, keep: !$('#inbox-trash').checked,
        take: ids.map(id => inbox.links[id] ? { id, url: inbox.links[id] } : { id }) } });
      drawInbox(r.files); if (r.files.some(f => f.result === 'added')) await startScan(inbox.slug);
    } catch (e) { el.disabled = false; if (e.status === 409) { toast('Some files moved or changed since this list was made. Listing again.', true); openInbox(inbox.slug, inbox.folder, inbox.days); } else fail(e); }
  },
  'scan-pause': async el => {
    const job = el.dataset.job, paused = el.dataset.paused === '1';
    try { await api(`/api/jobs/${encodeURIComponent(job)}/${paused ? 'resume' : 'pause'}`, { method: 'POST', body: {} }); el.dataset.paused = paused ? '0' : '1'; el.textContent = paused ? 'Pause' : 'Resume'; } catch (e) { fail(e); }
  },
  hit: async el => {
    if (el.closest('#hit-detail')) pickedHit = +el.dataset.id; // stay on it after the redraw
    try { await api(`/api/cases/${encodeURIComponent(el.dataset.slug)}/hits/${encodeURIComponent(el.dataset.id)}`, { method: 'POST', body: { status: el.dataset.status } }); render(); } catch (e) { fail(e); }
  },
  'pick-hit': el => { const h = window.__hits.find(x => String(x.id) === el.dataset.id); pickedHit = h.id; $('#hit-detail').innerHTML = hitDetail(route().slug, window.__case, h).s;
    document.querySelectorAll('[data-act="pick-hit"]').forEach(b => b.style.boxShadow = b === el ? 'inset 0 0 0 1.5px var(--ac)' : ''); refreshNoteCounts(route().slug); },
  cite: el => { const t = el.dataset.target && document.getElementById(el.dataset.target); t?.scrollIntoView({ behavior: 'smooth', block: 'center' }); t?.animate([{ background: 'var(--ac-bg)' }, { background: 'transparent' }], 1200); },
  jump: (el, e) => { e.preventDefault(); document.getElementById(el.dataset.id)?.scrollIntoView({ behavior: 'smooth' }); },
  'details-edit': () => { $('#report-head').innerHTML = detailsForm(window.__case).s; $('#report-head').scrollIntoView({ behavior: 'smooth' }); $('#details-form [name="client"]').focus(); },
  'details-cancel': () => { $('#report-head').innerHTML = reportHeader(window.__header).s; },
  'details-save': async el => {
    const d = window.__case.details, body = {};
    new FormData($('#details-form')).forEach((v, k) => { if (v.trim() !== (d[k] || '')) body[k] = v.trim(); });
    if (!Object.keys(body).length) return actions['details-cancel']();
    el.disabled = true;
    try { await api(`/api/cases/${encodeURIComponent(route().slug)}/details`, { method: 'POST', body }); toast('Saved. The change is in the case log.'); render(); } catch (e) { el.disabled = false; fail(e); }
  },
  'settings-save': async el => {
    const body = Object.fromEntries(new FormData($('#settings-form')));
    el.disabled = true;
    try { await api('/api/settings', { method: 'POST', body }); $('#settings-note').textContent = 'Saved.'; } catch (e) { fail(e); } finally { el.disabled = false; }
  },
  'logo-remove': async () => { try { await api('/api/settings', { method: 'POST', body: { logo: null } }); render(); } catch (e) { fail(e); } },
  back: (el, e) => { e.preventDefault(); if (el.closest('.life')) return render(); location.hash = lastHash || '#/'; },
  recheck: async el => {
    const slug = el.dataset.slug; el.disabled = true;
    try { watchRecheck(slug, (await api(`/api/cases/${encodeURIComponent(slug)}/recheck`, { method: 'POST', body: {} })).job); }
    catch (e) { el.disabled = false; fail(e.status === 409 && /mark/i.test(e.message) ? new Error('Mark the subject’s accounts on Is it them? first.') : e); }
  },
  'scan-new': async el => { rescan = null; if (await startScan(el.dataset.slug)) location.hash = `#/case/${el.dataset.slug}/scan`; },
  'note-open': el => openNotes(route().slug, el.dataset.about, el.dataset.ref ?? null, el.dataset.title || 'Notes', el.dataset.prefill || ''),
  'notes-close': () => { $('#notes')?.remove(); notesFor = null; },
  'notes-save': () => saveNote(),
  'notes-correct': el => { const n = window.__notes.get(+el.dataset.id); notesFor.replaces = n.id; $('#note-text').value = n.text; $('#note-text').focus();
    const r = $('#note-replacing'); r.textContent = `Correcting ${n.cite}: the old text stays in the record.`; r.classList.remove('hidden'); },
  'pack-do': async el => {
    const a = $('#pack-pass').value, b = $('#pack-again').value, folder = $('#pack-folder').value.trim(), out = $('#pack-out');
    if (a.length < 12) return toast('Use 12 or more characters.', true);
    if (a !== b) return toast('The two passphrases differ.', true);
    el.disabled = true; out.textContent = 'Packing… (large videos take a while)';
    try { const r = await api(`/api/cases/${encodeURIComponent(el.dataset.slug)}/pack`, { method: 'POST', body: { passphrase: a, ...(folder ? { folder } : {}) } });
      $('#pack-pass').value = $('#pack-again').value = '';
      out.innerHTML = html`Saved <span class="mono" style="overflow-wrap:anywhere">${r.name}</span> (${r.files} files, ${size(r.bytes)}). Fingerprint: ${fingerprint(r.sha256)}. Copy it to the other computer, and send the passphrase separately.`.s;
      toast('Case packed.');
    } catch (e) { el.disabled = false; out.textContent = ''; fail(e); }
  },
  'bring-open': () => $('#bring').classList.contains('hidden') ? openBring() : $('#bring').classList.add('hidden'),
  'bring-replace': () => { const pass = $('#bring-pass').value; drawBring('replace'); $('#bring-pass').value = pass; },
  'bring-do': async el => {
    const pick = $('input[name="bring-pick"]:checked'), passphrase = $('#bring-pass').value; if (!pick) return toast('Pick an archive first.', true);
    if (!passphrase) return toast('Type the case’s passphrase.', true);
    bring.pick = pick.value;
    if (!el.dataset.skipAsk && !el.dataset.replace && bring.slugs.includes(archiveCase(pick.value))) { drawBring('exists'); $(`input[value="${CSS.escape(pick.value)}"]`).checked = true; $('#bring-pass').value = passphrase; return; }
    el.disabled = true; $('#bring-out').textContent = 'Unpacking and checking every file against its manifest…';
    try { const r = await api('/api/case-archives/unpack', { method: 'POST', body: { name: pick.value, folder: pick.dataset.folder, passphrase, ...(el.dataset.replace ? { replace: true } : {}) } });
      bring.slugs.push(r.slug); $('#bring-pass').value = '';
      $('#bring-out').innerHTML = html`Unpacked as <a href="#/case/${r.slug}/search" style="color:var(--ac)">${r.slug}</a>: ${r.files} files, each matching the manifest${r.replaced ? '; the case that was here is in the Trash' : ''}. Watching is off on this computer. Turn it on here if this is where the case will be watched.`.s;
    } catch (e) { el.disabled = false; $('#bring-out').textContent = ''; fail(e); }
  },
  'mini-ask': async el => { // after retention: the photos and videos nobody kept, reported or noted go to the Trash; the case stays
    const box = el.closest('.life'), slug = el.dataset.slug; box.dataset.was = box.innerHTML;
    try { const m = await api(`/api/cases/${encodeURIComponent(slug)}/minimise`);
      box.innerHTML = (m.ready && m.count ? html`<div style="display:flex;flex-direction:column;gap:8px;width:100%"><span class="t2" style="font-size:14px">${m.count} photo${m.count === 1 ? '' : 's'} and video${m.count === 1 ? '' : 's'} (${size(m.bytes)}) that nobody kept, reported or noted go to the Trash. The case, its report and everything kept stay. Empty the Trash to finish removing them.</span>
        <div style="display:flex;gap:6px"><button class="btn sm" data-act="mini-do" data-slug="${slug}" data-count="${m.count}" data-bytes="${m.bytes}">Move ${m.count} to the Trash</button><button class="btn ghost sm" data-act="life-cancel">Cancel</button></div></div>`
        : html`<span class="muted" style="font-size:13.5px">${m.why || 'Nothing unused to remove.'}</span> <button class="btn ghost sm" data-act="life-cancel">OK</button>`).s;
    } catch (e) { fail(e); }
  },
  'mini-do': async el => { el.disabled = true;
    try { const r = await api(`/api/cases/${encodeURIComponent(el.dataset.slug)}/minimise`, { method: 'POST', body: { count: +el.dataset.count, bytes: +el.dataset.bytes } });
      el.closest('.life').innerHTML = html`<span class="muted" style="font-size:13.5px">Moved ${r.count} file${r.count === 1 ? '' : 's'} (${size(r.bytes)}) to the Trash. It’s in the case log.</span>`.s; }
    catch (e) { el.disabled = false; fail(e); } },
  'posts-tab': el => { try { sessionStorage.setItem(`hunt-posts-tab-${el.dataset.slug}`, el.dataset.tab); } catch { /* fine */ } render(); },
  'claim-filter': el => { claimFilter = el.dataset.key && claimFilter !== el.dataset.key ? el.dataset.key : null; render(); },
  'lead-set': async el => { // a scan lead is its flag (the Posts list and the report agree); a caption's or record's is set here
    const slug = route().slug, hit = el.dataset.hit, status = el.dataset.status || null; el.disabled = true;
    try { if (hit) await api(`/api/cases/${encodeURIComponent(slug)}/hits/${encodeURIComponent(hit)}`, { method: 'POST', body: { status } });
      else await api(`/api/cases/${encodeURIComponent(slug)}/leads/${encodeURIComponent(el.dataset.id)}`, { method: 'POST', body: { status } });
      render(); } catch (e) { el.disabled = false; fail(e); } },
  'details-edit-go': el => { location.hash = `#/case/${el.dataset.slug}/report`; setTimeout(() => actions['details-edit'](), 1200); },
  'person-hide': async el => { try { await api(`/api/cases/${encodeURIComponent(route().slug)}/people/${encodeURIComponent(el.dataset.id)}/hide`, { method: 'POST', body: { hidden: !!el.dataset.hidden } }); render(); } catch (e) { fail(e); } },
  'person-case': el => { wiz = newWizard(); wiz.seeds = [el.dataset.name]; location.hash = '#/new'; toast('A new case: say who asked and why it’s lawful to look into this person.'); },
  'mark-ask': el => { const box = el.closest('.life'); box.dataset.was = box.innerHTML; box.innerHTML = html`<input class="input" id="mark-label" placeholder="Who is it? e.g. Dan, or woman in red" style="flex:1;min-width:200px;font-size:14px" maxlength="200">
    <button class="btn sm" data-act="mark-do" data-media="${el.dataset.media}">Mark</button><button class="btn ghost sm" data-act="life-cancel">Cancel</button>`.s; $('#mark-label').focus(); },
  'mark-do': async el => { const label = $('#mark-label').value.trim(); if (!label) return toast('Write who it is, in your own words.', true);
    try { await api(`/api/cases/${encodeURIComponent(route().slug)}/people/photo`, { method: 'POST', body: { media_id: +el.dataset.media, label } });
      el.closest('.life').innerHTML = html`<span class="muted" style="font-size:13.5px">Marked “${label}”. It’s in the case log and on People around the subject.</span>`.s; } catch (e) { fail(e); } },
  'wl-open': async el => { // her click, audited; a pacing warning (LinkedIn) asks first
    const { slug, account } = el.dataset, confirmed = !!el.dataset.confirmed;
    try { const r = await api(`/api/cases/${encodeURIComponent(slug)}/worklist/open`, { method: 'POST', body: { account, confirmed } });
      toast(r.started ? 'Opening the Hunt Browser…' : 'Opened in the Hunt Browser. Turn on Hunt Capture there to record.'); wlSig = ''; drawWorklist(slug); }
    catch (e) {
      if (e.status === 409 && !confirmed && !/browser|install|playwright/i.test(e.message)) el.closest('.life').innerHTML = html`<span class="t2" style="font-size:14px">${e.message}</span>
        <button class="btn sm" data-act="wl-open" data-account="${account}" data-slug="${slug}" data-confirmed="1">Open anyway</button>`.s;
      else fail(e);
    }
  },
  'wl-compare': async el => { el.disabled = true;
    try { const r = await api(`/api/cases/${encodeURIComponent(el.dataset.slug)}/captures/compare`, { method: 'POST', body: {} }); toast(`${r.changes.length} change${r.changes.length === 1 ? '' : 's'} found`); wlSig = ''; drawWorklist(el.dataset.slug); }
    catch (e) { el.disabled = false; fail(e); } },
  preview: async el => {
    const url = el.dataset.url, slug = el.dataset.slug; el.disabled = true; el.textContent = 'Reading…';
    try { const r = await api(`/api/cases/${encodeURIComponent(slug)}/preview`, { method: 'POST', body: { url } });
      previews[url] = r.note || 'Read.'; if (r.added) await startScan(slug); }
    catch (e) { previews[url] = e.status === 501 ? 'Not available yet: the public preview reader is still being built.' : e.message; }
    drawWorklist(slug);
  },
  'setup-get': async el => {
    const id = el.dataset.id, box = $(`#dl-${id}`); el.disabled = true;
    try { const { job } = await api(`/api/setup/${encodeURIComponent(id)}`, { method: 'POST', body: { size: +el.dataset.size } });
      box.innerHTML = html`<div class="bar"><i></i></div><span class="muted" style="font-size:13px">Starting…</span>`.s;
      const es = follow(job, ev => {
        if (ev.type === 'progress') { box.querySelector('i').style.transform = `scaleX(${ev.total ? ev.done / ev.total : 0})`; box.querySelector('span').textContent = ev.total ? `${size(ev.done)} of ${size(ev.total)}` : ev.message || ''; }
        if (ev.type === 'error') { es.close(); box.innerHTML = html`<span style="color:var(--rd);font-size:13px">${ev.message}</span>`.s; }
        if (ev.type === 'done') { es.close(); box.innerHTML = html`<span style="color:var(--gr);font-size:13px">Done.</span>`.s; }
      });
    } catch (e) { el.disabled = false; fail(e); }
  },
  'opl-load': async el => {
    const box = el.parentElement; el.disabled = true;
    try { const { job } = await api('/api/powerlifting', { method: 'POST', body: { size: +el.dataset.size } });
      box.innerHTML = html`<span class="muted" style="font-size:13px">Downloading and loading the results: a few minutes. You can keep working.</span>`.s;
      const es = follow(job, ev => {
        if (ev.type === 'error') { es.close(); box.innerHTML = html`<span style="color:var(--rd);font-size:13px">${ev.message}</span>`.s; }
        if (ev.type === 'done') { es.close(); box.innerHTML = html`<span style="color:var(--gr);font-size:13px">Loaded. Search again to look the name up in them.</span>`.s; }
      });
    } catch (e) { el.disabled = false; fail(e); }
  },
  'key-save': async el => {
    const key = el.dataset.key, input = document.querySelector(`.key-in[data-key="${key}"]`), value = el.dataset.clear ? '' : input.value.trim();
    if (!value && !el.dataset.clear) return toast('Paste the key first.', true);
    el.disabled = true;
    try { const { keys } = await api('/api/keys', { method: 'POST', body: { [key]: value } }); input.value = '';
      $('#key-rows').innerHTML = fmt(keys.map(keyRow)); toast(value ? 'Saved. Hunt uses it from now on.' : 'Removed.'); }
    catch (e) { el.disabled = false; fail(e); }
  },
  'resume-ask': el => { const box = el.closest('.life'); box.dataset.was = box.innerHTML; box.innerHTML = html`<div style="display:flex;flex-direction:column;gap:8px"><span class="t2" style="font-size:14px">Only resume after you’ve spoken to your firm, and never with another account.</span>
    <div style="display:flex;gap:6px"><button class="btn sm" data-act="resume-do" data-platform="${el.dataset.platform}">Resume ${el.dataset.platform}</button><button class="btn ghost sm" data-act="life-cancel">Cancel</button></div></div>`.s; },
  'resume-do': async el => { el.disabled = true;
    try { await api('/api/browser/resume', { method: 'POST', body: { platform: el.dataset.platform } }); toast(`${el.dataset.platform}: Hunt Capture can record there again.`);
      if (el.closest('#boot')) el.closest('.reason').innerHTML = html`<span class="muted" style="font-size:13.5px">Resumed.</span>`.s; else render(); }
    catch (e) { el.disabled = false; fail(e); } },
  'accounts-save': async el => { const handles = Object.fromEntries([...document.querySelectorAll('.acct-in')].map(i => [i.dataset.platform, i.value.trim()]).filter(([, v]) => v));
    try { await api('/api/browser/accounts', { method: 'POST', body: handles }); toast('Saved. Captures will say which account you were logged in as.'); } catch (e) { fail(e); } },
  'capture-set': async el => { el.disabled = true;
    try { await api('/api/browser/capture', { method: 'POST', body: el.dataset.on ? { case: el.dataset.slug, on: true } : { on: false } });
      toast(el.dataset.on ? 'Capturing into this case. Browse in the Hunt Browser.' : 'Capture is off.'); drawWorklist(el.dataset.slug); }
    catch (e) { el.disabled = false; fail(e); } },
  'connect-skip': el => { const sk = skipped(), pf = el.dataset.platform; setSkipped(sk.includes(pf) ? sk.filter(x => x !== pf) : [...sk, pf]); render(); },
  'signout-ask': el => { el.closest('.life').innerHTML = html`<span class="muted" style="font-size:13.5px">This signs you out of every platform in the Hunt Browser. The profile goes to the Trash.</span>
    <button class="btn sm" style="background:var(--rd-bg);color:var(--rd)" data-act="signout-do">Sign out</button><button class="btn ghost sm" data-act="back">Cancel</button>`.s; },
  'signout-do': async el => { el.disabled = true; try { await api('/api/browser/sign-out', { method: 'POST', body: {} }); toast('Signed out of everything. The old profile is in the Trash.'); render(); }
    catch (e) { el.disabled = false; fail(e.status === 409 ? new Error('Quit the Hunt Browser first, then sign out.') : e); } },
  'pair-new': async () => { try { const r = await api('/api/pairing', { method: 'POST', body: {} }); pairCode = { code: r.code, until: Date.now() + r.expires_in * 1000 }; $('#pairing').innerHTML = pairingPanel({ paired: false }, pairCode).s; } catch (e) { fail(e); } },
  'pair-copy': async el => { try { await navigator.clipboard.writeText(el.dataset.code); toast('Copied.'); } catch { toast('Select the code and copy it.', true); } },
  'pair-forget': async () => { try { await api('/api/pairing/forget', { method: 'POST', body: {} }); toast('Unpaired. Its key stopped working.'); render(); } catch (e) { fail(e); } },
  'browser-open': async el => {
    const confirmed = !!el.dataset.confirmed;
    try { await api('/api/browser/open', { method: 'POST', body: { url: el.dataset.url, confirmed, ...(el.dataset.case ? { case: el.dataset.case } : {}) } }); toast('Opened in the Hunt Browser. Hunt never sees your password.'); }
    catch (e) {
      if (e.status === 409 && !confirmed) { // LinkedIn (AP12): she reads why, then opens it anyway or doesn't
        const box = document.createElement('div'); box.className = 'reason warn'; box.style.cssText = 'flex-direction:column;align-items:stretch;gap:8px';
        box.innerHTML = html`<span>${e.message}</span><span style="display:flex;gap:6px"><button class="btn sm" data-act="browser-open" data-url="${el.dataset.url}" data-case="${el.dataset.case || ''}" data-confirmed="1">Open anyway</button></span>`.s;
        el.replaceWith(box);
      } else fail(e.status === 503 ? new Error('Install the Hunt Browser first: uv run playwright install chromium') : e);
    }
  },
  'life-ask': el => { const box = el.closest('.life'); box.dataset.was = box.innerHTML; box.innerHTML = (el.dataset.mode === 'pack' ? packForm(el.dataset.slug) : lifeForm(el.dataset.slug, el.dataset.mode)).s; box.querySelector('input').focus(); },
  'life-cancel': el => { const box = el.closest('.life'); box.innerHTML = box.dataset.was || ''; },
  'guided-set': async el => {
    const on = !!el.dataset.on, note = on ? $('#guided-note').value.trim() || null : null, acknowledged = on && $('#guided-ack').checked;
    if (on && !acknowledged) return toast('Tick the box first: it records that you understand what guided mode does.', true);
    el.disabled = true;
    try { await api('/api/browser/guided', { method: 'POST', body: { on, acknowledged, note } }); toast(on ? 'Guided mode is on. The change is logged.' : 'Guided mode is off.'); render(); }
    catch (e) { el.disabled = false; fail(e); }
  },
  'counsel-ok': async el => {
    const by = $('#counsel-by').value.trim(), note = $('#counsel-note').value.trim();
    if (!by) return toast('Add the name of the counsel who approved it.', true);
    el.disabled = true;
    try { await api(`/api/cases/${encodeURIComponent(el.dataset.slug)}/hits/${el.dataset.id}/counsel`, { method: 'POST', body: { by, note: note || null } });
      toast('Approval recorded in the case log.'); render(); } catch (e) { el.disabled = false; fail(e); }
  },
  'demo-open': async el => {
    el.disabled = true;
    try { let d = await api('/api/demo');
      if (!d.exists) { el.textContent = 'Building the demo…'; el.classList.add('busy'); d = await api('/api/demo', { method: 'POST', body: {} }); }
      location.hash = `#/case/${d.slug}/identity`;
    } catch (e) { el.disabled = false; el.textContent = 'Open the demo case'; el.classList.remove('busy'); fail(e); }
  },
  'demo-rebuild': async el => {
    el.disabled = true; el.textContent = 'Rebuilding…';
    try { await api('/api/demo', { method: 'POST', body: { reset: true } }); toast('The demo was rebuilt; the old copy is in the Trash.'); render(); }
    catch (e) { el.disabled = false; el.textContent = 'Rebuild the demo'; fail(e); }
  },
  'demo-delete': async el => { // fictional and rebuilt in a second: no name to type
    const slug = el.dataset.slug || location.hash.split('/')[2], box = el.closest('.life'); el.disabled = true;
    try { await api(`/api/cases/${encodeURIComponent(slug)}/delete`, { method: 'POST', body: { confirm: slug, reason: 'the demo' } }); toast('Demo deleted: it’s in the Trash. Open it again from Home any time.');
      if (el.closest('#boot')) box.innerHTML = html`<span class="muted" style="font-size:13.5px">Demo deleted.</span>`.s; else location.hash = '#/';
    } catch (e) { el.disabled = false; fail(e); }
  },
  'life-do': async el => {
    const { slug, mode } = el.dataset, box = el.closest('.life') || document.body, v = box.querySelector('input')?.value.trim() || '';
    if (mode === 'delete' && v !== slug) return toast(`Type ${slug} exactly to move it to the Trash.`, true);
    const body = { close: { reason: v || null }, reopen: {}, hold: { on: true, reason: v || null }, unhold: { on: false }, delete: { confirm: v } }[mode];
    el.disabled = true;
    try {
      await api(`/api/cases/${encodeURIComponent(slug)}/${mode === 'unhold' ? 'hold' : mode}`, { method: 'POST', body }); toast(LIFE_DONE[mode]);
      if (el.closest('#boot')) box.innerHTML = html`<span class="muted" style="font-size:13.5px">${LIFE_DONE[mode]}</span>`.s; // the startup list stays put
      else if (mode === 'delete') location.hash = '#/'; else render();
    } catch (e) { el.disabled = false; fail(e); }
  },
};
document.addEventListener('click', e => {
  document.querySelectorAll('details.menu[open]').forEach(d => { if (!d.contains(e.target)) { d.open = false; d.querySelectorAll('input[type=password]').forEach(i => { i.value = ''; }); } });
  const el = e.target.closest('[data-act]'); if (!el || el.disabled || el.getAttribute('aria-disabled') === 'true') return;
  if (el.dataset.act === 'screening') return; // handled on change
  const fn = actions[el.dataset.act]; if (fn) { if (el.tagName === 'BUTTON') e.preventDefault(); fn(el, e); }
});
document.addEventListener('change', async e => {
  if (e.target.dataset.act === 'screening') { sessionStorage.setItem('hunt-screening', e.target.checked ? '1' : '0'); render(); }
  if (e.target.id === 'up-files') upload(e.target.dataset.slug, e.target.files);
  if (e.target.id === 'wiz-country') { wiz.country = e.target.value; wiz.state = ''; wiz.faceOn = false; drawWizard(); wizGate(); }
  if (e.target.id === 'wiz-state') { wiz.state = e.target.value; wiz.faceOn = false; drawWizard(); wizGate(); }
  if (e.target.id === 'wiz-face-on') { wiz.faceOn = e.target.checked; drawWizard(); }
  if (e.target.id === 'wiz-ref') { wiz.faceFiles = [...e.target.files]; drawWizard(); }
  if (e.target.id === 'face-ref-add' && e.target.files.length) {
    const form = new FormData(); [...e.target.files].forEach(f => form.append('files[]', f));
    try { await api(`/api/cases/${encodeURIComponent(route().slug)}/reference`, { method: 'POST', form }); toast('Added. Search again to compare faces with it.'); render(); } catch (err) { fail(err); }
  }
  if (e.target.id === 'fb-files' || e.target.id === 'fb-folder') uploadFacebook(e.target.dataset.slug, e.target.files);
  if (e.target.id === 'bring-folder') openBring(e.target.value.trim());
  if (e.target.id === 'watch-on' || e.target.id === 'watch-every') {
    const slug = e.target.dataset.slug, on = $('#watch-on').checked;
    if (e.target.id === 'watch-every' && !on) return;
    try { await api(`/api/cases/${encodeURIComponent(slug)}/watch`, { method: 'POST', body: { on, every_days: +$('#watch-every').value } }); toast(on ? 'Watching this subject.' : 'Stopped watching.'); render(); }
    catch (err) { if (e.target.id === 'watch-on') e.target.checked = !on; fail(err); }
  }
  if (e.target.id === 'watch-bg') {
    try { await api('/api/watch/background', { method: 'POST', body: { on: e.target.checked } }); toast(e.target.checked ? 'Hunt will keep watching while it’s closed.' : 'Background watching removed.'); }
    catch (err) { e.target.checked = !e.target.checked; fail(err); }
  }
  if (e.target.id === 'logo-file' && e.target.files[0]) {
    const form = new FormData(); form.append('file', e.target.files[0]);
    try { await api('/api/settings/logo', { method: 'POST', form }); render(); } catch (err) { fail(err); }
  }
  if (e.target.id === 'inbox-days' || e.target.id === 'inbox-folder') openInbox(inbox.slug, $('#inbox-folder').value.trim(), +$('#inbox-days').value);
  if (e.target.classList.contains('inbox-pick')) { const b = $('[data-act="inbox-take"]'), n = document.querySelectorAll('.inbox-pick:checked').length; b.textContent = `File ${n} into this case`; b.disabled = !n; }
});
let unfurling; // the latest link typed or pasted, read once typing pauses
document.addEventListener('input', e => {
  const el = e.target; if (el.id !== 'up-link' && !el.classList.contains('inbox-link')) return;
  clearTimeout(unfurling); unfurling = setTimeout(async () => {
    const url = el.value.trim(), u = await unfurl(url);
    if (el.id === 'up-link') {
      if (u?.platform) { const o = [...$('#up-platform').options].find(o => o.text.toLowerCase() === u.platform.toLowerCase()); $('#up-platform').value = o ? o.text : 'Other'; }
      if (u?.posted_at) $('#up-date').value = u.posted_at.slice(0, 10);
      $('#up-note').textContent = u ? [u.platform, u.handle && '@' + u.handle, u.posted_at && `posted ${utc(u.posted_at)}, read from the post’s ID`].filter(Boolean).join(' · ') + '. The link fills in the platform and date; Hunt doesn’t open it.' : '';
      return;
    }
    const id = el.dataset.id, f = inbox.files.find(x => x.id === id);
    inbox.links[id] = u ? url : undefined;
    $(`#chips-${id}`).innerHTML = (u ? chips({ ...u, from: { platform: 'link', handle: 'link', posted_at: 'post id' } }) : chips(f)).map(c => c.s).join('');
  }, 350);
});
document.addEventListener('dragover', e => { if (e.target.closest('.drop')) { e.preventDefault(); e.target.closest('.drop').style.borderColor = 'var(--ac)'; } });
document.addEventListener('dragleave', e => { const d = e.target.closest('.drop'); if (d) d.style.borderColor = ''; });
document.addEventListener('drop', e => { const d = e.target.closest('.drop'); if (d) { e.preventDefault(); d.style.borderColor = ''; upload(route().slug, e.dataTransfer.files); } });
async function upload(slug, files) {
  if (!files?.length) return;
  const form = new FormData(); [...files].forEach(f => form.append('files[]', f));
  const platform = $('#up-platform')?.value, date = $('#up-date')?.value;
  if (platform) form.append('platform', platform); if (date) form.append('posted_at', date);
  try { const r = await api(`/api/cases/${encodeURIComponent(slug)}/media`, { method: 'POST', form });
    if (!r.added) return toast(files.length === 1 ? 'That file is already in this case.' : 'Those files are already in this case.');
    toast(`Added ${r.added} file${r.added === 1 ? '' : 's'}. Checking ${r.added === 1 ? 'it' : 'them'} now.`); await startScan(slug); location.hash = `#/case/${slug}/scan`; render();
  } catch (e) { fail(e); }
}

/* ---------- router ---------- */
function route() {
  const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean);
  if (parts[0] === 'case' && parts[1]) return { name: parts[2] || 'search', slug: decodeURIComponent(parts[1]) };
  return { name: parts[0] || (sessionStorage.getItem('hunt-booted') ? 'home' : 'startup') };
}
let lastHash = '', hereHash = ''; // where "← Back" goes
async function render() {
  if (location.hash !== hereHash) [lastHash, hereHash] = [hereHash, location.hash];
  const r = route(); if (!['search', 'scan'].includes(r.name)) stopLive();
  clearInterval(poller);
  if (notesFor && notesFor.slug !== r.slug) actions['notes-close']();
  const fn = screens[r.name] || screens.home;
  try { await fn(r.slug); } catch (e) { fail(e); if (r.slug && r.name !== 'search') location.hash = `#/case/${r.slug}/search`; }
}
window.addEventListener('hashchange', render);
render();
