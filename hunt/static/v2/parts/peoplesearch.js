// People-search sites (hunt/peoplesearch.py). Hunt reads TruePeopleSearch, FastPeopleSearch, ThatsThem and IDCrawl
// itself: the card says what it took from each site, and from
// the people whose age fits, their towns, phones, emails and usernames become new things to search. A site that hits a
// human check goes on the Help Hunt list. By hand (open the site, paste or drop the page back) stays behind one link.
import { busy, html, toast } from '../core.js';
import { icon } from '../icons/index.js';
import { A } from '../api.js';

const KIND = [['location', 'Towns'], ['phone', 'Phones'], ['email', 'Emails'], ['username', 'Usernames']];
const people = n => `${n.toLocaleString('en-US')} ${n === 1 ? 'person' : 'people'}`;
const last = {}; // slug → the last page's result, kept while she moves around the case
const kinds = seeds => { const k = KIND.filter(([kind]) => (seeds || []).some(x => x.kind === kind)).map(([, l]) => l.toLowerCase());
  return k.length > 1 ? `${k.slice(0, -1).join(', ')} and ${k.at(-1)}` : k[0] || ''; };
// One line per site Hunt read: read [{site, listings, fitting, seeds?, status?: reading|done|human|failed}] (circle stores
// {site, listings, fitting} today: no seeds there means "not told", never "nothing new")
// shortcut: the status names are this card's guess until circle's automatic reader lands; done is assumed when absent.
const siteLine = r => {
  if (r.status === 'reading') return html`<li><span class="spinner"></span><span><b>${r.site}:</b> reading…</span></li>`;
  if (r.status === 'human') return html`<li class="wait"><span><b>${r.site}:</b> wants a quick check (Help Hunt above)</span></li>`;
  if (r.status === 'failed') return html`<li class="skipped"><span><b>${r.site}:</b> didn’t answer</span></li>`;
  const k = kinds(r.seeds);
  return html`<li><span><b>${r.site}:</b> ${r.fitting ? `${people(r.fitting)} whose age fits` : `${people(r.listings || 0)} listed, none whose age fits`}${k ? ` → searching their ${k}` : r.fitting && r.seeds ? ', nothing new to search' : ''}</span></li>`;
};

const taken = r => {
  const groups = KIND.map(([k, label]) => [label, r.seeds.filter(s => s.kind === k).map(s => s.value)]).filter(([, v]) => v.length);
  return html`<div class="ps-taken"><p><b>${r.site}:</b> ${people(r.listings)} on the page, ${r.fitting} whose age fits.
      ${r.seeds.length ? `Hunt is searching what they list.` : r.fitting ? 'Nothing new to search from them.' : 'Nothing taken: no listing fits their age.'}</p>
    ${groups.length ? html`<dl>${groups.map(([label, v]) => html`<dt>${label}</dt><dd>${v.join(', ')}</dd>`)}</dl>` : ''}</div>`;
};

// el: where the card goes; d: GET people-search ({links, read}); onJob(job): the search the paste started
export function peopleCard(el, slug, d, onJob) {
  const links = d?.links || [];
  if (!el || !links.length) { if (el) el.innerHTML = ''; return; }
  let site = links[0].site;
  const read = (d.read || []).filter(r => r.site);
  el.innerHTML = html`<div class="card ps-card">
    <h2 class="h2">People-search sites</h2>
    ${read.length ? html`<ul class="ps-auto">${read.map(siteLine)}</ul>` : html`<p class="muted">Hunt is reading them now.</p>`}
    <details class="ps-hand"${last[slug] ? ' open' : ''}><summary>Do it by hand</summary>
    <p class="muted">Open a site in your browser, then paste what the page shows here, or drop the saved page.</p>
    <div class="ps-sites">${links.map(l => html`<a class="btn big ps-site" href="${l.url}" target="_blank" rel="noopener noreferrer" data-site="${l.site}">${l.site} ${icon('external-link', { size: 16 })}</a>`)}</div>
    <form class="ps-form" id="ps-form">
      <label class="field"><span>Page from</span><select name="site">${links.map(l => html`<option>${l.site}</option>`)}</select></label>
      <label class="ps-drop" id="ps-drop"><textarea name="text" rows="5" placeholder="Paste what the page shows, or drop the saved page" spellcheck="false"></textarea>
        <input type="file" id="ps-file" accept=".html,.htm,.txt,.mhtml,text/html,text/plain" hidden></label>
      <div class="go-row"><label class="btn ghost" for="ps-file">Choose a saved page…</label><button class="btn primary big" type="submit">Read it</button></div>
    </form>
    <div id="ps-result">${last[slug] ? taken(last[slug]) : ''}</div></details>
  </div>`.s;
  const form = el.querySelector('#ps-form'), box = form.text, pick = form.site;
  el.querySelectorAll('.ps-site').forEach(a => a.addEventListener('click', () => { site = a.dataset.site; pick.value = site; }));
  const send = text => busy(form.querySelector('[type=submit]'), async () => {
    if (!text.trim()) { toast('Paste the page first, or drop the saved page'); return; }
    try {
      const r = await A.peoplePaste(slug, pick.value, text);
      last[slug] = { ...r, site: pick.value };
      box.value = '';
      el.querySelector('#ps-result').innerHTML = taken(last[slug]).s;
      if (r.job) onJob?.(r.job);
    } catch (err) { toast(err.message || 'Hunt couldn’t read that page'); }
  }, 'Reading…');
  form.addEventListener('submit', e => { e.preventDefault(); send(box.value); });
  const file = f => f && f.text().then(t => { box.value = ''; send(t); });
  el.querySelector('#ps-file').addEventListener('change', e => file(e.target.files[0]));
  const drop = el.querySelector('#ps-drop');
  drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('over'); file(e.dataTransfer.files[0]); });
}
