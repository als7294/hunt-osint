// Pure helpers the screens share: words for scores, counts, ranking, the search's combined text. No DOM here, so
// test_v2_live.py runs it under node.

export const MAIN = ['instagram', 'facebook', 'x', 'tiktok', 'threads', 'linkedin', 'snapchat', 'youtube'];
export const NAMES = { instagram: 'Instagram', facebook: 'Facebook', x: 'X', tiktok: 'TikTok', threads: 'Threads', linkedin: 'LinkedIn', snapchat: 'Snapchat', youtube: 'YouTube' };

// A score (0-1 or 0-100) in plain words: never a percentage, and never a statement that the account is theirs.
export function likeness(score) {
  if (score == null) return { text: 'Not checked yet', tone: 'grey' };
  const s = score > 1 ? score / 100 : score;
  return s >= 0.7 ? { text: 'Strong fit', tone: 'good' } : s >= 0.4 ? { text: 'Possible fit', tone: 'amber' } : { text: 'Weak fit', tone: 'grey' };
}

export const STATUS = { found: 'Found', several: 'A few to check', private: 'Private', none: 'Not found', off: 'Switched off', not_checked: 'Not checked yet' };

// Every candidate across platforms, best first: confirmed, then undecided by score, then the ones she ruled out.
export function ranked(platforms) {
  const host = u => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch { return 'Other site'; } };
  const all = (platforms || []).flatMap(p => (p.candidates || []).map(c => ({ ...c, platform: p.key, platformName: p.key === 'other' ? host(c.url) : p.name || NAMES[p.key] || p.key })));
  const rank = c => c.confirmed === true || c.decision === 'him' ? 0 : c.confirmed === false || c.decision === 'not him' ? 2 : 1;
  return all.sort((a, b) => rank(a) - rank(b) || (b.score ?? -1) - (a.score ?? -1));
}

// The main eight first in their order, then "Other sites".
export function grouped(platforms) {
  const by = new Map((platforms || []).map(p => [p.key, p]));
  const main = MAIN.map(k => by.get(k) || { key: k, name: NAMES[k], status: 'not_checked', candidates: [] });
  return { main, other: (platforms || []).filter(p => !MAIN.includes(p.key)) };
}

// "Checked 5 of 8 sites · 7 possible accounts · 1 confirmed"
export function progress(platforms, running) {
  const { main, other } = grouped(platforms), all = [...main, ...other];
  const done = all.filter(p => p.status && p.status !== 'not_checked').length, cands = ranked(platforms);
  const yes = cands.filter(c => c.confirmed === true).length;
  const parts = [running ? `Checked ${done} of ${all.length} sites` : `${done} of ${all.length} sites checked`,
    many(cands.length, 'possible account')];
  if (yes) parts.push(`${yes} chosen`);
  return { text: parts.join(' · '), fraction: all.length ? done / all.length : 0, confirmed: yes };
}

// What ties this account to the person, in words about THIS account: [{kind, for, strong, text, url}]. The server's own
// ties when it sends them (search._entry); until then, worked out here from what the page shows against the accounts she
// confirmed and the name she typed. `for: false` counts against; a handle alone is said once, last.
const CLUE = { face: 'The face matches your photo', photo: 'Same profile picture as another possible account', email: 'Tied to the email you gave', phone: 'Lists the phone number you gave',
  relative: 'Tied to a relative', circle: 'People around them follow it', employer: 'Names the employer you gave', birth_year: 'Shows the birth year you gave',
  dob: 'Shows the birth date you gave', link: 'Linked from another possible account', ai_link: 'Reads like the same person', described: 'Mentions something you described' };
const STRONG = new Set(['face', 'photo', 'email', 'phone', 'link', 'post']);
const flat = s => String(s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
export function ties(c, anchors = [], subject = '') {
  if (Array.isArray(c.ties)) return c.ties.map(tidy).filter(Boolean);
  const out = [], a = anchors.find(x => x.url !== c.url), name = flat(c.name), words = s => String(s || '').toLowerCase().match(/[a-z]{3,}/g) || [];
  if (c.confirmed === true) out.push({ kind: 'yes', for: true, text: 'You said this one is them' });
  for (const k of c.clues || []) {
    const place = String(k.quote || '').match(/^(?:bio says )?'([^']+)'/);
    if (CLUE[k.type]) out.push({ kind: k.type, for: true, strong: STRONG.has(k.type), text: CLUE[k.type], url: k.url, quote: k.quote });
    else if (k.type === 'place') out.push({ kind: 'place', for: true, text: `The page mentions ${place ? place[1] : 'their area'}`, url: k.url });
  }
  if (name && name !== flat(c.handle)) { // a page whose "name" is just its handle says nothing
    const known = [subject, a?.name].filter(Boolean), same = known.find(n => flat(n) === name);
    if (same) out.push({ kind: 'name', for: true, short: same === subject ? 'The name you typed' : `Same name as their ${a.platformName}`, text: same === subject ? `The page's name is ${c.name}, the name you typed` : `Same name as their ${a.platformName}: ${c.name}` });
    else if (subject && !words(c.name).some(w => [...words(subject), ...words(a?.name), ...words(a?.handle)].some(v => v.includes(w) || w.includes(v))))
      out.push({ kind: 'name', for: false, short: `Name is ${c.name}, not ${subject}`, text: `The page's name is ${c.name}, not ${subject}` });
  }
  if (a && c.handle && flat(c.handle) === flat(a.handle)) out.push({ kind: 'handle', for: true, short: `Same handle as their ${a.platformName}`, text: `Same handle as their ${a.platformName}: @${c.handle}` });
  if (!out.length) out.push({ kind: 'none', for: null, short: c.photo || c.bio || c.name ? 'Nothing matches yet' : 'Nothing to compare', text: c.photo || c.bio || c.name ? 'Came up in the search; nothing on the page matches yet' : 'Nothing on this page to compare: no picture, no name, no bio' });
  return out.sort((x, y) => !!y.strong - !!x.strong || (x.kind === 'handle') - (y.kind === 'handle'));
}
// The server's tie as she should read it: no counts in brackets, the name match in her terms, and nothing about how rare
// the handle she typed is (that is about her search, not this account).
function tidy(t) {
  let text = String(t.text || '').replace(/\s*\((?:taken on [^)]*|judged by [^)]*|read as [^)]*|almost certain)\)/g, '').trim(), short = t.short;
  if (/^username '[^']*' is (?:rare|fairly distinctive|common)/i.test(text)) return null;
  const name = text.match(/^name '([^']+)' matches '[^']+'$/i);
  if (name) { text = `The page's name is ${name[1]}, the name you typed`; short = 'The name you typed'; }
  return { ...t, text: text.replace(/^./, c => c.toUpperCase()), short };
}

// 'set' (Hunt thinks it's one of theirs), 'maybe' (something for it) or 'no'. The server's own tier when it sends one.
export function tier(c, anchors, subject) {
  if (c.confirmed === true) return 'set';
  if (c.tier) return c.tier;
  const t = ties(c, anchors, subject), yes = new Set(t.filter(x => x.for).map(x => x.kind)), tone = likeness(c.score).tone;
  return tone === 'good' && yes.size >= 2 && !t.some(x => x.for === false) ? 'set' : tone !== 'grey' ? 'maybe' : 'no';
}
// Under a name: the profile's own numbers and place, then the two things that tie it (the bio has its own line).
export const blurb = (c, anchors, subject) => [...(c.facts || []), ...ties(c, anchors, subject).filter(t => t.kind !== 'yes').slice(0, 2).map(t => t.short || t.text)].join(' · ');

// The Check screen's piles: the set (her confirmed ones, then the accounts that fit with them), the few others worth a
// look (main sites first), everything else by site, and the ones she ruled out. Each yes or no reshuffles them.
export function shortlist(platforms, subject = '', n = 6) {
  const all = ranked(platforms), anchors = all.filter(c => c.confirmed === true), tone = c => ['good', 'amber', 'grey'].indexOf(likeness(c.score).tone);
  const open = all.filter(c => c.confirmed == null).sort((a, b) => tone(a) - tone(b) || MAIN.includes(b.platform) - MAIN.includes(a.platform) || (b.score ?? -1) - (a.score ?? -1));
  const tiers = new Map(open.map(c => [c, tier(c, anchors, subject)])), fits = open.filter(c => tiers.get(c) === 'set');
  const maybe = open.filter(c => tiers.get(c) === 'maybe'), top = (fits.length || maybe.length || anchors.length ? maybe : open.slice(0, 3)).slice(0, n), shown = new Set([...fits, ...top]);
  const { main, other } = grouped(platforms);
  const sites = [...main, ...other].map(p => ({ key: p.key, name: p.key === 'other' ? 'Smaller sites' : p.name || NAMES[p.key] || p.key, status: p.status, hidden: p.hidden || 0, why_not: p.why_not, namesakes: p.namesakes || [],
    more: open.filter(c => c.platform === p.key && !shown.has(c)) }));
  return { anchors, set: [...anchors, ...fits], top, sites, out: all.filter(c => c.confirmed === false) };
}

export const many = (n, word) => `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;

export function daysAfter(d) {
  if (d == null) return '';
  if (d === 0) return 'The day of the injury';
  return d > 0 ? `${many(d, 'day')} after the injury` : `${many(-d, 'day')} before the injury`;
}

export function when(iso) {
  if (!iso) return '';
  const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(iso) ? `${iso}T12:00:00` : iso); if (isNaN(d)) return String(iso); // a bare date is that day where she is, not UTC midnight
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

// Name, email, phone, address and handle each take several values (chips on the Who form, no limit): a list, or a
// plain string from an older caller.
export const list = v => (Array.isArray(v) ? v : v ? [v] : []).map(s => String(s).trim()).filter(Boolean);
// The Who form → the body the search gets: structured fields plus one combined line (today's backend reads q).
export function query(f) {
  const people = splitPeople(f.people), names = list(f.name), others = [...names.slice(1), ...list(f.email), ...list(f.phone), ...list(f.handle).map(h => `@${h.replace(/^@/, '')}`)];
  const q = [names[0], others.length && `also ${others.join(', ')}`, f.dob && `born ${f.dob}`, !f.dob && f.age && `age ${f.age}`, list(f.address).join('; '), f.injury_date && `injured ${f.injury_date}`, f.limits && `says they can't ${f.limits}`,
    people.length && `knows ${people.map(p => p.relation ? `${p.name} (${p.relation})` : p.name).join(', ')}`, f.extra].filter(Boolean).join('; ');
  return { q, subject: { name: names[0] || '', names, emails: list(f.email), phones: list(f.phone), handles: list(f.handle).map(h => h.replace(/^@/, '')),
    dob: f.dob || '', address: list(f.address)[0] || '', addresses: list(f.address), injury_date: f.injury_date || '', limits: f.limits || '', people, extra: f.extra || '' } };
}
export function splitPeople(text) {
  return String(text || '').split(/[\n;]+/).map(s => s.trim()).filter(Boolean).map(s => {
    const m = s.match(/^(.*?)(?:\s*[,(–-]\s*|\s+\()([^,()]+?)\)?$/); return m && m[1] ? { name: m[1].trim(), relation: m[2].trim() } : { name: s, relation: '' };
  });
}
const PROFILE = { instagram: u => `https://www.instagram.com/${u}/`, tiktok: u => `https://www.tiktok.com/@${u}`, facebook: u => `https://www.facebook.com/${u}`,
  x: u => `https://x.com/${u}`, youtube: u => `https://www.youtube.com/@${u}`, snapchat: u => `https://www.snapchat.com/add/${u}`, threads: u => `https://www.threads.net/@${u}`,
  reddit: u => `https://www.reddit.com/user/${u}`, linkedin: u => `https://www.linkedin.com/in/${u}` };
// The seed strings today's POST /api/cases understands (hunt/seed.py detect()).
export function seeds(f) {
  const out = [];
  for (const n of list(f.name)) out.push(`name:${n}`);
  if (f.dob) out.push(`dob:${f.dob}`);
  if (f.age && !f.dob) out.push(`age:${f.age}`); // a birthday says more; an age alone still narrows it
  for (const a of list(f.address)) out.push(`address:${a}`);
  for (const e of list(f.email)) out.push(`email:${e}`);
  for (const p of list(f.phone)) out.push(`phone:${p}`);
  for (const h of list(f.handle)) { const u = h.replace(/^@/, ''), site = f.handle_sites?.[u.toLowerCase()];
    out.push(site ? PROFILE[site](u) : `username:${u}`); } // a known site: its profile link (the server reads link + username from it)
  return [...out, ...extraSeeds(f.extra)];
}
// "Anything else" → whole seeds: emails, links, @handles and phone numbers as they are written ("(480) 555-0143" is one),
// and a line or comma-separated piece that is one bare word as a username. Longer phrases ("works at Sample Moving Co",
// a full name) are not cut into words: they go to the server as free text (fields.q) for its own patterns.
const TOKEN = /https?:\/\/\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|@[\w.]{2,}|\+?\(?\d[\d ().-]{6,}\d/g;
export function extraSeeds(text) {
  const out = [];
  for (const piece of String(text || '').split(/[\n,;]+/)) {
    const found = piece.match(TOKEN) || [], rest = found.reduce((s, t) => s.replace(t, ' '), piece).trim();
    out.push(...found.map(t => t.trim()));
    if (rest && !/\s/.test(rest)) out.push(rest);
  }
  return out;
}

// Live bar for collection and footage review, real counts only: "412 of 1,030 saved · 380 of 412 reviewed" (a pass while
// posts are still coming covers the ones saved so far, so a percentage would read as the whole account)
export function liveLine(s) {
  const parts = [];
  if (s.total) parts.push(`${s.saved.toLocaleString('en-US')} of ${s.total.toLocaleString('en-US')} saved`);
  else if (s.saved) parts.push(`${s.saved.toLocaleString('en-US')} saved`);
  if (s.scanTotal) parts.push(`${(s.scanned || 0).toLocaleString('en-US')} of ${s.scanTotal.toLocaleString('en-US')} reviewed`);
  return parts.join(' · ') || s.stage || 'Starting';
}
export function reduceLive(s, e) {
  if (e.type === 'collect') { s.saved = e.saved ?? s.saved; s.total = e.total ?? s.total; }
  else if (e.type === 'source') { if (e.saved != null) { s.saved = e.saved; s.total = e.total ?? s.total; } else s.saved = Math.max(s.saved, e.checked || 0); }
  else if (e.type === 'scan') { s.scanned = e.checked; s.scanTotal = e.total; }
  else if (e.type === 'stage') s.stage = e.stage === 'done' && e.first_pass ? 'Still digging: relatives, records, the detective' : { collecting: 'Saving posts', scanning: 'Reviewing footage', asking: 'Searching', finding: 'Matching' }[e.stage] || e.stage;
  else if (e.type === 'done') s.done = true;
  else if (e.type === 'error') { s.done = true; s.error = e.message; }
  return s;
}
export const freshLive = () => ({ saved: 0, total: 0, scanned: 0, scanTotal: 0, stage: '', done: false, error: null });

// Today's /api/cases/{slug}/results (people with accounts) in the v2/results shape, until the search session ships it.
export function fromOldResults(r) {
  const by = new Map();
  for (const person of r.people || []) for (const a of person.accounts || []) {
    const key = String(a.site || 'other').toLowerCase().replace(/[^a-z0-9]/g, '').replace('twitter', 'x');
    if (!by.has(key)) by.set(key, { key, name: a.site, status: 'found', candidates: [] });
    const v = String(a.verdict || '');
    by.get(key).candidates.push({ url: a.url, handle: a.handle, name: person.own ? person.name : '', photo: '', why: person.own ? person.summary : '',
      score: /certain|very likely/.test(v) ? 0.9 : /likely/.test(v) && !/unlikely/.test(v) ? 0.75 : /possible/.test(v) ? 0.5 : 0.2,
      clues: [], confirmed: person.confirmed ? true : null });
  }
  for (const p of by.values()) if (p.candidates.length > 1) p.status = 'several';
  return { platforms: [...by.values()] };
}

// Today's scan hits (GET /api/cases/{slug}/posts → hits) in the reel shape, until the footage session ships /reel.
export function fromHits(slug, hits, q) {
  const ev = f => f ? `/evidence/${encodeURIComponent(slug)}/${encodeURIComponent(String(f).split('/').pop())}` : '';
  const t = String(q || '').toLowerCase();
  return (hits || []).map(h => ({ id: h.id, post_id: h.post_id, sentence: h.what || h.caption || h.category, category: h.category, days_after: h.days_after ?? null,
    who: h.who === 'subject' ? 'him' : h.who || 'unknown', score: h.p ?? null, posted_at: h.posted_at, url: h.url, platform: h.source, status: h.status,
    child_faces: !!h.blur, t0: h.t0, t1: h.t1, thumb: /\.(jpe?g|png|webp|gif)$/i.test(h.file || '') ? ev(h.file) : '', clip: /\.(mp4|mov|webm|m4v)$/i.test(h.file || '') ? ev(h.file) : '' }))
    .filter(m => !t || `${m.sentence} ${m.category}`.toLowerCase().includes(t));
}

// GET /reel (hunt/api2/reel.py): {moments: [{media_id, post_id, t, t0, t1, score, categories, thumb, sentence, hit_id, status,
// who, children, posted_at, days_after, source, url, caption}]} → the card shape. Keep/Skip need a hit_id; without one id is null.
export function fromReel(r) {
  const out = (Array.isArray(r) ? r : r?.moments || []).map(m => m.hit_id === undefined ? m : {
    ...m, id: m.hit_id ?? null, key: m.hit_id ?? `${m.media_id}-${m.t0 ?? ''}`, platform: m.platform || m.source,
    sentence: m.sentence || m.caption || (m.categories || []).join(', '), who: m.who === 'subject' ? 'him' : m.who,
    child_faces: (m.children || []).length > 0, category: (m.categories || [])[0] });
  out.indexed = r?.indexed?.rows ?? null; // 0: the footage isn't indexed yet, so a search can't find anything
  if (r?.counts) out.counts = r.counts; // over every moment, not just the page
  return out;
}

// GET /circle (hunt/circle.py) → lists of {text, url} per section, and people as {name, relation, why, url}.
export function fromCircle(d) {
  const L = v => Array.isArray(v) ? v : [];
  const top = o => Object.entries(o || {}).sort((a, b) => b[1] - a[1]).filter(([, n]) => n).slice(0, 2).map(([k]) => k);
  const hours = L(d?.routine?.hours), peak = hours.length ? hours.indexOf(Math.max(...hours)) : -1;
  const clock = h => `${h % 12 || 12} ${h < 12 ? 'am' : 'pm'}`;
  return {
    ran: !!d && Object.keys(d).length > 0, // {} before any search: "not searched" is not "searched, none found"
    people: L(d?.people).map(p => ({ name: p.name, relation: p.relation, label: p.label, how: p.how, found: p.found, why: p.why || p.quote, url: p.url || p.source_url, photo: p.minor ? '' : p.photo })),
    by_others: L(d?.by_others).map(p => typeof p === 'string' ? p : { text: [p.posted_by && `@${p.posted_by}`, p.text, p.posted_at && when(p.posted_at)].filter(Boolean).join(' · ') || p.url, url: p.url }),
    showing_up: L(d?.showing_up).map(s => typeof s === 'string' ? s : s.text ? s : { text: `@${s.handle} shows up with them${s.count ? ` in ${many(s.count, 'post')}` : ''}`, url: s.url }),
    home_area: L(d?.home_area).map(h => typeof h === 'string' || h.text ? h : { text: `${h.place}${h.posts ? ` (${many(h.posts, 'post')})` : ''}` }),
    routine: Array.isArray(d?.routine) ? d.routine : top(d?.routine?.days).length ? [{ text: `Posts most on ${top(d.routine.days).join(' and ')}${peak >= 0 && hours[peak] ? `, around ${clock(peak)}` : ''}` }] : [],
    days: L(d?.days).map(x => typeof x === 'string' ? x : { text: x.text, url: (x.urls || [])[0] || x.url }),
    side_jobs: L(d?.side_jobs).map(x => typeof x === 'string' || x.text ? x : { text: [x.what, x.date && when(x.date)].filter(Boolean).join(' · '), url: x.url }),
  };
}

// GET /results → platforms (hunt/search.py checklist()): there `confirmed` is only "marked him"; her call is `decision`
// ('him'|'not him'|'unsure'|null). Photos on other sites can't load under the page's CSP (img-src 'self'), so they're
// dropped for the initial until the server serves them from this origin.
export function fromChecklist(platforms) {
  return { platforms: (platforms || []).map(p => ({ ...p, candidates: (p.candidates || []).map(c => ({ ...c,
    confirmed: c.decision === 'him' ? true : c.decision === 'not him' ? false : null,
    photo: /^(\/|data:)/.test(c.photo || '') ? c.photo : '' })) })) };
}

// A pasted profile link for "Scan these accounts".
const SITES = [['instagram', 'Instagram'], ['facebook', 'Facebook'], ['fb.com', 'Facebook'], ['tiktok', 'TikTok'], ['threads', 'Threads'], ['twitter', 'X'], ['x.com', 'X'],
  ['youtube', 'YouTube'], ['linkedin', 'LinkedIn'], ['snapchat', 'Snapchat'], ['bsky', 'Bluesky'], ['strava', 'Strava'], ['reddit', 'Reddit'], ['pinterest', 'Pinterest']];
export function profile(line) { // 'instagram.com/rae_o' → {url, site: 'Instagram', handle: 'rae_o'}; null if it isn't a link
  const s = line.trim(); if (!s) return null;
  try {
    const u = new URL(/^https?:\/\//i.test(s) ? s : `https://${s}`), host = u.hostname.replace(/^(www|m)\./, '');
    if (!host.includes('.')) return null;
    const site = SITES.find(([k]) => host.includes(k))?.[1] || host;
    const handle = decodeURIComponent(u.pathname.split('/').filter(Boolean).filter(p => !/^(in|user|c|channel|profile\.php)$/.test(p))[0] || u.searchParams.get('id') || '').replace(/^@/, '');
    return { url: u.href, site, handle };
  } catch { return null; }
}

// --- The Reel at the size of a 300-video account: filters and days -------------------------------------------------
// "Talking about it" = their own words about the accident, injury or claim, said or written: footage's "about_case"
// (an older server marked it "talks" + "injury"; a spoken "went to the gym" is ["sport", "talks"] and counts as physical
// activity). "face" is a clear view of the face.
// Counts come from the server's `counts` (over every moment, not just the page) when it sends them.
const PHYSICAL = new Set(['activity', 'lifting', 'sport', 'walks', 'driving', 'travel', 'other_job']);
export const REEL_FILTERS = [['talks', 'Talking'], ['activity', 'Activity'], ['face', 'Faces'], ['all', 'All']];
export function inFilter(m, f) {
  const c = m.categories || (m.category ? [m.category] : []);
  if (f === 'talks') return c.includes('about_case') || (c.includes('talks') && c.includes('injury'));
  if (f === 'activity') return c.some(k => PHYSICAL.has(k));
  if (f === 'face') return c.includes('face') || !!m.clear_face;
  return true;
}
export function reelCounts(items) {
  const own = Object.fromEntries(REEL_FILTERS.map(([k]) => [k, items.filter(m => inFilter(m, k)).length])), srv = items.counts;
  if (!srv) return own; // the server's talks counts every spoken moment, so "talking about it" is about_case
  return { talks: srv.about_case ?? srv.injury_talks ?? own.talks, activity: srv.activity ?? own.activity, face: srv.face ?? own.face, all: srv.all ?? own.all };
}
// Days, each {key: 'YYYY-MM-DD' | '', label, days_after, items}: after the date of loss newest first, then the days
// before it newest first, then moments with no date. Inside a day, the server's order.
export function byDay(items) {
  const day = iso => { const d = new Date(iso); return isNaN(d) ? '' : `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const groups = new Map();
  for (const m of items) { const k = m.day || (m.posted_at ? day(m.posted_at) : ''); if (!groups.has(k)) groups.set(k, { key: k, days_after: m.days_after ?? null, items: [] }); groups.get(k).items.push(m); }
  const rank = g => !g.key ? 2 : g.days_after != null && g.days_after < 0 ? 1 : 0;
  return [...groups.values()].sort((a, b) => rank(a) - rank(b) || b.key.localeCompare(a.key)).map(g => ({ ...g,
    label: g.key ? new Date(`${g.key}T12:00:00`).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }) : 'Date not known' }));
}
export const clock = s => s == null || isNaN(s) ? '' : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

// Every kind of clue comes from the server's list (GET /api/clue-types: {type, group, label, means, source, direction}), so
// no clue's name is written in the UI. The server names each type's icon too; the icon per group is only the fallback for a list without one.
export const CLUE_GROUP_ICON = { 'Name and handle': 'user', Place: 'map-pin', 'Birthday and age': 'cake', 'People around them': 'users', Work: 'briefcase', 'Photos and face': 'image',
  'Links between accounts': 'link', 'Posts and comments': 'message-circle', 'Public records': 'file-text', 'Searches and listings': 'search', 'Email and phone': 'mail', 'Her decision': 'check' };
// A tie or reason with what the list says about its kind: label (the server's own on the tie wins), group, icon, means, source.
// A kind the list doesn't know keeps what it had and gets the plain check icon.
export function withClueType(t, types) {
  if (t.where === 'comment') return { ...t, group: 'Posts and comments', icon: CLUE_GROUP_ICON['Posts and comments'] }; // rank marks a comment tie with where, not with a type of its own
  const k = types?.get(t.where) || types?.get(t.type) || types?.get(t.kind);
  return k ? { ...t, label: t.label || k.label, group: k.group, icon: k.icon || CLUE_GROUP_ICON[k.group] || 'check', means: k.means, source: k.source } : { ...t, icon: t.icon || 'check' };
}
