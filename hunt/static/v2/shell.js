// The floating pill nav every screen sits under, the back button, and the logo.
import { api, html, raw } from './core.js';
import { icon } from './icons/index.js';
import { A, MOCK } from './api.js';

// The new mark. Each copy needs its own mask id.
// Hunt's mark: the dog from the opening (icons/hound.png) in Hunt's pink, drawn as a mask so it takes any colour
export const logo = (size = 26, color = 'var(--hunt-text)') => { size = String(size).replace(/[^\d%]/g, ''); return raw(`<span aria-hidden="true" style="display:block;width:${size}px;height:${size}px;background:${color};-webkit-mask:url(${new URL('./icons/hound.png', import.meta.url).href}) center/contain no-repeat;mask:url(${new URL('./icons/hound.png', import.meta.url).href}) center/contain no-repeat"></span>`); };

// The guide: the four steps of a case, in the top bar on every screen. Inside a case each is a link; before one
// exists only "Who" is live. The current step is marked; the ones before it show a tick.
const STEPS = [['who', 'Who'], ['check', 'Accounts'], ['reel', 'Footage'], ['report', 'Report']];
// Who inside a case is that case's own facts (#/case/{slug}/who), never an empty Hunt form that leaves the case
const stepHref = (k, slug) => k === 'who' && !slug ? '#/' : slug ? `#/case/${encodeURIComponent(slug)}/${k}` : '';
const steps = (slug, step) => { const at = STEPS.findIndex(s => s[0] === step);
  return html`<ol class="steps" id="steps" aria-label="Steps">${STEPS.map(([k, label], i) => { const href = stepHref(k, slug), cls = `step ${i === at ? 'on' : i < at ? 'done' : ''}`;
    const inner = html`<i>${i < at ? icon('check', { size: 14 }) : i + 1}</i><span>${label}</span>`;
    return html`<li>${href ? html`<a class="${cls}" data-step="${k}" href="${href}" ${i === at ? raw('aria-current="step"') : ''}>${inner}</a>` : html`<span class="${cls} off" data-step="${k}">${inner}</span>`}</li>`; })}</ol>`; };
// The case screen switches between Footage and Report without redrawing the frame
export function setStep(step) { const at = STEPS.findIndex(s => s[0] === step);
  document.querySelectorAll('#steps .step').forEach((el, i) => { el.classList.toggle('on', i === at); el.classList.toggle('done', i < at); el.querySelector('i').innerHTML = i < at ? icon('check', { size: 14 }).s : String(i + 1); }); }

// The three areas. A case's Accounts screen belongs to Hunt; everything after it (footage, report) to Fetch.
const AREAS = [['hunt', 'Hunt', '#/'], ['fetch', 'Fetch', '#/fetch'], ['history', 'History', '#/history']];
const area = () => { const p = location.hash.replace(/^#\/?/, '').split('/'); return p[0] === 'case' ? (p[2] === 'check' ? 'hunt' : 'fetch') : p[0] === 'tool' && p[1] === 'media' ? 'fetch' : ['fetch', 'history', 'settings'].includes(p[0]) ? p[0] : 'hunt'; }; // MediaPuller is Fetch's; other tool pages are Hunt's

// Under the gear: the one-off tools, then Settings. It closes on a click anywhere else and when a link in it is followed.
// No username or profile-link tools: the main box checks both itself
const MENU = [['#/tool/media', 'MediaPuller', 'video'], ['#/tool/clean', 'Clean a document', 'file-text'], [''], ['#/settings', 'Settings', 'settings'], ['/api/help/guide.pdf', 'Help', 'external-link']]; // Help: the investigator's guide, a PDF the server sends; it opens in its own tab so the app stays where it is
document.addEventListener('keydown', e => { if (e.key !== 'Escape') return; for (const m of document.querySelectorAll('details.menu[open]')) { m.open = false; m.querySelector('summary').focus(); } });
document.addEventListener('keydown', e => { if (e.key !== 'Escape' || e.defaultPrevented) return; const d = document.activeElement?.closest?.('details[open]:not(.menu)'); if (!d || d.closest('dialog')) return; d.open = false; d.querySelector(':scope > summary')?.focus(); }); // Escape folds the open section she's in (Other records, Keep since a date) and leaves her on its title; a sheet's own Escape is the sheet's // Escape closes a menu and hands focus back to its button
document.addEventListener('click', e => { if (e.target.closest('a.skip')) { e.preventDefault(); document.getElementById('main')?.focus(); } });
document.addEventListener('click', e => { for (const m of document.querySelectorAll('details.menu[open]')) if (!m.contains(e.target) || e.target.closest('a')) m.open = false; });
// page(content, { back, slug, step, label }): every screen's frame. back: where the back button goes (none on an area's
// first screen). slug + step: inside a case, a strip under the top bar carries the case's name (#case-name, filled in
// by the screen), its facts (#case-facts) and the four steps with this one marked.
export const page = (content, { back, slug, step, label = '' } = {}) => html`<div class="shell"><a class="sr skip" href="#main">Skip to content</a>
  <header class="top"><div class="top-in">
    <a class="nav-logo" href="#/" aria-label="Hunt, start a search">${logo()}<span>hunt</span></a>
    <nav class="areas" aria-label="Hunt">${AREAS.map(([k, label, href]) => html`<a class="area ${k === area() ? 'on' : ''}" data-k="${k}" href="${href}" ${k === area() ? raw('aria-current="page"') : ''}>${label}</a>`)}</nav>
    ${jobsPill()}
    <details class="menu top-right"><summary class="icon-btn ${area() === 'settings' ? 'on' : ''}" aria-label="Tools and settings" title="Tools and settings">${icon('settings', { size: 20 })}</summary>
      <div class="menu-pop" role="menu">${MENU.map(([href, label, ic]) => href ? html`<a role="menuitem" href="${href}" ${href.startsWith('/api/') ? raw('target="_blank" rel="noopener"') : ''}>${icon(ic, { size: 18, opacity: .6 })}${label}</a>` : html`<hr>`)}</div></details>
  </div></header>
  ${slug || back ? html`<div class="casebar ${slug ? '' : 'solo'}"><div class="casebar-in">${back ? html`<a class="back" href="${back}" aria-label="Back" title="Back">${icon('arrow-left', { size: 20 })}${slug ? '' : html`<span>Back</span>`}</a>` : ''}
    <span class="case-name" id="case-name" role="${slug ? 'heading' : 'presentation'}" aria-level="1">${label}</span><span class="case-facts" id="case-facts"></span>${slug ? steps(slug, step) : ''}</div></div>` : ''}
  <main class="main" id="main" tabindex="-1">${content}</main></div>`;

// What's running (GET /api/jobs/running), in a quiet pill beside the gear: a ring (pink, or turning when there are no
// counts yet), "2 running" when there's more than one, and under it each job's case, step, View and Cancel. Polled every
// 5 s while the tab is visible; the pill is drawn from the last answer, so a screen change doesn't make it blink.
let jobs = [];
const pct = j => j.total ? Math.round(100 * j.done / j.total) : null;
const ring = p => raw(`<svg class="jr ${p == null ? 'spin' : ''}" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8"/><circle class="on" cx="10" cy="10" r="8" pathLength="100" stroke-dasharray="${p == null ? '28 100' : `${Math.max(p, 4)} 100`}"/></svg>`);
const KIND = { search: 'Finding accounts', follow: 'Reading accounts', collect: 'Getting posts', scan: 'Reviewing footage', recheck: 'Checking again', circle: 'Family and friends', detective: 'AI Investigator', mentions: 'Web mentions', download: 'Making the report', update: 'Making the update', 'accounts summary': 'Accounts summary', watch: 'Watching' };
const view = j => j.pull ? `#/tool/media/${encodeURIComponent(j.slug)}/${encodeURIComponent(j.id)}`
  : `#/case/${encodeURIComponent(j.slug)}/${{ search: 'check', follow: 'check', circle: 'check', download: 'report', update: 'report', 'accounts summary': 'report' }[j.kind] || 'reel'}/${encodeURIComponent(j.id)}`;
function jobsInner() {
  const counted = jobs.filter(j => pct(j) != null), all = counted.length ? Math.round(counted.reduce((t, j) => t + pct(j), 0) / counted.length) : null;
  const one = jobs.length === 1 ? pct(jobs[0]) : all;
  return html`<summary class="jobs-pill" aria-label="${jobs.length} running" title="What's running">${ring(one)}<span>${jobs.length > 1 ? `${jobs.length} running` : one != null ? `${one}%` : 'Running'}</span></summary>
  <div class="menu-pop jobs-pop" role="menu">${jobs.map(j => html`<div class="job">${ring(pct(j))}<div class="job-t"><b>${j.label}</b><span>${KIND[j.kind] || j.kind} · ${j.state === 'cancelled' ? 'Stopping' : j.stage}${pct(j) != null ? ` · ${pct(j)}%` : ''}</span></div>
    <a href="${view(j)}">View</a><button type="button" data-act="job-cancel" data-id="${j.id}" ${j.state === 'cancelled' ? raw('disabled') : ''}>Cancel</button></div>`)}</div>`;
}
function jobsPill() { return html`<details class="menu jobs" id="jobs" ${jobs.length ? '' : raw('hidden')}>${jobs.length ? jobsInner() : ''}</details>`; }
async function pollJobs() {
  if (MOCK || document.hidden) return;
  try { jobs = (await api('/api/jobs/running')).jobs || []; } catch { return; } // signed out or the server restarting: next tick
  const el = document.getElementById('jobs'); if (!el) return;
  if (!jobs.length) { el.open = false; el.hidden = true; el.innerHTML = ''; return; }
  const open = el.open; el.hidden = false; el.innerHTML = jobsInner().s; el.open = open; // the dropdown stays open across ticks
}
setInterval(pollJobs, 5000);
document.addEventListener('visibilitychange', pollJobs);
window.addEventListener('hashchange', () => setTimeout(pollJobs, 800)); // a screen that just started a job: show it soon
document.addEventListener('click', async e => { const b = e.target.closest('[data-act="job-cancel"]'); if (!b) return;
  b.disabled = true; b.textContent = 'Stopping'; try { await A.stop(b.dataset.id); } catch { /* it had already finished */ } pollJobs(); });
pollJobs();
