// The router. Three screens in order (Who → Are these them? → The case) plus Settings; each exports render(params).
//   #/                          Hunt: who are we looking for
//   #/fetch                     Fetch: two choices, AI Investigator or MediaPuller
//   #/fetch/ai                  AI Investigator: pick a case or paste profile links
//   #/tool/media[/{slug}[/{job}]] MediaPuller: links or @handles, a start date, dated stills to tick, the document
//   #/tool/{key}                One of Hunt's other one-off tools (clean)
//   #/history                   History: every case
//   #/case/{slug}/check[/{job}]  Are these them? (a running search's job id rides in the address, so a reload keeps it)
//   #/case/{slug}[/{tab}[/{job}]] The case: reel, posts, people, report
//   #/settings                  Settings
//   #/settings/connect/{site}   Settings with that site's sign-in open: one link for a first sign-in
import { fail, leave, toast } from './core.js';
import * as who from './screens/who.js';
// Only the first screen's code comes with the page. The other screens (about half of all the script) are fetched the
// first time she opens one, and warmed in the background a moment after the first screen is up so a click never waits.
const SCREENS = { who: () => who, check: () => import('./screens/check.js'), kase: () => import('./screens/case.js'), settings: () => import('./screens/settings.js'),
  history: () => import('./screens/history.js'), media: () => import('./screens/media.js'), fetchPick: () => import('./screens/fetch.js') };
import { A } from './api.js';
import * as assistant from './parts/assistant.js';
import * as feedback from './parts/feedback.js';
import * as livepanel from './parts/livepanel.js';
import * as dither from './parts/dither.js';

function route() {
  const p = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  if (p[0] === 'case' && p[1]) return p[2] === 'check' ? { screen: 'check', params: { slug: p[1], job: p[3] } } : { screen: 'kase', params: { slug: p[1], tab: p[2] || 'reel', job: p[3] } };
  if (p[0] === 'settings') return { screen: 'settings', params: { connect: p[1] === 'connect' ? p[2] : null } };
  if (p[0] === 'history') return { screen: 'history', params: {} };
  if (p[0] === 'fetch' && !p[1]) return { screen: 'fetchPick', params: {} };
  if (p[0] === 'tool' && p[1] === 'media') return { screen: 'media', params: { slug: p[2], job: p[3] } }; // MediaPuller
  return { screen: 'who', params: { fetch: p[0] === 'fetch', tool: p[0] === 'tool' ? p[1] : null } }; // Fetch's first screen is the same form in its paste-profiles mode
}
let shown = 0; // screens drawn so far: the first one leaves focus where the browser put it
async function render() { // stale(): she moved on while this screen was loading, so it mustn't draw over the new one
  const { screen: key, params } = route(), at = location.hash;
  if ((key === 'kase' || key === 'check') && params.slug) try { localStorage.setItem(`hunt.at.${params.slug}`, `#/case/${encodeURIComponent(params.slug)}/${key === 'check' ? 'check' : params.tab}`); } catch { /* private mode: History opens the case at its start */ } // where she is in each case, so History brings her back there (the job id is left out: it ends)
  leave(); for (const a of ['data-live', 'data-still', 'data-start']) document.body.removeAttribute(a);
  dither.pulse(); // a screen opens: one ring through the background
  document.querySelectorAll('dialog.sheet').forEach(d => d.close()); // a sheet belongs to the screen it opened on
  try { const screen = await SCREENS[key](); if (location.hash !== at) return; await screen.render({ ...params, stale: () => location.hash !== at }); }
  catch (e) { // the screen's own code or its first read didn't arrive (Hunt restarting, the connection gone): say so in the page, with a way to try again, never a blank screen
    console.error(e); if (location.hash !== at) return;
    const lost = !e?.status && /import|module|fetch|network|load/i.test(e?.message || '');
    if (!lost && document.querySelector('#main')?.children.length) return fail(e); // the screen is up and one part failed: a quiet line is enough
    document.getElementById('app').innerHTML = `<div class="shell"><main class="main" id="main" tabindex="-1"><div class="oops" role="alert"><p>${lost ? 'Hunt isn’t answering right now.' : 'Hunt couldn’t open this screen.'} <span>${lost ? 'It may be restarting. Your work is saved.' : 'Try again in a moment.'}</span></p><button class="btn" type="button" id="oops-again">Try again</button> <a class="btn ghost" href="#/">Back to the start</a></div></main></div>`;
    document.getElementById('oops-again').addEventListener('click', render);
  }
  if (location.hash !== at) return;
  // keyboard and screen reader: the tab is named for the screen, and focus starts at its content, not back at the logo
  const name = (document.querySelector('#case-name')?.textContent.trim() || document.querySelector('#main h1:not(#who-title)')?.textContent || '').trim().replace(/\s+/g, ' '); document.title = name ? `${name} · Hunt` : 'Hunt';
  if (shown++ && document.activeElement === document.body) document.getElementById('main')?.focus({ preventScroll: true });
}
window.addEventListener('hashchange', render);
setTimeout(() => { for (const k of Object.keys(SCREENS)) Promise.resolve(SCREENS[k]()).catch(() => {}); }, 2500); // warm the rest once the first screen has settled
render();
A.watchDue().then(w => { if ((w.cases || []).some(c => c.changed)) document.body.dataset.news = '1'; }).catch(e => { if (e?.signedOut) toast(e.message); }); // signed out: said as the page loads, not only at her first click // a watched case changed: a dot on History
assistant.mount();
feedback.mount();
livepanel.mount();
dither.mount();
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js', { scope: './' }).catch(() => { /* not served yet: still a web page */ });
