// Every request the app makes, in one place. With ?mock=1 in the address, mock.js answers instead (no server data),
// so the whole flow clicks through while the backend is still being built. A 404 from an endpoint not merged yet
// falls back to today's route where there is one; otherwise the screen shows the part that works.
import { api, follow as stream, toast } from './core.js';
import { fromChecklist, fromCircle, fromHits, fromOldResults, fromReel, withClueType } from './state.js';

export const MOCK = new URLSearchParams(location.search).has('mock');
let M; const mock = async () => (M ||= await import('./mock.js'));
const e = encodeURIComponent, C = slug => `/api/cases/${e(slug)}`;
// rank's search.asks(report): {id, kind, name, relation, minor, answer, label ("Possible spouse": the relation guess, so it is `said`), line, url, where, reasons: [{text, url}]}
const fromAsk = x => ({ ...x, minor: x.minor || x.possible_minor || false, kind: x.kind || 'relative', photo: x.photo || '', answer: x.answer ?? null,
  said: x.said || (x.label ? x.label[0].toLowerCase() + x.label.slice(1) : undefined),
  reasons: (x.reasons || []).length ? x.reasons.map(r => ({ where: x.where, ...r })) : [{ text: x.line || x.text || '', url: x.url, where: x.where, pics: x.pics }] });
const or404 = async (first, then) => { try { return await first(); } catch (err) { if (err.status === 404 || err.status === 405) return then(); throw err; } };
const post = (path, body) => api(path, { method: 'POST', body });
const viaMock = (name, fallback) => async (...a) => MOCK ? (await mock())[name](...a) : fallback(...a);

// needs_human from any job: the live sign-in panel opens itself (set by parts/livepanel.js)
export const hooks = { needsHuman: null };

const rawResults = viaMock('results', async slug => { const r = await api(`${C(slug)}/results`); return { ...(r.platforms ? fromChecklist(r.platforms) : fromOldResults(r)), running: r.running, subject: r.subject || '', same_name_records: r.same_name_records || [], asks: (r.asks || []).map(fromAsk) }; });
// The server's list of every kind of clue, read once: Map(type -> {type, group, label, means, source, direction, keeps, seen_as})
let clueMap = null;
let typeList = null, sourceList = null; // read once per page load; an older server without the routes answers empty lists, never an error
const clueTypes = () => typeList ||= viaMock('clueTypes', () => or404(() => api('/api/clue-types'), () => ({ types: [], groups: [], directions: {} })))().catch(e => { typeList = null; throw e; });
const sources = () => sourceList ||= viaMock('sources', () => or404(() => api('/api/sources'), () => ({ sources: [], counts: {}, total: 0 })))().catch(e => { sourceList = null; throw e; });
let sourceByName = null;
const sourceMap = () => sourceByName ||= sources().then(r => new Map((r.sources || []).map(s => [String(s.name).toLowerCase(), s])), e => { sourceByName = null; throw e; });
const clueKinds = () => clueMap ||= clueTypes().then(r => new Map((r.types || []).map(t => [t.type, t])), () => { clueMap = null; return new Map(); }); // an older server without the list: clues keep their own words
const results = async slug => { const [r, types] = await Promise.all([rawResults(slug), clueKinds()]);
  for (const p of r.platforms || []) for (const c of p.candidates || []) if (Array.isArray(c.ties)) c.ties = c.ties.map(t => withClueType(t, types));
  for (const a of r.asks || []) a.reasons = (a.reasons || []).map(x => withClueType(x, types));
  return r; };
export const A = {
  cases: viaMock('cases', () => api('/api/cases')),
  caseInfo: viaMock('caseInfo', slug => api(C(slug))),
  saveDetails: viaMock('saveDetails', (slug, body) => post(`${C(slug)}/details`, body)), // the claim's own fields: injury_date, limits, …
  intake: viaMock('intake', fileOrText => {
    if (typeof fileOrText === 'string') return post('/api/intake', { text: fileOrText });
    const form = new FormData(); form.append('file', fileOrText); return api('/api/intake', { method: 'POST', form });
  }),
  create: viaMock('create', body => api('/api/cases', { method: 'POST', body })),
  known: viaMock('known', slug => api(`${C(slug)}/subject-file`)),
  profileLines: viaMock('profileLines', slug => or404(() => api(`${C(slug)}/profile-lines`), () => ({}))), // {work, school, vehicles, hometown, area: [{id, text, decision: 'right'|null}], rejected: [{id, kind, text}]}: the report's sentences from their own posts, each ending " (url)."
  factCall: viaMock('factCall', (slug, id, decision) => post(`${C(slug)}/profile-lines`, { id, decision })), // her That's right ('right') / Not right ('not right') / undo (null)
  placeViewed: viaMock('placeViewed', (slug, body) => post(`${C(slug)}/places/viewed`, body)), // she opened a look at an address; her_words: her own line about what she saw
  idExtras: viaMock('idExtras', slug => or404(() => api(`${C(slug)}/id`), () => ({}))), // {locked, candidates (other records)}; any needs_human it carries is not shown: she gets no lookup list
  // her answer on the possible ID, saved on the case (ids): 'keep' or 'not it' -> the possible ID after it (the next best one, or {}); GET carries `decision`
  // her No on a "Hunt noticed" suggestion, saved on the case (steer e298a73): the investigator never digs that value -> {value, no: [all she declined]}
  suggestNo: viaMock('suggestNo', (slug, value) => post(`${C(slug)}/suggestions/no`, { value })),
  decidePossibleId: viaMock('decidePossibleId', (slug, decision) => post(`${C(slug)}/possible-id`, { decision })),
  possibleId: viaMock('possibleId', slug => or404(() => api(`${C(slug)}/possible-id`), () => ({}))), // one public licence or ID locked in for the case, or {}
  // dated aerial photographs of an address: POST fetches and keeps them (about 5 s) -> {views: [{address, date, source, quote, file}], kept};
  // GET lists what the case already keeps. 501: this copy has no aerial reader, so the button is not shown.
  aerial: viaMock('aerial', (slug, address) => post(`${C(slug)}/aerial`, { address })),
  aerials: viaMock('aerials', slug => api(`${C(slug)}/aerial`)),
  places: viaMock('places', slug => api(`${C(slug)}/places`)), // each address with Street View and the county's aerial viewer
  subjectFile: viaMock('subjectFile', (slug, r) => post(`${C(slug)}/subject-file`, r)), // what the TLO report said, kept on the case
  // the reference photo goes up as `files`, the field the server reads (add_reference)
  photo: viaMock('photo', (slug, file) => { const form = new FormData(); form.append('files', file); return api(`${C(slug)}/reference`, { method: 'POST', form }); }),
  search: viaMock('search', (slug, body) => post(`${C(slug)}/search`, body)),
  quickscan: viaMock('quickscan', body => post('/api/quickscan', body)), // {links, look_for: keys and typed text} → {slug, job, accounts, skipped}
  quickscanOptions: viaMock('quickscanOptions', () => api('/api/quickscan/options')),
  repull: viaMock('repull', slug => post(`${C(slug)}/repull`, {})), // History's Run again on a MediaPuller case: the same accounts and start date → {job}
  pull: viaMock('pull', body => post('/api/pull', body)), // Get their media: {links, since} → {slug, job, accounts, skipped}
  towns: viaMock('towns', q => api(`/api/towns?q=${encodeURIComponent(q)}`)), // {towns}: which names are US towns (offline table)
  stills: viaMock('stills', slug => api(`${C(slug)}/stills`)),
  investigate: viaMock('investigate', slug => post(`${C(slug)}/investigate`, {})), // {job}: a MediaPuller case goes to the AI Investigator
  removeCase: viaMock('removeCase', slug => post(`${C(slug)}/delete`, { confirm: slug, reason: 'removed from MediaPuller' })), // to the Trash // {since, stills: [{post_id, item, of, kind, file, posted_at, platform, handle, url}]}
  frame: viaMock('frame', (slug, b) => post(`${C(slug)}/frame`, b)), // {post_id, item, t}: the frame the document shows
  picked: viaMock('picked', (slug, ids) => ids ? post(`${C(slug)}/picked`, { posts: ids }) : api(`${C(slug)}/picked`)), // {posts: [id] | null, since}
  results: slug => results(slug), // every tie and reason carries its kind's label, group and icon from the server's clue list
  clueTypes: () => clueTypes(), // {types: [{type, group, label, means, source, direction, icon, keeps, seen_as}], groups: [12 in order], directions}, read once; empty on a server without the list
  clueKinds: () => clueKinds(), // the same as a Map by type, read once
  sources: () => sources(), // {sources: [{name, label, group, holds, record_kind, state, county, site, sites, access, via, kinds, what}], counts, total} as the server sends it, read once; empty on a server without the list
  sourceMap: () => sourceMap(), // the same rows as a Map by lower-cased name, read once
  coverage: viaMock('coverage', slug => api(`${C(slug)}/coverage`)), // {pairs, asked, found, failed, never, left_out: [names], untried: [{source, kind, seed, status}], routes_left: []}
  // her answer on a possible relative or other name: yes true, no false, and null takes a confirmed one back ("i should be
  // able to remove a confirmed clue if i realize i was wrong", the owner 2026-12-05). -> {started, found, moved, job}: follow the job, then re-read results
  answerAsk: viaMock('answerAsk', (slug, a, yes) => post(`${C(slug)}/asks/${encodeURIComponent(a.id)}`, { answer: yes == null ? 'unsure' : yes ? 'yes' : 'no' })),
  // "Not right" on one clue line of an account ({url, type, quote} as the clue carries them), and its undo. Re-read results after either.
  clueOff: viaMock('clueOff', (slug, clue, undo) => post(`${C(slug)}/clues/off`, { url: clue.url, type: clue.type, quote: clue.quote, ...(undo ? { undo: true } : {}) })),
  // take back an answer (or a skip) she gave to Hunt's question -> {id, status: 'undone', removed: [...]}: starts no job, so re-read the question and the results after
  undoQuestion: viaMock('undoQuestion', (slug, id) => post(`${C(slug)}/question`, { id, undo: true })),
  // → {decision, moved: [{url, from, to, why}], following, job?}: a yes re-ranks at once and starts the follow-up from that account
  decide: viaMock('decide', (slug, url, decision, face) => post(`${C(slug)}/decisions`, { url, decision: decision === 'not them' ? 'not him' : decision === 'them' ? 'him' : 'unsure', ...(face ? { face_shown: true } : {}) })),
  question: viaMock('question', slug => or404(() => api(`${C(slug)}/question`), () => ({ question: null, answered: [] }))), // the one thing Hunt asks her: {question: {id, text, kind, options, about} | null, answered: [{id, text (may be null), answer, added, status}] newest first}
  answerQuestion: viaMock('answerQuestion', (slug, body) => post(`${C(slug)}/question`, body)), // {id, answer} or {id, dismiss: true} -> {status, added[]}
  // Steering a search: add a clue she typed (or one Hunt noticed, with the account it came from), then search again, or stop
  pageShot: viaMock('pageShot', (slug, url) => post(`${C(slug)}/account/shot`, { url })), // → {shot}: a picture of that find's page, the one the search kept or taken now (logged out)
  addSeeds: viaMock('addSeeds', (slug, seeds, from) => post(`${C(slug)}/seeds`, from ? { seeds, from } : { seeds })),
  suggestions: viaMock('suggestions', async slug => (await or404(() => api(`${C(slug)}/suggestions`), () => ({ suggestions: [] }))).suggestions || []), // [{value, kind, why, source_url}]
  stop: viaMock('stop', job => post(`/api/jobs/${e(job)}/cancel`, {})),
  trail: viaMock('trail', slug => api(`${C(slug)}/trail`)),
  account: viaMock('account', (slug, url) => api(`${C(slug)}/account?url=${e(url)}`)), // {info: [[label, value]], sources: [], shot}
  shot: (slug, url) => post(`${C(slug)}/account/shot`, { url }),
  live: viaMock('live', slug => api(`${C(slug)}/live`)),
  collectState: slug => api(`${C(slug)}/collect`), // per account: posts, media, and `filling` while Instagram reads in the background
  collect: viaMock('collect', slug => or404(() => post(`${C(slug)}/collect`, {}), () => post(`${C(slug)}/scan`, {}))),
  reel: viaMock('reel', async (slug, q) => fromReel(await api(q ? `${C(slug)}/reel/search?q=${e(q)}&limit=500` : `${C(slug)}/reel?limit=500`))), // a 300-video account fits
  kept: viaMock('reel', async (slug, q) => fromHits(slug, (await api(`${C(slug)}/posts`)).hits, q)),
  hit: viaMock('hit', (slug, id, status) => post(`${C(slug)}/hits/${e(id)}`, { status })),
  sentence: viaMock('sentence', (slug, id, text) => post(`${C(slug)}/hits/${e(id)}/sentence`, { text })),
  posts: viaMock('posts', slug => api(`${C(slug)}/posts`)),
  mentions: viaMock('mentions', slug => api(`${C(slug)}/mentions`)), // {ran_at, queries, mentions, name_and_city, name_only}
  mentionsRun: viaMock('mentionsRun', slug => post(`${C(slug)}/mentions`, {})), // → {job}
  mentionKeep: viaMock('mentionKeep', (slug, url, keep) => post(`${C(slug)}/mentions/keep`, { url, keep })),
  // People they know (Beta): {job}. circleStart saves what she typed and searches from it; familyStart searches the relatives on file
  circleStart: viaMock('circleStart', (slug, known) => post(`${C(slug)}/circle`, { known })),
  familyStart: viaMock('familyStart', slug => post(`${C(slug)}/family`)),
  circle: viaMock('circle', async slug => fromCircle(await or404(() => api(`${C(slug)}/circle`), () => api(`${C(slug)}/people`)))),
  startDownload: viaMock('startDownload', slug => post(`${C(slug)}/download`, {})),
  startSummary: viaMock('startSummary', slug => post(`${C(slug)}/accounts-summary`, {})), // the report from the chosen accounts alone, no kept posts → {job}
  settings: viaMock('settings', () => api('/api/settings')),
  saveSettings: viaMock('saveSettings', body => post('/api/settings', body)),
  logo: viaMock('logo', file => { const form = new FormData(); form.append('file', file); return api('/api/settings/logo', { method: 'POST', form }); }),
  accounts: viaMock('accounts', async () => { const r = await api('/api/accounts'); return Array.isArray(r) ? r : r.accounts || []; }),
  connect: viaMock('connect', (platform, body) => post(`/api/accounts/${e(platform)}/connect`, body)), // {username, password} → {status: connected|code|human|wrong, handle, message, tab}
  connectCode: viaMock('connectCode', (platform, code) => post(`/api/accounts/${e(platform)}/connect/code`, { code })),
  disconnect: viaMock('disconnect', platform => post(`/api/accounts/${e(platform)}/disconnect`, {})),
  // Google and X lookups (hunt/api2/lookups.py): read-only, never a cookie or token in an answer.
  lookups: viaMock('lookups', () => api('/api/lookups')), // {google: {installed, connected, message}, x: {installed, accounts, message}}
  googleIn: viaMock('googleIn', encoded => post('/api/lookups/google', { encoded })),
  googleOut: viaMock('googleOut', () => post('/api/lookups/google/disconnect', {})),
  xIn: viaMock('xIn', (name, cookies) => post('/api/lookups/x', { name, cookies })),
  xOut: viaMock('xOut', name => post(`/api/lookups/x/${e(name)}/remove`, {})),
  browserOpen: viaMock('browserOpen', platform => post('/api/browser/tabs', { platform })),
  browserTabs: viaMock('browserTabs', () => api('/api/browser/tabs')), // {tabs, paused: {site: {reason, tab, since}}}: what waits on her
  browserInput: viaMock('browserInput', (tab, ev) => post(`/api/browser/${e(tab)}/input`, ev)),
  browserClose: viaMock('browserClose', tab => post(`/api/browser/${e(tab)}/close`, {})),
  // JSON with the file as a data: URL: the app guard lets only JSON through to /api/sanitize today (hunt/app.py:128)
  sanitize: viaMock('sanitize', async file => post('/api/sanitize', { filename: file.name, file: await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = () => no(r.error); r.readAsDataURL(file); }) })), // → {name, url, removed, by_kind, notes}
  reportOptions: viaMock('reportOptions', (slug, b) => b ? post(`${C(slug)}/report-options`, b) : api(`${C(slug)}/report-options`)), // {preserve_videos, person_word}
  next: viaMock('next', slug => api(`${C(slug)}/next`)), // the detective: {note, moves: [{text, status, found, at}], updated}
  // People-search sites she opens herself (circle acdce3f): {links: [{site, url}], read: [{site, listings, fitting}]}; a pasted page → {listings, fitting, seeds, job?}
  peopleSearch: viaMock('peopleSearch', slug => or404(() => api(`${C(slug)}/people-search`), () => ({ links: [], read: [] }))),
  captures: viaMock('captures', slug => or404(() => api(`${C(slug)}/captures`), () => ({ captures: [] }))), // pages she captured with the extension, newest first; a people-search page carries people_search: {addresses, relatives, possible, agreed, agreed_by, seeds}
  peoplePaste: viaMock('peoplePaste', (slug, site, text) => post(`${C(slug)}/people-search`, { site, text })),
  watchDue: viaMock('watchDue', () => api('/api/watch/due')), // {count, changed, line, cases: [{slug, label, every, next, due, changed, news}]}
  watchSeen: viaMock('watchSeen', slug => post(`${C(slug)}/alerts/seen`, {})), // the case's news has been looked at
  watch: viaMock('watch', slug => api(`${C(slug)}/watch`)), // {on, every_days, next, last}
  setWatch: viaMock('setWatch', (slug, days) => post(`${C(slug)}/watch`, days ? { on: true, every_days: days } : { on: false })),
  keepAccounts: viaMock('keepAccounts', slug => api(`${C(slug)}/keep-account`)), // {from_default, accounts: [{url, site, handle, posts, keep, from}]}
  keepAccount: viaMock('keepAccount', (slug, url, keep, from) => post(`${C(slug)}/keep-account`, from ? { url, keep, from } : { url, keep })), // from: YYYY-MM-DD, on or after
  useTemplate: viaMock('useTemplate', (kind, url) => post(`${url}/template`, { kind })), // url: the sanitize answer's; → {kind, title, headings, synopsis_sample}
  reportKind: viaMock('reportKind', (slug, kind) => kind ? post(`${C(slug)}/report-kind`, { kind }) : api(`${C(slug)}/report-kind`)), // {kind, kinds: [{id, title}]}
  feedback: viaMock('feedback', body => post('/api/feedback', body)),
  reportUrl: slug => MOCK ? 'mock-report.html' : `${C(slug)}/report.html?view=1`,
  downloads: slug => MOCK ? [] : [`${C(slug)}/download.zip`, `${C(slug)}/report.pdf`],
};

// A job's events (search, collect). needs_human opens the live panel wherever she is.
export function follow(job, onEvent, onerror) {
  const each = ev => {
    if (ev.type === 'needs_human' || ev.type === 'human_cleared') hooks.needsHuman?.(ev);
    // {type: 'notice', message, at}: a short heads-up ("Hunt's models are starting up"); a replayed old job shows none
    if (ev.type === 'notice' && Date.now() / 1000 - (ev.at || 0) < 60) toast(ev.message, 6000);
    onEvent(ev);
  };
  if (MOCK) { let stop = false; mock().then(m => m.job(job, ev => !stop && each(ev))); return { close: () => { stop = true; } }; }
  return stream(`/api/jobs/${e(job)}/events`, each, onerror);
}
export function frames(tab, onFrame) { // the live panel's picture: SSE of {data: base64 JPEG, w, h, url} (hunt/api2/browser.py)
  if (MOCK) { let stop = false; mock().then(m => m.frames(tab, f => !stop && onFrame(f))); return { close: () => { stop = true; } }; }
  return stream(`/api/browser/${e(tab)}/stream`, onFrame, null, { keep: true });
}
