// Settings: on top, how Hunt investigates (one switch a row, each saved the moment it's flipped; they set how a NEW case
// starts, an existing case keeps its own). Under that, folded: Sign-ins and Report details.
// Sign-ins: the
// accounts Hunt needs (Instagram, Google) each get one big button that opens the site's REAL sign-in page in the live
// panel (Hunt's own browser), where she signs in as she normally would: 2FA, "continue with Google", whatever the site
// offers. Hunt keeps that session. No username or password box anywhere; everything else sits under one quiet "More".
import { $, actions, busy, html, load, mount, toast } from '../core.js';
import { page } from '../shell.js';
import { brand, icon } from '../icons/index.js';
import { A, MOCK } from '../api.js';
import { MAIN, NAMES, when } from '../state.js';
import * as livepanel from '../parts/livepanel.js';

const REPORT = [['firm', 'Firm'], ['investigator', 'Investigator'], ['licence', 'Licence number'], ['contact', 'Contact'], ['timezone', 'Time zone'], ['confidentiality', 'Confidentiality line']];
// [setting, what it does, one plain line]: every one changes what Hunt does (hunt/report.py FLAGS, case_defaults)
const HOW = [['records_always', 'Always search public records', 'Court, property, voter and licence records, for every new case'],
  ['faces_always', 'Always compare faces', 'Profile pictures against the photo you give, and against accounts you’ve chosen as theirs'],
  ['archives_always', 'Read archived copies of profiles', 'Old bios and usernames a profile used to show'],
  ['variants_always', 'Try other spellings of usernames', 'Common other forms of their handle, tried on Instagram'],
  ['emails_always', 'Search with emails found on their pages', 'An email their own site publishes is searched like one you typed'],
  ['pixelate_children', 'Blur children’s faces in reports', 'The saved original is never changed']];
// Off as installed: there if she wants them. `layout` is a text setting, shown as a switch ('detailed' or hers).
const EXTRA = [['deep_always', 'Dig longer on every search', 'Twice the time to follow leads, so a search takes about twice as long'],
  ['layout', 'Longer, detailed reports', 'Hunt’s detailed layout in place of your own']];
const ACC = { connected: ['Signed in', 'good'], reconnect: ['Signed out', 'amber'], not_connected: ['Not signed in', 'grey'] };
const NEED = ['instagram', 'google']; // the sign-ins Hunt needs; the rest are under "More"
// Both are optional: each row says what signing in is for
const FOR = { instagram: 'Optional. Signed in, Hunt can read more Instagram profiles and posts than it can logged out.', google: 'Optional. Lets Hunt confirm a Gmail address quietly; nothing is sent to the address.' };
const NAME = p => p === 'google' ? 'Google' : NAMES[p];
// Hunt's own routes this page uses (api.js stays as it is): a POST with no body, a GET; mock mode answers here
const req = async (path, method = 'GET') => {
  const r = await fetch(path, { method, credentials: 'same-origin', headers: method === 'POST' ? { 'Content-Type': 'application/json' } : {}, body: method === 'POST' ? '{}' : undefined });
  const d = await r.json().catch(() => ({})); if (!r.ok) throw Object.assign(new Error(d.detail || d.message || r.statusText), { status: r.status }); return d;
};
const igStatus = () => MOCK ? Promise.resolve({ mode: 'signed out', resumes: null }) : req('/api/instagram/status').catch(() => null);

export async function render({ stale, connect: first = null }) {
  mount(page(html`<section class="settings">
    <h1 class="title">Settings</h1>
    <div class="card how"><h2 class="h2">How Hunt investigates</h2><div id="set-how"></div></div>
    <details class="set-fold" id="set-signins-fold" ${first ? 'open' : ''}><summary>${icon('lock', { size: 20 })}<b>Sign-ins</b><span id="set-signins-sum"></span>${icon('chevron-down', { size: 18 })}</summary>
      <div class="signins" id="set-signins"><p class="muted">Sign in the way you always do. Hunt keeps it on this computer and only reads.</p>
      <div id="set-accounts"></div>
      <details class="more-signins" id="set-more"><summary>More</summary><div id="set-more-accounts"></div><div id="set-lookups"></div></details></div></details>
    <details class="set-fold"><summary>${icon('file-text', { size: 20 })}<b>Report details</b><span id="set-report-sum"></span>${icon('chevron-down', { size: 18 })}</summary><div id="set-report"></div></details>
  </section>`, { back: '#/' }));
  if (stale()) return;
  load($('#set-report'), 'Getting your report details', A.settings, s => {
    const sw = ([k, label, line]) => html`<label class="switch how-row"><span><b>${label}</b><small>${line}</small></span><input type="checkbox" name="${k}" ${(k === 'layout' ? s.layout === 'detailed' : s[k]) ? 'checked' : ''}><span class="knob"></span></label>`;
    $('#set-how').innerHTML = html`${HOW.map(sw)}<h3 class="how-more">Off unless you turn them on</h3>${EXTRA.map(sw)}`.s;
    $('#set-how').addEventListener('change', e => { const el = e.target; // flipped: saved at once; a failed save flips it back
      A.saveSettings({ [el.name]: el.name === 'layout' ? (el.checked ? 'detailed' : '') : el.checked }).then(() => toast('Saved')).catch(err => { el.checked = !el.checked; toast(err.message || 'That didn’t save'); }); });
    $('#set-report-sum').textContent = [s.firm, s.investigator].filter(Boolean).join(' · ');
    $('#set-report').innerHTML = html`<form class="who-form" id="set-form">${REPORT.map(([k, label]) => html`<label class="field"><span>${label}</span><input name="${k}" value="${s[k] || ''}" autocomplete="off"></label>`)}
      <label class="field"><span>Logo</span><div class="row">${s.logo ? html`<img class="logo-prev" src="/api/settings/logo" alt="Your logo">` : html`<span class="muted">No logo yet</span>`}<label class="btn">Choose…<input type="file" id="set-logo" accept="image/png,image/jpeg" hidden></label></div></label>
      <div class="go-row wide"><button class="btn primary" type="submit">Save</button></div></form>`.s;
    $('#set-form').addEventListener('submit', e => {
      e.preventDefault(); const f = e.target, body = Object.fromEntries(REPORT.map(([k]) => [k, f[k].value.trim()]));
      busy(f.querySelector('[type=submit]'), async () => { await A.saveSettings(body); toast('Saved'); }, 'Saving…');
    });
    $('#set-logo').addEventListener('change', e => e.target.files[0] && A.logo(e.target.files[0]).then(() => { toast('Logo saved'); render({ stale: () => false }); }).catch(err => toast(err.message)));
  });
  accounts(first);
  lookups();
}

function accounts(first) { // first: a site whose sign-in opens at once (#/settings/connect/instagram)
  load($('#set-accounts'), 'Checking your sign-ins', async () => Promise.all([A.accounts(), A.lookups().catch(() => ({})), igStatus()]), ([list, look, ig]) => {
    const by = new Map(list.map(a => [a.platform, a])), g = (look || {}).google || {};
    const row = (k, big) => {
      const a = by.get(k) || { platform: k, status: 'not_connected' };
      const on = k === 'google' ? !!g.connected : a.status === 'connected';
      const st = k === 'google' ? (on ? 'connected' : a.status === 'connected' ? 'reconnect' : 'not_connected') : a.status;
      const [label] = ACC[st] || ACC.not_connected;
      const who = k === 'google' && on ? (g.account ? `Signed in as ${g.account}` : 'Signed in') : on && a.handle ? `Signed in as @${String(a.handle).replace(/^@/, '')}` : label;
      const line = a.paused ? 'Waiting for you: tap Help Hunt' : k === 'instagram' && ig ? igLine(ig, on) : k === 'google' ? (on ? 'Email lookups are on' : g.installed === false ? 'GHunt isn’t installed on this computer' : 'For email lookups') : on && a.last_used ? `Used ${when(a.last_used)}` : '';
      const btn = a.paused?.tab ? html`<button class="btn primary ${big ? 'big' : ''}" type="button" data-act="set-help" data-p="${k}" data-tab="${a.paused.tab}" data-why="${a.paused.reason || ''}">Help Hunt</button>`
        : on ? html`<button class="btn ${big ? 'big' : ''}" type="button" data-act="${k === 'google' ? 'set-google-off' : 'set-off'}" data-p="${k}">Sign out</button>`
        : k === 'google' ? '' // Google refuses sign-in in Hunt's panel: the paste box below instead
        : html`<button class="btn primary ${big ? 'big' : ''}" type="button" data-act="set-on" data-p="${k}">Sign in with ${NAME(k)}</button>`;
      const paste = k === 'google' && !on && g.installed !== false ? googlePaste() : '';
      return big ? html`<div class="need-row">${brand(NAME(k), { size: 30 })}<div><b>${NAME(k)}</b><small class="need-for">${FOR[k] || ''}</small><small>${[who, line].filter(Boolean).join(' · ')}</small>${paste}</div>${btn}</div>`
        : html`<div class="acc">${brand(NAME(k), { size: 24 })}<b>${NAME(k)}</b><span class="chip ${(ACC[st] || ACC.not_connected)[1]}">${who}</span><small>${line}</small><span class="acc-btns">${btn}</span>${paste}</div>`;
    };
    $('#set-accounts').innerHTML = html`<div class="need">${NEED.map(k => row(k, true))}</div>`.s;
    $('#set-more-accounts').innerHTML = html`<div class="accounts">${MAIN.filter(k => !NEED.includes(k)).map(k => row(k, false))}</div>`.s;
    const on = NEED.filter(k => k === 'google' ? g.connected : by.get(k)?.status === 'connected').length; $('#set-signins-sum').textContent = `Optional · ${on} of ${NEED.length} signed in`;
    if (list.some(a => a.paused)) $('#set-signins-fold').open = true; // a site waiting for her: no hunting for it
    if (list.some(a => a.paused && !NEED.includes(a.platform))) $('#set-more').open = true; // a site waiting for her: no hunting for it
    if (first && first !== 'google' && (by.get(first) || {}).status !== 'connected') {
      if (!NEED.includes(first)) $('#set-more').open = true;
      $(`[data-p="${first}"]`)?.scrollIntoView({ block: 'center' });
      signIn(first);
    }
  });
}

// Instagram's line: which way Hunt reads it now (GET /api/instagram/status), and when a pause ends
function igLine(ig, on) {
  if (ig.mode === 'paused') return `Paused until ${ig.resumes}, Instagram asked Hunt to slow down`;
  if (ig.mode === 'off') return 'Switched off';
  if (on && ig.mode === 'signed out' && ig.resumes) return `Resting until ${ig.resumes}, reading logged out meanwhile`;
  return on ? 'Hunt reads with this account' : 'Hunt reads logged out until you sign in';
}

// One click: the site's own sign-in page in the live panel. When she closes it, the row shows what happened.
function signIn(p) {
  livepanel.open({ platform: p, onClose: () => $('#set-accounts') && accounts() });
}

// Google: Google refuses sign-in inside Hunt's panel ("This browser or app may not be secure"), so she signs in on
// Firefox (Chrome's store dropped the extension) and pastes the code GHunt's Companion extension makes. It goes once to POST /api/lookups/google (GHunt's own
// login) and the box is cleared whatever happens; no answer carries it back.
function googlePaste() {
  return html`<form id="set-google-paste" class="lookup-form"><textarea name="encoded" rows="2" placeholder="Paste the code from GHunt Companion" autocomplete="off" spellcheck="false"></textarea>
      <button class="btn primary" type="submit">Save</button></form>
    <ol class="muted lookup-help"><li>In Firefox, add GHunt Companion (Firefox add-ons).</li>
      <li>Sign in to Google in Firefox, open GHunt Companion and copy its code.</li><li>Paste it here and tap Save.</li></ol>`;
}

document.addEventListener('submit', e => {
  if (e.target.id !== 'set-google-paste') return;
  e.preventDefault(); const f = e.target, v = f.encoded.value; f.encoded.value = ''; if (!v.trim()) return;
  busy(f.querySelector('[type=submit]'), async () => {
    try {
      const r = await A.googleIn(v);
      toast(r.connected ? 'Google signed in: email lookups are on' : r.message || 'Google didn’t accept that code. Copy it again.');
    } catch (err) { toast(err.message || 'Google didn’t accept that code. Copy it again.'); }
    if ($('#set-accounts')) accounts();
  }, 'Saving…');
});

// X lookups (under More): read-only accounts she made for this. What she pastes goes once to the server and the box is
// cleared; no answer carries a cookie or token back. Google's paste box is in its row above.
function lookups() {
  load($('#set-lookups'), 'Checking the lookups', A.lookups, d => {
    const x = d.x || {};
    $('#set-lookups').innerHTML = html`<div class="lookups">
      <div class="lookup"><div class="lookup-head">${brand('X', { size: 24 })}<b>X accounts</b>
          <span class="chip ${(x.accounts || []).length ? 'good' : 'grey'}">${(x.accounts || []).length ? `${x.accounts.length} added` : 'None added'}</span></div>
        ${x.message ? html`<p class="lookup-msg">${x.message}</p>` : ''}
        ${(x.accounts || []).length ? html`<ul class="lookup-list">${x.accounts.map(n => html`<li><span>${n}</span><button class="btn ghost" type="button" data-act="set-x-off" data-name="${n}">Remove</button></li>`)}</ul>` : ''}
        <form id="set-x" class="lookup-form x"><input name="name" placeholder="Name (optional)" aria-label="A name for this X account (optional)" autocomplete="off">
          <textarea name="cookies" rows="2" placeholder="auth_token=…; ct0=…" aria-label="The X account’s cookies" autocomplete="off" spellcheck="false"></textarea>
          <button class="btn primary" type="submit">Add</button></form>
        <p class="muted lookup-help">Use accounts you made for this; Hunt only reads with them. The Hunt Browser’s own X sign-in is used too.</p></div>
    </div>`.s;
    $('#set-x').addEventListener('submit', e => {
      e.preventDefault(); const f = e.target, v = f.cookies.value; if (!v.trim()) return;
      busy(f.querySelector('[type=submit]'), async () => {
        try { const r = await A.xIn(f.name.value.trim(), v); f.cookies.value = ''; toast(`X account ${r.name} added`); lookups(); }
        catch (err) { f.cookies.value = ''; toast(err.message || 'That cookie line didn’t work'); }
      }, 'Adding…');
    });
  });
}

Object.assign(actions, {
  'set-on': el => signIn(el.dataset.p),
  'set-google-off': el => busy(el, async () => { await A.googleOut(); await A.disconnect('google').catch(() => {}); toast('Google signed out'); accounts(); }),
  'set-x-off': el => busy(el, async () => { await A.xOut(el.dataset.name); toast(`${el.dataset.name} removed`); lookups(); }),
  'set-help': el => livepanel.open({ platform: el.dataset.p, tab: el.dataset.tab, note: el.dataset.why || `${NAMES[el.dataset.p]} wants a quick check. Tap through it and Hunt carries on.`, onClose: () => $('#set-accounts') && accounts() }),
  'set-off': el => busy(el, async () => { await A.disconnect(el.dataset.p); toast(`${NAME(el.dataset.p)} signed out`); accounts(); }),
});
